"""Persistência SQLite: valores em centavos, validação e transações atômicas."""
from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / 'data'
DB_PATH = DATA_DIR / 'painel.sqlite3'
# Limite defensivo: 10^14 centavos, representáveis exatamente em JS/SQLite.
MAX_CENTS = 100_000_000_000_000
CATEGORIES = {'mercado','compras','transporte','servicos','assinaturas','delivery',
              'saude','viagem','alimentacao','lazer','educacao','tarifas','pix','outros','terceiros'}
SYNC_STATES = {'success', 'partial', 'failed'}

SCHEMA = '''
CREATE TABLE IF NOT EXISTS accounts (
  bank TEXT PRIMARY KEY, name TEXT NOT NULL, due_date TEXT NOT NULL DEFAULT '',
  has_card INTEGER NOT NULL DEFAULT 0, source_item_ids TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS transactions (
  id TEXT PRIMARY KEY, bank TEXT NOT NULL, bill_month TEXT NOT NULL,
  date TEXT NOT NULL, description TEXT NOT NULL, amount REAL NOT NULL,
  amount_cents INTEGER, origin TEXT NOT NULL CHECK(origin IN ('cartao','conta')),
  type TEXT, category TEXT, status TEXT NOT NULL DEFAULT 'POSTED',
  provider_id TEXT, source_item_id TEXT, source_account_id TEXT, raw_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_transactions_month ON transactions(bill_month);
CREATE INDEX IF NOT EXISTS idx_transactions_bank ON transactions(bank);
CREATE TABLE IF NOT EXISTS category_rules (
  normalized_description TEXT PRIMARY KEY, category TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sync_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT NOT NULL,
  finished_at TEXT, status TEXT NOT NULL, message TEXT
);
'''

def money_cents(value, *, nonnegative=False):
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise ValueError('Valor monetário deve ser numérico')
    try:
        number = Decimal(str(value))
        if not number.is_finite() or abs(number) > Decimal(MAX_CENTS) / 100:
            raise ValueError('Valor monetário inválido ou fora do limite')
        if nonnegative and number < 0:
            raise ValueError('Meta deve ser não negativa')
        cents = int((number * 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
    except (InvalidOperation, OverflowError, TypeError) as exc:
        raise ValueError('Valor monetário inválido') from exc
    return cents

def connect(path: Path = DB_PATH):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=30)
    con.row_factory = sqlite3.Row
    try:
        con.execute('PRAGMA foreign_keys=ON')
        con.execute('PRAGMA trusted_schema=OFF')
        # DDL e migrações serializados; nada é exposto pela metade.
        con.executescript('BEGIN IMMEDIATE;\n' + SCHEMA)
        account_cols = {r['name'] for r in con.execute('PRAGMA table_info(accounts)')}
        if 'source_item_ids' not in account_cols:
            con.execute("ALTER TABLE accounts ADD COLUMN source_item_ids TEXT NOT NULL DEFAULT '[]'")
            if 'source_item_id' in account_cols:
                for r in con.execute('SELECT bank,source_item_id FROM accounts').fetchall():
                    if r['source_item_id']:
                        con.execute('UPDATE accounts SET source_item_ids=? WHERE bank=?',
                                    (json.dumps([r['source_item_id']]),r['bank']))
        tx_cols = {r['name'] for r in con.execute('PRAGMA table_info(transactions)')}
        for name, typ in [('source_item_id','TEXT'), ('source_account_id','TEXT'), ('amount_cents','INTEGER')]:
            if name not in tx_cols:
                con.execute(f'ALTER TABLE transactions ADD COLUMN {name} {typ}')
        for r in con.execute('SELECT id,amount FROM transactions WHERE amount_cents IS NULL').fetchall():
            c = money_cents(r['amount'])
            con.execute('UPDATE transactions SET amount_cents=?,amount=? WHERE id=?',(c,c/100,r['id']))
        if con.execute("SELECT 1 FROM transactions WHERE typeof(amount_cents)!='integer' OR abs(amount_cents)>? LIMIT 1",(MAX_CENTS,)).fetchone():
            raise ValueError('Banco contém valor em centavos inválido; restaure um backup válido.')
        con.commit()
        return con
    except Exception:
        con.rollback()
        con.close()
        raise

def _text(value, label, limit=180, *, allow_empty=False):
    if not isinstance(value, str):
        raise ValueError(f'{label} deve ser texto')
    if len(value) > limit or (not allow_empty and not value.strip()) or any(ord(c)<32 or ord(c)==127 or 0xD800<=ord(c)<=0xDFFF for c in value):
        raise ValueError(f'{label} inválido')
    return value

def _id(value, label):
    # IDs numéricos legados são aceitos, exceto booleanos.
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)
    return _text(value,label)

