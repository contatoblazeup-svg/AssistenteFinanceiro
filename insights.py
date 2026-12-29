"""Análises determinísticas, exclusivamente sobre observações já autorizadas.

Sem recomendações de compra/venda, previsões de rentabilidade ou envio de
informação financeira a modelos externos. As comparações seguem o mês da
fatura para cartões e a data do lançamento para contas.
"""
from __future__ import annotations

import calendar
import re
import unicodedata
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from storage import CATEGORIES, merchant_key, money_cents
from wealth import position_performance

BR = timezone(timedelta(hours=-3))
PERIODS = {'month': 1, 'quarter': 3, 'semester': 6, 'year': 12}
NAMES = {'delivery':'Delivery','alimentacao':'Restaurantes & Café','mercado':'Mercado',
         'transporte':'Carro & Transporte','assinaturas':'Assinaturas & Apps','compras':'Compras',
         'saude':'Saúde & Bem-estar','lazer':'Lazer','viagem':'Viagem','educacao':'Educação',
         'servicos':'Contas & Serviços','tarifas':'Juros & Tarifas','pix':'Pix & Transferências',
         'terceiros':'Compras para terceiros','outros':'Outros'}
# Mesmas palavras-chave e precedência da interface existente; não se infere renda.
KEYWORDS = {
    'tarifas': 'iof|juros|anuidade|encargo|multa|tarifa|mora |rotativo|seguro fatura|protecao|cred pessoal|parcelamento de fatura|parc fatura',
    'delivery': 'ifood|i food|ifd*|ifd |rappi|uber eats|ubereats|ze delivery|zedelivery|aiqfome|james delivery|99food|keeta',
    'assinaturas': 'netflix|spotify|facebk|melimais|applecombill|google google|linkedin|amazon music|utmify|amazon prime|prime video|primevideo|disney|hbo|hbomax|youtube|google storage|google one|googleone|apple.com|apple com|icloud|deezer|globoplay|paramount|chatgpt|openai|claude.ai|anthropic|adobe|canva|microsoft|xbox|playstation|crunchyroll|tidal|dropbox|notion|figma|capcut|midjourney|envato|linkedin|tinder|duolingo|kindle unl|audible|mubi|star+|telecine|premiere|dazn|skeelo|lovable|godaddy|turbocloud|hostinger|vercel|netlify|aws |cursor|github|elevenlabs|runway|heygen',
    'viagem': 'airbnb|booking|hotel|pousada|latam|gol linhas|gol trans|azul linhas|azul |decolar|123milhas|hostel|smiles|livelo|tam |cvc|expedia|hurb|buser|rodoviaria|clickbus',
    'compras': 'amazon|amzn|mercadolivre|mercado livre|mercadopago|mp *|shopee|shein|aliexpress|magalu|magazine|americanas|casas bahia|renner|riachuelo|c&a|cea |zara|nike|adidas|centauro|netshoes|kabum|pichau|fast shop|leroy|tok stok|tokstok|havan|decathlon|temu|hering|apple store|samsung|dafiti|zattini|uniforme|polo wear|ishop|tiktok sh|acessorio|parafus|ferragens|boticario|natura|sephora|livraria|saraiva|kalunga|ponto frio|extra.com',
    'transporte': 'uber|99app|99 app|99pop|99 pop|99*|cabify|posto|autoposto|auto posto|shell|ipiranga|petrobras|br mania|estacion|estapar|sem parar|conectcar|veloe|metro|combust|pedagio|zul |autopass|bilhete unico|localiza|movida|unidas|indriver|buser|escapament|autopec|auto pec|mecanica|pneu|lavauto|lava jato',
    'mercado': 'supermerc|superm|minimerc|hipermerc|mercado |acougue|festval|mercearia|carrefour|assai|atacad|pao de acucar|hortifruti|sams club|zaffari|condor|muffato|savegnago|st marche|sacolao|emporio|hiper|dia brasil|oba hortifruti|mambo|guanabara|prezunic|bh supermercados|comper|tenda',
    'saude': 'farmacia|drogaria|droga|raia|pacheco|pague menos|panvel|drogasil|suplement|hospital|clinica|laborat|dentist|odonto|unimed|amil|hapvida|sulamerica|smartfit|smart fit|academia|gympass|wellhub|totalpass|bluefit|psicolog|fisioter|otica|barbearia|salao|estetica',
    'educacao': 'udemy|alura|coursera|hotmart|kiwify|eduzz|curso|escola|faculdade|universidade|colegio|domestika|rocketseat|skillshare|masterclass|cakto',
    'servicos': 'tim |vivo|claro|oi |net servicos|internet|energia|enel|cemig|sabesp|light|copel|celesc|coelba|comgas|seguro|porto seguro|condominio|aluguel|telefonica|sky |recarga|cartorio|detran|ipva|correios',
    'lazer': 'cinema|cinemark|kinoplex|cinepolis|ingresso|sympla|eventim|ticketmaster|steam|show|teatro|parque|game|nintendo|epic games|riot|blizzard|bilheteria|museu|clube|boliche|festa|play toy|nuuvem|roblox|keydrop|gamers club',
    'alimentacao': 'restaurante|rest |lanchonete|padaria|panificadora|burger|burguer|mcdonald|mc donald|bk brasil|pizza|cafe|coffee|starbucks|outback|sushi|churrasc|bar |boteco|lanche|lanches|fabrica do pao|espetin|bomboniere|costela|gela boca|empada|chope|beer|foods|cachorro quente|acai|sorvet|hamburg|cantina|bistro|madero|coco bambu|subway|habib|spoleto|giraffas|kfc|popeyes|cervej|pastel|doceria|confeitaria|gelato|bobs',
}
MATCHERS = {k:re.compile(r'(?<![a-z0-9])(?:'+'|'.join(re.escape(w) for w in v.split('|'))+')') for k,v in KEYWORDS.items()}
KINDS = ('income','external','internal','investment','refund','unknown')

