"""Camada exclusivamente online. Sem dados ou credenciais no disco permanente."""
import os, json, re, secrets, tempfile, uuid, hmac, hashlib, time
from datetime import datetime, timezone
from threading import Lock
from pathlib import Path
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit, parse_qs
from http.cookies import SimpleCookie, CookieError
from http import HTTPStatus
from server import _render_document, _content_security_policy, _reject_json_constant, _finite_float, _bounded_int, _unique_object
import storage
import wealth
import insights
import crypto_watch
import alert_center
import push_center
from pluggy_client import PluggyClient, PluggyError
from sync_pluggy import sync_once

ROOT = Path(__file__).resolve().parent
LIMIT = 3_500_000
COOKIE = '__Host-finance'
REFRESH_COOKIE = '__Host-finance-refresh'
LOGOUT_COOKIE = '__Host-finance-signed-out'
# Janela renovável. Não prolonga a validade do JWT nem impõe uma expiração
# artificial da sessão Supabase; respeita o limite de cookies persistentes do browser.
REFRESH_COOKIE_AGE = 400*24*60*60
AUTO_INTERVAL=60*60
PROVIDER_CHECK_INTERVAL=120
FAILURE_RETRY_INTERVAL=15*60
SYNC_LOCK=Lock()
ALERT_LOCK=Lock()
ALERT_INTERVAL=300
STATIC = {'/manifest.webmanifest': ('manifest.webmanifest','application/manifest+json'),
          '/sw.js': ('sw.js','application/javascript; charset=utf-8'),
          '/icons/icon-192.png': ('icons/icon-192.png','image/png'),
          '/icons/icon-512.png': ('icons/icon-512.png','image/png')}