def _day(value,label, *, allow_empty=False):
    s = _text(value,label,10,allow_empty=allow_empty)
    if not s and allow_empty:
        return s
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',s):
        raise ValueError(f'{label} deve ser AAAA-MM-DD')
    try:
        date.fromisoformat(s)
    except ValueError as exc:
        raise ValueError(f'{label} inválida') from exc
    return s

def _month(value):
    s = _text(value,'fatura',7)
    if not re.fullmatch(r'\d{4}-\d{2}',s):
        raise ValueError('Fatura deve ser AAAA-MM')
    _day(s+'-01','fatura')
    return s

def _timestamp(value,label,*,allow_empty=False):
    s = _text(value,label,64,allow_empty=allow_empty)
    if not s and allow_empty:
        return s
    try:
        if 'T' not in s:
            raise ValueError()
        datetime.fromisoformat(s.replace('Z','+00:00'))
    except ValueError as exc:
        raise ValueError(f'{label} inválido') from exc
    return s

def _category(value):
    if not isinstance(value, str) or value not in CATEGORIES:
        raise ValueError('Categoria não reconhecida')
    return value

def merchant_key(description):
    """Equivale ao mkey do HTML; legado pode conter a chave original."""
    norm = ''.join(c for c in unicodedata.normalize('NFD',str(description).lower()) if not 0x300<=ord(c)<=0x36f)
    key = re.sub(r'parc\w*', ' ', norm, flags=re.ASCII)
    key = re.sub(r'\d+\s*/\s*\d+', ' ', key, flags=re.ASCII)
    key = re.sub(r'[^a-z ]', ' ', key)
    key = re.sub(r'\b(pg|pag|ebn|dl|ec|br|com|ltda|sa|me|da|de|do|das|dos|e)\b', ' ', key)
    return ' '.join(key.split()[:2]) or re.sub(r'\s+', '', norm)

def _valid_rules(rules):
    if not isinstance(rules, dict) or len(rules) > 5000:
        raise ValueError('Regras inválidas: esperado objeto com até 5000 entradas')
    clean = {}
    for key, value in rules.items():
        key = _text(key,'Descrição da regra').strip()
        if not merchant_key(key) or key.lower() in {'__proto__','constructor','prototype'} or merchant_key(key) in {'constructor','prototype'}:
            raise ValueError('Chave de regra inválida')
        clean[key] = _category(value)
    return clean

def _valid_status(status):
    if not isinstance(status,dict):
        raise ValueError('syncStatus deve ser objeto')
    state = status.get('state')
    if not isinstance(state,str) or state not in SYNC_STATES:
        raise ValueError('Estado de sincronização inválido')
    out = {'state':state,'updatedAt':_timestamp(status.get('updatedAt'),'syncStatus.updatedAt')}
    out['message'] = _text(status.get('message',''),'Mensagem de sincronização',2000,allow_empty=True)
    items = status.get('items',[])
    if not isinstance(items,list) or len(items)>1000:
        raise ValueError('Lista de conexões inválida')
    out['items'] = []
    seen = set()
    for item in items:
        if not isinstance(item,dict) or not isinstance(item.get('state'),str) or item['state'] not in SYNC_STATES:
            raise ValueError('Conexão de sincronização inválida')
        iid = _id(item.get('itemId'),'itemId')
        if iid in seen:
            raise ValueError('Conexão duplicada')
        seen.add(iid)
        row = {'itemId':iid,'name':_text(item.get('name'),'Nome do banco'),
               'state':item['state'],'updatedAt':_timestamp(item.get('updatedAt'),'item.updatedAt')}
        if item.get('message'):
            row['message'] = _text(item['message'],'Mensagem da conexão',500)
        if item.get('lastSuccessAt'):
            row['lastSuccessAt'] = _timestamp(item['lastSuccessAt'],'lastSuccessAt')
        out['items'].append(row)
    return out


