"""Private Chromium Android Web Push (RFC 8291, 8292).

Cryptographic primitives from cryptography. Single RFC 8291 aes128gcm record.
Only FCM HTTPS subscription endpoints; no redirects, no user supplied hosts.
The private server state must never be serialized into the public dashboard.
"""
import base64, hashlib, hmac, json, os, re, struct, time
from datetime import datetime, timezone
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError
from cryptography.hazmat.primitives.asymmetric import ec, utils
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAX_DEVICES=6
GROUPS=('market','aave','finance')
ENDPOINT=re.compile(r'https://fcm\.googleapis\.com/(?:fcm/send|wp)/[A-Za-z0-9_:%=.-]{10,4096}\Z')
ID=re.compile(r'[a-f0-9]{32}\Z')
B64=re.compile(r'[A-Za-z0-9_-]+\Z')

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None

def b64(b): return base64.urlsafe_b64encode(b).rstrip(b'=').decode('ascii')
def decode(s,n):
    if not isinstance(s,str) or not B64.fullmatch(s) or len(s)>128: raise ValueError('Chave inválida')
    raw=base64.urlsafe_b64decode(s+'='*(-len(s)%4))
    if len(raw)!=n or b64(raw)!=s: raise ValueError('Chave inválida')
    return raw

def point(key): return key.public_key().public_bytes(serialization.Encoding.X962,serialization.PublicFormat.UncompressedPoint)
def private(raw): return ec.derive_private_key(int.from_bytes(decode(raw,32),'big'),ec.SECP256R1())
def stamp(): return datetime.now(timezone.utc).isoformat(timespec='seconds')
def _time(s):
    if not isinstance(s,str) or len(s)>40 or datetime.fromisoformat(s).tzinfo is None: raise ValueError('Data inválida')
    return s
def device_id(endpoint): return hashlib.sha256(endpoint.encode()).hexdigest()[:32]

def new_state():
    k=ec.generate_private_key(ec.SECP256R1())
    return {'key':b64(k.private_numbers().private_value.to_bytes(32,'big')),'devices':[]}

def subscription(s):
    if not isinstance(s,dict) or set(s)!={'endpoint','keys'} or not isinstance(s['endpoint'],str) or not ENDPOINT.fullmatch(s['endpoint']) or not isinstance(s['keys'],dict) or set(s['keys'])!={'p256dh','auth'}: raise ValueError('Assinatura incompatível. Use Chrome no Android.')
    p=decode(s['keys']['p256dh'],65)
    ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(),p)
    decode(s['keys']['auth'],16)
    return {'endpoint':s['endpoint'],'keys':dict(s['keys'])}

def groups(g):
    if not isinstance(g,list) or not g or len(g)>3 or any(x not in GROUPS for x in g) or len(set(g))!=len(g): raise ValueError('Preferências inválidas')
    return list(g)

def validate(state):
    if not isinstance(state,dict) or set(state)!={'key','devices'} or not isinstance(state['devices'],list) or len(state['devices'])>MAX_DEVICES: raise ValueError('Configuração Web Push inválida')
    private(state['key'])
    ds=[];seen=set()
    for d in state['devices']:
        if not isinstance(d,dict) or set(d)!={'id','subscription','groups','createdAt','lastTestAt'}: raise ValueError('Dispositivo inválido')
        s=subscription(d['subscription']); i=device_id(s['endpoint'])
        if i!=d['id'] or i in seen: raise ValueError('Dispositivo duplicado')
        seen.add(i)
        ds.append({'id':i,'subscription':s,'groups':groups(d['groups']),'createdAt':_time(d['createdAt']),'lastTestAt':_time(d['lastTestAt']) if d['lastTestAt'] is not None else None})
    return {'key':state['key'],'devices':ds}

def config(state):
    if not state: return {'publicKey':None,'devices':[]}
    return {'publicKey':b64(point(private(state['key']))),'devices':[{k:d[k] for k in ('id','groups','createdAt','lastTestAt')} for d in state['devices']]}

def register(state,sub,g):
    s=validate(state); sub=subscription(sub); g=groups(g); i=device_id(sub['endpoint'])
    old=next((d for d in s['devices'] if d['id']==i),None)
    if old:
        old['subscription']=sub;old['groups']=g
    else:
        if len(s['devices'])>=MAX_DEVICES: raise ValueError('Limite de dispositivos. Revogue um antes de adicionar.')
        s['devices'].append({'id':i,'subscription':sub,'groups':g,'createdAt':stamp(),'lastTestAt':None})
    return s

def extract(salt,ikm): return hmac.new(salt,ikm,hashlib.sha256).digest()
def expand(prk,info,n): return hmac.new(prk,info+b'\x01',hashlib.sha256).digest()[:n]

def encrypt(sub,payload,*,sender=None,salt=None):
    # RFC 8291 §3.4, RFC 8188. One record with final delimiter; max 4KB.
    if not isinstance(payload,bytes) or len(payload)>2000: raise ValueError('Mensagem muito grande')
    u=decode(sub['keys']['p256dh'],65); a=decode(sub['keys']['auth'],16)
    sender=sender or ec.generate_private_key(ec.SECP256R1()); salt=salt or os.urandom(16)
    pub=point(sender); shared=sender.exchange(ec.ECDH(),ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(),u))
    ikm=expand(extract(a,shared),b'WebPush: info\x00'+u+pub,32)
    prk=extract(salt,ikm)
    cek=expand(prk,b'Content-Encoding: aes128gcm\x00',16)
    nonce=expand(prk,b'Content-Encoding: nonce\x00',12)
    return salt+struct.pack('!IB',4096,len(pub))+pub+AESGCM(cek).encrypt(nonce,payload+b'\x02',None)

def vapid(key,origin):
    k=private(key)
    enc=lambda o:b64(json.dumps(o,separators=(',',':')).encode())
    msg=enc({'typ':'JWT','alg':'ES256'})+'.'+enc({'aud':'https://fcm.googleapis.com','exp':int(time.time())+3600,'sub':origin})
    r,s=utils.decode_dss_signature(k.sign(msg.encode(),ec.ECDSA(hashes.SHA256())))
    jwt=msg+'.'+b64(r.to_bytes(32,'big')+s.to_bytes(32,'big'))
    return 'vapid t='+jwt+', k='+b64(point(k))

def send(state,device,origin,count,*,test=False):
    sub=subscription(device['subscription'])
    # Lock-screen safe: never include amounts, assets, rule thresholds, wallets or identifiers.
    msg={'test':True} if test else {'count':max(1,min(250,int(count)))}
    try:
        raw=encrypt(sub,json.dumps(msg,separators=(',',':')).encode())
        req=Request(sub['endpoint'],data=raw,headers={'Authorization':vapid(state['key'],origin),'Content-Encoding':'aes128gcm','Content-Type':'application/octet-stream','TTL':'3600','Urgency':'high'},method='POST')
        with build_opener(NoRedirect()).open(req,timeout=7) as r: return 'accepted' if 200<=r.status<300 else 'failed'
    except HTTPError as e:
        status=e.code;e.close();return 'expired' if status in (404,410) else 'failed'
    except Exception: return 'failed'

def group(kind):
    return kind if kind in ('market','aave') else 'finance'
