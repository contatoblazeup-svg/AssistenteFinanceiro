"""Cliente HTTP Pluggy somente leitura. Credenciais permanecem no ambiente local."""
from __future__ import annotations

import json
import os
import time
from urllib.parse import quote, urlsplit, parse_qsl, urlencode
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError, URLError

BASE='https://api.pluggy.ai'
MAX_RESPONSE=32*1024*1024
MAX_PAGES=1000

class PluggyError(RuntimeError):
    pass

class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Não encaminhar X-API-KEY ou corpo de autenticação para outra URL.
        return None

class PluggyClient:
    def __init__(self, client_id=None, client_secret=None):
        self.client_id=client_id or os.getenv('PLUGGY_CLIENT_ID')
        self.client_secret=client_secret or os.getenv('PLUGGY_CLIENT_SECRET')
        if not self.client_id or not self.client_secret:
            raise PluggyError('Configure PLUGGY_CLIENT_ID e PLUGGY_CLIENT_SECRET no ambiente local.')
        self.api_key=None
        self.expires_at=0
        self._opener=build_opener(_NoRedirect())

    def _request(self, method, path, payload=None, *, timeout=35, retry_limit=2):
        if not isinstance(path,str) or not path.startswith('/') or path.startswith('//') or '#' in path:
            raise PluggyError('Caminho de API inválido.')
        data=json.dumps(payload).encode() if payload is not None else None
        refreshed=False
        retries=0
        while True:
            headers={'Accept':'application/json'}
            if data is not None: headers['Content-Type']='application/json'
            if path!='/auth': headers['X-API-KEY']=self._auth()
            req=Request(BASE+path,data=data,headers=headers,method=method)
            try:
                with self._opener.open(req,timeout=timeout) as res:
                    raw=res.read(MAX_RESPONSE+1)
                    if len(raw)>MAX_RESPONSE:
                        raise PluggyError('Resposta da Pluggy acima do limite permitido.')
                    try: return json.loads(raw.decode('utf-8'))
                    except (ValueError,UnicodeDecodeError) as exc:
                        raise PluggyError('Resposta JSON inválida da Pluggy.') from exc
            except HTTPError as e:
                code=e.code
                retry_after=e.headers.get('Retry-After','') if e.headers else ''
                e.close()
                if code==401 and path!='/auth' and not refreshed and retry_limit:
                    self.api_key=None; self.expires_at=0; refreshed=True
                    continue
                if method=='GET' and code in {429,500,502,503,504} and retries<retry_limit:
                    delay=min(10,max(1,int(retry_after))) if retry_after.isdecimal() and len(retry_after)<=4 else 2**retries
                    retries+=1
                    time.sleep(delay)
                    continue
                # Não imprimir conteúdo bruto: pode conter dados bancários/segredos.
                raise PluggyError(f'Pluggy respondeu HTTP {code}.') from None
            except (URLError,TimeoutError,ConnectionError) as exc:
                if method=='GET' and retries<retry_limit:
                    time.sleep(2**retries); retries+=1; continue
                raise PluggyError('Falha de conexão com Pluggy.') from None

    def _auth(self):
        if not self.api_key or time.time()>=self.expires_at-60:
            result=self._request('POST','/auth',{'clientId':self.client_id,'clientSecret':self.client_secret})
            token=result.get('apiKey') if isinstance(result,dict) else None
            if not isinstance(token,str) or not token.strip():
                raise PluggyError('Autenticação Pluggy retornou chave inválida.')
            self.api_key=token
            self.expires_at=time.time()+7100
        return self.api_key

    def get(self,path):
        return self._request('GET',path)

    @staticmethod
    def _results(result):
        if isinstance(result,list):
            rows=result
        elif isinstance(result,dict) and isinstance(result.get('results'),list):
            rows=result['results']
        else:
            raise PluggyError('Resposta da Pluggy sem lista válida de resultados.')
        if any(not isinstance(row,dict) for row in rows):
            raise PluggyError('Resposta da Pluggy com registro inválido.')
        return rows

    @staticmethod
    def _next_path(value, endpoint):
        if not isinstance(value,str) or not value.strip():
            raise PluggyError('Cursor de paginação inválido.')
        parsed=urlsplit(value)
        if parsed.fragment or parsed.username or parsed.password:
            raise PluggyError('Cursor de paginação inválido.')
        if value.startswith('?'):
            return endpoint + value
        if not parsed.scheme and not parsed.netloc and parsed.path==endpoint:
            return value
        if parsed.scheme=='https' and parsed.netloc==urlsplit(BASE).netloc and parsed.path==endpoint:
            return endpoint + ('?'+parsed.query if parsed.query else '')
        raise PluggyError('Cursor de paginação fora do endpoint autorizado.')

    def _paged(self,path,*,cursor_required=False,max_pages=MAX_PAGES,get=None):
        get=get or self.get
        endpoint=urlsplit(path).path
        rows=[]
        visited=set()
        seen_page_ids=set()
        expected_total=None
        for _ in range(max_pages):
            if path in visited: raise PluggyError('A paginação da Pluggy retornou um cursor repetido.')
            visited.add(path)
            page=get(path)
            if cursor_required and not isinstance(page,dict):
                raise PluggyError('Resposta inesperada na listagem paginada de transações.')
            chunk=self._results(page)
            # Resposta não confiável se um conjunto completo de IDs é repetido em outra página.
            signature=tuple(str(r.get('id')) for r in chunk)
            if signature and all(r.get('id') is not None for r in chunk):
                if signature in seen_page_ids:
                    raise PluggyError('A paginação da Pluggy repetiu uma página de registros.')
                seen_page_ids.add(signature)
            rows.extend(chunk)
            if isinstance(page,dict):
                if isinstance(page.get('total'),int) and not isinstance(page.get('total'),bool):
                    total=page['total']
                    if total<0: raise PluggyError('Total de registros inválido.')
                    if expected_total is not None and total!=expected_total:
                        raise PluggyError('Total de registros mudou durante paginação; tente novamente.')
                    expected_total=total
                if page.get('next') is not None and page.get('next')!='':
                    path=self._next_path(page['next'],endpoint)
                    continue
                # v1 pode retornar metadados page/totalPages em vez de cursor.
                if 'totalPages' in page and page.get('totalPages') is not None:
                    pages=page['totalPages']
                    current=page.get('page',1)
                    if (isinstance(pages,bool) or not isinstance(pages,int) or pages<0
                        or isinstance(current,bool) or not isinstance(current,int) or current<1):
                        raise PluggyError('Metadados de paginação inválidos.')
                    if current<pages:
                        args=dict(parse_qsl(urlsplit(path).query,keep_blank_values=True))
                        args['page']=str(current+1)
                        path=endpoint+'?'+urlencode(args)
                        continue
            if expected_total is not None and len(rows)!=expected_total:
                raise PluggyError('Resposta paginada incompleta; dados locais preservados.')
            return rows
        raise PluggyError('Limite de paginação da Pluggy excedido.')

    def items(self):
        return self._paged('/v2/items')

    def item(self,item_id):
        result=self.get('/items/'+quote(str(item_id),safe=''))
        if not isinstance(result,dict) or str(result.get('id'))!=str(item_id):
            raise PluggyError('A Pluggy retornou conexão diferente da solicitada.')
        return result

    def accounts(self,item_id):
        return self._paged('/accounts?itemId='+quote(str(item_id),safe=''))

    def investments(self,item_id):
        return self._paged('/investments?itemId='+quote(str(item_id),safe=''))

    def bills(self,account_id):
        return self._paged('/bills?accountId='+quote(str(account_id),safe=''))

    def transactions(self,account_id,date_from):
        path=f'/v2/transactions?accountId={quote(str(account_id),safe="")}&dateFrom={quote(str(date_from),safe="")}'
        return self._paged(path,cursor_required=True)

    def investment_transactions(self,investment_id,date_from,date_to):
        endpoint='/v2/investments/'+quote(str(investment_id),safe='')+'/transactions'
        path=endpoint+'?'+urlencode({'dateFrom':date_from,'dateTo':date_to})
        # Bounded enrichment; a failure leaves balances available and prior
        # observation marked stale. Never silently truncate a second page.
        return self._paged(path,cursor_required=True,max_pages=2,
                           get=lambda p:self._request('GET',p,timeout=3,retry_limit=0))
