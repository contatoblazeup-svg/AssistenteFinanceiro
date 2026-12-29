"""Consultas somente leitura ao CoinGecko e Aave V3.

Fontes oficiais:
https://docs.coingecko.com/reference/endpoint-overview
https://docs.coingecko.com/demo/reference/authentication
https://www.coingecko.com/en/api/wallet
https://aave.com/docs/aave-v3/markets/positions
https://aave.com/docs/aave-v3/markets/data

Nenhuma credencial, endereço de RPC, URL ou consulta GraphQL é recebida do cliente.
Endereços públicos são enviados apenas aos provedores selecionados na tela de cripto.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.parse import urlencode
from urllib.error import HTTPError, URLError
import json
import os
import re
import math

WATCHLIST = {
    'bitcoin': ('BTC', 'Bitcoin'),
    'ethereum': ('ETH', 'Ethereum'),
    'solana': ('SOL', 'Solana'),
    'binancecoin': ('BNB', 'BNB'),
    'pendle': ('PENDLE', 'Pendle'),
    'internet-computer': ('ICP', 'Internet Computer'),
    'chainlink': ('LINK', 'Chainlink'),
    'aave': ('AAVE', 'Aave'),
    'lido-dao': ('LDO', 'Lido DAO'),
}
NETWORKS = {'eth':1, 'arbitrum':42161, 'base':8453, 'optimism':10,
            'polygon_pos':137, 'bsc':56, 'avax':43114, 'solana':None}
EVM = re.compile(r'0x[0-9a-fA-F]{40}\Z')
COIN = re.compile(r'[a-z0-9][a-z0-9-]{0,79}\Z')
BASE58 = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz'
MAX_WALLETS = 3
MAX_HOLDINGS = 50
MAX_MARKETS = 50
MAX_ROWS = 300
MAX_RESPONSE = 2_000_000
DEMO = 'https://api.coingecko.com/api/v3'
PRO = 'https://pro-api.coingecko.com/api/v3'
AAVE = 'https://api.v3.aave.com/graphql'
DEFAULT = {'holdings': [], 'wallets': []}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Unavailable(Exception):
    """Deliberately sanitized external error."""


def _dict(x):
    return x if isinstance(x, dict) else {}


def _text(x, fallback='', maxlen=120):
    if not isinstance(x, str):
        return fallback
    return ''.join(c for c in x if c.isprintable()).strip()[:maxlen] or fallback


def _number(x, *, nonnegative=False):
    """Finite numeric output, only within conservative application bounds."""
    if isinstance(x, bool) or not isinstance(x, (int, float, str, Decimal)):
        return None
    if isinstance(x, str) and (not x or len(x) > 80):
        return None
    try:
        d = Decimal(str(x))
        if not d.is_finite() or abs(d) > Decimal('1e18') or (nonnegative and d < 0):
            return None
        n = float(d)
        return n if math.isfinite(n) else None
    except (ValueError, InvalidOperation, OverflowError):
        return None


def _solana(s):
    if not isinstance(s, str) or not 32 <= len(s) <= 44 or any(c not in BASE58 for c in s):
        return False
    n = 0
    for c in s:
        n = n * 58 + BASE58.index(c)
    leading = len(s) - len(s.lstrip('1'))
    return leading + (n.bit_length() + 7)//8 == 32


def _address(s, solana=False):
    if not isinstance(s, str):
        raise ValueError('Endereço público inválido.')
    if solana and _solana(s):
        return s
    if not solana and EVM.fullmatch(s):
        return s.lower()
    raise ValueError('Informe apenas um endereço público válido, nunca seed ou chave privada.')


def validate_settings(settings):
    if not isinstance(settings, dict) or set(settings) != {'holdings', 'wallets'}:
        raise ValueError('Configuração cripto inválida.')
    raw_h, raw_w = settings['holdings'], settings['wallets']
    if not isinstance(raw_h, list) or not isinstance(raw_w, list) or len(raw_h) > MAX_HOLDINGS or len(raw_w) > MAX_WALLETS:
        raise ValueError('Limites de carteira excedidos.')
    holdings, wallets, ids, addresses = [], [], set(), set()
    for h in raw_h:
        if not isinstance(h, dict) or set(h) != {'id', 'quantity'}:
            raise ValueError('Posição manual inválida.')
        coin = h['id']
        q = _number(h['quantity'], nonnegative=True)
        if not isinstance(coin, str) or not COIN.fullmatch(coin) or coin in ids or q is None or q <= 0:
            raise ValueError('ID duplicado ou quantidade de cripto inválida.')
        ids.add(coin)
        holdings.append({'id': coin, 'quantity': q})
    for w in raw_w:
        if not isinstance(w, dict) or set(w) != {'address', 'label', 'networks', 'aave'}:
            raise ValueError('Carteira inválida.')
        nets = w['networks']
        if (not isinstance(nets, list) or not nets or len(nets) > len(NETWORKS)
                or any(not isinstance(n, str) or n not in NETWORKS for n in nets) or len(set(nets)) != len(nets)):
            raise ValueError('Rede não suportada.')
        is_sol = 'solana' in nets
        if is_sol and nets != ['solana']:
            raise ValueError('Carteira Solana deve usar sua própria rede.')
        a = _address(w['address'], is_sol)
        if a in addresses or type(w['aave']) is not bool or (is_sol and w['aave']):
            raise ValueError('Carteira duplicada ou Aave indisponível nesta rede.')
        label = w['label']
        if not isinstance(label, str) or len(label) > 50 or label != _text(label, '', 50) or not label:
            raise ValueError('Nome da carteira inválido.')
        addresses.add(a)
        wallets.append({'address':a, 'label':label, 'networks':nets[:], 'aave':w['aave']})
    return {'holdings':holdings, 'wallets':wallets}


def _request(url, headers=None, body=None):
    """Fixed caller-built HTTPS URLs, no redirects, bounded payload/time."""
    headers = {'Accept':'application/json', **(headers or {})}
    if body is not None:
        headers['Content-Type'] = 'application/json'
        body = json.dumps(body, allow_nan=False).encode()
    try:
        with build_opener(NoRedirect()).open(Request(url, data=body, headers=headers), timeout=7) as r:
            data = r.read(MAX_RESPONSE + 1)
        if len(data) > MAX_RESPONSE:
            raise Unavailable('Resposta acima do limite.')
        value = json.loads(data)
        if not isinstance(value, dict):
            raise Unavailable('Resposta inválida.')
        return value
    except HTTPError as e:
        code = e.code
        e.close()
        if code == 429:
            raise Unavailable('Limite de consultas atingido. Tente novamente mais tarde.')
        if code in (401,403):
            raise Unavailable('A API não autorizou a consulta. Confira a chave e o plano.')
        raise Unavailable('Provedor indisponível.')
    except (URLError, TimeoutError, ValueError, OSError, RecursionError):
        raise Unavailable('Provedor indisponível.')


def _cg_config():
    key = os.environ.get('COINGECKO_API_KEY', '').strip()
    plan = os.environ.get('COINGECKO_API_PLAN', 'demo').strip().lower()
    if not key or plan not in ('demo', 'pro'):
        return None
    return (PRO if plan == 'pro' else DEMO, {'x-cg-pro-api-key' if plan == 'pro' else 'x-cg-demo-api-key': key}, plan)


def _quotes(ids, config, request):
    rows = [{'id':cid, 'symbol':WATCHLIST.get(cid, ('',''))[0], 'name':WATCHLIST.get(cid, ('',cid))[1],
             'brl':None,'usd':None,'change24h':None,'updatedAt':None} for cid in ids]
    if config is None:
        return {'state':'unconfigured','note':'Defina COINGECKO_API_KEY e COINGECKO_API_PLAN na Vercel.', 'rows':rows}
    base, headers, _ = config
    try:
        raw = request(base+'/simple/price?'+urlencode({'ids':','.join(ids),'vs_currencies':'brl,usd',
                      'include_24hr_change':'true','include_last_updated_at':'true'}), headers)
        for r in rows:
            v = _dict(raw.get(r['id']))
            r.update(brl=_number(v.get('brl'),nonnegative=True),usd=_number(v.get('usd'),nonnegative=True),
                     change24h=_number(v.get('brl_24h_change')),updatedAt=_number(v.get('last_updated_at'),nonnegative=True))
        known = sum(r['brl'] is not None for r in rows)
        return {'state': 'ok' if known == len(rows) else 'partial' if known else 'unavailable',
                'note': 'Preços em BRL e USD; variação de 24 h em BRL.', 'rows':rows}
    except Unavailable as e:
        return {'state':'unavailable','note':str(e),'rows':rows}


def _wallet(w, config, request):
    out = {'address': w['address'], 'state':'unavailable', 'note':'', 'totalUsd':None, 'networks':[], 'rows':[]}
    if not config or config[2] != 'pro':
        out.update(state='unconfigured', note='Saldos on-chain exigem uma chave CoinGecko Pro no plano Analyst ou superior.')
        return out
    base, headers, _ = config
    try:
        raw = request(base+'/onchain/wallets/'+w['address']+'/balances?'+urlencode({'networks':','.join(w['networks']),'per_page':'100','sort':'value_usd_desc'}), headers)
        attrs = _dict(_dict(raw.get('data')).get('attributes'))
        returned = _address(attrs.get('wallet_address'),w['networks']==['solana'])
        if returned != w['address'] or not isinstance(attrs.get('balances'),list) or not isinstance(attrs.get('networks'),list):
            raise ValueError('Resposta inválida.')
        rows=[]
        seen=set()
        partial=False
        total_holdings=attrs.get('total_holdings')
        if type(total_holdings) is not int or total_holdings > len(attrs['balances']):
            partial=True
        for b in attrs['balances']:
            if len(rows)>=MAX_ROWS:
                partial=True
                break
            b = _dict(b)
            network = b.get('network')
            contract = _text(b.get('address'))
            if network not in w['networks'] or not contract or (network,contract) in seen:
                partial=True
                continue
            seen.add((network,contract))
            rows.append({'network':network,'symbol':_text(b.get('symbol'),'Ativo'),
                         'name':_text(b.get('name'),'Token on-chain'),'balance':_number(b.get('balance'),nonnegative=True),
                         'priceUsd':_number(b.get('price_usd'),nonnegative=True),'valueUsd':_number(b.get('value_usd'),nonnegative=True),
                         'change24h':_number(b.get('h24_price_change_percentage'))})
            if rows[-1]['valueUsd'] is None:
                partial=True
        for n in attrs['networks'][:len(NETWORKS)]:
            n = _dict(n)
            if n.get('network') not in w['networks']:
                partial=True
                continue
            out['networks'].append({'network':n['network'],'valueUsd':_number(n.get('value_usd'),nonnegative=True),
                                    'updatedAt':_text(n.get('last_updated_at'))})
        out['totalUsd'] = _number(attrs.get('total_value_usd'),nonnegative=True)
        covered={n['network'] for n in out['networks']}
        if set(w['networks'])-covered or out['totalUsd'] is None:
            partial=True
        out.update(state='partial' if partial else 'ok', rows=sorted(rows,key=lambda r:r['valueUsd'] or -1,reverse=True),
                   note='Total informado pelo CoinGecko; até 100 maiores posições são exibidas. Tokens não reconhecidos ou sem preço podem ficar fora.')
    except Unavailable as e:
        out['note']=str(e)
    except (ValueError,TypeError,KeyError):
        out['note']='Resposta de saldos inválida ou incompleta.'
    return out


def _aave_query(query, request):
    raw = request(AAVE, {}, {'query':query})
    if raw.get('errors') or not isinstance(raw.get('data'),dict):
        raise Unavailable('Aave não retornou dados completos.')
    return raw['data']


def _aave(w, request):
    out={'address':w['address'],'state':'unavailable','note':'','markets':[],'positions':[]}
    if not w['aave']:
        out.update(state='disabled',note='Consulta Aave desativada para esta carteira.')
        return out
    # Address and chain IDs are validated on the server; no free-form query.
    u=json.dumps(w['address'])
    chains=[NETWORKS[k] for k in w['networks'] if NETWORKS[k] is not None]
    try:
        raw=_aave_query('query { markets(request:{ chainIds:'+json.dumps(chains)+', user:'+u+' }) { name address chain { chainId name } userState { netWorth healthFactor } } }',request)
        markets=raw.get('markets')
        if not isinstance(markets,list):
            raise ValueError('Mercados inválidos.')
        partial = len(markets)>MAX_MARKETS
        refs=[]
        seen=set()
        for m in markets[:MAX_MARKETS]:
            m=_dict(m)
            chain=_dict(m.get('chain'))
            cid=chain.get('chainId')
            if type(cid) is not int or cid not in chains:
                partial=True
                continue
            try: addr=_address(m.get('address'))
            except ValueError:
                partial=True
                continue
            if (cid,addr) in seen:
                partial=True
                continue
            seen.add((cid,addr))
            refs.append('{ address:'+json.dumps(addr)+', chainId:'+str(cid)+' }')
            state=m.get('userState')
            if isinstance(state,dict):
                out['markets'].append({'market':_text(m.get('name'),'Aave V3'), 'chain':_text(chain.get('name'),str(cid)),
                    'chainId':cid, 'netWorthUsd':_number(state.get('netWorth')),
                    'healthFactor':_number(state.get('healthFactor'),nonnegative=True)})
        if set(chains)-{cid for cid,_ in seen}:
            partial=True
        if refs:
            args='request:{ markets:['+','.join(refs)+'], user:'+u+' }'
            q='query { userSupplies('+args+') { market { name chain { chainId } } currency { symbol name } balance { amount { value } usd } apy { formatted } isCollateral } userBorrows('+args+') { market { name chain { chainId } } currency { symbol name } debt { amount { value } usd } apy { formatted } } }'
            results=_aave_query(q,request)
            for kind,field,bal in [('supply','userSupplies','balance'),('borrow','userBorrows','debt')]:
                rows=results.get(field)
                if not isinstance(rows,list):
                    partial=True
                    continue
                if len(rows)>MAX_ROWS:
                    partial=True
                for p in rows[:MAX_ROWS]:
                    p=_dict(p);market=_dict(p.get('market'));curr=_dict(p.get('currency'));b=_dict(p.get(bal))
                    chain_id=_dict(market.get('chain')).get('chainId')
                    if type(chain_id) is not int or chain_id not in chains:
                        partial=True
                        continue
                    out['positions'].append({'kind':kind,'market':_text(market.get('name'),'Aave V3'),'chainId':chain_id,
                        'symbol':_text(curr.get('symbol'),'Ativo'),'name':_text(curr.get('name')),
                        'amount':_number(_dict(b.get('amount')).get('value'),nonnegative=True),
                        'valueUsd':_number(b.get('usd'),nonnegative=True),'apy':_number(_dict(p.get('apy')).get('formatted')),
                        'collateral':p.get('isCollateral') is True if kind=='supply' else False})
                    if out['positions'][-1]['valueUsd'] is None:
                        partial=True
        else:
            partial=True
        out.update(state='partial' if partial else 'ok',note='Mercados Aave V3 consultados; não inclui V4, V2 ou outros protocolos.')
    except Unavailable as e:
        out.update(state='partial' if out['markets'] else 'unavailable', note=str(e))
    except (ValueError, TypeError, KeyError):
        out.update(state='partial' if out['markets'] else 'unavailable', note='Resposta de Aave inválida.')
    return out


def refresh(settings, *, request=None, config=None):
    settings=validate_settings(settings)
    request = request or _request
    config = _cg_config() if config is None else config
    ids=list(dict.fromkeys([*WATCHLIST,*[h['id'] for h in settings['holdings']]]))
    with ThreadPoolExecutor(max_workers=4) as pool:
        quotes=pool.submit(_quotes, ids, config, request)
        watchers=[(pool.submit(_wallet,w,config,request),pool.submit(_aave,w,request)) for w in settings['wallets']]
        q=quotes.result()
        wallets=[{'wallet':wf.result(),'aave':af.result()} for wf,af in watchers]
    return {'updatedAt':datetime.now(timezone.utc).isoformat(timespec='seconds'), 'quotes':q,'watchers':wallets}
