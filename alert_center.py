"""Private, bounded alert rules and durable transition history; no trade actions."""
from datetime import datetime, timezone, timedelta, date
from zoneinfo import ZoneInfo
from hashlib import sha256
from uuid import uuid4
import math
import re
import crypto_watch
import insights

KINDS = {'price_above','price_below','change_above','change_below'}
MAX_RULES=30
MAX_EVENTS=250
HEX=re.compile(r'[a-f0-9]{32}\Z')
KEY=re.compile(r'[a-f0-9]{32}\Z')

def _num(v):
    return type(v) in (int,float) and math.isfinite(v) and abs(v)<=1e15

def _stamp(v):
    if not isinstance(v,str) or len(v)>40: raise ValueError('Data inválida')
    d=datetime.fromisoformat(v)
    if d.tzinfo is None: raise ValueError('Data sem fuso')
    return d

def _text(v,n):
    if not isinstance(v,str) or not v or len(v)>n or any(not c.isprintable() for c in v): raise ValueError('Texto inválido')
    return v

def _key(*parts):
    return sha256(repr(parts).encode()).hexdigest()[:32]

def default():
    return {'rules':[],'events':[],'lastCheck':None,'lastState':'never','financial':True}

def validate_rule(r):
    if not isinstance(r,dict) or set(r)!={'id','kind','coin','threshold','enabled'}: raise ValueError('Regra inválida')
    if not isinstance(r['id'],str) or not HEX.fullmatch(r['id']) or r['kind'] not in KINDS or r['coin'] not in crypto_watch.WATCHLIST or type(r['enabled']) is not bool or not _num(r['threshold']): raise ValueError('Regra inválida')
    t=r['threshold']
    if r['kind'].startswith('price') and t<=0 or r['kind'].startswith('change') and not -100<=t<=100000: raise ValueError('Limite inválido')
    return dict(r)

def validate(s):
    if not isinstance(s,dict) or set(s)!=set(default()) or type(s['financial']) is not bool or s['lastState'] not in {'never','ok','partial','unavailable'}: raise ValueError('Central inválida')
    if s['lastCheck'] is not None: _stamp(s['lastCheck'])
    if not isinstance(s['rules'],list) or len(s['rules'])>MAX_RULES or not isinstance(s['events'],list) or len(s['events'])>MAX_EVENTS: raise ValueError('Limite de alertas')
    rules=[validate_rule(r) for r in s['rules']]
    if len({r['id'] for r in rules})!=len(rules): raise ValueError('Regras duplicadas')
    events=[]; ids=set(); active=set()
    for e in s['events']:
        if not isinstance(e,dict) or set(e)!={'id','key','kind','title','detail','severity','at','active','read'}: raise ValueError('Evento inválido')
        if any(not isinstance(e[k],str) or not HEX.fullmatch(e[k]) for k in ('id','key')) or e['id'] in ids or type(e['active']) is not bool or type(e['read']) is not bool or e['severity'] not in {'warning','critical','info'} or e['kind'] not in {'market','aave','bill','maturity','budget','sync','spending'}: raise ValueError('Evento inválido')
        if e['active'] and e['key'] in active: raise ValueError('Evento duplicado')
        _text(e['title'],120);_text(e['detail'],300);_stamp(e['at'])
        ids.add(e['id'])
        if e['active']: active.add(e['key'])
        events.append(dict(e))
    return {**s,'rules':rules,'events':events}

