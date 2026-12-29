"""Consultas somente leitura ao CoinGecko, Alchemy e Aave V3.

Fontes oficiais:
https://docs.coingecko.com/reference/endpoint-overview
https://docs.coingecko.com/demo/reference/authentication
https://docs.coingecko.com/docs/querying-coin-data
https://www.coingecko.com/en/api/wallet
https://aave.com/docs/aave-v3/markets/positions
https://aave.com/docs/aave-v3/markets/data
https://www.alchemy.com/docs/data/portfolio-apis/portfolio-api-endpoints/portfolio-api-endpoints/get-tokens-by-address

Nenhuma credencial, endereço de RPC, URL ou consulta GraphQL é recebida do cliente.
Endereços públicos são enviados apenas aos provedores selecionados na tela de cripto.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.parse import urlencode, quote
from urllib.error import HTTPError, URLError
import json
import os
import re
import math
import time
from threading import Lock
from copy import deepcopy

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
MAX_HOLDINGS = 120
MAX_HISTORY_IDS = 5
HISTORY_DAYS = (1, 7, 30, 90, 365)
MAX_HISTORY_POINTS = 480
HISTORY_TTL = 900
MAX_MARKETS = 50
MAX_ROWS = 300
MAX_RESPONSE = 2_000_000
DEMO = 'https://api.coingecko.com/api/v3'
PRO = 'https://pro-api.coingecko.com/api/v3'
AAVE = 'https://api.v3.aave.com/graphql'
DEFAULT = {'holdings': [], 'wallets': []}
ALCHEMY = 'https://api.g.alchemy.com/data/v1/'
ALCHEMY_NETWORKS = {'eth':'eth-mainnet','arbitrum':'arb-mainnet','base':'base-mainnet',
                    'optimism':'opt-mainnet','polygon_pos':'matic-mainnet','bsc':'bnb-mainnet',
                    'avax':'avax-mainnet','solana':'solana-mainnet'}
ALCHEMY_NETWORKS_REV = {v:k for k,v in ALCHEMY_NETWORKS.items()}
# Bounded warm-instance cache, not a global distributed quota limiter.
_CACHE = {}
_CACHE_LOCK = Lock()
QUOTE_TTL = 75
WALLET_TTL = 180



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
    if (not isinstance(settings, dict) or not {'holdings', 'wallets'} <= set(settings) <= {'holdings', 'wallets', 'autoWatch'}
            or ('autoWatch' in settings and type(settings['autoWatch']) is not bool)):
        raise ValueError('Configuração cripto inválida.')
    raw_h, raw_w = settings['holdings'], settings['wallets']
    if not isinstance(raw_h, list) or not isinstance(raw_w, list) or len(raw_h) > MAX_HOLDINGS or len(raw_w) > MAX_WALLETS:
        raise ValueError('Limites de carteira excedidos.')
    holdings, wallets, ids, addresses = [], [], set(), set()
    for h in raw_h:
        if not isinstance(h, dict) or not {'id', 'quantity'} <= set(h) <= {'id', 'quantity', 'costUsd'}:
            raise ValueError('Posição manual inválida.')
        coin = h['id']
        q = _number(h['quantity'], nonnegative=True)
        if not isinstance(coin, str) or not COIN.fullmatch(coin) or coin in ids or q is None or q <= 0:
            raise ValueError('ID duplicado ou quantidade de cripto inválida.')
        ids.add(coin)
        holding = {'id': coin, 'quantity': q}
        if h.get('costUsd') is not None:
            cost = _number(h['costUsd'], nonnegative=True)
            if cost is None:
                raise ValueError('Custo de aquisição em USD inválido.')
            holding['costUsd'] = cost
        holdings.append(holding)
    for w in raw_w:
        if not isinstance(w, dict) or not {'address','label','networks','aave'} <= set(w) <= {'address','label','networks','aave','healthThreshold'}:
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
        wallet = {'address':a, 'label':label, 'networks':nets[:], 'aave':w['aave']}
        if 'healthThreshold' in w:
            raw = w['healthThreshold']
            threshold = _number(raw)
            if raw is not None and (not w['aave'] or threshold is None or not 1 <= threshold <= 100):
                raise ValueError('Limite de saúde inválido. Use de 1 a 100 para uma carteira Aave.')
            wallet['healthThreshold'] = threshold
        wallets.append(wallet)
    out = {'holdings':holdings, 'wallets':wallets}
    if 'autoWatch' in settings:
        out['autoWatch'] = settings['autoWatch']
    return out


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
    # A maioria das carteiras cabe em uma chamada. IDs muito longos não devem
    # exceder o tamanho prudente de URL de proxies do provedor.
    def query(chunk):
        return base+'/simple/price?'+urlencode({'ids':','.join(chunk),'vs_currencies':'brl,usd',
                       'include_24hr_change':'true','include_last_updated_at':'true'})
    chunks, current = [], []
    for cid in ids:
        if current and len(query(current+[cid])) > 6000:
            chunks.append(current)
            current=[]
        current.append(cid)
    if current: chunks.append(current)
    index={r['id']:r for r in rows}
    notes=[]
    for chunk in chunks:
        try:
            raw = request(query(chunk), headers)
            for cid in chunk:
                v = _dict(raw.get(cid))
                index[cid].update(brl=_number(v.get('brl'),nonnegative=True),usd=_number(v.get('usd'),nonnegative=True),
                         change24h=_number(v.get('usd_24h_change')),updatedAt=_number(v.get('last_updated_at'),nonnegative=True))
        except Unavailable as e:
            notes.append(str(e))
    known = sum(r['usd'] is not None for r in rows)
    return {'state':'ok' if known == len(rows) else 'partial' if known else 'unavailable',
            'note':'Preços e variação de 24 h em USD.'+(' '+notes[0] if notes else ''), 'rows':rows}


def _history_coin(cid, days, config, request):
    """Only validated coin IDs, never a user-supplied provider URL or credential."""
    row={'id':cid,'state':'unavailable','points':[]}
    if config is None:
        return row
    base, headers, _ = config
    try:
        data=request(base+'/coins/'+quote(cid,safe='')+'/market_chart?'+urlencode({'vs_currency':'usd','days':days}),headers)
    except Unavailable:
        return row
    raw=data.get('prices')
    if not isinstance(raw,list) or len(raw)>5000:
        return row
    by_time={}
    now_ms=int(time.time()*1000)
    # The most recent provider point can lag; a small grace window prevents
    # accidentally accepting an erroneous timestamp or a seconds-based one.
    earliest=now_ms-(days+2)*86400000
    for p in raw:
        if not isinstance(p,list) or len(p)!=2: continue
        ts=_number(p[0],nonnegative=True)
        v=_number(p[1],nonnegative=True)
        if ts is None or v is None or ts!=int(ts) or not earliest<=ts<=now_ms+300000:
            continue
        by_time[int(ts)]=v
    points=sorted(by_time.items())
    if len(points)<2:
        return row
    # Evenly sample long series, retaining exact source points and endpoints.
    if len(points)>MAX_HISTORY_POINTS:
        points=[points[(i*(len(points)-1))//(MAX_HISTORY_POINTS-1)] for i in range(MAX_HISTORY_POINTS)]
    row.update(state='ok',points=[list(p) for p in points])
    return row


def history(settings, ids, days, *, request=None, config=None):
    """Public USD prices only, authenticated by the calling server route."""
    settings=validate_settings(settings)
    allowed=set(WATCHLIST)|{h['id'] for h in settings['holdings']}
    if (type(days) is not int or days not in HISTORY_DAYS or not isinstance(ids,list)
            or not 1<=len(ids)<=MAX_HISTORY_IDS
            or any(not isinstance(cid,str) or cid not in allowed for cid in ids)
            or len(set(ids))!=len(ids)):
        raise ValueError('Selecione entre 1 e 5 ativos válidos e um período suportado.')
    use_cache=request is None and config is None
    request=request or _request
    config=_cg_config() if config is None else config
    stamp=datetime.now(timezone.utc).isoformat(timespec='seconds')
    if config is None:
        return {'days':days,'state':'unconfigured','rows':[{'id':cid,'state':'unavailable','points':[]} for cid in ids],
                'note':'Configure a chave CoinGecko na Vercel para consultar o histórico.','updatedAt':stamp}
    def fetch(cid):
        return _cached(('history',cid,days,config[2]),HISTORY_TTL,lambda:_history_coin(cid,days,config,request),use_cache)
    with ThreadPoolExecutor(max_workers=3) as pool:
        rows=list(pool.map(fetch,ids))
    valid=sum(r['state']=='ok' for r in rows)
    state='ok' if valid==len(rows) else 'partial' if valid else 'unavailable'
    return {'days':days,'state':state,'rows':rows,
            'note':'Histórico de preços públicos em USD do CoinGecko. Não contém transações, saldos históricos ou lucro realizado.' if valid else 'Histórico indisponível. Confira o plano e a chave CoinGecko ou tente mais tarde.',
            'updatedAt':stamp}


def _wallet(w, config, request):
    out = {'address': w['address'], 'provider':'CoinGecko', 'state':'unavailable', 'note':'', 'totalUsd':None, 'networks':[], 'rows':[]}
    if not config or config[2] != 'pro':
        out.update(state='unconfigured', note='Para saldos, defina ALCHEMY_API_KEY (plano gratuito) ou configure CoinGecko Pro Analyst.')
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
                    'chainId':cid, 'marketAddress':addr, 'netWorthUsd':_number(state.get('netWorth')),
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


def _alchemy_key():
    return os.environ.get('ALCHEMY_API_KEY','').strip()


def _alchemy_wallet(w, key, request):
    out = {'address':w['address'],'provider':'Alchemy','state':'unavailable','note':'',
           'totalUsd':None,'networks':[],'rows':[]}
    # Alchemy limits each wallet entry to at most five networks. No URL or key
    # can be provided by the browser; the secret is server-side and never echoed.
    url = ALCHEMY + quote(key,safe='') + '/assets/tokens/by-address'
    rows, seen, coverage, missing, incomplete = [], set(), set(), set(), False
    notes = []
    for off in range(0,len(w['networks']),5):
        nets = w['networks'][off:off+5]
        args = {'addresses':[{'address':w['address'],'networks':[ALCHEMY_NETWORKS[n] for n in nets]}],
                'withMetadata':True,'withPrices':True,'includeNativeTokens':True,
                'includeErc20Tokens':True,'includeBlockMetadata':False}
        page_keys = set()
        for page in range(2):  # bounded pagination
            try:
                raw = request(url, {}, args)
                d = _dict(raw.get('data'))
                if not isinstance(d.get('tokens'),list):
                    raise Unavailable('Resposta de saldos inválida.')
                failed = _dict(raw.get('error')).get('partialErrors',[])
                if raw.get('error'):
                    incomplete = True
                    identified = set()
                    if isinstance(failed,list):
                        for f in failed:
                            f = _dict(f)
                            name = f.get('network')
                            if isinstance(name,str) and ALCHEMY_NETWORKS_REV.get(name) in nets:
                                identified.add(ALCHEMY_NETWORKS_REV[name])
                    missing.update(identified or nets)
                coverage.update(nets)
                for t in d['tokens']:
                    if len(rows)>=MAX_ROWS:
                        incomplete=True
                        missing.update(nets)
                        break
                    t=_dict(t); meta=_dict(t.get('tokenMetadata'))
                    network = ALCHEMY_NETWORKS_REV.get(t.get('network')) if isinstance(t.get('network'),str) else None
                    try:
                        address = _address(t.get('address'),network=='solana')
                    except ValueError:
                        incomplete=True; missing.update(nets); continue
                    contract = t.get('tokenAddress')
                    if address!=w['address'] or network not in nets or (contract is not None and not isinstance(contract,str)):
                        incomplete=True; missing.update(nets); continue
                    if contract is not None:
                        try: contract = _address(contract,network=='solana')
                        except ValueError:
                            incomplete=True; missing.add(network); continue
                    row_key=(network,contract)
                    if row_key in seen:
                        incomplete=True; missing.add(network); continue
                    seen.add(row_key)
                    amount=None
                    raw_balance=t.get('tokenBalance')
                    decimals=meta.get('decimals')
                    # API emits raw base units, not already scaled token quantities.
                    if isinstance(raw_balance,str) and 0<len(raw_balance)<=100:
                        try:
                            if re.fullmatch(r'0x[0-9a-fA-F]+',raw_balance): raw_int=int(raw_balance,16)
                            elif re.fullmatch(r'[0-9]+',raw_balance): raw_int=int(raw_balance)
                            else: raise ValueError()
                            if raw_int==0: continue
                            if type(decimals) is int and 0<=decimals<=36:
                                amount=_number(Decimal(raw_int).scaleb(-decimals),nonnegative=True)
                        except (ValueError,InvalidOperation,OverflowError):
                            pass
                    quotes = t.get('tokenPrices')
                    price = next((_dict(q) for q in quotes if _dict(q).get('currency')=='usd'),{}) if isinstance(quotes,list) else {}
                    usd = _number(price.get('value'),nonnegative=True)
                    value = _number(Decimal(str(amount))*Decimal(str(usd)),nonnegative=True) if amount is not None and usd is not None else None
                    if value is None or t.get('error'):
                        incomplete=True
                        if t.get('error'): missing.add(network)
                    rows.append({'network':network,'symbol':_text(meta.get('symbol'),'Ativo'),'name':_text(meta.get('name'),'Token on-chain'),
                                 'balance':amount,'priceUsd':usd,'valueUsd':value,'change24h':None,
                                 'updatedAt':_text(price.get('lastUpdatedAt'))})
                cursor = d.get('pageKey') or raw.get('pageKey')
                if not cursor: break
                if not isinstance(cursor,str) or len(cursor)>1024 or cursor in page_keys or page==1 or len(rows)>=MAX_ROWS:
                    incomplete=True; missing.update(nets); break
                page_keys.add(cursor)
                args['pageKey']=cursor
            except Unavailable as e:
                incomplete=True
                missing.update(nets)
                notes.append(str(e))
                break
            except (ValueError,TypeError,KeyError,ArithmeticError):
                incomplete=True
                missing.update(nets)
                notes.append('Resposta de saldos inválida.')
                break
    for network in w['networks']:
        positions = [r for r in rows if r['network']==network]
        values = [r['valueUsd'] for r in positions if r['valueUsd'] is not None]
        known = sum(values) if values else (0 if not positions and network in coverage and network not in missing else None)
        out['networks'].append({'network':network,'valueUsd':known,'updatedAt':None,
                                'state':'partial' if network in missing or any(x['valueUsd'] is None for x in positions) else 'ok'})
    valid=[n['valueUsd'] for n in out['networks'] if n['valueUsd'] is not None]
    out['totalUsd']=sum(valid) if valid else None
    out['rows']=sorted(rows,key=lambda r:r['valueUsd'] if r['valueUsd'] is not None else -1,reverse=True)
    out['state']='unavailable' if not coverage else 'partial' if incomplete or len(coverage)!=len(w['networks']) else 'ok'
    out['note']='Saldos Alchemy; subtotal dos tokens com preço em USD. Valores sem preço, tokens não retornados ou spam podem afetar a cobertura.'
    if notes: out['note']+=' '+notes[0]
    return out


def _cached(key,ttl,fn,cache):
    if not cache:
        value=fn()
        value['checkedAt']=datetime.now(timezone.utc).isoformat(timespec='seconds')
        return value
    now=time.monotonic()
    with _CACHE_LOCK:
        hit=_CACHE.get(key)
        if hit and now-hit[0]<ttl:
            return deepcopy(hit[1])
    value=fn()
    value['checkedAt']=datetime.now(timezone.utc).isoformat(timespec='seconds')
    with _CACHE_LOCK:
        if len(_CACHE)>=24:
            oldest=min(_CACHE,key=lambda k:_CACHE[k][0])
            _CACHE.pop(oldest,None)
        _CACHE[key]=(time.monotonic(),deepcopy(value))
    return value


def health_alerts(settings, watchers):
    """Reported threshold breaches only. No result never means healthy."""
    configured={w['address']:w for w in settings['wallets'] if w.get('aave') and w.get('healthThreshold') is not None}
    alerts=[]
    for item in watchers:
        a=_dict(item.get('aave'))
        w=configured.get(a.get('address'))
        if not w or a.get('state') not in ('ok','partial'): continue
        for m in a.get('markets',[]):
            hf=_number(m.get('healthFactor'),nonnegative=True)
            if hf is None or hf>=w['healthThreshold']: continue
            alerts.append({'wallet':w['label'],'address':w['address'],'market':m.get('market'),
                          'marketAddress':m.get('marketAddress'),'chainId':m.get('chainId'),
                          'healthFactor':hf,'threshold':w['healthThreshold'],
                          'severity':'critical' if hf<1 else 'warning'})
    return alerts


def refresh(settings, *, request=None, config=None, quotes_only=False, alchemy_key=None):
    settings=validate_settings(settings)
    cache = request is None and config is None and alchemy_key is None
    request = request or _request
    config = _cg_config() if config is None else config
    key = _alchemy_key() if alchemy_key is None else alchemy_key
    ids=list(dict.fromkeys([*WATCHLIST,*[h['id'] for h in settings['holdings']]]))
    # Only keyless tuples go into the cache; credentials neither stored nor returned.
    qkey=('quotes',tuple(ids),config[2] if config else None)
    def quote_job():
        return _cached(qkey,QUOTE_TTL,lambda:_quotes(ids,config,request),cache)
    def wallet_job(w):
        wk=('wallet','Alchemy' if key else 'CoinGecko',w['address'],tuple(w['networks']))
        return _cached(wk,WALLET_TTL,lambda:_alchemy_wallet(w,key,request) if key else _wallet(w,config,request),cache)
    def aave_job(w):
        ak=('aave',w['address'],tuple(w['networks']),w['aave'])
        return _cached(ak,WALLET_TTL,lambda:_aave(w,request),cache)
    with ThreadPoolExecutor(max_workers=4) as pool:
        quotes=pool.submit(quote_job)
        watchers=[] if quotes_only else [(pool.submit(wallet_job,w),pool.submit(aave_job,w)) for w in settings['wallets']]
        q=quotes.result()
        wallets=[{'wallet':wf.result(),'aave':af.result()} for wf,af in watchers]
    return {'updatedAt':datetime.now(timezone.utc).isoformat(timespec='seconds'), 'quotes':q,'watchers':wallets,
            'quotesOnly':bool(quotes_only),'healthAlerts':health_alerts(settings,wallets)}


def alert_snapshot(ids, wallets):
    """Minimal independent monitor: just configured prices and Aave markets."""
    config=_cg_config()
    with ThreadPoolExecutor(max_workers=4) as pool:
        quotes=pool.submit(lambda:_cached(('alert-quotes',tuple(ids),config[2] if config else None),QUOTE_TTL,lambda:_quotes(ids,config,_request),True)) if ids else None
        jobs=[pool.submit(lambda w=w:_cached(('aave',w['address'],tuple(w['networks']),w['aave']),WALLET_TTL,lambda:_aave(w,_request),True)) for w in wallets]
        return {'quotes':quotes.result() if quotes else {'rows':[]},'aave':[j.result() for j in jobs]}