ENTRY_KINDS = {'income','external','internal','investment','refund','unknown'}
BILL_STATES = {'ok','partial','stale'}

def _valid_entries(entries):
    if not isinstance(entries,list) or len(entries)>300000:
        raise ValueError('Lista de entradas inválida')
    result=[]; seen=set()
    for entry in entries:
        if not isinstance(entry,dict):
            raise ValueError('Entrada inválida')
        eid=_id(entry.get('id'),'ID da entrada')
        if eid in seen:
            raise ValueError('Entrada duplicada')
        seen.add(eid)
        kind=entry.get('kind')
        if not isinstance(kind,str) or kind not in ENTRY_KINDS or entry.get('status')!='POSTED' or entry.get('currency')!='BRL':
            raise ValueError('Tipo de entrada inválido')
        amount=money_cents(entry.get('amount'),nonnegative=True)
        if amount<=0:
            raise ValueError('Entrada deve ser positiva')
        result.append({'id':eid,'banco':_text(entry.get('banco'),'Banco'),
                       'date':_day(entry.get('date'),'Data da entrada'),'desc':_text(entry.get('desc'),'Descrição da entrada',500),
                       'amount':amount/100,'kind':kind,'currency':'BRL','status':'POSTED',
                       'sourceItemId':_id(entry.get('sourceItemId'),'sourceItemId'),
                       'sourceAccountId':_id(entry.get('sourceAccountId'),'sourceAccountId')})
        if 'method' in entry:
            method=entry['method']
            if not isinstance(method,str) or method not in {'pix','deposit','transfer','other'}:
                raise ValueError('Meio de entrada inválido')
            result[-1]['method']=method
    return result


def _valid_bills(bills):
    if not isinstance(bills,list) or len(bills)>30000:
        raise ValueError('Lista de faturas inválida')
    result=[]; seen=set()
    for bill in bills:
        if not isinstance(bill,dict):
            raise ValueError('Fatura inválida')
        bid=_id(bill.get('id'),'ID da fatura')
        if bid in seen:
            raise ValueError('Fatura duplicada')
        seen.add(bid)
        due=_day(bill.get('dueDate'),'Vencimento da fatura')
        month=_month(bill.get('month'))
        state=bill.get('state')
        if due[:7]!=month or not isinstance(state,str) or state not in BILL_STATES or bill.get('currency')!='BRL':
            raise ValueError('Dados oficiais de fatura inválidos')
        cents={k:None if bill.get(k) is None else money_cents(bill[k],nonnegative=k!='total')
               for k in ('total','paid','open')}
        expected = max(0,cents['total']-cents['paid']) if cents['total'] is not None and cents['paid'] is not None else None
        if cents['open']!=expected or (state=='ok' and expected is None):
            raise ValueError('Valor em aberto não conciliado')
        result.append({'id':bid,'banco':_text(bill.get('banco'),'Banco'),
                       'sourceItemId':_id(bill.get('sourceItemId'),'sourceItemId'),
                       'sourceAccountId':_id(bill.get('sourceAccountId'),'sourceAccountId'),
                       'dueDate':due,'month':month,'currency':'BRL','state':state,
                       'updatedAt':_timestamp(bill.get('updatedAt'),'Atualização da fatura'),
                       **{k:None if v is None else v/100 for k,v in cents.items()}})
    return result


def _valid_entries_coverage(data):
    if not isinstance(data,dict) or data.get('state') not in ('ok','partial'):
        raise ValueError('Cobertura de entradas inválida')
    start=None if data.get('from') is None else _day(data.get('from'),'Início observado')
    end=_day(data.get('to'),'Fim consultado')
    if (start and start>end) or (data['state']=='ok' and not start):
        raise ValueError('Período inválido')
    result={'state':data['state'],'from':start,'to':end,
            'updatedAt':_timestamp(data.get('updatedAt'),'Atualização de entradas')}
    if 'requestedFrom' in data:
        requested=_day(data['requestedFrom'],'Início solicitado')
        if requested>end:
            raise ValueError('Janela consultada inválida')
        result['requestedFrom']=requested
    return result