def edit(state, body):
    s=validate(state); action=body.get('action')
    if action=='add' and set(body)=={'action','kind','coin','threshold'}:
        if len(s['rules'])>=MAX_RULES: raise ValueError('Limite de regras')
        r=validate_rule({'id':uuid4().hex,'kind':body['kind'],'coin':body['coin'],'threshold':body['threshold'],'enabled':True})
        if any(all(x[k]==r[k] for k in ('kind','coin','threshold')) for x in s['rules']): raise ValueError('Regra duplicada')
        s['rules'].append(r)
    elif action in ('toggle','delete') and set(body)==({'action','id','enabled'} if action=='toggle' else {'action','id'}):
        r=next((r for r in s['rules'] if r['id']==body['id']),None)
        if not r: raise ValueError('Regra inexistente')
        if action=='delete': s['rules'].remove(r)
        else:
            if type(body['enabled']) is not bool: raise ValueError('Estado inválido')
            r['enabled']=body['enabled']
        if action=='delete' or not r['enabled']:
            for e in s['events']:
                if e['key']==_key('market',r['id']): e['active']=False
    elif action=='read' and set(body)=={'action','id','read'} and type(body['read']) is bool:
        if body['id']!='all' and not any(e['id']==body['id'] for e in s['events']): raise ValueError('Alerta inexistente')
        for e in s['events']:
            if body['id'] in ('all',e['id']): e['read']=body['read']
    elif action=='financial' and set(body)=={'action','enabled'} and type(body['enabled']) is bool:
        s['financial']=body['enabled']
        if not s['financial']:
            for e in s['events']:
                if e['kind'] not in ('market','aave'): e['active']=False
    else: raise ValueError('Ação inválida')
    return validate(s)

def _fresh(stamp,now,hours):
    try: return 0 <= (now-_stamp(stamp)).total_seconds() <= hours*3600
    except (ValueError,TypeError): return False

def _day(v):
    try: return date.fromisoformat(v)
    except (ValueError,TypeError): return None

