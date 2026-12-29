"""Patrimônio: coleta somente leitura, por conexão autorizada, sem inferir saldos ausentes."""
import re
import time
from datetime import datetime, date, timezone, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

BLOCKED={'LOGIN_ERROR','WAITING_USER_INPUT','OUTDATED','UPDATING','ERROR','BLOCKED','USER_AUTHORIZATION_PENDING'}
STATES={'ok','unavailable','stale','partial'}
CLOSED={'TOTAL_WITHDRAWAL','TOTAL_WITHDRAW','TOTAL_WITHDRAWN','TOTAL_COM_SAQUE'}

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

def position_performance(row):
    """Return official net profit or separately identified balance/capital variation.
    This latter calculation does not account for withdrawals/dividends and is
    never represented as an official return or annualized performance.
    """
    profit=row.get('profit')
    capital=row.get('original')
    balance=row.get('balance')
    if profit is not None:
        return profit,'reported'
    if (capital is not None and capital>0 and balance is not None and balance>=0
        and str(row.get('status','')).upper() not in CLOSED):
        return numeric(Decimal(str(balance))-Decimal(str(capital)),True),'estimated'
    return None,None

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

def validate_distributions(data):
    if not isinstance(data,dict) or data.get('state') not in STATES:
        raise ValueError('Rendimentos inválidos')
    out={'state':data['state'], 'from':day(data.get('from')), 'to':day(data.get('to')),
         'lastSuccessAt':data.get('lastSuccessAt'), 'lastAttemptAt':data.get('lastAttemptAt'), 'gross':numeric(data.get('gross'),True),
         'net':numeric(data.get('net'),True)}
    for stamp in (out['lastSuccessAt'],out['lastAttemptAt']):
        if stamp is not None:
            if not isinstance(stamp,str): raise ValueError('Data inválida')
            datetime.fromisoformat(stamp.replace('Z','+00:00'))
    count=data.get('count')
    if (count is not None and (not isinstance(count,int) or isinstance(count,bool) or not 0<=count<=1000)):
        raise ValueError('Contagem inválida')
    if out['from'] and out['to'] and out['from']>out['to']: raise ValueError('Período inválido')
    out['count']=count
    return out

def investment_distributions(client, investment_id, start, end, stamp):
    rows=client.investment_transactions(investment_id,start,end)
    if not isinstance(rows,list) or len(rows)>1000: raise ValueError('Resposta inválida')
    gross=[];net=[];seen=set();count=0
    for tx in rows:
        if not isinstance(tx,dict): raise ValueError('Movimentação inválida')
        rid=ident(tx.get('id'))
        if rid in seen: raise ValueError('Movimentação repetida')
        seen.add(rid)
        d=day(tx.get('date'))
        if not d or not start<=d<=end: raise ValueError('Data fora da consulta')
        if tx.get('type')!='INTEREST': continue
        count+=1
        # INTEREST = dividendos, juros, cupons, etc. Não somar resgates/amortizações.
        # O provedor informa o fluxo da posição como DEBIT, não invertendo
        # os valores de operações CREDIT/reinvestidas para não chamar de receita.
        if tx.get('movementType') not in (None,'DEBIT'): gross.append(None);net.append(None);continue
        gross.append(numeric(tx.get('amount'),True));net.append(numeric(tx.get('netAmount'),True))
    total=lambda values: float(sum(Decimal(str(v)) for v in values)) if values and all(v is not None and v>=0 for v in values) else None
    return {'state':'ok' if count==0 or (total(gross) is not None or total(net) is not None) else 'partial',
            'from':start,'to':end,'lastSuccessAt':stamp,'lastAttemptAt':stamp,'count':count,'gross':total(gross),'net':total(net)}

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
                    x['performance'],x['performanceSource']=position_performance(x)
                    if 'distributions' in r: x['distributions']=validate_distributions(r['distributions'])
                out.append(x)
            result[kind]={'state':state,'rows':out,'lastSuccessAt':stamp}
        clean['items'].append(result)
    return clean

def refresh(client, wanted, previous=None, now=None, *, include_income=True):
    current=now or datetime.now(timezone.utc)
    stamp=current.isoformat(timespec='seconds')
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
                if kind=='investments':
                    old_rows={r['id']:r for r in prev.get('rows',[])}
                    for r in rows:
                        earlier=old_rows.get(r['id'],{}).get('distributions')
                        if earlier: r['distributions']=earlier
                if len({r['id'] for r in rows})!=len(rows): raise ValueError('Posição duplicada')
                state='partial' if any(r['balance'] is None or r['currency'] is None for r in rows) else 'ok'
                entry[kind]={'state':state,'rows':rows,'lastSuccessAt':stamp}
            except Exception:
                entry[kind]={'state':'stale' if prev.get('lastSuccessAt') else 'unavailable','rows':prev.get('rows',[]),'lastSuccessAt':prev.get('lastSuccessAt')}
        result.append(entry)
    # Low-latency, rotating sample. Investment movements are not required
    # for refreshing account balances and must never block the full portfolio.
    # Query at most three positions and no retries, prioritizing stale/missing.
    if include_income and callable(getattr(client,'investment_transactions',None)):
        end=current.date().isoformat();start=(current.date()-timedelta(days=364)).isoformat()
        eligible=[r for i in result for r in i['investments']['rows']
                  if i['investments']['state'] in {'ok','partial'} and r.get('currency') and
                  str(r.get('status','')).upper() not in CLOSED]
        eligible.sort(key=lambda r:(r.get('distributions',{}).get('lastAttemptAt') or '',r['id']))
        eligible=[r for r in eligible if (day(r.get('distributions',{}).get('lastAttemptAt')) or '') < end]
        deadline=time.monotonic()+6
        for r in eligible[:3]:
            if time.monotonic()>=deadline: break
            try: r['distributions']=validate_distributions(investment_distributions(client,r['id'],start,end,stamp))
            except Exception:
                earlier=r.get('distributions')
                r['distributions']={**earlier,'state':'stale' if earlier.get('lastSuccessAt') else 'unavailable','lastAttemptAt':stamp} if earlier else {'state':'unavailable','from':start,'to':end,'lastSuccessAt':None,'lastAttemptAt':stamp,'count':None,'gross':None,'net':None}
    return validate_wealth({'updatedAt':stamp,'items':result})
