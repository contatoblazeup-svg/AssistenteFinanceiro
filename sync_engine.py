"""Conversão conservadora das respostas Pluggy para o painel de despesas.

Nunca adivinha valores nem elimina despesas comuns só por conterem a palavra
"pagamento". Identificadores transitórios de supressão permitem ao sincronizador
mesclar sem eliminar registros que não foram efetivamente reconhecidos.
"""
from __future__ import annotations

import calendar
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import re
import unicodedata

BR = timezone(timedelta(hours=-3))
# Mesmo limite de representação em centavos adotado pelo armazenamento.
MAX_CENTS = 100_000_000_000_000
BAD_ITEM_STATES = {'LOGIN_ERROR', 'WAITING_USER_INPUT', 'OUTDATED', 'UPDATING', 'ERROR'}
_PAYMENT_OPS = {
    'PAGAMENTO_FATURA', 'PAGAMENTO_DE_FATURA', 'CREDIT_CARD_PAYMENT',
    'CARD_PAYMENT', 'CREDIT_CARD_BILL_PAYMENT', 'BILL_PAYMENT_CREDIT_CARD',
}
_TRANSFER_OPS = {'PIX', 'TED', 'DOC', 'TRANSFER', 'TRANSFERENCIA', 'BANK_TRANSFER',
                 'INTERNAL_TRANSFER', 'TRANSFERENCIA_INTERNA', 'TRANSFERENCIA_MESMA_TITULARIDADE',
                 'SAME_OWNER_TRANSFER'}
_INVESTMENT_OPS = {'INVESTMENT', 'INVESTMENT_APPLICATION', 'INVESTMENT_REDEMPTION',
                   'APLICACAO', 'RESGATE', 'APLICACAO_INVESTIMENTO', 'RESGATE_INVESTIMENTO'}
_TARIFF_OPS = {'FEE', 'TARIFF', 'TARIFA', 'BANK_FEE', 'INTEREST', 'JUROS',
               'CHARGE', 'ENCARGO', 'IOF'}
_PAYMENT_RE = re.compile(r'\b(?:PAGAMENTO|PAGTO|PGTO|PAG)\s*(?:DE\s+|DA\s+|DO\s+)?'
                         r'(?:FATURA|CARTAO(?:\s+DE\s+CREDITO)?)\b|\bCREDITO DE PAGAMENTO\b')
_TRANSFER_RE = re.compile(r'\b(?:PIX|TED|DOC|TRANSFERENCIA|TRANSFER)\b')
_INSTALLMENT_RE = re.compile(r'\s+\d{1,2}/\d{1,2}\s*$')


def _dict(value):
    return value if isinstance(value, dict) else {}


def _date(value, *, preserve_midnight=False):
    if not value:
        return None
    try:
        s = str(value)
        if re.fullmatch(r'\d{4}-\d{2}-\d{2}', s):
            return date.fromisoformat(s)
        if not re.match(r'^\d{4}-\d{2}-\d{2}[T ]', s):
            return None
        dt = datetime.fromisoformat(s.replace('Z', '+00:00'))
        if preserve_midnight and dt.hour == dt.minute == dt.second == dt.microsecond == 0:
            return dt.date()
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(BR).date()
    except (ValueError, TypeError, OverflowError):
        return None


def _tx_date(tx):
    return _date(tx.get('date')) or _date(tx.get('transactionDateTime'))


def _month(d: date) -> str:
    return f'{d.year:04d}-{d.month:02d}'