def validate_payload(payload: dict[str, Any]):
    """Valida e devolve cópia saneada, preservando somente o contrato público."""
    if not isinstance(payload,dict) or not isinstance(payload.get('txs'),list):
        raise ValueError('JSON inválido: esperado objeto com lista txs')
    accounts = payload.get('contas',[])
    if not isinstance(accounts,list) or len(accounts)>5000 or len(payload['txs'])>300000:
        raise ValueError('Contas ou lançamentos fora dos limites')
    out = {'txs':[], 'contas':[]}
    account_ids = set()
    for a in accounts:
        if not isinstance(a,dict):
            raise ValueError('Conta deve ser objeto')
        bank = _text(a.get('banco'),'Banco')
        if bank in account_ids:
            raise ValueError('Banco duplicado')
        account_ids.add(bank)
        card = a.get('cartao',False)
        if not isinstance(card,bool):
            raise ValueError('cartao deve ser booleano')
        source = a.get('sourceItemIds',[])
        if not isinstance(source,list) or len(source)>1000:
            raise ValueError('sourceItemIds deve ser lista')
        out['contas'].append({'banco':bank,'nome':_text(a.get('nome',bank),'Nome do banco'),
                              'vencimento':_day(a.get('vencimento',''),'Vencimento',allow_empty=True),
                              'cartao':card,'sourceItemIds':list(dict.fromkeys(_id(s,'sourceItemId') for s in source))})
    ids = set()
    for t in payload['txs']:
        if not isinstance(t,dict):
            raise ValueError('Lançamento deve ser objeto')
        required=('id','banco','fatura','date','desc','amount','origem')
        missing=[k for k in required if k not in t]
        if missing:
            raise ValueError('Lançamento sem campos obrigatórios: '+', '.join(missing))
        tid = _id(t['id'],'ID do lançamento')
        if tid in ids:
            raise ValueError('ID de lançamento duplicado')
        ids.add(tid)
        if t['origem'] not in ('cartao','conta'):
            raise ValueError('origem deve ser cartao ou conta')
        status = _text(t.get('status','POSTED'),'Status',32)
        if status not in {'POSTED','PENDING'}:
            raise ValueError('Status de despesa deve ser POSTED ou PENDING')
        row = {'id':tid,'banco':_text(t['banco'],'Banco'),'fatura':_month(t['fatura']),
               'date':_day(t['date'],'Data do lançamento'),'desc':_text(t['desc'],'Descrição',500),
               'amount':money_cents(t['amount'])/100,'origem':t['origem'],'status':status}
        if t.get('tipo') is not None:
            row['tipo'] = _text(t['tipo'],'Tipo de lançamento',60)
        if t.get('cat') is not None:
            row['cat'] = _category(t['cat'])
        for k in ('providerId','sourceItemId','sourceAccountId'):
            if t.get(k) is not None:
                row[k] = _id(t[k],k)
        # Flags financeiras/documentais explícitas; não guardamos resposta bruta do provedor.
        for k in ('estimatedBill','estimatedBillMonth'):
            if k in t:
                if not isinstance(t[k],bool): raise ValueError(f'{k} deve ser booleano')
                row[k] = t[k]
        for k in ('installmentNumber','totalInstallments'):
            if k in t:
                if isinstance(t[k],bool) or not isinstance(t[k],int) or not 1<=t[k]<=1000:
                    raise ValueError(f'{k} inválido')
                row[k] = t[k]
        out['txs'].append(row)
    if 'regras' in payload:
        out['regras'] = _valid_rules(payload['regras'])
    if 'atualizado' in payload:
        out['atualizado'] = _timestamp(payload['atualizado'],'Atualizado',allow_empty=True)
    if 'aviso' in payload:
        out['aviso'] = _text(payload['aviso'],'Aviso',4000,allow_empty=True)
    if 'exemplo' in payload:
        if not isinstance(payload['exemplo'],bool):
            raise ValueError('exemplo deve ser booleano')
        out['exemplo'] = payload['exemplo']
    if 'meta' in payload:
        out['meta'] = money_cents(payload['meta'],nonnegative=True)/100
    if 'syncStatus' in payload:
        out['syncStatus'] = _valid_status(payload['syncStatus'])
    if 'wealth' in payload:
        from wealth import validate_wealth
        out['wealth'] = validate_wealth(payload['wealth'])
    if 'entries' in payload:
        out['entries'] = _valid_entries(payload['entries'])
    if 'bills' in payload:
        out['bills'] = _valid_bills(payload['bills'])
    if 'entriesCoverage' in payload:
        out['entriesCoverage'] = _valid_entries_coverage(payload['entriesCoverage'])
    if 'crypto' in payload:
        from crypto_watch import validate_settings
        out['crypto'] = validate_settings(payload['crypto'])
    if 'categoryOverrides' in payload:
        overrides=payload['categoryOverrides']
        if not isinstance(overrides,dict) or len(overrides)>30000: raise ValueError('Categorias individuais inválidas')
        out['categoryOverrides']={_id(k,'ID de compra'):_category(v) for k,v in overrides.items()}
    if 'entryOverrides' in payload:
        overrides=payload['entryOverrides']
        if not isinstance(overrides,dict) or len(overrides)>30000: raise ValueError('Classificações de entradas inválidas')
        if any(not isinstance(v,str) or v not in ENTRY_KINDS for v in overrides.values()): raise ValueError('Classificação de entrada inválida')
        out['entryOverrides']={_id(k,'ID da entrada'):v for k,v in overrides.items()}
    if 'readAlerts' in payload:
        alerts=payload['readAlerts']
        if not isinstance(alerts,list) or len(alerts)>4000 or any(not isinstance(k,str) or not re.fullmatch(r'[0-9]{4}-[0-9]{2}:[a-f0-9]{16}',k) for k in alerts):
            raise ValueError('Avisos lidos inválidos')
        out['readAlerts']=list(dict.fromkeys(alerts))
    if 'pushPrivate' in payload:
        from push_center import validate as validate_push
        out['pushPrivate']=validate_push(payload['pushPrivate'])
    if 'alertCenter' in payload:
        from alert_center import validate
        out['alertCenter']=validate(payload['alertCenter'])
    if 'autoSyncAt' in payload:
        out['autoSyncAt']=_timestamp(payload['autoSyncAt'],'Última tentativa automática')
    if 'providerCheckedAt' in payload:
        out['providerCheckedAt']=_timestamp(payload['providerCheckedAt'],'Última consulta ao provedor')
    if 'bankWebhookEvents' in payload:
        ids=payload['bankWebhookEvents']
        if not isinstance(ids,list) or len(ids)>64 or any(not isinstance(i,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',i) for i in ids):
            raise ValueError('Eventos bancários inválidos')
        out['bankWebhookEvents']=list(dict.fromkeys(ids))
    return out

def _setting(con,key,value):
    con.execute('INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(key,str(value)))

def _write_payload(con, payload, *, preserve_rules=False):
    con.execute('DELETE FROM transactions')
    con.execute('DELETE FROM accounts')
    for a in payload['contas']:
        con.execute('INSERT INTO accounts(bank,name,due_date,has_card,source_item_ids) VALUES(?,?,?,?,?)',
                    (a['banco'],a['nome'],a['vencimento'],int(a['cartao']),json.dumps(a['sourceItemIds'])))
    for t in payload['txs']:
        cents = money_cents(t['amount'])
        con.execute("""INSERT INTO transactions
            (id,bank,bill_month,date,description,amount,amount_cents,origin,type,category,status,
             provider_id,source_item_id,source_account_id,raw_json) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (t['id'],t['banco'],t['fatura'],t['date'],t['desc'],cents/100,cents,t['origem'],
             t.get('tipo'),t.get('cat'),t.get('status','POSTED'),t.get('providerId'),
             t.get('sourceItemId'),t.get('sourceAccountId'),json.dumps(t,ensure_ascii=False,allow_nan=False)))
    if 'regras' in payload and not preserve_rules:
        # Importação preserva regras locais não presentes; sincronização nunca as regrava.
        for k,v in payload['regras'].items():
            con.execute('INSERT INTO category_rules(normalized_description,category) VALUES(?,?) ON CONFLICT(normalized_description) DO UPDATE SET category=excluded.category',(k,v))
    if 'wealth' in payload:
        _setting(con,'wealth',json.dumps(payload['wealth'],ensure_ascii=False,allow_nan=False))
    elif not preserve_rules:
        con.execute("DELETE FROM settings WHERE key='wealth'")
    for section in ('entries','bills','entriesCoverage','crypto','categoryOverrides','entryOverrides','readAlerts','autoSyncAt','providerCheckedAt','bankWebhookEvents','alertCenter','pushPrivate'):
        if section in payload:
            _setting(con,section,json.dumps(payload[section],ensure_ascii=False,allow_nan=False))
        elif not preserve_rules:
            con.execute('DELETE FROM settings WHERE key=?',(section,))
    _setting(con,'updated_at',payload.get('atualizado',''))
    _setting(con,'warning',payload.get('aviso',''))
    _setting(con,'demo',json.dumps(payload.get('exemplo',False)))
    if 'meta' in payload:
        _setting(con,'budget_cents',money_cents(payload['meta'],nonnegative=True))
    if 'syncStatus' in payload:
        _setting(con,'sync_status',json.dumps(payload['syncStatus'],ensure_ascii=False))
    elif not preserve_rules:
        con.execute("DELETE FROM settings WHERE key IN ('sync_status','last_sync')")

def import_payload(payload: dict[str, Any], path: Path = DB_PATH):
    clean = validate_payload(payload)
    con = connect(path)
    try:
        with con:
            con.execute('BEGIN IMMEDIATE')
            _write_payload(con,clean)
    finally: con.close()

def _export_payload(con):
    accounts=[dict(banco=r['bank'],nome=r['name'],vencimento=r['due_date'],cartao=bool(r['has_card']),sourceItemIds=json.loads(r['source_item_ids'] or '[]')) for r in con.execute('SELECT * FROM accounts ORDER BY name')]
    txs=[]
    for r in con.execute('SELECT * FROM transactions ORDER BY date,id'):
        t={'id':r['id'],'banco':r['bank'],'fatura':r['bill_month'],'date':r['date'],'desc':r['description'],'amount':r['amount_cents']/100,'origem':r['origin'],'status':r['status']}
        for key,col in [('tipo','type'),('cat','category'),('providerId','provider_id'),('sourceItemId','source_item_id'),('sourceAccountId','source_account_id')]:
            if r[col]:
                t[key]=r[col]
        try:
            extra = json.loads(r['raw_json'] or '{}')
        except (ValueError,TypeError):
            extra = {}
        if isinstance(extra,dict):
            for k in ('estimatedBill','estimatedBillMonth','installmentNumber','totalInstallments'):
                if k in extra:
                    t[k]=extra[k]
        txs.append(t)
    rules={r['normalized_description']:r['category'] for r in con.execute('SELECT * FROM category_rules')}
    settings={r['key']:r['value'] for r in con.execute('SELECT * FROM settings')}
    out={'atualizado':settings.get('updated_at',''),'contas':accounts,'regras':rules,'txs':txs}
    if settings.get('demo','false')=='true': out['exemplo']=True
    if settings.get('warning'): out['aviso']=settings['warning']
    if 'budget_cents' in settings: out['meta']=int(settings['budget_cents'])/100
    elif 'meta' in settings: out['meta']=money_cents(Decimal(settings['meta']),nonnegative=True)/100
    if 'sync_status' in settings: out['syncStatus']=json.loads(settings['sync_status'])
    if 'wealth' in settings: out['wealth']=json.loads(settings['wealth'])
    for section in ('entries','bills','entriesCoverage','crypto','categoryOverrides','entryOverrides','readAlerts','autoSyncAt','providerCheckedAt','bankWebhookEvents','alertCenter','pushPrivate'):
        if section in settings: out[section]=json.loads(settings[section])
    return out

def export_payload(path: Path = DB_PATH):
    con = connect(path)
    try:
        with con:
            con.execute('BEGIN')
            return _export_payload(con)
    finally: con.close()

def atomic_update_payload(transform, path: Path = DB_PATH, *, backup_fn=None,
                          preserve_rules=False, sync_run=None):
    """Aplica uma transformação sobre o snapshot MAIS RECENTE, sob lock.

    A consulta remota ocorre fora desta função. Backups usam outra conexão de
    leitura sob lock de escrita reservado; nenhuma edição pode intercalar.
    """
    path = Path(path)
    existed = path.exists()
    con = connect(path)
    try:
        with con:
            con.execute('BEGIN IMMEDIATE')
            previous = _export_payload(con)
            clean = validate_payload(transform(previous))
            backup = backup_fn(path) if existed and backup_fn else None
            _write_payload(con,clean,preserve_rules=preserve_rules)
            if sync_run:
                started, finished, state, message = sync_run
                con.execute('INSERT INTO sync_runs(started_at,finished_at,status,message) VALUES(?,?,?,?)',
                            (started,finished,state,message))
                _setting(con,'last_sync',state)
        return clean,backup
    finally: con.close()

def record_sync_failure(status, started_at, path: Path = DB_PATH):
    """Registra tentativa sem tocar em dados, meta, modo demo ou data anterior."""
    clean = _valid_status(status)
    con = connect(path)
    try:
        with con:
            con.execute('BEGIN IMMEDIATE')
            # Caso uma tentativa concorrente termine, preserve seu lastSuccessAt.
            previous = _export_payload(con).get('syncStatus',{}).get('items',[])
            last = {i['itemId']:i.get('lastSuccessAt') for i in previous}
            for row in clean['items']:
                if last.get(row['itemId']):
                    row['lastSuccessAt'] = last[row['itemId']]
            seen = {r['itemId'] for r in clean['items']}
            clean['items'].extend(i for i in previous if i['itemId'] not in seen)
            _setting(con,'sync_status',json.dumps(clean,ensure_ascii=False))
            _setting(con,'last_sync','failed')
            con.execute('INSERT INTO sync_runs(started_at,finished_at,status,message) VALUES(?,?,?,?)',
                        (started_at,clean['updatedAt'],'failed',clean['message']))
    finally: con.close()

def _apply_categories(con, changes):
    """Atualiza regras e lançamentos em um único scan, mesmo na migração em lote."""
    if not changes:
        return
    for r in con.execute('SELECT normalized_description FROM category_rules').fetchall():
        key=merchant_key(r[0])
        if key in changes and r[0]!=key:
            con.execute('DELETE FROM category_rules WHERE normalized_description=?',(r[0],))
    con.executemany('INSERT INTO category_rules(normalized_description,category) VALUES(?,?) ON CONFLICT(normalized_description) DO UPDATE SET category=excluded.category',changes.items())
    updates=[]
    for r in con.execute('SELECT id,description FROM transactions'):
        key=merchant_key(r['description'])
        if key in changes:
            updates.append((changes[key],r['id']))
    con.executemany('UPDATE transactions SET category=? WHERE id=?', updates)

def set_category_key(key: str, category: str, path: Path = DB_PATH):
    _text(key,'Chave da categoria')
    _valid_rules({key:category})
    key=merchant_key(key)
    con=connect(path)
    try:
        with con:
            con.execute('BEGIN IMMEDIATE')
            _apply_categories(con,{key:category})
    finally: con.close()

def set_category(description: str, category: str, path: Path = DB_PATH):
    _text(description,'Descrição',500)
    set_category_key(merchant_key(description),category,path)

def merge_category_rules(rules: dict[str,str], path: Path = DB_PATH, *, overwrite=False):
    clean=_valid_rules(rules)
    con=connect(path)
    try:
        with con:
            con.execute('BEGIN IMMEDIATE')
            existing={merchant_key(r[0]) for r in con.execute('SELECT normalized_description FROM category_rules')}
            changes={}
            for k,v in clean.items():
                key=merchant_key(k)
                if key not in existing or overwrite:
                    changes[key]=v
                    existing.add(key)
            _apply_categories(con,changes)
    finally: con.close()

def replace_category_rules(rules: dict[str,str], path: Path = DB_PATH):
    """Operação administrativa legada; API interativa usa merge ou chave única."""
    clean=_valid_rules(rules)
    con=connect(path)
    try:
        with con:
            con.execute('BEGIN IMMEDIATE')
            con.execute('DELETE FROM category_rules')
            con.executemany('INSERT INTO category_rules(normalized_description,category) VALUES(?,?)',clean.items())
    finally: con.close()

def set_budget(meta, path: Path = DB_PATH):
    cents=money_cents(meta,nonnegative=True)
    con=connect(path)
    try:
        with con:
            con.execute('BEGIN IMMEDIATE')
            _setting(con,'budget_cents',cents)
    finally: con.close()
    return cents/100