class Problem(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None

def config():
    names = ('SUPABASE_URL','SUPABASE_ANON_KEY','SUPABASE_SERVICE_ROLE_KEY','OWNER_USER_ID','APP_ORIGIN')
    c = {n:os.environ.get(n,'').strip() for n in names}
    try:
        if not all(c.values()): raise ValueError()
        c['OWNER_USER_ID'] = str(uuid.UUID(c['OWNER_USER_ID']))
        # Não permitir URLs arbitrárias, redirecionamentos ou caminhos.
        if not re.fullmatch(r'https://[a-z0-9]+\.supabase\.co', c['SUPABASE_URL']): raise ValueError()
        if not re.fullmatch(r'https://[a-z0-9.-]+', c['APP_ORIGIN']): raise ValueError()
        if c['SUPABASE_ANON_KEY'] == c['SUPABASE_SERVICE_ROLE_KEY']: raise ValueError()
    except ValueError:
        raise Problem(503,'Configuração privada pendente.')
    return c

def upstream(c, method, path, *, body=None, token=None, service=False, prefer=None):
    key = c['SUPABASE_SERVICE_ROLE_KEY'] if service else c['SUPABASE_ANON_KEY']
    headers = {'apikey':key, 'Accept':'application/json', 'Content-Type':'application/json'}
    if service: headers['Authorization']='Bearer '+key
    elif token: headers['Authorization']='Bearer '+token
    if prefer: headers['Prefer']=prefer
    raw = None if body is None else json.dumps(body,ensure_ascii=False,allow_nan=False).encode()
    if raw is not None and len(raw)>LIMIT: raise Problem(413,'Base acima do limite desta versão.')
    try:
        with build_opener(NoRedirect()).open(Request(c['SUPABASE_URL']+path,data=raw,headers=headers,method=method), timeout=15) as r:
            raw=r.read(12_000_001)
            if len(raw)>12_000_000: raise Problem(503,'Resposta do armazenamento acima do limite.')
            return json.loads(raw) if raw else None
    except HTTPError as e:
        code=e.code; e.close()
        if not service and code in (400,401,403,422): raise Problem(401,'Credenciais ou sessão inválidas.')
        if code==429: raise Problem(429,'Muitas tentativas. Aguarde e tente novamente.')
        raise Problem(503,'Serviço privado indisponível.')
    except (URLError, TimeoutError, ValueError):
        raise Problem(503,'Serviço privado indisponível.')

def read_body(env):
    if env.get('CONTENT_TYPE','').split(';')[0].strip().lower()!='application/json':
        raise Problem(415,'Envie JSON.')
    try:
        n=int(env.get('CONTENT_LENGTH',''))
        if n<2 or n>LIMIT: raise ValueError()
        raw=env['wsgi.input'].read(n)
        if len(raw)!=n: raise ValueError()
        result=json.loads(raw.decode('utf-8'),parse_constant=_reject_json_constant,parse_float=_finite_float,
                          parse_int=_bounded_int,object_pairs_hook=_unique_object)
        if not isinstance(result,dict): raise ValueError()
        json.dumps(result,ensure_ascii=False,allow_nan=False).encode()
        return result
    except (ValueError,UnicodeError,RecursionError,OverflowError):
        raise Problem(400,'JSON inválido ou acima do limite.')

def valid_token(value):
    return isinstance(value,str) and len(value)<=3800 and bool(re.fullmatch(r'[A-Za-z0-9._-]+',value))


def token_cookie(env,name=COOKIE):
    try:
        jar=SimpleCookie(); jar.load(env.get('HTTP_COOKIE',''))
        t=jar[name].value if name in jar else ''
        return t if valid_token(t) else ''
    except CookieError: return ''


def cookie_header(name,value,age):
    # Host-only: __Host- exige Secure, Path=/ e ausência de Domain.
    # Lax permite abrir o painel por links externos (GET de documento).
    # A proteção de POST continua exigindo origem confiável.
    return ('Set-Cookie',f'{name}={value}; Secure; HttpOnly; SameSite=Lax; Path=/; Max-Age={age}')


def clear_session():
    # Marcador local impede que uma resposta de renovação ainda em trânsito
    # restaure a sessão depois de o usuário ter saído.
    return [cookie_header(COOKIE,'',0),cookie_header(REFRESH_COOKIE,'',0),
            cookie_header(LOGOUT_COOKIE,'1',REFRESH_COOKIE_AGE)]


def session_from_result(c,result):
    """Só aceita credenciais completas e emitidas para o proprietário."""
    if not isinstance(result,dict):
        raise Problem(503,'Resposta de autenticação inválida.')
    user=result.get('user')
    if not isinstance(user,dict) or user.get('id')!=c['OWNER_USER_ID']:
        raise Problem(401,'Credenciais ou sessão inválidas.')
    access,refresh=result.get('access_token'),result.get('refresh_token')
    if not valid_token(access) or not valid_token(refresh):
        raise Problem(503,'Não foi possível estabelecer a sessão.')
    try:
        age=min(3600,max(1,int(result.get('expires_in',3600))))
    except (TypeError,ValueError,OverflowError):
        raise Problem(503,'Não foi possível estabelecer a sessão.')
    return access,[cookie_header(COOKIE,access,age),
                   cookie_header(REFRESH_COOKIE,refresh,REFRESH_COOKIE_AGE)]


def authorize(c,env):
    """Valida cada acesso e renova automaticamente sem expor tokens ao JS."""
    if token_cookie(env,LOGOUT_COOKIE)=='1': raise Problem(401,'Entre para acessar.')
    t=token_cookie(env)
    if t:
        try:
            user=upstream(c,'GET','/auth/v1/user',token=t)
        except Problem as e:
            if e.status!=401: raise
        else:
            if not isinstance(user,dict) or user.get('id')!=c['OWNER_USER_ID']:
                raise Problem(401,'Entre para acessar.')
            return t,[]
    # Quando o JWT expira (inclusive enquanto o app está fechado), troca o
    # refresh token por um novo par usando a rotação nativa do Supabase.
    # Falhas transitórias não eliminam cookies nem exibem um login falso.
    refresh=token_cookie(env,REFRESH_COOKIE)
    if not refresh: raise Problem(401,'Entre para acessar.')
    result=upstream(c,'POST','/auth/v1/token?grant_type=refresh_token',
                    body={'refresh_token':refresh})
    return session_from_result(c,result)


def check_request_origin(c,env,method,path):
    """Permite navegação externa legítima, mas não acesso externo às APIs."""
    site=env.get('HTTP_SEC_FETCH_SITE','')
    if (method=='GET' and path in ('/','/index.html')
            and site in ('same-site','cross-site')
            and env.get('HTTP_SEC_FETCH_MODE')=='navigate'
            and env.get('HTTP_SEC_FETCH_DEST')=='document'):
        return
    if site not in ('','same-origin','none'):
        raise Problem(403,'Origem não autorizada.')
    if method=='POST':
        origin=env.get('HTTP_ORIGIN','')
        if origin==c['APP_ORIGIN']:
            return
        # Alguns WebViews/PWAs omitem Origin ou enviam "null". Além da
        # confirmação de mesma origem pelo browser, aceite o cabeçalho não
        # simples do próprio app quando o navegador antigo não envia metadados.
        # Uma página de outra origem não consegue enviá-lo por fetch: OPTIONS/
        # CORS não são permitidos. Formulários não podem definir esse cabeçalho.
        trusted_request=(site=='same-origin' or
                         (not site and env.get('HTTP_X_AF_REQUEST')=='1'))
        if (origin in ('','null') and trusted_request
                and env.get('HTTP_SEC_FETCH_MODE','') in ('','cors','same-origin')
                and env.get('HTTP_SEC_FETCH_DEST','') in ('','empty')
                and env.get('CONTENT_TYPE','').split(';')[0].strip().lower()=='application/json'):
            return
        raise Problem(403,'Origem não autorizada.')

def row_path(c, revision=None):
    q={'owner_id':'eq.'+c['OWNER_USER_ID']}
    if revision is not None: q['revision']='eq.'+str(revision)
    return '/rest/v1/finance_state?'+urlencode(q)

def load_state(c):
    rows=upstream(c,'GET',row_path(c),service=True)
    if not rows:
        demo=json.loads((ROOT/'data/demo.json').read_text(encoding='utf-8'))
        upstream(c,'POST','/rest/v1/finance_state?on_conflict=owner_id',service=True,
                 body={'owner_id':c['OWNER_USER_ID'],'payload':demo},prefer='resolution=ignore-duplicates,return=minimal')
        rows=upstream(c,'GET',row_path(c),service=True)
    if not isinstance(rows,list) or len(rows)!=1: raise Problem(503,'Estado financeiro indisponível.')
    row=rows[0]
    storage.validate_payload(row['payload'])
    return row

def save_state(c,row,payload):
    storage.validate_payload(payload)
    result=upstream(c,'PATCH',row_path(c,row['revision']),service=True,
                    body={'payload':payload,'revision':row['revision']+1},prefer='return=representation')
    if not isinstance(result,list) or len(result)!=1: raise Problem(409,'Dados alterados em outro acesso. Atualize e tente novamente.')

def pluggy_config():
    wanted={x.strip() for x in os.environ.get('PLUGGY_ITEM_IDS','').split(',') if x.strip()}
    if not wanted or not os.environ.get('PLUGGY_CLIENT_ID') or not os.environ.get('PLUGGY_CLIENT_SECRET'):
        raise Problem(503,'Configure a integração Pluggy e os IDs autorizados.')
    return wanted

def parse_stamp(value):
    try:
        stamp=datetime.fromisoformat(value.replace('Z','+00:00'))
        return stamp if stamp.tzinfo else None
    except (AttributeError,ValueError,TypeError): return None

def bank_refresh(c, automatic=False, webhook_event=None):
    # Somente leitura: consulta os snapshots disponibilizados pelo Passport.
    # Não faz PATCH para forçar coleta bancária ou ampliar a autorização.
    if not SYNC_LOCK.acquire(blocking=False):
        if webhook_event: raise Problem(503,'Sincronização em andamento.')
        return {'ok':True,'skipped':True}
    try:
        row=load_state(c); current=row['payload']
        now=datetime.now(timezone.utc)
        last=parse_stamp(current.get('autoSyncAt'))
        checked=parse_stamp(current.get('providerCheckedAt')) or last
        events=current.get('bankWebhookEvents',[])
        def skipped():
            return {'ok':True,'skipped':True,'lastSync':current.get('autoSyncAt')}
        if webhook_event and webhook_event in events:
            return skipped()
        if automatic and not webhook_event and checked and 0 <= (now-checked).total_seconds() < PROVIDER_CHECK_INTERVAL:
            return skipped()
        wanted=pluggy_config()
        client=PluggyClient()
        last_state=current.get('syncStatus',{}).get('state')
        retrying=last_state in ('partial','failed')
        if automatic and not webhook_event and last and 0 <= (now-last).total_seconds() < AUTO_INTERVAL:
            changed=False; readable=True
            for iid in sorted(wanted):
                try:
                    item=client.item(iid)
                    updated=parse_stamp(item.get('lastUpdatedAt')) if isinstance(item,dict) and item.get('id')==iid else None
                    if not updated:
                        readable=False
                    elif updated>last:
                        changed=True; break
                except (PluggyError,ValueError,TypeError,TimeoutError): readable=False
            if not changed and not (retrying and (now-last).total_seconds()>=FAILURE_RETRY_INTERVAL):
                # Persiste também a consulta sem alteração; evita uma chamada
                # ao provedor a cada aba/dispositivo. Sem marcar uma coleta como nova.
                payload=dict(current)
                payload['providerCheckedAt']=now.isoformat(timespec='seconds')
                save_state(c,row,payload)
                if not readable: raise Problem(502,'Não foi possível verificar todos os bancos.')
                return skipped()
        # O snapshot novo é validado em temporário antes da persistência.
        # A revisão otimista também protege edições em outros dispositivos.
        with tempfile.TemporaryDirectory() as tmp:
            db=Path(tmp)/'state.sqlite'
            storage.import_payload(current,db)
            failed=False
            try: sync_once(client,db,wanted=wanted)
            except PluggyError: failed=True
            payload=storage.export_payload(db)
        try:
            payload['wealth']=wealth.refresh(client,wanted,payload.get('wealth'))
        except (PluggyError,ValueError,TimeoutError): pass
        payload['autoSyncAt']=now.isoformat(timespec='seconds')
        payload['providerCheckedAt']=payload['autoSyncAt']
        # Um evento repetido não faz nova coleta. Um erro total não é confirmado.
        if webhook_event and not failed:
            payload['bankWebhookEvents']=[*events,webhook_event][-64:]
        save_state(c,row,payload)
        if failed: raise Problem(502,'Sincronização bancária não concluída. Dados anteriores preservados.')
        return {'ok':True,'skipped':False,'lastSync':payload['autoSyncAt'],'syncStatus':payload.get('syncStatus')}
    finally:
        SYNC_LOCK.release()


def pluggy_webhook(c,env):
    # Opt-in: sem segredo de assinatura no ambiente não há endpoint ativo.
    secret=os.environ.get('PLUGGY_WEBHOOK_SECRET','')
    if not re.fullmatch(r'whsec_[0-9a-fA-F]{64}',secret): raise Problem(503,'Webhook não configurado.')
    signature=re.fullmatch(r't=(\d{1,12}),v1=([0-9a-f]{64})',env.get('HTTP_X_PLUGGY_SIGNATURE',''))
    if not signature: raise Problem(401,'Assinatura inválida.')
    stamp,digest=signature.groups()
    if abs(time.time()-int(stamp))>300: raise Problem(401,'Assinatura expirada.')
    try:
        n=int(env.get('CONTENT_LENGTH',''))
        if not 1<=n<=65536: raise ValueError()
        raw=env['wsgi.input'].read(n)
        if len(raw)!=n: raise ValueError()
    except (ValueError,TypeError): raise Problem(400,'Evento inválido.')
    expected=hmac.new(secret.encode(),stamp.encode()+b'.'+raw,hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected,digest): raise Problem(401,'Assinatura inválida.')
    try:
        event=json.loads(raw.decode('utf-8'),object_pairs_hook=_unique_object,parse_constant=_reject_json_constant)
        if not isinstance(event,dict): raise ValueError()
    except (ValueError,UnicodeError): raise Problem(400,'Evento inválido.')
    if event.get('clientId')!=os.environ.get('PLUGGY_CLIENT_ID') or not os.environ.get('PLUGGY_CLIENT_ID'):
        raise Problem(403,'Aplicação não autorizada.')
    if event.get('event') not in ('item/created','item/updated'):
        return {'ok':True,'ignored':True}
    item=event.get('itemId'); eid=event.get('eventId')
    if not isinstance(item,str) or not isinstance(eid,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',eid):
        raise Problem(400,'Evento inválido.')
    if item not in pluggy_config():
        return {'ok':True,'ignored':True}
    # Não confia em dados financeiros nem URLs do payload. Apenas sinaliza
    # uma coleta autenticada dos IDs autorizados; retries são idempotentes.
    result=bank_refresh(c,automatic=True,webhook_event=eid)
    return {'ok':True,'skipped':result.get('skipped',False)}


def telegram_configured():
    return bool(re.fullmatch(r'[0-9]{4,20}:[A-Za-z0-9_-]{20,100}',os.environ.get('ALERT_TELEGRAM_BOT_TOKEN',''))
                and re.fullmatch(r'[0-9]{1,20}',os.environ.get('ALERT_TELEGRAM_CHAT_ID','')))

def notify_telegram(count,c):
    # Optional, private chat only. No financial values, wallet addresses or secrets in the message.
    if not telegram_configured(): return 'not_configured'
    try:
        token=os.environ['ALERT_TELEGRAM_BOT_TOKEN']
        body=json.dumps({'chat_id':os.environ['ALERT_TELEGRAM_CHAT_ID'],
                         'text':f'Assistente Financeiro: {count} novo(s) alerta(s). Abra seu painel privado: {c["APP_ORIGIN"]}',
                         'link_preview_options':{'is_disabled':True}}).encode()
        req=Request('https://api.telegram.org/bot'+token+'/sendMessage',data=body,headers={'Content-Type':'application/json'},method='POST')
        with build_opener(NoRedirect()).open(req,timeout=8) as r:
            return 'sent' if json.loads(r.read(32_768)).get('ok') is True else 'failed'
    except Exception: return 'failed'

def prune_push_devices(c, expired):
    if not expired: return
    # Reload newest revision; do not delete a replaced subscription.
    try:
        row=load_state(c); p=dict(row['payload']); state=p.get('pushPrivate')
        if not state: return
        remain=[d for d in state['devices'] if not any(d['id']==e['id'] and d['subscription']==e['subscription'] for e in expired)]
        if len(remain)!=len(state['devices']):
            p['pushPrivate']={**state,'devices':remain};save_state(c,row,p)
    except Problem: pass

def deliver_push(c,state,events):
    if not state or not events: return {'accepted':0,'failed':0,'expired':0}
    from concurrent.futures import ThreadPoolExecutor
    out={'accepted':0,'failed':0,'expired':0}; expired=[]
    # Same captured state as the successful alerts commit. Only deliver matching categories.
    def job(d):
        count=sum(push_center.group(e['kind']) in d['groups'] for e in events)
        return push_center.send(state,d,c['APP_ORIGIN'],count) if count else None
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs=[(d,pool.submit(job,d)) for d in state['devices']]
        for d,f in jobs:
            result=f.result()
            if result:
                out[result]+=1
                if result=='expired': expired.append(d)
    prune_push_devices(c,expired)
    return out

def push_mutate(c,path,body):
    row=load_state(c); p=dict(row['payload']); state=p.get('pushPrivate')
    if path=='/api/push/init':
        if body: raise ValueError()
        if not state:
            state=push_center.new_state();p['pushPrivate']=state;save_state(c,row,p)
        return push_center.config(state)
    if not state: raise Problem(409,'Ative Web Push primeiro.')
    if path=='/api/push/register':
        if set(body)!={'subscription','groups'}: raise ValueError()
        state=push_center.register(state,body['subscription'],body['groups']);p['pushPrivate']=state;save_state(c,row,p)
        return push_center.config(state)
    if path=='/api/push/remove':
        if set(body)!={'id'} or not isinstance(body['id'],str) or not push_center.ID.fullmatch(body['id']): raise ValueError()
        state={**state,'devices':[d for d in state['devices'] if d['id']!=body['id']]}
        p['pushPrivate']=state;save_state(c,row,p);return push_center.config(state)
    if path=='/api/push/test':
        if set(body)!={'id'}: raise ValueError()
        d=next((d for d in state['devices'] if d['id']==body['id']),None)
        if not d: raise Problem(404,'Dispositivo não registrado.')
        if d['lastTestAt'] and alert_center._fresh(d['lastTestAt'],datetime.now(timezone.utc),1/60): raise Problem(429,'Aguarde um minuto antes de testar novamente.')
        d['lastTestAt']=push_center.stamp();p['pushPrivate']=state
        save_state(c,row,p)
        result=push_center.send(state,d,c['APP_ORIGIN'],1,test=True)
        if result=='expired': prune_push_devices(c,[d])
        return {'delivery':result}
    raise ValueError()

def refresh_alerts(c):
    if not ALERT_LOCK.acquire(blocking=False):
        return {'ok':True,'skipped':True,'alertCenter':load_state(c)['payload'].get('alertCenter',alert_center.default()),'telegramConfigured':telegram_configured()}
    try:
        row=load_state(c); payload=dict(row['payload'])
        state=payload.get('alertCenter',alert_center.default())
        now=datetime.now(timezone.utc)
        if state['lastCheck'] and alert_center._fresh(state['lastCheck'],now,ALERT_INTERVAL/3600):
            return {'ok':True,'skipped':True,'alertCenter':state,'telegramConfigured':telegram_configured()}
        snapshot=alert_center.market_snapshot(payload)
        state,n=alert_center.evaluate(payload,snapshot,now=now)
        payload['alertCenter']=state
        save_state(c,row,payload)
        # Only the revision winner notifies; never send before durable commit. A provider error
        # is not silently considered delivery. No automatic duplicate retry on ambiguous timeout.
        delivery=notify_telegram(n,c) if n else 'none'
        push_delivery=deliver_push(c,payload.get('pushPrivate'),state['events'][:n]) if n else {}
        return {'ok':True,'alertCenter':state,'newCount':n,'telegramConfigured':telegram_configured(),'delivery':delivery,'pushDelivery':push_delivery}
    finally: ALERT_LOCK.release()

def mutate(c,path,body):
    if path.startswith('/api/push/'): return push_mutate(c,path,body)
    if path=='/api/alert-center/check':
        if body: raise ValueError()
        return refresh_alerts(c)
    if path in ('/api/sync','/api/auto-sync'):
        if body: raise ValueError()
        return bank_refresh(c,automatic=path=='/api/auto-sync')
    row=load_state(c)
    if path=='/api/alert-center/settings':
        payload=dict(row['payload'])
        payload['alertCenter']=alert_center.edit(payload.get('alertCenter',alert_center.default()),body)
        save_state(c,row,payload)
        return {'ok':True,'alertCenter':payload['alertCenter'],'telegramConfigured':telegram_configured()}
    if path=='/api/category-override':
        if set(body)!={'id','category'} or not isinstance(body['id'],str): raise ValueError()
        tid=storage._id(body['id'],'ID da compra')
        cat=storage._category(body['category'])
        payload=dict(row['payload'])
        if tid not in {str(t['id']) for t in payload['txs']}: raise Problem(404,'Compra não encontrada.')
        payload['categoryOverrides']={**payload.get('categoryOverrides',{}),tid:cat}
        save_state(c,row,payload)
        return {'ok':True,'categoryOverrides':payload['categoryOverrides']}
    if path=='/api/entry-override':
        if set(body)!={'id','kind'} or not isinstance(body['id'],str): raise ValueError()
        eid=storage._id(body['id'],'ID da entrada')
        kind=body['kind']
        if kind is not None and (not isinstance(kind,str) or kind not in storage.ENTRY_KINDS): raise ValueError()
        payload=dict(row['payload'])
        if eid not in {str(t['id']) for t in payload.get('entries',[])}: raise Problem(404,'Entrada não encontrada.')
        overrides=dict(payload.get('entryOverrides',{}))
        if kind is None: overrides.pop(eid,None)
        else: overrides[eid]=kind
        payload['entryOverrides']=overrides
        save_state(c,row,payload)
        return {'ok':True,'entryOverrides':overrides}
    if path=='/api/alerts/read':
        if set(body)!={'id','read'} or not isinstance(body['id'],str) or not re.fullmatch(r'[0-9]{4}-[0-9]{2}:[a-f0-9]{16}',body['id']) or not isinstance(body['read'],bool): raise ValueError()
        payload=dict(row['payload'])
        ids=[v for v in payload.get('readAlerts',[]) if v!=body['id']]
        if body['read']: ids.append(body['id'])
        payload['readAlerts']=ids[-4000:]
        save_state(c,row,payload)
        return {'ok':True,'readAlerts':payload['readAlerts']}
    if path=='/api/crypto/settings':
        payload=dict(row['payload'])
        payload['crypto']=crypto_watch.validate_settings(body)
        save_state(c,row,payload)
        return {'ok':True,'crypto':payload['crypto']}
    if path=='/api/crypto/history':
        if set(body)!={'ids','days'}: raise ValueError()
        settings=row['payload'].get('crypto',crypto_watch.DEFAULT)
        return {'ok':True,'history':crypto_watch.history(settings,body['ids'],body['days'])}
    if path=='/api/crypto':
        if body and (set(body)!={'quotesOnly'} or not isinstance(body['quotesOnly'],bool)): raise ValueError()
        settings=crypto_watch.validate_settings(row['payload'].get('crypto',crypto_watch.DEFAULT))
        return {'ok':True,'snapshot':crypto_watch.refresh(settings,quotes_only=True) if body.get('quotesOnly') else crypto_watch.refresh(settings)}
    if path=='/api/wealth':
        if body: raise ValueError()
        wanted={x.strip() for x in os.environ.get('PLUGGY_ITEM_IDS','').split(',') if x.strip()}
        if not wanted or not os.environ.get('PLUGGY_CLIENT_ID') or not os.environ.get('PLUGGY_CLIENT_SECRET'):
            raise Problem(503,'Configure a integração Pluggy e os IDs autorizados.')
        payload=dict(row['payload'])
        payload['wealth']=wealth.refresh(PluggyClient(),wanted,payload.get('wealth'))
        save_state(c,row,payload)
        return {'ok':True,'wealth':payload['wealth']}
    with tempfile.TemporaryDirectory() as tmp:
        db=Path(tmp)/'state.sqlite'
        storage.import_payload(row['payload'],db)
        if path=='/api/categories':
            if set(body) not in ({'key','category'},{'description','category'}) or not all(isinstance(v,str) for v in body.values()): raise ValueError()
            if 'key' in body: storage.set_category_key(body['key'],body['category'],db)
            else: storage.set_category(body['description'],body['category'],db)
        elif path=='/api/rules':
            if set(body)!={'rules'} or not isinstance(body['rules'],dict): raise ValueError()
            storage.merge_category_rules(body['rules'],db,overwrite=False)
        elif path=='/api/settings':
            if set(body)!={'meta'} or isinstance(body['meta'],bool) or not isinstance(body['meta'],(int,float)): raise ValueError()
            meta=storage.set_budget(body['meta'],db)
        elif path=='/api/import':
            body={k:v for k,v in body.items() if k not in ('pushPrivate','bankWebhookEvents','providerCheckedAt')}
            for key in ('pushPrivate','bankWebhookEvents','providerCheckedAt'):
                if key in row['payload']: body[key]=row['payload'][key]
            storage.validate_payload(body)
            storage.import_payload(body,db)
        payload=storage.export_payload(db)
        save_state(c,row,payload)
    return {'ok':True, **({'meta':meta} if path=='/api/settings' else {})}

def login_html(nonce):
    return f'''<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Assistente Financeiro</title><style>
body{{background:#111827;color:#f5f7fa;font:16px system-ui;min-height:100vh;display:grid;place-items:center;margin:0}}main{{width:min(360px,85vw);background:#1d2939;border:1px solid #344154;border-radius:20px;padding:30px;box-sizing:border-box}}h1{{font-size:25px}}label{{display:block;margin-top:16px}}input,button{{width:100%;padding:12px;margin-top:7px;box-sizing:border-box;border-radius:8px;border:1px solid #445166;font:inherit}}input{{background:#111827;color:white}}button{{background:#e7bf74;color:#111827;font-weight:700;cursor:pointer;margin-top:22px}}p{{color:#aeb9ca}}#msg{{color:#f7b4b4}}</style><main><img src="/icons/icon-192.png" width="56" alt=""><h1>Assistente Financeiro</h1><p>Acesso privado ao seu painel.</p><p style="font-size:13px">O login permanece ativo neste aparelho. Use Sair da conta em dispositivos compartilhados.</p><form id="login"><label>E-mail<input id="email" type="email" autocomplete="username" required></label><label>Senha<input id="password" type="password" autocomplete="current-password" required></label><button>Entrar</button></form><p id="msg" role="status"></p></main><script nonce="{nonce}">document.querySelector('#login').addEventListener('submit',async e=>{{e.preventDefault();let b=e.currentTarget.querySelector('button');b.disabled=true;document.querySelector('#msg').textContent='Entrando…';try{{let r=await fetch('/api/login',{{method:'POST',headers:{{'Content-Type':'application/json','X-AF-Request':'1'}},body:JSON.stringify({{email:document.querySelector('#email').value,password:document.querySelector('#password').value}})}});if(r.ok)location.replace(location.hash==='#p=alertas'?'/' + location.hash:'/');else document.querySelector('#msg').textContent=(await r.json()).error||'Não foi possível entrar.'}}catch{{document.querySelector('#msg').textContent='Falha de conexão.'}}finally{{b.disabled=false;document.querySelector('#password').value=''}}}})</script></html>'''.encode()

def panel_html(payload,nonce):
    template=(ROOT/'web/modelo.html').read_text(encoding='utf-8')
    controls=(ROOT/'web/cloud_ui.html').read_text(encoding='utf-8')
    script='''<script>
const cloudStatus=document.getElementById('cloud-status');
const setCloudStatus=(message,state='neutral')=>{cloudStatus.textContent=message;cloudStatus.dataset.state=state};
const settingsDialog=document.getElementById('af-settings'),moreDialog=document.getElementById('af-more');
document.getElementById('af-settings-open').addEventListener('click',()=>{document.getElementById('af-settings-status').textContent='';settingsDialog.showModal()});
document.getElementById('af-more-open').addEventListener('click',()=>moreDialog.showModal());
for(const dialog of [settingsDialog,moreDialog]){
 dialog.querySelector('[data-af-close]').addEventListener('click',()=>dialog.close());
 dialog.addEventListener('click',e=>{if(e.target===dialog){const r=dialog.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)dialog.close()}});
}
moreDialog.querySelectorAll('[data-nav]').forEach(b=>b.addEventListener('click',()=>moreDialog.close()));
document.getElementById('af-notification-settings').addEventListener('click',()=>{settingsDialog.close();setPage('alertas');const panel=document.getElementById('af-push-panel');if(panel){panel.open=true;panel.scrollIntoView({block:'start'})}});
const themeButton=document.getElementById('af-theme-toggle');
const themeLabel=()=>{themeButton.textContent=document.documentElement.dataset.tema==='light'?'Usar tema escuro':'Usar tema claro'};
themeButton.addEventListener('click',()=>setTheme(document.documentElement.dataset.tema==='light'?'dark':'light'));
new MutationObserver(themeLabel).observe(document.documentElement,{attributes:true,attributeFilter:['data-tema']});themeLabel();
function updateMobileNav(){
 const page=document.body.dataset.pg;
 const primary=[...document.querySelectorAll('.af-mobile-nav [data-nav]')];
 for(const b of [...primary,...moreDialog.querySelectorAll('[data-nav]')]){
  const active=b.dataset.nav===page;b.classList.toggle('on',active);if(active)b.setAttribute('aria-current','page');else b.removeAttribute('aria-current');
 }
 document.getElementById('af-more-open').classList.toggle('on',!primary.some(b=>b.dataset.nav===page));
}
new MutationObserver(updateMobileNav).observe(document.body,{attributes:true,attributeFilter:['data-pg']});updateMobileNav();
matchMedia('(max-width:760px)').addEventListener('change',e=>{if(!e.matches&&moreDialog.open)moreDialog.close()});
const privacy=document.getElementById('cloud-privacy');
const privacyLabel=()=>{privacy.textContent=document.body.classList.contains('ocultar')?'Mostrar valores':'Ocultar valores'};
privacy.addEventListener('click',()=>{document.body.classList.toggle('ocultar');try{localStorage.setItem('ctrl-ocultar',document.body.classList.contains('ocultar')?'1':'0')}catch{}privacyLabel()});
new MutationObserver(privacyLabel).observe(document.body,{attributes:true,attributeFilter:['class']});privacyLabel();
async function cloudPost(path,body){const r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json','X-AF-Request':'1'},body:JSON.stringify(body)});if(r.status===401){location.replace('/');throw Error('Sessão expirada.')}if(!r.ok){const j=await r.json().catch(()=>({}));throw Error(j.error||'Operação não concluída.')}return r.json()}
let bankBusy=false,bankStopped=false,bankLastCheck=0;
async function refreshBank(manual=false){
 if(bankBusy||(!manual&&(bankStopped||document.hidden||Date.now()-bankLastCheck<60*1000)))return;
 if(!manual&&(flushing||document.activeElement?.matches('input,textarea,select')))return;
 bankBusy=true;bankLastCheck=Date.now();const btn=document.getElementById('cloud-sync');btn.disabled=true;
 setCloudStatus(manual?'Consultando bancos…':'Verificando atualizações…');
 try{
  const r=await fetch(manual?'/api/sync':'/api/auto-sync',{method:'POST',headers:{'Content-Type':'application/json','X-AF-Request':'1'},body:'{}'});
  if(r.status===401){bankStopped=true;throw Error('Sessão expirada — entre novamente para atualizar.')}
  if(!r.ok){const j=await r.json().catch(()=>({}));throw Error(j.error||'Consulta indisponível.')}
  const sync=await r.json();
  if(!manual&&sync.lastSync===PLUGGY.autoSyncAt){setCloudStatus('Atualização automática ativa','ok');return}
  const data=await fetch('/api/data',{cache:'no-store'});if(!data.ok)throw Error('Dados não atualizados.');
  const next=await data.json();
  if(manual||next.autoSyncAt!==PLUGGY.autoSyncAt||next.atualizado!==PLUGGY.atualizado){
   if(document.activeElement?.matches('input,textarea,select')||flushing){setCloudStatus('Dados atualizados; próxima consulta.','ok');bankLastCheck=0;}
   else{Object.assign(PLUGGY,next);for(const key of Object.keys(BANCOS))delete BANCOS[key];for(const c of PLUGGY.contas||[])BANCOS[c.banco]=c.nome;for(const t of PLUGGY.txs||[])if(!BANCOS[t.banco])BANCOS[t.banco]=t.banco;initData();render();window.dispatchEvent(new Event('af-data'));}
  }
  if(bankLastCheck)setCloudStatus('Sincronização automática ativa','ok');
 }catch(err){setCloudStatus(err.message,'error');}finally{bankBusy=false;btn.disabled=false;}
}
document.getElementById('cloud-sync').addEventListener('click',()=>refreshBank(true));
setTimeout(()=>refreshBank(),4000);
setInterval(()=>refreshBank(),60*1000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden){bankLastCheck=0;refreshBank()}});
window.addEventListener('online',()=>{bankLastCheck=0;refreshBank()});
document.getElementById('cloud-logout').addEventListener('click',async()=>{try{if(window.afPushLogout)await window.afPushLogout();await cloudPost('/api/logout',{});location.replace('/')}catch(err){document.getElementById('af-settings-status').textContent=err.message}});
document.getElementById('cloud-import').addEventListener('click',()=>document.getElementById('cloud-file').click());
document.getElementById('cloud-file').addEventListener('change',async e=>{const f=e.target.files[0];if(!f)return;if(!confirm('Substituir os dados atuais pelo backup selecionado? Uma cópia anterior será mantida no servidor.')){e.target.value='';return}try{if(f.size>3500000)throw Error('Arquivo acima do limite.');await cloudPost('/api/import',JSON.parse(await f.text()));location.reload()}catch(err){document.getElementById('af-settings-status').textContent=err.message;e.target.value=''}});
window.addEventListener('pageshow',e=>{if(e.persisted)location.reload()});
</script>'''
    def menu(page,title,shape):
        return f'<a data-nav="{page}"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">{shape}</svg>{title}</a>'
    nav=''.join([
        menu('entradas','Entradas','<path d="M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4"/>'),
        menu('patrimonio','Patrimônio','<path d="M3 20h18M5 16l5-5 4 3 6-8M15 6h5v5"/>'),
        menu('analise','Análise','<path d="M3 20h18M5 15l5-5 4 3 7-8M5 20v-2m5 2v-5m5 5v-3m5 3v-8"/>'),
        menu('relatorios','Relatórios','<rect x="5" y="3" width="14" height="18" rx="2"/><path d="M8 8h8M8 12h8M8 16h5"/>'),
        menu('alertas','Alertas inteligentes','<path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9M10 21h4"/>'),
        menu('crypto','Cripto','<path d="M9 3v18m4-18v3m0 12v3M6 6h9a3 3 0 0 1 0 6H6m3 0h7a3 3 0 0 1 0 6H6"/>')
    ])
    sections=''.join((ROOT/'web'/name).read_text(encoding='utf-8') for name in ('wealth.html','entries.html','insights.html','crypto.html','alerts.html'))
    scripts=''.join('<script>'+ (ROOT/'web'/name).read_text(encoding='utf-8')+'</script>' for name in ('wealth.js','cashflow.js','insights.js','crypto.js','alerts.js','push.js'))
    cash=(ROOT/'web/cashflow.html').read_text(encoding='utf-8')
    template=template.replace('<body>','<body class="af-cloud" data-pg="geral">',1)
    template=template.replace('</nav>',nav+'</nav>',1).replace('</main>',sections+'</main>',1)
    template=re.sub(r'<a data-nav=', '<a role="button" tabindex="0" data-nav=',template)
    template=template.replace('<main>','<main>'+controls+cash,1).replace('</body>',script+scripts+'</body>',1)
    return _render_document(template,payload,nonce)

def app_response(start,status,body,typ='application/json; charset=utf-8',nonce=None,extra=()):
    if isinstance(body,dict): body=json.dumps(body,ensure_ascii=False,allow_nan=False).encode()
    if len(body)>4_000_000:
        status=413; body=b'{"error":"Base acima do limite de resposta."}'; typ='application/json'
    headers=[('Content-Type',typ),('Content-Length',str(len(body))),('Cache-Control','private, no-store, max-age=0'),
             ('Content-Security-Policy',_content_security_policy(nonce)),('X-Content-Type-Options','nosniff'),
             ('X-Frame-Options','DENY'),('Referrer-Policy','same-origin'),('Cross-Origin-Resource-Policy','same-origin'),
             ('Strict-Transport-Security','max-age=31536000'),('Permissions-Policy','camera=(), microphone=(), geolocation=(), payment=()')]
    start(f'{status} {HTTPStatus(status).phrase}',headers+list(extra))
    return [body]

def application(env,start):
    method=env.get('REQUEST_METHOD',''); path=env.get('PATH_INFO','')
    # Encaminha a rotação mesmo se a rota autenticada falhar depois:
    # assim o navegador não perde a nova credencial.
    session_headers=[]
    def respond(status,body,typ='application/json; charset=utf-8',nonce=None,extra=()):
        return app_response(start,status,body,typ,nonce,[*session_headers,*extra])
    try:
        if method not in ('GET','POST'): raise Problem(405,'Método não permitido.')
        if method=='GET' and path in STATIC:
            filename,typ=STATIC[path]; return respond(200,(ROOT/'web'/filename).read_bytes(),typ)
        c=config()
        if env.get('HTTP_HOST','').lower()!=urlsplit(c['APP_ORIGIN']).netloc:
            raise Problem(403,'Host não autorizado.')
        if method=='POST' and path=='/api/webhooks/pluggy':
            return respond(200,pluggy_webhook(c,env))
        if method=='GET' and path in ('/api/cron/sync','/api/cron/alerts','/api/cron/monitor'):
            expected=os.environ.get('CRON_SECRET','')
            supplied=env.get('HTTP_AUTHORIZATION','')
            if len(expected)<16 or not hmac.compare_digest(supplied.encode(),('Bearer '+expected).encode()):
                raise Problem(401,'Acesso de agendamento não autorizado.')
            if path=='/api/cron/monitor':
                # Reutiliza o mesmo agendamento; não duplica a cota de jobs.
                # Alertas são priorizados e erros isolados.
                errors=[]
                try: refresh_alerts(c)
                except Exception: errors.append('alerts')
                try: bank_refresh(c,automatic=True)
                except Exception: errors.append('bank')
                return respond(503 if errors else 200,{'ok':not errors,'failed':errors})
            if path=='/api/cron/alerts':
                result=refresh_alerts(c)
                return respond(200,{'ok':True,'skipped':result.get('skipped',False),'delivery':result.get('delivery','none'),**({'pushDelivery':result['pushDelivery']} if 'pushDelivery' in result else {})})
            result=bank_refresh(c,automatic=True)
            return respond(200,{'ok':True,'skipped':result.get('skipped',False)})
        check_request_origin(c,env,method,path)
        if method=='POST' and path=='/api/login':
            b=read_body(env)
            if set(b)!={'email','password'} or not all(isinstance(v,str) and 0<len(v)<=512 for v in b.values()): raise Problem(400,'Credenciais inválidas.')
            result=upstream(c,'POST','/auth/v1/token?grant_type=password',body=b)
            _,headers=session_from_result(c,result)
            return respond(200,{'ok':True},extra=[*headers,cookie_header(LOGOUT_COOKIE,'',0)])
        if method=='POST' and path=='/api/logout':
            read_body(env)
            # Revoga somente esta sessão; outros aparelhos continuam ativos.
            # Limpa o navegador mesmo se o serviço remoto estiver indisponível.
            revoked=False
            try:
                t,_=authorize(c,env)
                upstream(c,'POST','/auth/v1/logout?scope=local',token=t)
                revoked=True
            except Problem as e:
                revoked=e.status==401
            return respond(200,{'ok':True,'serverRevoked':revoked},extra=[
                *clear_session(),('Clear-Site-Data','"cache", "storage"')])
        try: _,session_headers=authorize(c,env)
        except Problem as e:
            if e.status==401 and method=='GET' and path in ('/','/index.html'):
                n=secrets.token_urlsafe(24);return respond(200,login_html(n),'text/html; charset=utf-8',n)
            raise
        if method=='GET':
            if path=='/api/health': return respond(200,{'ok':True,'mode':'cloud-private','version':'15'})
            if path=='/api/push/config': return respond(200,push_center.config(load_state(c)['payload'].get('pushPrivate')))
            if path=='/api/alert-center':
                return respond(200,{'alertCenter':load_state(c)['payload'].get('alertCenter',alert_center.default()),'telegramConfigured':telegram_configured()})
            if path=='/api/insights':
                q=parse_qs(env.get('QUERY_STRING',''),keep_blank_values=True,max_num_fields=2)
                if set(q)-{'period','month'} or any(len(v)!=1 for v in q.values()): raise ValueError()
                period=q.get('period',['month'])[0]
                month=q.get('month',[None])[0]
                if period not in ('month','quarter','semester','year') or (month is not None and not re.fullmatch(r'20\d{2}-(0[1-9]|1[0-2])',month)): raise ValueError()
                return respond(200,insights.build_insights(load_state(c)['payload'],month=month,period=period))
            if path in ('/','/index.html','/api/data','/api/export'):
                payload={k:v for k,v in load_state(c)['payload'].items() if k not in ('pushPrivate','bankWebhookEvents','providerCheckedAt')}
                if path in ('/','/index.html'):
                    n=secrets.token_urlsafe(24);return respond(200,panel_html(payload,n),'text/html; charset=utf-8',n)
                return respond(200,payload,extra=[('Content-Disposition','attachment; filename="assistente-financeiro.json"')] if path=='/api/export' else ())
        if method=='POST' and path in ('/api/categories','/api/rules','/api/settings','/api/import','/api/sync','/api/wealth','/api/crypto','/api/crypto/settings','/api/crypto/history','/api/auto-sync','/api/category-override','/api/alerts/read','/api/entry-override','/api/alert-center/settings','/api/alert-center/check','/api/push/init','/api/push/register','/api/push/remove','/api/push/test'):
            return respond(200,mutate(c,path,read_body(env)))
        raise Problem(404,'Rota não encontrada.')
    except Problem as e: return respond(e.status,{'error':e.message})
    except (ValueError,TypeError,KeyError,OverflowError,RecursionError): return respond(400,{'error':'Dados inválidos.'})
    except Exception: return respond(500,{'error':'Não foi possível concluir a operação.'})