def _cents(value):
    try:
        n = Decimal(str(value))
        if not n.is_finite():
            return None
        # Evita também valores enormes que não podem ser tratados com segurança
        # por SQLite/JSON/JavaScript. A representação de saída continua em reais.
        if abs(n) > Decimal(MAX_CENTS) / 100:
            return None
        cents = int((n * 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
        return cents
    except (InvalidOperation, ValueError, TypeError, OverflowError):
        return None


def _money(v):
    cents = _cents(v)
    return cents / 100 if cents is not None else None


def _norm(s):
    return ' '.join(unicodedata.normalize('NFKD', str(s or '')).encode('ascii', 'ignore').decode().upper().split())


def _code(s):
    return re.sub(r'[^A-Z0-9]+', '_', _norm(s)).strip('_')


def _description(tx):
    return str(tx.get('description') or tx.get('descriptionRaw') or 'Lançamento sem descrição')


def _plain_text(value, limit=180):
    return ' '.join(re.sub(r'[\x00-\x1f\x7f]', ' ', str(value)).split())[:limit]


def _valid_id(value):
    return (isinstance(value, (str, int)) and not isinstance(value, bool) and
            bool(str(value).strip()) and len(str(value)) <= 180 and
            not re.search(r'[\x00-\x1f\x7f]', str(value)))


def _safe_desc(desc):
    # CPF/CNPJ/cartões reconhecíveis não precisam aparecer na interface.
    # Não grava dados de pagamento/payer/receiver ou o objeto bruto.
    desc = re.sub(r'\b\d{3}\.\d{3}\.\d{3}-\d{2}\b', '[documento oculto]', str(desc))
    desc = re.sub(r'\b\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}\b', '[documento oculto]', desc)
    desc = re.sub(r'(?<!\d)(?:\d[ -]?){10,18}\d(?!\d)', '[número oculto]', desc)
    return _plain_text(desc) or 'Lançamento sem descrição'


def _is_payment(desc):
    s = _norm(desc)
    return 'PARCELAMENTO' not in s and bool(_PAYMENT_RE.search(s))


def _payment_candidate(tx, *, card=False, cents=None):
    s = _norm(_description(tx))
    if 'PARCELAMENTO' in s or re.search(r'\b(?:ESTORNO|DEVOLUCAO|REEMBOLSO)\b', s):
        return False
    op_explicit = _code(tx.get('operationType')) in _PAYMENT_OPS
    # Faturas de energia, internet, etc. são boletos legítimos, mesmo se
    # coincidem por acaso com um valor de cartão.
    utility = bool(re.search(r'\bFATURA\s+(?:(?:DE|DA|DO)\s+)?(?:ENERGIA|AGUA|INTERNET|TELEFONE|GAS|CELULAR|ESCOLA|SERVICO)\b', s))
    explicit = op_explicit or (_is_payment(s) and not utility)
    if card:
        # Somente créditos do cartão (negativos na convenção Pluggy usada pelo
        # projeto) são pagamento; compras positivas permanecem despesas.
        return cents is not None and cents < 0 and (
            explicit or bool(re.fullmatch(r'PAGAMENTO(?: RECEBIDO| EFETUADO)?|PAGTO|PGTO', s))
        )
    return explicit


def _document(value):
    if isinstance(value, dict):
        value = value.get('value') or value.get('number') or value.get('documentNumber') or value.get('taxNumber')
    if not isinstance(value, (str, int)) or isinstance(value, bool):
        return None
    digits = re.sub(r'\D', '', str(value or ''))
    # Nunca aceite identificadores vazios ou fragmentos triviais como identidade.
    return digits if len(digits) >= 6 and len(set(digits)) > 1 else None


def _party_document(party):
    party = _dict(party)
    return _document(party.get('documentNumber') or party.get('taxNumber') or party.get('document'))


def _documents(tx):
    pd = _dict(tx.get('paymentData'))
    return _party_document(pd.get('payer')), _party_document(pd.get('receiver'))


def is_credit_card(account):
    # A Pluggy diferencia CREDIT_CARD de empréstimos no subtipo. Em
    # conectores antigos sem subtype, preserve a compatibilidade de CREDIT.
    return _code(account.get('type')) == 'CREDIT' and _code(account.get('subtype')) in ('', 'CREDIT_CARD')


def _card_cents(tx, cents):
    # A API atual documenta o tipo do ponto de vista do cliente; versões
    # anteriores retornavam o sinal invertido para cartões. A direção tem
    # precedência quando vem explícita; o painel usa despesa positiva.
    direction = _code(tx.get('type'))
    return abs(cents) if direction == 'DEBIT' else -abs(cents) if direction == 'CREDIT' else cents


def _entry_method(tx):
    op, method = _code(tx.get('operationType')), _code(_dict(tx.get('paymentData')).get('paymentMethod'))
    desc = _norm(_description(tx) + ' ' + str(tx.get('descriptionRaw') or ''))
    if 'PIX' in (op, method) or re.search(r'\bPIX\b', desc):
        return 'pix'
    if op in {'DEPOSIT','DEPOSITO','DEPOSITO_EM_DINHEIRO','DEPOSITO_EM_CHEQUE','CASH_DEPOSIT','CHECK_DEPOSIT'} or method in {'DEPOSIT','DEPOSITO','CASH_DEPOSIT','CHECK_DEPOSIT'} or re.search(r'\b(?:DEPOSITO|DEPOSIT)\b', desc):
        return 'deposit'
    if _is_transfer(tx):
        return 'transfer'
    return 'other'


def _transfer_identity(tx, account):
    # Compare CPF/CNPJ completos (não mascarados) e, como evidência
    # conservadora de titularidade, igualdade exata do nome completo
    # informado pelo provedor, nunca substring/fuzzy. Não persista nenhum.
    pdoc, rdoc = _documents(tx)
    pdoc = pdoc if pdoc and len(pdoc) in (11,14) else None
    rdoc = rdoc if rdoc and len(rdoc) in (11,14) else None
    owner_doc = _document(account.get('taxNumber'))
    owner_doc = owner_doc if owner_doc and len(owner_doc) in (11,14) else None
    owner_name = _norm(account.get('owner'))
    payment = _dict(tx.get('paymentData'))
    payer_name = _norm(_dict(payment.get('payer')).get('name'))
    receiver_name = _norm(_dict(payment.get('receiver')).get('name'))
    direction = _code(tx.get('type'))
    source_party = pdoc if direction == 'CREDIT' else rdoc
    account_party = rdoc if direction == 'CREDIT' else pdoc
    source_name = payer_name if direction == 'CREDIT' else receiver_name
    if owner_doc and account_party and owner_doc != account_party:
        return None # dados de contraparte não correspondem à conta
    if pdoc and pdoc == rdoc:
        return 'internal'
    if owner_doc and source_party:
        return 'internal' if owner_doc == source_party else 'external'
    if pdoc and rdoc and pdoc != rdoc:
        return 'external'
    op = _code(tx.get('operationType'))
    if op in {'TRANSFERENCIA_MESMA_TITULARIDADE','SAME_OWNER_TRANSFER'} or re.search(r'\bMESMA TITULARIDADE\b', _norm(_description(tx))):
        return 'internal'
    if source_name and len(source_name.split()) >= 2 and (
           source_name == owner_name or (payer_name and payer_name == receiver_name)):
        return 'internal'
    return None


def _investment(tx):
    op = _code(tx.get('operationType'))
    s = _norm(_description(tx))
    return op in _INVESTMENT_OPS or bool(
        re.fullmatch(r'(?:APLICACAO|RESGATE)', s) or
        re.match(r'^(?:APLICACAO(?: FINANCEIRA| AUTOMATICA| EM CDB| CDB| RDB| FUNDO| INVESTIMENTO)|APLIC AUTOMATICA|RESGATE(?: DE)?(?: INVESTIMENTO| CDB| RDB| FUNDO| APLICACAO| FINANCEIRO))(?:\b|$)', s)
    )


def _is_investment_or_transfer(tx):
    # Compatibilidade para consumidores anteriores: só evidência direta.
    pdoc, rdoc = _documents(tx)
    return _investment(tx) or bool(pdoc and pdoc == rdoc)


def _is_transfer(tx):
    pd = _dict(tx.get('paymentData'))
    return (_code(tx.get('operationType')) in _TRANSFER_OPS or
            _code(pd.get('paymentMethod')) in _TRANSFER_OPS or
            bool(_TRANSFER_RE.search(_norm(_description(tx)))))


def _transfer_refs(tx):
    pd = _dict(tx.get('paymentData'))
    # Se os dois lados trazem uma referência de pagamento diferente, não
    # conciliamos apesar de data e valor próximos.
    return {str(v) for k in ('endToEndId', 'paymentId', 'transactionId')
            if (v := pd.get(k)) and not isinstance(v, (dict, list))}


def _bank_slug(name, item_id):
    s = re.sub(r'[^a-z0-9]+', '', _norm(name).lower())[:24]
    return s or ('banco' + re.sub(r'\W', '', str(item_id))[:8])


def _add_months(d, count):
    idx = d.year * 12 + d.month - 1 + count
    y, m0 = divmod(idx, 12)
    return date(y, m0 + 1, min(d.day, calendar.monthrange(y, m0 + 1)[1]))


def _month_offset(a, b):
    return (a.year - b.year) * 12 + a.month - b.month


def _installments(tx):
    meta = _dict(tx.get('creditCardMetadata'))
    try:
        n, total = meta.get('installmentNumber'), meta.get('totalInstallments')
        n, total = (int(n), int(total))
        # Não aceite bool, float fracionário nem número fora do contrato visual.
        if (Decimal(str(meta.get('installmentNumber'))) != n or
                Decimal(str(meta.get('totalInstallments'))) != total):
            return None, None
        if n < 1 or total < n or total > 48:
            return None, None
        return n, total
    except (ValueError, InvalidOperation, TypeError, OverflowError):
        return None, None


def _bill_id(tx):
    return str(_dict(tx.get('creditCardMetadata')).get('billId') or tx.get('billId') or '')


def _bill_indexes(raw_bills, txs):
    """Datas oficiais e eventual estimativa de fechamento de fatura histórica.

    Última compra à vista vinculada é uma evidência de limite inferior, não a
    confirmação do fechamento. Só a utilizamos próximo ao vencimento.
    """
    due_by_id = {}
    closing_by_id = {}
    last_purchase = {}
    for bill in raw_bills:
        if not isinstance(bill, dict) or bill.get('id') is None:
            continue
        due = _date(bill.get('dueDate'), preserve_midnight=True)
        if not due:
            continue
        key = str(bill['id'])
        due_by_id[key] = due
        close = _date(bill.get('billClosingDate') or bill.get('closeDate') or bill.get('closingDate') or
                      bill.get('balanceCloseDate'),
                      preserve_midnight=True)
        if close and 0 <= (due - close).days <= 40:
            closing_by_id[key] = close
    for tx in txs:
        if not isinstance(tx, dict):
            continue
        key = _bill_id(tx)
        if key not in due_by_id:
            continue
        n, total = _installments(tx)
        meta = _dict(tx.get('creditCardMetadata'))
        dt = _tx_date(tx)
        cents = _cents(tx.get('amount'))
        if cents is not None:
            cents = _card_cents(tx, cents)
        # Uma compra à vista, confirmada e positiva, pode ajudar a estimar
        # fechamento quando ocorreu razoavelmente perto do vencimento.
        if (dt and cents is not None and cents > 0 and not (total and total > 1)
                and _code(meta.get('paymentType')) != 'A_PRAZO'
                and _code(tx.get('status') or 'POSTED') == 'POSTED'
                and not _payment_candidate(tx, card=True, cents=cents)
                and 1 <= (due_by_id[key] - dt).days <= 18):
            last_purchase[key] = max(last_purchase.get(key, dt), dt)
    return due_by_id, closing_by_id, last_purchase


def _cycle_month(dt, bills, account, *, closes=None, last_purchase=None):
    """Reconstrói o ciclo correto perto da data, em vez de usar a fatura atual
    para todo o histórico. Data do próprio fechamento pertence ao próximo ciclo.
    """
    closes, last_purchase = closes or {}, last_purchase or {}
    credit = _dict(account.get('creditData'))
    explicit_due = _date(credit.get('balanceDueDate'), preserve_midnight=True)
    anchor = explicit_due or (max(bills.values()) if bills else None)
    if not anchor:
        return None
    anchor_close = _date(credit.get('balanceCloseDate'), preserve_midnight=True)
    anchored_close = bool(explicit_due and anchor_close and 0 <= (anchor - anchor_close).days <= 40)
    known_by_month = {}
    for key, d in sorted(bills.items(), key=lambda pair: pair[1]):
        # Pode haver várias faturas no mês durante uma renegociação; o billId
        # sempre prevalece, mas uma estimativa usa a primeira data desse mês.
        known_by_month.setdefault(_month(d), (key, d))
    off = _month_offset(dt, anchor)
    candidates = []
    # Um fechamento pode ocorrer no mês anterior ao vencimento.
    for i in range(off - 1, off + 4):
        try:
            due_guess = _add_months(anchor, i)
            key, due = known_by_month.get(_month(due_guess), ('', due_guess))
            close = closes.get(key)
            if close is None and anchored_close:
                close = _add_months(anchor_close, i)
                if close > due or (due - close).days > 40:
                    close = None
            if close is None and key in last_purchase:
                close = last_purchase[key] + timedelta(days=1)
            if close is None:
                close = due - timedelta(days=7)
            candidates.append((close, due))
        except (ValueError, OverflowError):
            continue
    eligible = [pair for pair in candidates if dt < pair[0]]
    return _month(min(eligible, key=lambda pair: pair[1])[1]) if eligible else None


def _card_month(tx, bills, account, *, closes=None, last_purchase=None, shift_installment=False):
    bill_id = _bill_id(tx)
    if bill_id and bill_id in bills:
        return _month(bills[bill_id])
    forecast = _dict(tx.get('creditCardMetadata')).get('billForecastDate')
    if isinstance(forecast, str) and re.fullmatch(r'\d{4}-(?:0[1-9]|1[0-2])', forecast):
        return forecast
    dt = _tx_date(tx)
    if not dt:
        return None
    month = _cycle_month(dt, bills, account, closes=closes, last_purchase=last_purchase)
    n, total = _installments(tx)
    if month and shift_installment and n and total and n > 1:
        try:
            month = _month(_add_months(date.fromisoformat(month + '-01'), n - 1))
        except (ValueError, OverflowError):
            return None
    return month


def _open_month(account, bills, now, closes, last_purchase):
    credit = _dict(account.get('creditData'))
    explicit_due = _date(credit.get('balanceDueDate'), preserve_midnight=True)
    inferred = _cycle_month(now, bills, account, closes=closes, last_purchase=last_purchase)
    # Se a data de vencimento fornecida estiver desatualizada (fechamento já
    # ocorrido), o próximo ciclo é o aberto; não adivinha quando não há âncora.
    if explicit_due and inferred:
        return max(_month(explicit_due), inferred)
    return inferred or (_month(explicit_due) if explicit_due else None)


def _bank_kind(tx):
    op = _code(tx.get('operationType'))
    pd = _dict(tx.get('paymentData'))
    method = _code(pd.get('paymentMethod'))
    s = _norm(_description(tx))
    if op in _TARIFF_OPS or method in _TARIFF_OPS or re.search(
            r'\b(?:TARIFA(?:S)?|IOF|JUROS|ENCARGOS?)\b', s):
        return 'Tarifa'
    if op == 'PIX' or method == 'PIX' or re.search(r'\bPIX\b', s):
        return 'Pix'
    if ('BOLETO' in op or 'BOLETO' in method or op == 'BANK_SLIP' or method == 'BANK_SLIP'
            or re.search(r'\bBOLETO\b', s)):
        return 'Boleto'
    if _is_transfer(tx) or _payment_candidate(tx):
        return 'Outros'
    if op in {'DEBIT', 'DEBIT_CARD', 'CARD_DEBIT', 'CARTAO_DEBITO', 'COMPRA_DEBITO'} or method in {
            'DEBIT', 'DEBIT_CARD', 'CARTAO_DEBITO'}:
        return 'Débito'
    return 'Débito' if not op and not method else 'Outros'


def _mutual_unique(edges):
    """Casamento 1:1. Se houver mais de uma possibilidade, não suprime nada."""
    reverse = defaultdict(list)
    for left, rights in edges.items():
        for right in set(rights):
            reverse[right].append(left)
    return {left: rights[0] for left, rights in edges.items()
            if len(set(rights)) == 1 and len(reverse[rights[0]]) == 1}


def _make_transaction(row, month, origin, amount, desc, *, kind=None, category=None, estimated=False):
    return {
        'id': row['id'], 'banco': row['bank'], 'fatura': month,
        'date': row['date'].isoformat(), 'desc': _safe_desc(desc),
        'amount': amount / 100, 'origem': origin, 'status': row['status'],
        'providerId': row['id'], 'sourceItemId': row['iid'], 'sourceAccountId': row['aid'],
        **({'tipo': kind} if kind else {}), **({'cat': category} if category else {}),
        **({'estimatedBill': True} if estimated else {}),
    }



def _entry_kind(row, matched_by_transfer, account):
    """Classifica entradas por evidência, não por uma suposição de renda."""
    tx = row['tx']
    op = _code(tx.get('operationType'))
    cat = _code(tx.get('category'))
    desc = _norm(_description(tx))
    identity = _transfer_identity(tx, account)
    if identity == 'internal' or row['id'] in matched_by_transfer:
        return 'internal'
    if _investment(tx):
        return 'investment'
    if (op in {'REFUND', 'REVERSAL', 'CASHBACK', 'ESTORNO', 'REEMBOLSO', 'DEVOLUCAO'} or
            re.search(r'\b(?:ESTORNO|REEMBOLSO|DEVOLUCAO|CASHBACK)\b', desc)):
        return 'refund'
    # Crédito de empréstimo não é renda, mesmo se nominalmente salário/consignado.
    if re.search(r'\b(?:EMPRESTIMO|CREDITO CONSIGNADO|FINANCIAMENTO|ADIANTAMENTO)\b', desc):
        return 'unknown'
    income_ops = {'SALARY', 'PAYROLL', 'SALARIO', 'FOLHA_DE_PAGAMENTO', 'PRO_LABORE',
                  'RETIREMENT', 'PENSION', 'APOSENTADORIA', 'PENSAO', 'REMUNERACAO'}
    if (op in income_ops or cat in income_ops or
            (not _is_transfer(tx) and re.match(
                r'^(?:(?:CREDITO|PAGAMENTO|DEPOSITO) (?:DE |DO |DA )?)?(?:SALARIO|FOLHA DE PAGAMENTO|PRO LABORE|APOSENTADORIA|PENSAO|REMUNERACAO)\b', desc))):
        return 'income'
    if _entry_method(tx) in {'pix', 'deposit', 'transfer'} and identity == 'external':
        return 'external'
    return 'unknown'


def _official_bill(ctx, raw, today, now):
    """Valores oficiais da API. Ausência de pagamentos não vira quitação."""
    if not isinstance(raw, dict) or not _valid_id(raw.get('id')):
        return None
    due = _date(raw.get('dueDate'), preserve_midnight=True)
    if not due:
        return None
    currency = _code(raw.get('totalAmountCurrencyCode') or raw.get('currencyCode') or
                     ctx['account'].get('currencyCode'))
    if currency not in {'BRL', 'BRL_REAL'}:
        return None
    total = _cents(raw.get('totalAmount'))
    paid = None
    payments = raw.get('payments')
    if isinstance(payments, list):
        valid = True
        points, seen = [], {}
        for payment in payments:
            if not isinstance(payment, dict):
                valid = False
                break
            dt = _date(payment.get('paymentDate'), preserve_midnight=True)
            value = _cents(payment.get('amount'))
            cur = _code(payment.get('currencyCode') or currency)
            if not dt or dt > today or value is None or value < 0 or cur not in {'BRL', 'BRL_REAL'}:
                valid = False
                break
            pid = payment.get('id')
            identity = ('id', str(pid)) if _valid_id(pid) else ('no-id', dt, value)
            point = (dt, value)
            if identity in seen:
                # Identidade repetida sem identificador próprio é ambígua.
                if identity[0] == 'no-id' or seen[identity] != point:
                    valid = False
                    break
                continue
            seen[identity] = point
            points.append(value)
        if valid and sum(points) <= MAX_CENTS:
            paid = sum(points)
    outstanding = max(0, total - paid) if total is not None and paid is not None else None
    return {
        'id': str(raw['id']), 'banco': ctx['bank'], 'sourceItemId': ctx['iid'],
        'sourceAccountId': ctx['aid'], 'dueDate': due.isoformat(), 'month': _month(due),
        'currency': 'BRL', 'total': None if total is None else total / 100,
        'paid': None if paid is None else paid / 100,
        'open': None if outstanding is None else outstanding / 100,
        'state': 'ok' if total is not None and paid is not None else 'partial',
        'updatedAt': now.isoformat(timespec='seconds'),
    }

def build_payload(items, accounts_by_item, bills_by_account, transactions_by_account, *, now=None):
    now = now or datetime.now(BR)
    if now.tzinfo is None:
        now = now.replace(tzinfo=BR)
    now = now.astimezone(BR)
    today = now.date()
    payload = {'atualizado': now.strftime('%Y-%m-%dT%H:%M'), 'contas': [], 'regras': {}, 'txs': [], 'avisos': [], 'entries': [], 'bills': []}
    rows, account_rows, account_context = {}, defaultdict(list), {}
    observed, suppressed, incomplete, failed, collisions = set(), set(), set(), set(), set()
    reliable = defaultdict(int)
    expected_accounts = set()
    excluded_card_accounts = set()

    def warn(row, msg, *, invalid=False):
        payload['avisos'].append(f"{row['bank_name']}: {msg}")
        if invalid:
            incomplete.add(row['iid'])

    def suppress(row):
        suppressed.add(row['id'])
        reliable[row['iid']] += 1

    def accept(row, tx):
        payload['txs'].append(tx)
        reliable[row['iid']] += 1

    for item in items:
        if not isinstance(item, dict) or not _valid_id(item.get('id')):
            continue
        iid = str(item['id'])
        connector = _dict(item.get('connector'))
        bank_name = _plain_text(connector.get('name') or item.get('name') or 'Banco conectado') or 'Banco conectado'
        bank = _bank_slug(bank_name, iid)
        item_info = {'iid': iid, 'bank_name': bank_name}
        accts = accounts_by_item.get(iid, [])
        if _code(item.get('status')) in BAD_ITEM_STATES or not isinstance(accts, list) or not accts:
            warn(item_info, 'conexão precisa ser revisada; dados anteriores devem ser mantidos.', invalid=True)
            failed.add(iid)
            continue
        for account in accts:
            if not isinstance(account, dict):
                warn(item_info, 'conta com dados inválidos.', invalid=True)
                continue
            typ = _code(account.get('type'))
            if typ not in {'CREDIT', 'BANK'}:
                continue
            if typ == 'CREDIT' and not is_credit_card(account):
                if _valid_id(account.get('id')):
                    excluded_card_accounts.add((iid, str(account['id'])))
                continue
            expected_accounts.add(iid)
            if not _valid_id(account.get('id')):
                warn(item_info, 'conta sem identificador.', invalid=True)
                continue
            aid = str(account['id'])
            ctx = {**item_info, 'aid': aid, 'bank': bank, 'typ': typ}
            key = (iid, aid)
            raw_txs = transactions_by_account.get(aid)
            raw_bills = bills_by_account.get(aid, [])
            if not isinstance(raw_txs, list) or not isinstance(raw_bills, list):
                warn(ctx, 'resposta de conta/faturas/transações inválida.', invalid=True)
                continue
            due, closes, last_purchase = _bill_indexes(raw_bills, raw_txs) if typ == 'CREDIT' else ({}, {}, {})
            if _code(account.get('currencyCode')) not in {'', 'BRL', 'BRL_REAL'}:
                warn(ctx, 'conta em moeda estrangeira sem conversão comprovada para reais; dados anteriores preservados.', invalid=True)
                continue
            account_context[key] = {**ctx, 'account': account, 'raw_bills': raw_bills,
                                    'bills': due, 'closes': closes, 'last_purchase': last_purchase}
            credit = _dict(account.get('creditData'))
            open_due = _date(credit.get('balanceDueDate'), preserve_midnight=True)
            venc = open_due or (max(due.values()) if due else None)
            payload['contas'].append({'banco': bank, 'nome': bank_name,
                'vencimento': venc.isoformat() if typ == 'CREDIT' and venc else '',
                'cartao': typ == 'CREDIT', 'sourceItemIds': [iid]})
            # Uma conta vazia é válida; o sincronizador decide se a ausência
            # inesperada de histórico merece aviso adicional.
            if not raw_txs:
                reliable[iid] += 1
            for tx in raw_txs:
                if not isinstance(tx, dict) or not _valid_id(tx.get('id')):
                    warn(ctx, 'lançamento sem identificador válido foi ignorado.', invalid=True)
                    continue
                pid = str(tx['id']).strip()
                if not pid or len(pid) > 180:
                    warn(ctx, 'lançamento sem identificador válido foi ignorado.', invalid=True)
                    continue
                observed.add(pid)
                dt = _tx_date(tx)
                cents = _cents(tx.get('amount'))
                if _code(tx.get('currencyCode')) not in {'', 'BRL', 'BRL_REAL'}:
                    cents = _cents(tx.get('amountInAccountCurrency'))
                    if cents is None:
                        warn(ctx, 'lançamento em moeda estrangeira sem valor convertido foi ignorado.', invalid=True)
                        continue
                if cents is None or not dt:
                    warn(ctx, 'lançamento sem valor ou data válida foi ignorado.', invalid=True)
                    continue
                if typ == 'CREDIT':
                    cents = _card_cents(tx, cents)
                row = {**ctx, 'id': pid, 'date': dt, 'cents': cents, 'tx': tx,
                       'status': _code(tx.get('status') or 'POSTED')}
                if pid in collisions:
                    incomplete.add(iid)
                    continue
                if pid in rows:
                    old = rows[pid]
                    if (old['iid'], old['aid']) != key:
                        warn(row, 'identificador de lançamento repetido entre contas distintas; verifique a origem.', invalid=True)
                        incomplete.add(old['iid'])
                        collisions.add(pid)
                        del rows[pid]
                        continue
                    if old['status'] == 'PENDING' and row['status'] in {'POSTED', 'CANCELLED', 'CANCELED', 'DELETED'}:
                        rows[pid] = row
                    elif old['status'] != 'PENDING' and row['status'] != 'PENDING' and (
                            old['date'], old['cents'], _description(old['tx'])) != (
                            row['date'], row['cents'], _description(row['tx'])):
                        warn(row, 'lançamento confirmado repetido com conteúdo divergente.', invalid=True)
                else:
                    rows[pid] = row

    # Cada ID global é processado uma única vez, preferindo confirmado a pendente.
    for row in rows.values():
        account_rows[row['iid'], row['aid']].append(row)
    for key, ctx in account_context.items():
        if ctx['typ'] != 'CREDIT':
            continue
        # Evidência de parcelas retornadas com a MESMA data de compra. Caso
        # contrário não se soma o número da parcela a uma data já mensalizada.
        grouped = defaultdict(Counter)
        for row in account_rows[key]:
            n, total = _installments(row['tx'])
            if total and total > 1:
                base = _norm(_INSTALLMENT_RE.sub('', _description(row['tx'])))
                grouped[(base, total, row['date'])][n] += 1
        ctx['repeated_installment_dates'] = grouped

    # Cartão: resolver faturas e separar pagamentos/estornos antes da conciliação.
    card_payments, card_expenses = [], defaultdict(list)
    bank_rows = []
    for row in rows.values():
        tx, cents, dt = row['tx'], row['cents'], row['date']
        status = row['status']
        if status in {'CANCELLED', 'CANCELED', 'DELETED'}:
            suppress(row)
            continue
        if status not in {'POSTED', 'PENDING'}:
            warn(row, 'lançamento com status desconhecido foi ignorado.', invalid=True)
            continue
        if row['typ'] == 'BANK':
            bank_rows.append(row)
            continue
        if _payment_candidate(tx, card=True, cents=cents):
            card_payments.append(row)
            suppress(row)
            continue
        ctx = account_context[row['iid'], row['aid']]
        account, bills, closes, last = ctx['account'], ctx['bills'], ctx['closes'], ctx['last_purchase']
        meta = _dict(tx.get('creditCardMetadata'))
        n, total = _installments(tx)
        desc = _description(tx)
        forecast = meta.get('billForecastDate')
        estimated = _bill_id(tx) not in bills and not (isinstance(forecast, str) and re.fullmatch(r'\d{4}-(?:0[1-9]|1[0-2])', forecast))
        shift = False
        if total and total > 1 and n > 1 and estimated:
            base = _norm(_INSTALLMENT_RE.sub('', desc))
            explicit_purchase = _date(meta.get('purchaseDate'))
            numbers = ctx['repeated_installment_dates'][(base, total, dt)]
            shift = ((len(numbers) > 1 and max(numbers.values()) == 1) or explicit_purchase == dt)
            if not shift:
                warn(row, 'parcela sem fatura e com data de compra ambígua; confira o mês estimado.')
        month = _card_month(tx, bills, account, closes=closes, last_purchase=last, shift_installment=shift)
        if not month:
            warn(row, 'não foi possível determinar a fatura de um lançamento.', invalid=True)
            continue
        if estimated:
            warn(row, 'há faturas estimadas sem identificador oficial; confira os valores no banco.')
        has_installment_metadata = meta.get('installmentNumber') is not None or meta.get('totalInstallments') is not None
        if has_installment_metadata and n is None:
            warn(row, 'lançamento com dados de parcelamento inválidos; projeção indisponível.')
            if _INSTALLMENT_RE.search(desc):
                desc = _INSTALLMENT_RE.sub('', desc)
        open_month = _open_month(account, bills, today, closes, last)
        if total and total > 1:
            if open_month and month > open_month:
                # O painel calcula compromissos futuros a partir das parcelas
                # correntes, sem duplicar parcelas ainda não faturadas.
                suppress(row)
                continue
            desc = f'{_safe_desc(_INSTALLMENT_RE.sub("", desc).strip())[:174]} {n:02d}/{total:02d}'
        out = _make_transaction(row, month, 'cartao', cents, desc, estimated=estimated)
        if total and total > 1:
            out.update(installmentNumber=n, totalInstallments=total)
        accept(row, out)
        if status == 'POSTED':
            card_expenses[(row['iid'], row['aid'])].append((row, out))

    # Conciliação de transferência própria: documentos iguais bastam. Sem
    # documento, exige par de contas conectadas distintas, crédito/saída,
    # valor exato, datas próximas, tipo de transferência e correspondência única.
    incoming, outgoing = [], []
    for row in bank_rows:
        tx = row['tx']
        direction = _code(tx.get('type'))
        if direction == 'CREDIT':
            if row['status'] == 'POSTED' and _is_transfer(tx) and not _investment(tx):
                incoming.append(row)
            suppress(row)
            continue
        if direction != 'DEBIT':
            warn(row, 'lançamento de conta sem tipo reconhecido foi ignorado.', invalid=True)
            continue
        if row['status'] == 'PENDING' and row['date'] > today:
            suppress(row)
            continue
        pdoc, rdoc = _documents(tx)
        if _investment(tx) or (_is_transfer(tx) and _transfer_identity(tx, account_context[(row['iid'], row['aid'])]['account']) == 'internal') or (pdoc and pdoc == rdoc):
            suppress(row)
            continue
        outgoing.append(row)

    in_index = defaultdict(list)
    for row in incoming:
        in_index[abs(row['cents'])].append(row)
    transfer_edges = defaultdict(list)
    for row in outgoing:
        tx = row['tx']
        if row['status'] != 'POSTED' or not _is_transfer(tx) or _payment_candidate(tx):
            continue
        pdoc, rdoc = _documents(tx)
        if (pdoc and rdoc and pdoc != rdoc) or _transfer_identity(tx, account_context[(row['iid'], row['aid'])]['account']) == 'external':
            continue
        for other in in_index[abs(row['cents'])]:
            if (row['iid'], row['aid']) == (other['iid'], other['aid']) or abs((row['date'] - other['date']).days) > 1:
                continue
            opdoc, ordoc = _documents(other['tx'])
            if (opdoc and ordoc and opdoc != ordoc) or _transfer_identity(other['tx'], account_context[(other['iid'], other['aid'])]['account']) == 'external':
                continue
            if pdoc and opdoc and pdoc != opdoc or rdoc and ordoc and rdoc != ordoc:
                continue
            if _transfer_refs(tx) and _transfer_refs(other['tx']) and not _transfer_refs(tx) & _transfer_refs(other['tx']):
                continue
            transfer_edges[row['id']].append(other['id'])
    transfer_matches = _mutual_unique(transfer_edges)
    # A correspondência por valor/data é suficiente para o mecanismo antigo
    # de conciliação, mas não constitui prova de renda nem de transferência
    # própria na aba de entradas. Só referências iguais comprovam esse par.
    proven_in = {rid for oid, rid in transfer_matches.items()
                 if _transfer_refs(rows[oid]['tx']) & _transfer_refs(rows[rid]['tx'])}
    entry_partial = False
    bank_dates = defaultdict(list)
    invalidated_entries = set()
    for row in rows.values():
        if row['typ'] != 'BANK':
            continue
        tx, cents, status = row['tx'], row['cents'], row['status']
        direction = _code(tx.get('type'))
        if status in {'CANCELLED', 'CANCELED', 'DELETED'} or (
                direction == 'DEBIT' and status in {'POSTED', 'PENDING'}):
            invalidated_entries.add(row['id'])
        if status != 'POSTED':
            continue
        if row['date'] > today:
            entry_partial = True
            continue
        bank_dates[(row['iid'], row['aid'])].append(row['date'])
        if direction != 'CREDIT':
            continue
        ctx = account_context[(row['iid'], row['aid'])]
        cur = _code(ctx['account'].get('currencyCode') or tx.get('currencyCode'))
        # Um tipo CREDIT com valor negativo, ou moeda não demonstrada,
        # não é convertido à força em entrada positiva.
        if cents == 0:
            continue
        if cents < 0 or cur not in {'BRL', 'BRL_REAL'}:
            entry_partial = True
            continue
        payload['entries'].append({
            'id': row['id'], 'banco': row['bank'], 'date': row['date'].isoformat(),
            'desc': _safe_desc(_description(tx)), 'amount': cents / 100, 'kind': _entry_kind(row, proven_in, ctx['account']),
            'method': _entry_method(tx),
            'status': 'POSTED', 'currency': 'BRL', 'sourceItemId': row['iid'], 'sourceAccountId': row['aid'],
        })
    bank_keys = {key for key, ctx in account_context.items() if ctx['typ'] == 'BANK'}
    observed_from = max((min(bank_dates[k]) for k in bank_keys), default=None) if bank_keys and all(bank_dates[k] for k in bank_keys) else None
    payload['entriesCoverage'] = {'from': observed_from.isoformat() if observed_from else None,
                                  'to': today.isoformat(), 'updatedAt': now.isoformat(timespec='seconds'),
                                  'state': 'ok' if observed_from and not entry_partial else 'partial'}
    payload['invalidatedEntryIds'] = sorted(invalidated_entries)
    payload['excludedCardAccounts'] = sorted(excluded_card_accounts)
    bill_rows, bill_conflicts = {}, set()
    for ctx in account_context.values():
        if ctx['typ'] != 'CREDIT':
            continue
        for raw in ctx['raw_bills']:
            bill = _official_bill(ctx, raw, today, now)
            if bill is None:
                continue
            bid = bill['id']
            if bid in bill_conflicts:
                continue
            if bid in bill_rows and bill_rows[bid] != bill:
                bill_conflicts.add(bid); del bill_rows[bid]
                warn(ctx, 'fatura duplicada com dados divergentes; posição preservada até revisão.')
                continue
            bill_rows[bid] = bill
    payload['bills'] = list(bill_rows.values())
    for row in outgoing:
        if row['id'] in transfer_matches:
            suppress(row)
            other = rows[transfer_matches[row['id']]]
            if not (_transfer_refs(row['tx']) & _transfer_refs(other['tx'])):
                warn(row, 'transferência entre contas conciliada por valor/data; confira se necessário.')
        elif row['id'] in transfer_edges:
            warn(row, 'transferência própria ambígua; saída mantida até conciliação.')

    # Pagamentos bancários de cartão somente são retirados se a dívida estiver
    # representada pelas transações de uma fatura correspondente. Não casar
    # apenas pelo valor com uma compra aleatória. Fatura precisa ter compras
    # importadas e total oficial/observado coerente; pagamento explícito no
    # cartão também é evidência quando compras associadas foram recuperadas.
    # Alvos de pagamento canônicos: pagamentos oficiais em /bills, créditos
    # explícitos da conta de cartão, ou (apenas quando não há metadados)
    # total/vencimento de uma fatura completa. A mesma evidência não vira dois
    # alvos, evitando suprimir duas saídas do banco para um só pagamento.
    bill_targets = {}
    official = {}
    bills_with_official_targets = set()
    for key, ctx in account_context.items():
        if ctx['typ'] != 'CREDIT':
            continue
        expenses = card_expenses[key]
        for bill in ctx['raw_bills']:
            if not isinstance(bill, dict):
                continue
            bid = str(bill.get('id') or '')
            due = ctx['bills'].get(bid)
            if not due:
                continue
            linked = [(row, out) for row, out in expenses if _bill_id(row['tx']) == bid]
            net = sum(row['cents'] for row, _ in linked)
            total = _cents(bill.get('totalAmount'))
            if not linked or net <= 0 or (total is not None and total != net):
                continue
            bill_targets[key, bid] = (due, net, ctx['bank'], 'payments' in bill)
            # Um array fornecido (mesmo vazio) não é substituído por uma
            # hipótese de pagamento integral se seus registros não comprovam
            # o pagamento. Pagamentos parciais podem ser conciliados.
            payments = bill.get('payments')
            if not isinstance(payments, list):
                continue
            points = []
            for payment in payments:
                if not isinstance(payment, dict):
                    points = None
                    break
                dt = _date(payment.get('paymentDate'), preserve_midnight=True)
                cents = _cents(payment.get('amount'))
                currency = _code(payment.get('currencyCode') or bill.get('totalAmountCurrencyCode') or bill.get('currencyCode'))
                if not dt or cents is None or not cents or currency not in {'BRL', 'BRL_REAL'}:
                    points = None
                    break
                points.append((dt, abs(cents)))
            if points is None or sum(cents for _, cents in points) > net:
                continue
            for dt, cents in points:
                bills_with_official_targets.add((key, bid))
                # Datas/valores iguais podem reaparecer em faturas do mesmo
                # cartão. Um só alvo impede dupla exclusão e deixa a
                # ambiguidade para revisão (não é identificador fictício).
                target = ('bill-payment', key, dt, cents)
                official[target] = (ctx['bank'], cents, dt, 1, key)
    targets = dict(official)
    direct_payments = []
    for p in card_payments:
        key = (p['iid'], p['aid'])
        coverage = sum(r['cents'] for r, out in card_expenses[key]
                       if abs(_month_offset(date.fromisoformat(out['fatura'] + '-01'), p['date'])) <= 1)
        if p['status'] != 'POSTED' or coverage < abs(p['cents']):
            continue
        direct_payments.append(p)
        # O crédito do cartão e a linha payments oficial podem corresponder
        # à mesma operação, mesmo se a data de efetivação diverge em um dia.
        if any(other_key == key and abs(p['cents']) == cents and
               abs((p['date'] - dt).days) <= 1
               for _, cents, dt, _, other_key in official.values()):
            continue
        # Havendo pagamentos da fatura representada em período próximo, não
        # acrescente outro alvo potencialmente pertencente à mesma obrigação.
        if any(bill_key == key and (bill_key, bid) in bills_with_official_targets and
               abs((p['date'] - due).days) <= 7
               for (bill_key, bid), (due, _, _, _) in bill_targets.items()):
            continue
        targets['payment', p['id']] = (p['bank'], abs(p['cents']), p['date'], 1, key)
    for (key, bid), (due, net, bank, has_payments) in bill_targets.items():
        if has_payments:
            continue
        # Havendo algum pagamento explícito próximo, usar a evidência real,
        # não o total estimado adicional que poderia suprimir outra saída.
        if any((p['iid'], p['aid']) == key and abs((p['date'] - due).days) <= 7
               for p in direct_payments):
            continue
        targets['bill', key, bid] = (bank, net, due, 7, key)

    pay_edges = defaultdict(list)
    for row in outgoing:
        if row['id'] in suppressed or not _payment_candidate(row['tx']) or row['status'] != 'POSTED':
            continue
        cents = abs(row['cents'])
        candidates = [target for target, (_, value, dt, tolerance, _) in targets.items()
                      if value == cents and abs((dt - row['date']).days) <= tolerance]
        # Se a origem indica o mesmo banco, priorize somente correspondências
        # daquele banco quando disponíveis. Pagamento interbancário é possível.
        same = [target for target in candidates if targets[target][0] == row['bank']]
        if candidates:
            pay_edges[row['id']].extend(same or candidates)
    pay_matches = _mutual_unique(pay_edges)
    for row in outgoing:
        if row['id'] in suppressed:
            continue
        tx = row['tx']
        desc = _description(tx)
        if _payment_candidate(tx):
            if row['id'] in pay_matches:
                suppress(row)
                continue
            warn(row, 'pagamento de cartão não conciliado; mantido como despesa até revisão.')
        kind = _bank_kind(tx)
        category = 'tarifas' if kind == 'Tarifa' else None
        if kind == 'Pix':
            receiver = _dict(_dict(tx.get('paymentData')).get('receiver'))
            if isinstance(receiver.get('name'), str) and receiver['name'].strip():
                desc = receiver['name']
            document = _party_document(receiver)
            if document and len(document) == 11:
                category = 'pix'
        accept(row, _make_transaction(row, _month(row['date']), 'conta',
                                      abs(row['cents']), desc, kind=kind, category=category))

    # Pendente confirmado: comparação por conta, valor, descrição, parcela e
    # mês. Correspondência única preserva compras legítimas iguais/repetidas.
    confirmed_index = defaultdict(list)
    pending = []
    def duplicate_key(tx):
        return (tx['sourceItemId'], tx['sourceAccountId'], tx['origem'], tx['amount'],
                _norm(tx['desc']))
    for tx in payload['txs']:
        if tx['status'] == 'PENDING':
            pending.append(tx)
        else:
            confirmed_index[duplicate_key(tx)].append(tx)
    duplicate_edges = defaultdict(list)
    for tx in pending:
        for other in confirmed_index[duplicate_key(tx)]:
            if (abs((_date(other['date']) - _date(tx['date'])).days) <= 1 and
                    (other['fatura'] == tx['fatura'] or other.get('estimatedBill') or tx.get('estimatedBill'))):
                duplicate_edges[tx['id']].append(other['id'])
    duplicate_matches = _mutual_unique(duplicate_edges)
    for pid in duplicate_edges:
        if pid not in duplicate_matches:
            warn(rows[pid], 'lançamentos iguais pendentes/confirmados ambíguos; mantidos para revisão.')
    suppressed.update(duplicate_matches)
    payload['txs'] = [tx for tx in payload['txs'] if tx['id'] not in duplicate_matches]

    failed.update(iid for iid in expected_accounts if iid in incomplete and not reliable[iid])
    # Contas repetidas do mesmo banco: uma entrada visual, origem de todas as
    # conexões preservada. Contas totalmente inválidas não são declaradas frescas.
    merged = {}
    for a in payload['contas']:
        if set(a['sourceItemIds']) <= failed:
            continue
        old = merged.get(a['banco'])
        if not old:
            merged[a['banco']] = a
        else:
            old['cartao'] = old['cartao'] or a['cartao']
            old['sourceItemIds'] = sorted(set(old['sourceItemIds'] + a['sourceItemIds']))
            if a['vencimento'] and (not old['vencimento'] or a['vencimento'] > old['vencimento']):
                old['vencimento'] = a['vencimento']
    payload['contas'] = list(merged.values())
    payload['observedTxIds'] = sorted(observed)
    payload['suppressedTxIds'] = sorted(suppressed)
    payload['incompleteItemIds'] = sorted(incomplete)
    payload['failedItemIds'] = sorted(failed)
    if incomplete or failed:
        payload['entriesCoverage']['state'] = 'partial'
    if payload['avisos']:
        payload['avisos'] = list(dict.fromkeys(payload['avisos']))
        payload['aviso'] = ' '.join(payload['avisos'])[:1000]
    return payload