def evaluate(payload, snapshot, *, now=None):
    now=now or datetime.now(timezone.utc); today=now.astimezone(ZoneInfo('America/Sao_Paulo')).date()
    stamp=now.isoformat(timespec='seconds')
    s=validate(payload.get('alertCenter',default()))
    observed={}; missing=0
    def observe(key,condition,kind,title,detail,severity='warning'):
        if condition is None: return
        observed[key]=(condition,kind,title[:120],detail[:300],severity)
    quote_rows={r['id']:r for r in snapshot.get('quotes',{}).get('rows',[])}
    for r in s['rules']:
        if not r['enabled']: continue
        q=quote_rows.get(r['coin'],{}); value=q.get('usd' if r['kind'].startswith('price') else 'change24h')
        updated=q.get('updatedAt')
        if not _num(value) or not _num(updated) or not -60 <= now.timestamp()-updated <= 900:
            missing+=1;continue
        above=r['kind'].endswith('above'); unit='USD' if r['kind'].startswith('price') else '% em 24h'
        name=crypto_watch.WATCHLIST[r['coin']][0]
        observe(_key('market',r['id']),value>=r['threshold'] if above else value<=r['threshold'],'market',f'{name} atingiu o limite',
                f'{value:.8g} {unit} · limite {"acima de" if above else "abaixo de"} {r["threshold"]:.8g}.','info')
    settings=payload.get('crypto',crypto_watch.DEFAULT)
    watchers={w.get('address'):w for w in snapshot.get('aave',[])}
    configured={w['address']:w for w in settings['wallets'] if w.get('aave') and w.get('healthThreshold') is not None}
    for addr,w in configured.items():
        a=watchers.get(addr,{}); vals=[m for m in a.get('markets',[]) if _num(m.get('healthFactor'))]
        if not vals: missing+=1; continue
        lowest=min(vals,key=lambda m:m['healthFactor']); hf=lowest['healthFactor']; t=w['healthThreshold']
        if hf>=t and a.get('state')!='ok': missing+=1;continue
        observe(_key('aave',addr),hf<t,'aave',f'Health Factor · {w["label"]}',
                f'{hf:.3f} · limite {t:.3f} · {lowest.get("market","Aave V3")}.', 'critical' if hf<1 else 'warning')
    aave_keys={_key('aave',a) for a in configured}
    for e in s['events']:
        if e['kind']=='aave' and e['key'] not in aave_keys: e['active']=False
    if s['financial'] and not payload.get('exemplo'):
        sync=payload.get('syncStatus',{}); last=payload.get('autoSyncAt') or payload.get('atualizado')
        if last or sync:
            ok=sync.get('state')=='success' and _fresh(last,now,48)
            observe(_key('sync'),not ok,'sync','Verifique a sincronização bancária','Consulta ausente, incompleta ou sem atualização recente. Dados podem estar defasados.')
        cards={c['banco'] for c in payload.get('contas',[]) if c.get('cartao')}
        for b in payload.get('bills',[]):
            due=_day(b.get('dueDate'))
            if not due or not _num(b.get('open')) or b.get('state')!='ok' or b.get('currency')!='BRL' or b.get('banco') not in cards or not _fresh(b.get('updatedAt'),now,168): continue
            days=(due-today).days
            if days < -60: continue
            observe(_key('bill',b.get('id'),b.get('banco'),due.isoformat()), b['open']>0 and days<=5,'bill','Fatura vencida' if days<0 else 'Fatura próxima do vencimento',f'{b["banco"]} · {due.strftime("%d/%m/%Y")} · R$ {b["open"]:.2f} em aberto.', 'critical' if days<0 else 'warning')
        for item in payload.get('wealth',{}).get('items',[]):
            inv=item.get('investments',{})
            if inv.get('state')!='ok' or not _fresh(inv.get('lastSuccessAt'),now,168): continue
            for r in inv.get('rows',[]):
                due=_day(r.get('dueDate'))
                if not due or not _num(r.get('balance')): continue
                days=(due-today).days
                observe(_key('maturity',r['id'],due.isoformat()),0<=days<=30 and r['balance']>0,'maturity','Investimento próximo do vencimento',f'{r["name"]} · {due.strftime("%d/%m/%Y")}.','info')
        report=insights.build_insights(payload,month=today.strftime('%Y-%m'),today=today)
        curr=report['current']; prev=report['previous']; meta=payload.get('meta')
        amount=curr.get('expense')
        if _num(meta) and meta>0 and _num(amount):
            observe(_key('budget',today.strftime('%Y-%m')),amount>=meta,'budget','Meta mensal de gastos atingida',f'Despesas líquidas registradas: R$ {amount:.2f} · meta R$ {meta:.2f}.')
        before=prev.get('expense')
        if today.day>=7 and _num(before) and before>0 and _num(amount) and prev.get('observedCount',0)>0:
            observe(_key('spending',today.strftime('%Y-%m')),amount>before*1.25,'spending','Gastos acima do período comparável',f'Despesas registradas mais de 25% superiores ao mesmo intervalo do mês anterior.')
    # Missing data cannot clear an active event. Rearm only on observed recovery.
    active={e['key']:e for e in s['events'] if e['active']}
    new=[]
    for key,(condition,kind,title,detail,severity) in observed.items():
        old=active.get(key)
        if condition and (old is None or old['severity']!=severity):
            if old: old['active']=False
            new.append({'id':uuid4().hex,'key':key,'kind':kind,'title':title,'detail':detail,'severity':severity,'at':stamp,'active':True,'read':False})
        elif old and not condition: old['active']=False
    # Preserve newest entries, including active events when possible.
    s['events']=(new+s['events'])[:MAX_EVENTS]
    s['lastCheck']=stamp;s['lastState']='partial' if missing and observed else 'unavailable' if missing else 'ok'
    return validate(s),len(new)

def market_snapshot(payload):
    s=payload.get('alertCenter',default()); settings=payload.get('crypto',crypto_watch.DEFAULT)
    ids=list(dict.fromkeys(r['coin'] for r in s['rules'] if r['enabled']))
    wallets=[w for w in settings['wallets'] if w.get('aave') and w.get('healthThreshold') is not None]
    return crypto_watch.alert_snapshot(ids,wallets)