def _day(value):
    try: return date.fromisoformat(value[:10]) if isinstance(value,str) else None
    except ValueError: return None

def _month(s):
    if not isinstance(s,str) or not re.fullmatch(r'20\d{2}-(0[1-9]|1[0-2])',s):
        raise ValueError('Mês inválido')
    return date.fromisoformat(s+'-01')

def _add(d,n):
    x=d.year*12+d.month-1+n
    return date(x//12,x%12+1,1)

def _month_key(d): return d.isoformat()[:7]
def _start(d): return d.replace(day=1)
def _end(d): return date(d.year,d.month,calendar.monthrange(d.year,d.month)[1])
def _num(x): return isinstance(x,(int,float)) and not isinstance(x,bool)
def _real(cents): return cents/100 if cents is not None else None
def _pct(x): return round(x*100,1)
def _clamp(x): return max(0.0,min(1.0,x))
def _finite(x):
    try: return _num(x) and abs(x)<float('inf')
    except OverflowError: return False

def _category(tx,rules,overrides=None):
    if (c:=(overrides or {}).get(str(tx.get('id')))) in CATEGORIES: return c
    if (c:=rules.get(merchant_key(tx['desc']))) in CATEGORIES: return c
    if tx.get('cat') in CATEGORIES: return tx['cat']
    if tx.get('tipo')=='Tarifa': return 'tarifas'
    norm=' '.join(''.join(c for c in unicodedata.normalize('NFD',tx['desc'].lower()) if not 0x300<=ord(c)<=0x36f).split())
    for key,p in MATCHERS.items():
        if p.search(' '+norm+' '): return key
    return 'pix' if tx.get('tipo')=='Pix' else 'outros'

def _prepare(payload):
    rules={}
    for k,v in payload.get('regras',{}).items():
        if v in CATEGORIES: rules[merchant_key(k)]=v
    for k,v in payload.get('regras',{}).items():  # canonical key wins
        if v in CATEGORIES and k==merchant_key(k): rules[k]=v
    records=[]
    for tx in payload.get('txs',[]):
        day=_day(tx.get('date'))
        if not day: continue
        month=date.fromisoformat(tx['fatura']+'-01') if tx.get('origem')=='cartao' else _start(day)
        records.append((month,day,tx,money_cents(tx['amount']),_category(tx,rules,payload.get('categoryOverrides'))))
    entries=[]
    for item in payload.get('entries',[]):
        d=_day(item.get('date'))
        if d and item.get('status','POSTED')=='POSTED' and item.get('currency','BRL')=='BRL':
            entries.append((d,item,money_cents(item['amount'])))
    return records,entries

def _coverage(payload,start,end):
    """A janela observada não é garantia de que o provedor enviou tudo."""
    cov=payload.get('entriesCoverage') or {}
    begin,finish=_day(cov.get('from')),_day(cov.get('to'))
    return bool(not payload.get('exemplo') and 'entries' in payload and cov.get('state')=='ok'
                and begin and finish and begin<=start and finish>=end
                and payload.get('syncStatus',{}).get('state')=='success')

def _aggregate(payload,prepared,start,end):
    recs,entries=prepared
    observed=[]; pending=0; pending_count=0; refunds=0
    by_cat=defaultdict(int); by_count=defaultdict(int); by_shop={}; by_bank=defaultdict(int); installments=0
    for month,day,tx,cents,cat in recs:
        # Card installments belong to their billing month; not to a purchase
        # date which may have been repeated on several installments.
        if not (start<=month<=_start(end)) or day>end: continue
        if tx.get('status','POSTED')=='PENDING':
            pending+=max(0,cents);pending_count+=1;continue
        if tx.get('status','POSTED')!='POSTED': continue
        observed.append(cents)
        if cents<0:
            refunds-=cents
            continue
        if cents==0: continue
        by_cat[cat]+=cents;by_count[cat]+=1
        bank=tx['banco'];by_bank[bank]+=cents
        shop=merchant_key(tx['desc']) or tx['desc']
        row=by_shop.setdefault(shop,{'name':tx['desc'][:120],'amount':0,'count':0,'months':set()})
        row['amount']+=cents;row['count']+=1;row['months'].add(month)
        if tx.get('totalInstallments',0)>1: installments+=1
    gross=sum(by_cat.values())
    expenses=sum(observed) if observed else None
    by_kind={k:0 for k in KINDS}
    entry_count=0;manual_count=0
    overrides=payload.get('entryOverrides') or {}
    for d,entry,cents in entries:
        if start<=d<=end and cents>0:
            manual=overrides.get(str(entry.get('id')))
            k=manual if manual in KINDS else entry.get('kind','unknown')
            if manual in KINDS: manual_count+=1
            by_kind[k if k in KINDS else 'unknown']+=cents
            entry_count+=1
    entry_covered=_coverage(payload,start,end)
    # Sem observações, cobertura histórica ou confirmação de entrada, não inventamos um zero.
    received=sum(by_kind[k] for k in ('income','external','refund')) if entry_count or entry_covered else None
    income=by_kind['income'] if received is not None else None
    external=by_kind['external'] if received is not None else None
    # Analytical margin, not actual cash balance; transfers, deposits and refund
    # of provider accounts do not equal recurring income. Unknown late data stays unknown.
    margin=(income-expenses) if entry_covered and income is not None and expenses is not None else None
    savings=_pct(margin/income) if margin is not None and income>0 else None
    categories=[{'category':k,'label':NAMES[k],'amount':_real(v),'count':by_count[k],
                 'share':_pct(v/gross) if gross else None} for k,v in sorted(by_cat.items(),key=lambda kv:(-kv[1],kv[0]))]
    shops=sorted(by_shop.values(),key=lambda r:(-r['amount'],r['name']))[:6]
    merchants=[{'name':r['name'],'amount':_real(r['amount']),'count':r['count'],'months':len(r['months'])} for r in shops]
    return {
        'from':start.isoformat(),'to':end.isoformat(),'expense':_real(expenses),
        'grossExpense':_real(gross) if observed else None,'refunds':_real(refunds) if observed else None,
        'pending':_real(pending) if pending_count else None,'pendingCount':pending_count,
        'received':_real(received),'income':_real(income),'external':_real(external),
        'entryKinds':{k:_real(v) for k,v in by_kind.items()} if received is not None else None,
        'entryCount':entry_count,'entryManualCount':manual_count,'incomeCovered':entry_covered,'observedCount':len(observed),
        'entryState':'observed' if entry_covered else 'partial' if entry_count else 'unavailable',
        'margin':_real(margin), 'savingsRate':savings, 'positiveCount':sum(by_count.values()),
        'averageTicket':round(_real(gross)/sum(by_count.values()),2) if sum(by_count.values()) else None,
        'installmentCount':installments,'categories':categories,'merchants':merchants,
        'banks':[{'bank':k,'amount':_real(v)} for k,v in sorted(by_bank.items(),key=lambda kv:-kv[1])][:8],
    }

def _change(current,previous,key):
    a,b=current.get(key),previous.get(key)
    if a is None or b is None: return None
    if key in {'income','received','margin'} and not (current['incomeCovered'] and previous['incomeCovered']): return None
    return {'amount':round(a-b,2),'percent':_pct((a-b)/b) if b>0 else None}

def _timestamp_day(value):
    if not isinstance(value,str): return None
    try:
        d=datetime.fromisoformat(value.replace('Z','+00:00'))
        return d.astimezone(BR).date() if d.tzinfo else d.date()
    except ValueError: return _day(value)

def _fresh(sec,today,*,allow_partial=False):
    d=_timestamp_day(sec.get('lastSuccessAt'))
    return sec.get('state') in ({'ok','partial'} if allow_partial else {'ok'}) and d is not None and 0<=(today-d).days<=7

def _wealth(payload,today):
    items=payload.get('wealth',{}).get('items',[])
    accounts=[];invest=[];seen={'accounts':set(),'investments':set()}
    duplicate=False
    for item in items:
        for kind, dest in (('accounts',accounts),('investments',invest)):
            for r in item[kind]['rows']:
                if r['id'] in seen[kind]:
                    duplicate=True;continue
                seen[kind].add(r['id'])
                dest.append((r,item['name'],_fresh(item[kind],today,allow_partial=True)))
    completeA=bool(items) and not duplicate and all(_fresh(i['accounts'],today) for i in items) and all(_finite(r.get('balance')) and r.get('currency') for r,_,_ in accounts)
    completeI=bool(items) and not duplicate and all(_fresh(i['investments'],today) for i in items) and all(_finite(r.get('balance')) and r.get('currency') for r,_,_ in invest)
    by_cur={}
    for cur in sorted({r.get('currency') for r,_,_ in accounts+invest if r.get('currency')}):
        a=[(r,n,f) for r,n,f in accounts if r.get('currency')==cur and _finite(r.get('balance'))]
        i=[(r,n,f) for r,n,f in invest if r.get('currency')==cur and _finite(r.get('balance'))]
        p=[(r,n,f) for r,n,f in i if r['balance']>0]
        total=sum(money_cents(r['balance']) for r,_,_ in p)
        types=defaultdict(int);banks=defaultdict(int)
        for r,n,f in p:
            v=money_cents(r['balance']);types[r.get('type') or 'OTHER']+=v;banks[n]+=v
        rates={}
        for rate in ('lastMonthRate','lastTwelveMonthsRate','annualRate'):
            known=[(r,n,f) for r,n,f in p if f and _finite(r.get(rate))]
            weights=sum(money_cents(r['balance']) for r,_,_ in known)
            rates[rate]={'rate':round(sum(float(r[rate])*money_cents(r['balance']) for r,_,_ in known)/weights,3) if weights else None,
                         'coverage':_pct(weights/total) if total else None,'positions':len(known),'totalPositions':len(p)}
        perf=[r for r,_,f in i if f and _finite(r.get('profit')) and _finite(r.get('original')) and r['original']>0]
        original=sum(money_cents(r['original']) for r in perf);profit=sum(money_cents(r['profit']) for r in perf)
        # Official profit may be absent in Open Finance. The difference
        # between current net balance and reported original cost is a
        # position-level variation, not a time-weighted or realized return.
        position_rows=[(r,*position_performance(r)) for r,_,f in i if f]
        known_positions=[(r,value,source) for r,value,source in position_rows if
                         _finite(value) and _finite(r.get('original')) and r['original']>0]
        known_capital=sum(money_cents(r['original']) for r,_,_ in known_positions)
        known_variation=sum(money_cents(v) for _,v,_ in known_positions)
        # Report distributions separately, keeping NET and GROSS distinct.
        dist=[r['distributions'] for r,_,fresh in i if fresh and
              isinstance(r.get('distributions'),dict) and r['distributions'].get('state')=='ok' and
              (st:=_timestamp_day(r['distributions'].get('lastSuccessAt'))) and 0<=(today-st).days<=7]
        gross_dist=[money_cents(x['gross']) for x in dist if _finite(x.get('gross'))]
        net_dist=[money_cents(x['net']) for x in dist if _finite(x.get('net'))]
        reported=[money_cents(v) for _,v,source in position_rows if source=='reported' and _finite(v)]
        estimated=[money_cents(v) for _,v,source in position_rows if source=='estimated' and _finite(v)]
        by_cur[cur]={'cash':_real(sum(money_cents(r['balance']) for r,_,_ in a)) if a or completeA else None,
                     'invested':_real(sum(money_cents(r['balance']) for r,_,_ in i)) if i or completeI else None,
                     'cashFresh':completeA,'investmentsFresh':completeI,
                     'rates':rates,'sincePurchase':{'rate':_pct(profit/original) if original else None,
                                                    'profit':_real(profit) if perf else None,
                                                    'original':_real(original) if perf else None,
                                                    'positions':len(perf),'totalPositions':len(i)},
                     'positionPerformance':{'rate':_pct(known_variation/known_capital) if known_capital else None,
                                            'positions':len(known_positions),'totalPositions':len(i),
                                            'estimatedPositions':sum(source=='estimated' for _,_,source in known_positions),
                                            'original':_real(known_capital) if known_capital else None,
                                            'variation':_real(known_variation) if known_positions else None,
                                            'reportedProfit':_real(sum(reported)) if reported else None,
                                            'estimatedVariation':_real(sum(estimated)) if estimated else None},
                     'distributions':{'gross':_real(sum(gross_dist)) if gross_dist else None,
                                      'net':_real(sum(net_dist)) if net_dist else None,
                                      'observedPositions':len(dist),'totalPositions':len(i),
                                      'grossPositions':len(gross_dist),'netPositions':len(net_dist),
                                      'movements':sum(x.get('count',0) or 0 for x in dist)},
                     'types':[{'type':k,'amount':_real(v),'share':_pct(v/total)} for k,v in sorted(types.items(),key=lambda kv:-kv[1])] if total else [],
                     'institutions':[{'name':k,'amount':_real(v),'share':_pct(v/total)} for k,v in sorted(banks.items(),key=lambda kv:-kv[1])] if total else [],
                     'largestInstitutionShare':_pct(max(banks.values())/total) if total and banks else None}
    return {'updatedAt':payload.get('wealth',{}).get('updatedAt'),'currencies':by_cur,
            'completeAccounts':completeA,'completeInvestments':completeI}

def _score(payload,prepared,wealth,today):
    # Last three *completed* calendar months, not the current partial month.
    end=_start(today)-timedelta(days=1);start=_add(_start(today),-3)
    agg=_aggregate(payload,prepared,start,end)
    # Requiring observed activity in each month means a missing historical
    # period cannot be silently treated as a zero expense month.
    monthly=[_aggregate(payload,prepared,_add(start,n),_end(_add(start,n))) for n in range(3)]
    observed_months=[m for m in monthly if m['observedCount']>0 and _finite(m['expense'])]
    usable=agg['incomeCovered'] and len(observed_months)==3
    brl=wealth['currencies'].get('BRL',{})
    cards=payload.get('bills',[])
    known_bills=[b for b in cards if b.get('currency','BRL')=='BRL' and (d:=_day(b.get('dueDate'))) and start<=d<=today]
    def bill_fresh(b):
        d=_timestamp_day(b.get('updatedAt'))
        return b.get('state')=='ok' and _finite(b.get('open')) and d and 0<=(today-d).days<=7
    bills_ok=bool(known_bills) and all(bill_fresh(b) for b in known_bills) and payload.get('syncStatus',{}).get('state')=='success'
    overdue=sum(money_cents(b['open']) for b in known_bills if _day(b['dueDate'])<today and _finite(b.get('open'))) if bills_ok else None
    components=[]
    def add(key,label,weight,value,hint):
        components.append({'key':key,'label':label,'weight':weight,'points':round(weight*_clamp(value),1) if value is not None else None,'hint':hint})
    rate=agg['savingsRate']
    add('margin','Renda e despesas',40,(rate/20) if usable and rate is not None else None,
        'Margem registrada: 0 pontos se negativa/zero; teto com 20% da renda confirmada. Entradas de origem incerta não contam.')
    # Reserve does not depend on income classification. Use only completed
    # months with confirmed expenses. Missing months are never zeroes.
    expense_months=[m for m in observed_months if m['expense']>0]
    avg_expense=sum(m['expense'] for m in expense_months)/len(expense_months) if expense_months else None
    months=max(0,brl['cash'])/avg_expense if (avg_expense and brl.get('cashFresh')
        and _finite(brl.get('cash')) and payload.get('syncStatus',{}).get('state') in {'success','partial'}) else None
    add('cash','Reserva em caixa',35,months/6 if months is not None else None,
        f'Referência ilustrativa de seis meses de despesas médias observadas ({len(expense_months)} de 3 meses). Não exige renda classificada; se faltarem contas, a reserva pode estar superestimada. Considera caixa conhecido em reais, não liquidez total.')
    add('bills','Faturas vencidas',15,1 if overdue==0 else 0 if overdue is not None else None,
        '15 pontos sem valor vencido nas faturas conhecidas e recentes; zero se há valor em aberto vencido.')
    share=brl.get('largestInstitutionShare')
    add('diversification','Concentração institucional',10,(100-share)/50 if share is not None and brl.get('investmentsFresh') else None,
        'Referência ilustrativa: perde pontos a partir de 50% em uma instituição. Não mede risco dos ativos.')
    available=sum(v['weight'] for v in components if v['points'] is not None)
    # At least one core indicator (margin/reserve) is indispensable.
    # Partial observations show a range across the missing weights, not a
    # falsely precise complete score. We also expose the normalized estimate.
    earned=sum(v['points'] for v in components if v['points'] is not None)
    core=any(v['points'] is not None for v in components[:2])
    score=round(earned/available*100) if available>=35 and core and not payload.get('exemplo') else None
    provisional=(available<100 or len(expense_months)<3 or payload.get('syncStatus',{}).get('state')!='success')
    return {'score':score,'coveredWeight':available,'components':components,'from':start.isoformat(),'to':end.isoformat(),
            'cashMonths':round(months,1) if months is not None else None,'overdue':_real(overdue),
            'observedExpenseMonths':len(expense_months),
            'range':{'min':round(earned,1),'max':round(earned+100-available,1)} if score is not None else None,
            'status':'available' if score is not None and not provisional else 'provisional' if score is not None else 'insufficient'}

def _feedback(period,previous,wealth):
    items=[]
    cats=period['categories']
    if cats:
        c=cats[0]
        items.append({'title':'Principal destino do gasto','text':f'{c["label"]} responde por {c["share"]:.1f}% dos gastos brutos registrados no período. Confira se essa concentração está alinhada às suas prioridades.'.replace('.',',',1),'kind':'habit'})
    if period['installmentCount']:
        items.append({'title':'Compromissos parcelados','text':f'{period["installmentCount"]} lançamentos parcelados neste período. Revise o impacto das parcelas futuras antes de assumir novos compromissos.','kind':'habit'})
    for c in cats:
        if c['category']=='assinaturas':
            items.append({'title':'Revisar assinaturas e apps','text':'Verifique serviços sobrepostos ou pouco utilizados antes de cancelar. A frequência ou o valor não provam que uma assinatura seja desnecessária.','amount':c['amount'],'kind':'saving'})
        if c['category']=='tarifas':
            items.append({'title':'Conferir juros e tarifas','text':'Confira as cobranças com a instituição e avalie opções com menor custo, sem presumir que todos os encargos sejam evitáveis.','amount':c['amount'],'kind':'saving'})
    optional=[c for c in cats if c['category'] in {'delivery','alimentacao','compras','lazer'}]
    if optional:
        c=max(optional,key=lambda r:r['amount'])
        amount=round(c['amount']*.1,2)
        items.append({'title':'Simular uma pequena economia','text':f'Uma redução hipotética de 10% em {c["label"]} equivaleria a este valor no período. Ajuste a simulação à sua realidade, sem cortar despesas essenciais.','amount':amount,'kind':'saving'})
    change=_change(period,previous,'expense')
    if change and change['percent'] is not None and abs(change['percent'])>=10:
        items.append({'title':'Mudança no padrão de despesas','text':f'Os gastos registrados {"cresceram" if change["percent"]>0 else "diminuíram"} {abs(change["percent"]):.1f}% frente ao período de referência. Compare os dados disponíveis, pois a cobertura pode variar.'.replace('.',',',1),'kind':'habit'})
    for cur,w in wealth['currencies'].items():
        share=w['largestInstitutionShare']
        if share is not None and share>60:
            items.append({'title':'Avaliar concentração da carteira','text':f'Em {cur}, {share:.1f}% das posições com saldo positivo informado estão em uma única instituição. Conheça as exposições por emissor, tipo de ativo, liquidez e custos; a distribuição não substitui uma análise de risco.'.replace('.',',',1),'kind':'investment'})
        if w['types'] and len(w['types'])==1:
            items.append({'title':'Diversificação por classe','text':f'As posições conhecidas em {cur} estão em uma única classe. Explore os benefícios e riscos de classes diferentes de acordo com seu horizonte, tolerância a perdas, liquidez e objetivos. Não há orientação de compra ou venda.','kind':'investment'})
    if not any(x['kind']=='investment' for x in items):
        items.append({'title':'Revisão da estratégia','text':'Antes de tomar decisões de investimento, verifique prazo, liquidez, custos, risco e adequação ao seu perfil. A análise só conhece as instituições e moedas conectadas.','kind':'investment'})
    return items

def build_insights(payload,month=None,period='month',*,today=None):
    today=today or datetime.now(BR).date()
    if period not in PERIODS: raise ValueError('Período inválido')
    length=PERIODS[period]
    current_period_start=date(today.year,((today.month-1)//length)*length+1,1)
    selected=_month(month) if month is not None else _add(current_period_start,-1)
    if selected>_start(today): raise ValueError('Período futuro')
    start=date(selected.year,((selected.month-1)//length)*length+1,1)
    finish=_end(_add(start,length-1))
    end=min(finish,today)
    complete=finish<today
    previous_start=_add(start,-length);previous_finish=_end(_add(previous_start,length-1))
    previous_end=min(previous_finish,previous_start+(end-start)) if not complete else previous_finish
    prepared=_prepare(payload)
    current=_aggregate(payload,prepared,start,end)
    previous=_aggregate(payload,prepared,previous_start,previous_end)
    timeline_start=_add(start,-5) if period=='month' else start
    timeline=[]
    for n in range(6 if period=='month' else length):
        d=_add(timeline_start,n)
        if d>end: break
        m=_aggregate(payload,prepared,d,min(_end(d),end))
        timeline.append({'month':_month_key(d),**{k:m[k] for k in ('expense','income','received','observedCount','entryState','incomeCovered')}})
    wealth=_wealth(payload,today)
    return {'selectedMonth':_month_key(selected),'period':period,'complete':complete,'asOf':today.isoformat(),
            'current':current,'previous':previous,'changes':{k:_change(current,previous,k) for k in ('expense','income','received','margin')},
            'timeline':timeline,'wealth':wealth,'health':_score(payload,prepared,wealth,today),
            'feedback':_feedback(current,previous,wealth),'demo':bool(payload.get('exemplo')),
            'syncState':payload.get('syncStatus',{}).get('state'),'methodology':[
                'Cartão pelo mês de vencimento da fatura; conta pela data do lançamento. Não é extrato de fluxo de caixa bancário.',
                'Despesas líquidas = despesas POSTED menos estornos registrados. Pendências aparecem separadamente.',
                'Entradas confirmadas incluem renda, recebimentos externos e estornos. Transferências próprias, movimentações de investimento e créditos sem titularidade confirmada ficam separados; somente renda confirmada entra no cálculo de margem. Classificações explícitas do usuário têm prioridade para os respectivos lançamentos.',
                'Saldo analítico = renda confirmada menos despesas líquidas, quando há janela observada suficiente. Não corresponde ao saldo bancário.',
                'Rentabilidade média informada é ponderada pelo saldo atual das posições com taxa de desempenho explícita e consulta recente. A variação estimada compara saldo líquido e capital original, sem considerar fluxos intermediários. Rendimentos distribuídos são consultados separadamente e não somados à variação; taxas contratadas não contam.',
                'Score de 0 a 100 considera apenas dados em reais (BRL), é um indicador experimental e não uma pontuação oficial de crédito. Pontos conhecidos são normalizados a partir de 35% do peso, com pelo menos um indicador central (margem ou reserva). A faixa exibe o efeito possível dos critérios ausentes. Consulte cobertura e premissas.',
                'Dados podem estar parciais mesmo após uma sincronização bem-sucedida. Ausência de histórico não é valor zero.'
            ]}
