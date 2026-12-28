"""Patrimônio: coleta somente leitura, por conexão autorizada, sem inferir saldos ausentes."""
import re
from datetime import datetime, date, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

BLOCKED={'LOGIN_ERROR','WAITING_USER_INPUT','OUTDATED','UPDATING','ERROR','BLOCKED','USER_AUTHORIZATION_PENDING'}
STATES={'ok','unavailable','stale','partial'}

def label(value, fallback='', maxlen=180):
    if not isinstance(value,str): return fallback
    return ''.join(c for c in value if ord(c)>=32 and ord(c)!=127 and not 0xd800<=ord(c)<=0xdfff).strip()[:maxlen] or fallback

def ident(v):
    if not isinstance(v,str) or not v or v!=label(v) or len(v)>180: raise ValueError('Identificador inválido')
    return v

def numeric(v, money=False):
    if v is None: return None
    if isinstance(v,bool) or not isinstance(v,(int,float,Decimal)): raise ValueError('Valor inválido')
    try:
        d=Decimal(str(v))
        if not d.is_finite() or abs(d)>Decimal('1000000000000'): raise ValueError('Valor inválido')
        return float(d.quantize(Decimal('.01') if money else Decimal('.000001'),rounding=ROUND_HALF_UP))
    except InvalidOperation as exc: raise ValueError('Valor inválido') from exc

def currency(v):
    return v if isinstance(v,str) and re.fullmatch('[A-Z]{3}',v) else None

def day(v):
    if not isinstance(v,str): return None
    try: return date.fromisoformat(v[:10]).isoformat()
    except ValueError: return None

def account(row):
    return {'id':ident(row.get('id')), 'name':label(row.get('name'),'Conta bancária'),
            'currency':currency(row.get('currencyCode')), 'balance':numeric(row.get('balance'),True),
            'subtype':label(row.get('subtype'),'BANK')}

def investment(row):
    return {'id':ident(row.get('id')), 'name':label(row.get('name'),'Investimento'),
            'currency':currency(row.get('currencyCode')), 'type':label(row.get('type'),'OTHER'),
            'subtype':label(row.get('subtype')), 'balance':numeric(row.get('balance'),True),
            'original':numeric(row.get('amountOriginal'),True), 'profit':numeric(row.get('amountProfit'),True),
            'lastMonthRate':numeric(row.get('lastMonthRate')), 'lastTwelveMonthsRate':numeric(row.get('lastTwelveMonthsRate')),
            'annualRate':numeric(row.get('annualRate')), 'fixedAnnualRate':numeric(row.get('fixedAnnualRate')),
            'rate':numeric(row.get('rate')), 'rateType':label(row.get('rateType')), 'dueDate':day(row.get('dueDate')),
            'referenceDate':day(row.get('date')), 'issuer':label(row.get('issuer')),
            'status':label(row.get('status'))}

def validate_wealth(data):
    if not isinstance(data,dict) or not isinstance(data.get('items'),list) or len(data['items'])>1000: raise ValueError('Patrimônio inválido')
    clean={'updatedAt':data.get('updatedAt'),'items':[]}
    if not isinstance(clean['updatedAt'],str): raise ValueError('Data inválida')
    datetime.fromisoformat(clean['updatedAt'].replace('Z','+00:00'))
    seen=set()
    for item in data['items']:
        if not isinstance(item,dict): raise ValueError('Conexão inválida')
        iid=ident(item.get('itemId'))
        if iid in seen: raise ValueError('Conexão repetida')
        seen.add(iid); result={'itemId':iid,'name':label(item.get('name'),'Instituição')}
        for kind in ('accounts','investments'):
            sec=item.get(kind)
            if not isinstance(sec,dict): raise ValueError('Seção inválida')
            state=sec.get('state');rows=sec.get('rows')
            if state not in STATES or not isinstance(rows,list) or len(rows)>10000: raise ValueError('Dados de patrimônio inválidos')
            stamp=sec.get('lastSuccessAt')
            if stamp is not None:
                if not isinstance(stamp,str): raise ValueError('Data inválida')
                datetime.fromisoformat(stamp.replace('Z','+00:00'))
            ids=set(); out=[]
            for r in rows:
                if not isinstance(r,dict): raise ValueError('Posição inválida')
                rid=ident(r.get('id'))
                if rid in ids: raise ValueError('Posição duplicada')
                ids.add(rid)
                x={'id':rid,'name':label(r.get('name'),'Posição'),'currency':currency(r.get('currency')),'balance':numeric(r.get('balance'),True),'subtype':label(r.get('subtype'))}
                if kind=='investments':
                    x.update(type=label(r.get('type'),'OTHER'),rateType=label(r.get('rateType')),issuer=label(r.get('issuer')),status=label(r.get('status')),dueDate=day(r.get('dueDate')),referenceDate=day(r.get('referenceDate')))
                    for k in ('original','profit','lastMonthRate','lastTwelveMonthsRate','annualRate','fixedAnnualRate','rate'): x[k]=numeric(r.get(k),k in ('original','profit'))
                out.append(x)
            result[kind]={'state':state,'rows':out,'lastSuccessAt':stamp}
        clean['items'].append(result)
    return clean

def refresh(client, wanted, previous=None, now=None):
    stamp=(now or datetime.now(timezone.utc)).isoformat(timespec='seconds')
    old={i['itemId']:i for i in (previous or {}).get('items',[])}
    result=[]
    for iid in sorted(set(wanted)):
        ident(iid); past=old.get(iid,{})
        entry={'itemId':iid,'name':past.get('name','Instituição conectada')}
        try:
            item=client.item(iid)
            if item['id']!=iid or str(item.get('status','')).upper() in BLOCKED: raise ValueError('Conexão indisponível')
            entry['name']=label((item.get('connector') or {}).get('name'),entry['name'])
            ready=True
        except Exception: ready=False
        for kind, normalizer in [('accounts',account),('investments',investment)]:
            prev=past.get(kind,{})
            try:
                if not ready: raise ValueError('Conexão indisponível')
                raw=getattr(client,kind)(iid)
                if not isinstance(raw,list) or any(not isinstance(r,dict) for r in raw): raise ValueError('Resposta inválida')
                if kind=='accounts': raw=[x for x in raw if str(x.get('type','')).upper()=='BANK']
                rows=[normalizer(x) for x in raw]
                if len({r['id'] for r in rows})!=len(rows): raise ValueError('Posição duplicada')
                state='partial' if any(r['balance'] is None or r['currency'] is None for r in rows) else 'ok'
                entry[kind]={'state':state,'rows':rows,'lastSuccessAt':stamp}
            except Exception:
                entry[kind]={'state':'stale' if prev.get('lastSuccessAt') else 'unavailable','rows':prev.get('rows',[]),'lastSuccessAt':prev.get('lastSuccessAt')}
        result.append(entry)
    return validate_wealth({'updatedAt':stamp,'items':result})
