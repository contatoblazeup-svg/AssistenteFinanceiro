"""Servidor financeiro local. O proxy privado tem listener exclusivo em loopback.

Modelo de confiança: os processos e administradores do computador local já podem
ler os arquivos financeiros. O Tailscale Serve, e apenas ele, deve encaminhar
requisições remotas para a porta 8766. Não publique a porta local 8765, nem use
Funnel. A identidade fornecida pelo Serve é obrigatória no listener remoto,
mesmo quando ele reescreve o campo Host.
"""
from __future__ import annotations

from dataclasses import dataclass
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from threading import Thread
from urllib.parse import urlsplit
import html
import json
import math
import os
import re
import secrets

from storage import ROOT, DB_PATH, connect, import_payload, export_payload
from storage import set_category, set_category_key, merge_category_rules, set_budget
from gerenciar_dados import import_payload_with_backup

WEB = ROOT / 'web'
LOCAL_PORT = 8765
REMOTE_PORT = 8766
ALLOWED_HOSTS = {'127.0.0.1', 'localhost'}
MAX_BODY = 8_000_000
_DNS_NAME = re.compile(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*\Z')


@dataclass(frozen=True)
class AccessConfig:
    user: str
    host: str

    @property
    def origin(self):
        return f'https://{self.host}'


def _parse_host(value: str):
    """Host deve ser autoridade DNS/IPv4 simples, sem URL, caminho ou credenciais."""
    if not isinstance(value, str) or len(value) > 260:
        return None, None
    match = re.fullmatch(r'([A-Za-z0-9.-]+)(?::([0-9]{1,5}))?', value)
    if not match:
        return None, None
    name, port_text = match.groups()
    if len(name) > 253 or not _DNS_NAME.fullmatch(name):
        return None, None
    port = int(port_text) if port_text else None
    if port is not None and (port < 1 or port > 65535 or str(port) != port_text):
        return None, None
    return name.lower(), port


def _host_is_local(host_header: str, server_port: int) -> bool:
    hostname, port = _parse_host(host_header)
    return hostname in ALLOWED_HOSTS and port == server_port


def _is_tailnet_host(host_header: str) -> bool:
    hostname, port = _parse_host(host_header)
    return bool(hostname and hostname.endswith('.ts.net') and hostname.count('.') >= 3 and port in (None, 443))


def _parse_origin(origin: str):
    if not isinstance(origin, str) or len(origin) > 270:
        return None, None, None
    # Origin serializado pelo navegador não possui caminho/query/fragmento.
    match = re.fullmatch(r'(https?)://([^/]+)', origin)
    if not match:
        return None, None, None
    scheme, authority = match.groups()
    name, port = _parse_host(authority)
    if name is None:
        return None, None, None
    return scheme, name, port if port is not None else (443 if scheme == 'https' else 80)


def _origin_is_local(origin: str, server_port: int, host_header: str | None = None) -> bool:
    scheme, name, port = _parse_origin(origin)
    return (scheme == 'http' and name in ALLOWED_HOSTS and port == server_port
            and (host_header is None or _parse_host(host_header) == (name, port)))


def _origin_is_tailnet(origin: str, configured_host: str) -> bool:
    scheme, name, port = _parse_origin(origin)
    expected_name, expected_port = _parse_host(configured_host)
    return (scheme == 'https' and port == 443 and _is_tailnet_host(configured_host)
            and name == expected_name and expected_port in (None, 443))


def _load_access_config(path: Path | None = None) -> AccessConfig | None:
    """Leitura local; valores inválidos/antigos nunca habilitam acesso remoto."""
    config = ROOT / 'access.env' if path is None else Path(path)
    keys = ('TAILSCALE_ALLOWED_USER', 'TAILSCALE_ALLOWED_HOST')
    values = {key: os.environ.get(key, '') for key in keys}
    if config.exists():
        seen = set()
        for line in config.read_text(encoding='utf-8-sig').splitlines():
            line = line.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            key, value = line.split('=', 1)
            key = key.strip()
            if key in keys:
                if key in seen:
                    raise ValueError('Configuração de acesso possui campo repetido.')
                seen.add(key)
                values[key] = value.strip().strip('"\'')
    user = values['TAILSCALE_ALLOWED_USER'].strip().lower()
    host = values['TAILSCALE_ALLOWED_HOST'].strip().lower()
    if not user and not host:
        return None
    if (not user or len(user) > 254 or not user.isascii() or any(ch.isspace() or ord(ch) < 33 or ord(ch) == 127 for ch in user)
            or user.startswith('seu-email') or '@' not in user):
        raise ValueError('Preencha a identidade Tailscale autorizada em access.env.')
    if not _is_tailnet_host(host) or _parse_host(host)[1] is not None or host.startswith('seu-pc.'):
        raise ValueError('Preencha o hostname Tailscale exato do computador, sem https:// ou porta, em access.env.')
    return AccessConfig(user=user, host=host)


def init_db(db_path=DB_PATH, demo_path=None):
    """Cria a base demo apenas na primeira inicialização; nunca repovoa base vazia."""
    db_path = Path(db_path)
    demo_path = Path(demo_path) if demo_path else ROOT / 'data' / 'demo.json'
    first_run = not db_path.exists()
    con = connect(db_path); con.close()
    if first_run:
        import_payload(json.loads(demo_path.read_text(encoding='utf-8')), db_path)


def _reject_json_constant(value):
    raise ValueError('JSON não aceita NaN ou Infinity.')


def _finite_float(value):
    parsed = float(value)
    if not math.isfinite(parsed):
        raise ValueError('JSON possui número fora do limite.')
    return parsed


def _bounded_int(value):
    # Evita conversões custosas de inteiros com milhões de dígitos no Python 3.10.
    if len(value) > 180:
        raise ValueError('JSON possui inteiro fora do limite.')
    return int(value)


def _unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError('JSON possui chave repetida.')
        obj[key] = value
    return obj


def _render_document(template: str, payload: dict, nonce: str) -> bytes:
    # Nonce apenas no modelo local confiável; os dados vêm depois e jamais
    # contêm '<' literal, impedindo fechar o bloco script ou criar nova tag.
    template = re.sub(r'<script\b(?=[\s>])', f'<script nonce="{html.escape(nonce, quote=True)}"', template, flags=re.I)
    data = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    data = data.replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026').replace('\u2028', '\\u2028').replace('\u2029', '\\u2029')
    template, count = re.subn(r'(<script\b[^>]+id=["\']dados["\'][^>]*>).*?(</script>)',
                              lambda m: m.group(1) + data + m.group(2), template, count=1, flags=re.I | re.S)
    if count != 1:
        raise ValueError('Bloco de dados do painel não encontrado.')
    return template.encode('utf-8')


def _content_security_policy(nonce: str | None):
    script = f"'nonce-{nonce}' 'strict-dynamic'" if nonce else "'none'"
    return (f"default-src 'none'; script-src {script}; style-src 'unsafe-inline'; "
            "img-src 'self' data:; connect-src 'self'; font-src 'self' data:; worker-src 'self'; "
            "manifest-src 'self'; base-uri 'none'; object-src 'none'; frame-ancestors 'none'; form-action 'none'")


class Handler(BaseHTTPRequestHandler):
    """Listener exclusivamente local; nenhum cabeçalho de proxy é confiável aqui."""
    server_version = 'PainelFinanceiroLocal/3.0'
    sys_version = ''
    proxy_only = False

    def setup(self):
        self.request.settimeout(20)
        self._nonce = None
        super().setup()

    def log_message(self, fmt, *args):
        # Não gravar caminho/consulta, descrições, cabeçalhos ou corpo de requisição.
        pass

    def log_request(self, code='-', size='-'):
        print(f'[HTTP] {code}')

    def end_headers(self):
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Permissions-Policy', 'camera=(), microphone=(), geolocation=(), payment=()')
        self.send_header('Cache-Control', 'no-store, max-age=0')
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        self.send_header('Content-Security-Policy', _content_security_policy(self._nonce))
        super().end_headers()

    def send_bytes(self, code, raw, content_type):
        self.send_response(code)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(raw)

    def send_json(self, code, obj):
        raw = json.dumps(obj, ensure_ascii=False, allow_nan=False).encode('utf-8')
        self.send_bytes(code, raw, 'application/json; charset=utf-8')

    def _single_header(self, name):
        values = self.headers.get_all(name, [])
        if len(values) > 1:
            raise ValueError('Cabeçalho ambíguo.')
        return values[0] if values else None

    def _trusted_request(self, require_same_origin=False):
        try:
            if self.client_address[0] != '127.0.0.1':
                raise ValueError('Conexão fora do loopback.')
            host = self._single_header('Host') or ''
            origin = self._single_header('Origin')
            site = (self._single_header('Sec-Fetch-Site') or '').lower()
            # Nem mesmo uma página de outro subdomínio/porta do mesmo site deve
            # iniciar leitura ou escrita. A abertura direta de uma aba é 'none'.
            if site not in ('', 'none', 'same-origin'):
                raise ValueError('Requisição de outra origem.')
            if self.proxy_only:
                config = getattr(self.server, 'access_config', None)
                if not isinstance(config, AccessConfig):
                    raise ValueError('Acesso privado não configurado.')
                user = (self._single_header('Tailscale-User-Login') or '').strip().lower()
                if not user or user != config.user:
                    raise ValueError('Identidade Tailscale não autorizada.')
                remote_host, remote_port = _parse_host(host)
                # Host pode ser reescrito pelo Serve. O listener é dedicado e
                # exige identidade em ambos os casos, ao contrário do antigo.
                if not (_host_is_local(host, self.server.server_port) or
                        (remote_host == config.host and remote_port in (None, 443))):
                    raise ValueError('Host privado não autorizado.')
                forwarded_host = self._single_header('X-Forwarded-Host')
                if forwarded_host is not None:
                    fn, fp = _parse_host(forwarded_host)
                    if fn != config.host or fp not in (None, 443):
                        raise ValueError('Host encaminhado não autorizado.')
                forwarded_proto = self._single_header('X-Forwarded-Proto')
                if forwarded_proto is not None and forwarded_proto.lower() != 'https':
                    raise ValueError('Proxy privado sem HTTPS.')
                if origin is not None and not _origin_is_tailnet(origin, config.host):
                    raise ValueError('Origem privada não autorizada.')
                if require_same_origin and origin is None:
                    raise ValueError('Origem HTTPS obrigatória.')
            else:
                # Uma publicação antiga/de configuração errada para 8765 não
                # pode passar como acesso local se houver sinais de proxy.
                for header in self.headers.keys():
                    lower = header.lower()
                    if lower.startswith(('tailscale-', 'x-forwarded-')) or lower in ('forwarded', 'x-real-ip'):
                        raise ValueError('Proxy não permitido na porta local.')
                if not _host_is_local(host, self.server.server_port):
                    raise ValueError('Host local não autorizado.')
                if origin is not None and not _origin_is_local(origin, self.server.server_port, host):
                    raise ValueError('Origem local não autorizada.')
                if require_same_origin and origin is None:
                    raise ValueError('Origem local obrigatória.')
            if not self.path.startswith('/') or self.path.startswith('//') or '#' in self.path:
                raise ValueError('Caminho inválido.')
        except ValueError:
            self.send_json(403, {'error': 'Host, identidade ou origem não autorizados'})
            return False
        return True

    def read_json(self):
        if self.headers.get_all('Transfer-Encoding'):
            raise ValueError('Transfer-Encoding não suportado.')
        raw_length = self._single_header('Content-Length')
        if raw_length is None or not re.fullmatch(r'[0-9]{1,8}', raw_length):
            raise ValueError('Content-Length inválido ou ausente.')
        n = int(raw_length)
        if n < 2 or n > MAX_BODY:
            raise ValueError('Tamanho inválido. Limite de 8 MB.')
        if not self._single_header('Content-Type') or self.headers.get_content_type().lower() != 'application/json':
            raise ValueError('Content-Type deve ser application/json.')
        charset = self.headers.get_content_charset()
        if charset is not None and charset.lower() not in ('utf-8', 'utf8'):
            raise ValueError('JSON deve usar UTF-8.')
        try:
            raw = self.rfile.read(n)
            if len(raw) != n:
                raise ValueError('Corpo incompleto.')
            body = json.loads(raw.decode('utf-8'), parse_constant=_reject_json_constant,
                              parse_float=_finite_float, parse_int=_bounded_int, object_pairs_hook=_unique_object)
            # Rejeita surrogates isolados escapados, que não são Unicode válido.
            json.dumps(body, ensure_ascii=False, allow_nan=False).encode('utf-8')
        except (UnicodeError, json.JSONDecodeError, RecursionError, TimeoutError) as exc:
            raise ValueError('JSON inválido.') from exc
        if not isinstance(body, dict):
            raise ValueError('O corpo deve ser um objeto JSON.')
        return body

    def _path(self):
        return urlsplit(self.path).path

    def do_GET(self):
        if not self._trusted_request():
            return
        p = self._path()
        try:
            if p == '/api/health':
                mode = 'tailscale-identity' if self.proxy_only else 'localhost-only'
                return self.send_json(200, {'ok': True, 'database': DB_PATH.exists(), 'mode': mode})
            static = {
                '/manifest.webmanifest': ('manifest.webmanifest', 'application/manifest+json'),
                '/sw.js': ('sw.js', 'application/javascript; charset=utf-8'),
                '/icons/icon-192.png': ('icons/icon-192.png', 'image/png'),
                '/icons/icon-512.png': ('icons/icon-512.png', 'image/png'),
            }
            if p in static:
                name, content_type = static[p]
                try:
                    raw = (WEB / name).read_bytes()
                except OSError:
                    return self.send_json(404, {'error': 'Arquivo não encontrado'})
                return self.send_bytes(200, raw, content_type)
            if p == '/api/data':
                return self.send_json(200, export_payload())
            if p in ('/', '/index.html'):
                self._nonce = secrets.token_urlsafe(24)
                raw = _render_document((WEB / 'modelo.html').read_text(encoding='utf-8'), export_payload(), self._nonce)
                return self.send_bytes(200, raw, 'text/html; charset=utf-8')
            return self.send_json(404, {'error': 'Rota não encontrada'})
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception:
            self._nonce = None
            return self.send_json(500, {'error': 'Não foi possível carregar os dados'})

    do_HEAD = do_GET

    def do_OPTIONS(self):
        if self._trusted_request():
            self.send_json(405, {'error': 'Método não permitido'})

    def do_POST(self):
        if not self._trusted_request(require_same_origin=True):
            return
        p = self._path()
        if p not in ('/api/import', '/api/categories', '/api/rules', '/api/settings'):
            return self.send_json(404, {'error': 'Rota não encontrada'})
        try:
            body = self.read_json()
            if p == '/api/import':
                if self.proxy_only:
                    return self.send_json(403, {'error': 'Substituição da base permitida somente no computador local'})
                count = import_payload_with_backup(body)
                return self.send_json(200, {'ok': True, 'imported': count})
            if p == '/api/categories':
                if set(body) not in ({'key', 'category'}, {'description', 'category'}):
                    raise ValueError('Informe key (ou description) e category.')
                if not all(isinstance(v, str) for v in body.values()):
                    raise ValueError('A descrição/chave e a categoria devem ser texto.')
                if 'key' in body:
                    set_category_key(body['key'], body['category'])
                else:
                    set_category(body['description'], body['category'])
                return self.send_json(200, {'ok': True})
            if p == '/api/rules':
                if set(body) != {'rules'} or not isinstance(body['rules'], dict):
                    raise ValueError('Informe um objeto rules.')
                # Migração de regras antigas do browser. Só acrescenta chaves
                # novas; nunca sobrescreve regras explícitas de outro aparelho.
                merge_category_rules(body['rules'], overwrite=False)
                return self.send_json(200, {'ok': True, 'received': len(body['rules'])})
            if p == '/api/settings':
                if set(body) != {'meta'} or isinstance(body['meta'], bool) or not isinstance(body['meta'], (int, float)):
                    raise ValueError('Informe meta numérica.')
                meta = set_budget(body['meta'])
                return self.send_json(200, {'ok': True, 'meta': meta})
        except (ValueError, KeyError, TypeError, OverflowError) as exc:
            return self.send_json(400, {'error': str(exc)[:200] or 'Dados inválidos'})
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception:
            return self.send_json(500, {'error': 'Não foi possível concluir a operação'})


class ProxyHandler(Handler):
    """Listener privado: falha fechada sem configuração ou identidade válida."""
    proxy_only = True


def main():
    try:
        config = _load_access_config()
    except (ValueError, OSError) as exc:
        print(f'Acesso privado desativado: {exc}')
        config = None
    init_db()
    with ThreadingHTTPServer(('127.0.0.1', LOCAL_PORT), Handler) as local:
        remote = None
        try:
            print(f'Painel local: http://127.0.0.1:{LOCAL_PORT}')
            if config:
                try:
                    remote = ThreadingHTTPServer(('127.0.0.1', REMOTE_PORT), ProxyHandler)
                    remote.access_config = config
                    Thread(target=remote.serve_forever, daemon=True).start()
                    print(f'Listener privado preparado: 127.0.0.1:{REMOTE_PORT} (somente Tailscale Serve).')
                except OSError:
                    print(f'Acesso privado desativado: não foi possível abrir a porta {REMOTE_PORT}.')
            print('Dados armazenados em data/painel.sqlite3. Para encerrar, Ctrl+C.')
            local.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            if remote is not None:
                remote.shutdown()
                remote.server_close()


if __name__ == '__main__':
    main()
