"""Sincronização incremental Pluggy, mantendo histórico e dados não confirmados."""
from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone, date
from pathlib import Path
from contextlib import contextmanager

from pluggy_client import PluggyClient, PluggyError
from sync_engine import build_payload, is_credit_card
from storage import (export_payload, DB_PATH, ROOT, atomic_update_payload,
                     record_sync_failure, merchant_key, money_cents)
from gerenciar_dados import backup_database as create_sqlite_backup

ENV_FILE = ROOT / 'chaves.env'
BR = timezone(timedelta(hours=-3))
BLOCKED_STATES={'LOGIN_ERROR','WAITING_USER_INPUT','OUTDATED','UPDATING','ERROR','BLOCKED','USER_AUTHORIZATION_PENDING'}
ENV_KEYS={'PLUGGY_CLIENT_ID','PLUGGY_CLIENT_SECRET','PLUGGY_ITEM_IDS'}


def load_env_file(path=ENV_FILE):
    for candidate in (path, ROOT / '.env'):
        if not candidate.exists():
            continue
        for raw in candidate.read_text(encoding='utf-8-sig').splitlines():
            line=raw.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            k,v=line.split('=',1)
            k,v=k.strip(),v.strip().strip('"').strip("'")
            # Arquivos de credenciais não podem alterar outras variáveis de ambiente.
            if k in ENV_KEYS and k not in os.environ:
                os.environ[k]=v


def backup_database():
    return create_sqlite_backup(DB_PATH) if DB_PATH.exists() else None


def _merge_accounts(*groups):
    merged={}
    for group in groups:
        for account in group:
            bank=account.get('banco')
            if not bank: continue
            if bank not in merged:
                merged[bank]=dict(account)
                merged[bank]['sourceItemIds']=list(account.get('sourceItemIds') or [])
            else:
                old=merged[bank]
                old['cartao']=bool(old.get('cartao') or account.get('cartao'))
                old['sourceItemIds']=sorted(set(old.get('sourceItemIds',[])+(account.get('sourceItemIds') or [])))
                if account.get('vencimento') and account['vencimento']>old.get('vencimento',''):
                    old['vencimento']=account['vencimento']
    return list(merged.values())


def _merge_transactions(*groups):
    merged={}
    for group in groups:
        for tx in group:
            key=str(tx.get('id'))
            if key in merged:
                old=merged[key]
                a,b=old.get('sourceItemId'),tx.get('sourceItemId')
                if a and b and a!=b:
                    raise PluggyError('Identificador repetido entre conexões diferentes; histórico preservado.')
                # Uma confirmação já observada não volta a pendente em resposta atrasada.
                if old.get('status')=='PENDING' and tx.get('status')=='POSTED':
                    merged[key]=dict(tx)
                # Fresh tem precedência, exceto uma categoria explícita não substituída.
                elif tx.get('cat') and not old.get('cat'):
                    old['cat']=tx['cat']
            else:
                merged[key]=dict(tx)
    return list(merged.values())


def _pending_matches(pending, confirmed):
    # Histórico só é removido por correspondência 1:1 rigorosa, não por valor isolado.
    try:
        return (pending.get('sourceItemId') and pending.get('sourceAccountId') and
                all(pending.get(k)==confirmed.get(k) for k in ('sourceItemId','sourceAccountId','fatura','origem','banco')) and
                pending.get('desc','').strip().casefold()==confirmed.get('desc','').strip().casefold() and
                money_cents(pending['amount'])==money_cents(confirmed['amount']) and
                abs((date.fromisoformat(pending['date'])-date.fromisoformat(confirmed['date'])).days)<=1)
    except (TypeError,ValueError,KeyError):
        return False


def merge_preserving_previous(fresh, previous, selected_ids, failed, incomplete_ids=()):
    """Atualiza IDs observados, preserva toda ausência não explicada.

    Somente exclusões confirmadas pelo motor podem remover registros. A base
    demonstrativa não é misturada às contas reais.
    """
    selected_ids={str(x) for x in selected_ids}
    failed_ids={str(x[0]) for x in failed}
    complete=selected_ids-failed_ids-{str(x) for x in incomplete_ids}
    real_previous={} if previous.get('exemplo') else previous
    excluded_card_accounts={tuple(pair) for pair in fresh.get('excludedCardAccounts',[]) if isinstance(pair,(list,tuple)) and len(pair)==2 and pair[0] in selected_ids-failed_ids}
    excluded=lambda t:(t.get('sourceItemId'),t.get('sourceAccountId')) in excluded_card_accounts
    # Migração de registros antigos classificados erroneamente como cartão
    # quando o subtipo retornado agora comprova tratar-se de empréstimo.
    old_txs=[t for t in real_previous.get('txs',[]) if not (t.get('origem')=='cartao' and excluded(t))]
    incoming=fresh.get('txs',[])
    incoming_ids={str(t.get('id')) for t in incoming}
    previous_ids={str(t.get('id')) for t in old_txs}
    suppressed={str(x) for x in fresh.get('suppressedTxIds',[])}-incoming_ids
    observed={str(x) for x in fresh.get('observedTxIds',[])}
    old_pending=[t for t in old_txs if t.get('status')=='PENDING' and t.get('sourceItemId') in complete and str(t.get('id')) not in observed|incoming_ids]
    new_confirmed=[t for t in incoming if t.get('status')=='POSTED' and t.get('sourceItemId') in complete and str(t.get('id')) not in previous_ids]
    matches={str(p['id']):[str(c['id']) for c in new_confirmed if _pending_matches(p,c)] for p in old_pending}
    unique_matches={p for p, candidates in matches.items() if len(candidates)==1 and
                    sum(candidates[0] in v for v in matches.values())==1}
    preserved=[t for t in old_txs if not (str(t.get('id')) in suppressed|unique_matches and t.get('sourceItemId') in complete)]
    result=dict(fresh)
    result['txs']=_merge_transactions(incoming,preserved)
    result['contas']=_merge_accounts(fresh.get('contas',[]),real_previous.get('contas',[]))
    fresh_by_bank={a['banco']:a for a in fresh.get('contas',[])}
    excluded_items={pair[0] for pair in excluded_card_accounts}
    for account in result['contas']:
        fresh_account=fresh_by_bank.get(account['banco'])
        source_ids=set(account.get('sourceItemIds',[]))
        if fresh_account and source_ids and source_ids<=complete and source_ids & excluded_items:
            account['cartao']=fresh_account.get('cartao',False)
            if not account['cartao']: account['vencimento']=''
    if 'entries' in fresh or 'entries' in real_previous:
        new_entries={str(e['id']):dict(e) for e in fresh.get('entries',[])}
        invalidated={str(x) for x in fresh.get('invalidatedEntryIds',[])}
        for old in real_previous.get('entries',[]):
            key=str(old['id'])
            updated=new_entries.get(key)
            if updated is not None:
                if (old.get('sourceItemId'),old.get('sourceAccountId')) != (updated.get('sourceItemId'),updated.get('sourceAccountId')):
                    raise PluggyError('Identificador de entrada entre contas diferentes; histórico preservado.')
                # Uma ausência de metadados numa nova leitura não invalida
                # evidência de transferência própria já comprovada.
                if (updated.get('kind')=='unknown' and old.get('kind')=='internal' and
                        old.get('date')==updated.get('date') and old.get('amount')==updated.get('amount')):
                    updated['kind']='internal'
                if old.get('method') and updated.get('method') in (None,'other') and old.get('date')==updated.get('date') and old.get('amount')==updated.get('amount'):
                    updated['method']=old['method']
            elif key not in invalidated or old.get('sourceItemId') not in complete:
                new_entries[key]=dict(old)
        result['entries']=list(new_entries.values())
    if 'bills' in fresh or 'bills' in real_previous:
        new_bills={str(b['id']):dict(b) for b in fresh.get('bills',[])}
        for old in real_previous.get('bills',[]):
            if excluded(old):
                continue
            key=str(old['id'])
            updated=new_bills.get(key)
            if updated is not None:
                if (old.get('sourceItemId'),old.get('sourceAccountId')) != (updated.get('sourceItemId'),updated.get('sourceAccountId')):
                    raise PluggyError('Identificador de fatura entre contas diferentes; histórico preservado.')
                old_paid, new_paid=old.get('paid'), updated.get('paid')
                if (old_paid is not None and old.get('total')==updated.get('total') and
                        old.get('currency')==updated.get('currency') and
                        (new_paid is None or (old.get('sourceItemId') not in complete and new_paid<old_paid))):
                    # Em coleta parcial, ausência/redução de pagamentos não
                    # é confirmação de estorno. Mostre dado anterior como antigo.
                    new_bills[key]={**old,'state':'stale'}
            else:
                new_bills[key]={**old,'state':'stale'}
        result['bills']=list(new_bills.values())
    if 'entriesCoverage' in fresh:
        result['entriesCoverage']=dict(fresh['entriesCoverage'])
        if failed_ids or incomplete_ids or any(e.get('sourceItemId') not in complete for e in result.get('entries',[])):
            result['entriesCoverage']['state']='partial'
    elif 'entriesCoverage' in real_previous:
        result['entriesCoverage']={**real_previous['entriesCoverage'],'state':'partial'}
    return result


def _short(value,limit=180):
    return ' '.join(str(value or '').split())[:limit]


def _identity(row):
    iid=row.get('id')
    if not isinstance(iid,(str,int)) or isinstance(iid,bool) or not str(iid).strip() or len(str(iid))>180 or any(ord(c)<32 or ord(c)==127 for c in str(iid)):
        raise PluggyError('A Pluggy retornou um identificador inválido.')
    return str(iid)


def _rows(data,label):
    if not isinstance(data,list) or any(not isinstance(row,dict) for row in data):
        raise PluggyError(f'Resposta inválida de {label}.')
    return data


def _status_rows(rows, previous, started, finished):
    old={r['itemId']:r for r in previous.get('syncStatus',{}).get('items',[])}
    result=[]
    for iid,name,state,message in rows:
        r={'itemId':iid,'name':_short(name) or 'Banco conectado','state':state,'updatedAt':finished}
        if message: r['message']=_short(message,500)
        if state=='success': r['lastSuccessAt']=finished
        elif old.get(iid,{}).get('lastSuccessAt'): r['lastSuccessAt']=old[iid]['lastSuccessAt']
        result.append(r)
    # Os estados das outras conexões não são descartados quando o usuário filtra bancos.
    seen={r['itemId'] for r in result}
    result.extend(r for iid,r in old.items() if iid not in seen)
    return result


def _record_failed(db_path, rows, started, message, *, now=None):
    if not Path(db_path).exists():
        return
    finished=(now or datetime.now(BR)).astimezone(BR).isoformat(timespec='seconds')
    previous=export_payload(db_path)
    status={'state':'failed','updatedAt':finished,'message':_short(message,2000),
            'items':_status_rows(rows,previous,started,finished)}
    record_sync_failure(status,started,db_path)


def sync_once(client, db_path=DB_PATH, *, wanted=None, now=None):
    """Executa uma tentativa; client pode ser simulado em testes sem rede."""
    db_path=Path(db_path)
    clock=lambda: now or datetime.now(BR)
    started=clock().astimezone(BR).isoformat(timespec='seconds')
    preliminary=export_payload(db_path) if db_path.exists() else {}
    wanted=set(wanted or ())
    rows=[]
    failed=[]
    incomplete=set()
    accounts_by_item={}
    bills_by_account={}
    tx_by_account={}
    items=[]
    attempted_items=set()
    try:
        if wanted:
            # Plano pessoal/Free: listagem global não é garantida. IDs escolhidos
            # são consultados individualmente pelo endpoint público /items/{id}.
            for iid in sorted(wanted):
                if not iid or len(iid)>180 or any(ord(c)<32 or ord(c)==127 for c in iid):
                    raise PluggyError('PLUGGY_ITEM_IDS contém identificador inválido.')
                try:
                    item=client.item(iid)
                    if not isinstance(item,dict) or _identity(item)!=iid:
                        raise PluggyError('Conexão retornada não corresponde ao identificador solicitado.')
                    items.append(item)
                except Exception as exc:
                    message=_short(str(exc),300) if isinstance(exc,PluggyError) else 'Falha ao consultar conexão.'
                    failed.append((iid,'Conexão selecionada',message))
                    rows.append((iid,'Conexão selecionada','failed',message))
        else:
            try:
                all_items=_rows(client.items(),'conexões')
            except PluggyError as exc:
                raise PluggyError('Listagem de conexões Pluggy indisponível. Configure PLUGGY_ITEM_IDS no arquivo local chaves.env (especialmente para planos pessoais/Free).') from exc
            seen=set()
            for item in all_items:
                iid=_identity(item)
                if iid in seen: raise PluggyError('Conexão duplicada na resposta da Pluggy.')
                seen.add(iid)
                items.append(item)
        if not items:
            raise PluggyError('Nenhuma conexão bancária selecionada/encontrada.')
        date_from=(clock().astimezone(BR).date()-timedelta(days=430)).isoformat()
        previous_real=not preliminary.get('exemplo')
        old_txs=preliminary.get('txs',[]) if previous_real else []
        old_entries=preliminary.get('entries',[]) if previous_real else []
        old_bills=preliminary.get('bills',[]) if previous_real else []
        names={}
        all_account_ids=set()
        for item in items:
            iid=_identity(item)
            attempted_items.add(iid)
            connector=item.get('connector')
            name=_short((connector.get('name') if isinstance(connector,dict) else None) or item.get('name') or iid)
            names[iid]=name
            status=str(item.get('status') or '').upper()
            local_bills={}
            local_tx={}
            try:
                if status in BLOCKED_STATES:
                    raise PluggyError(f'Conexão em estado {status}.')
                supported=[a for a in _rows(client.accounts(iid),'contas')
                           if str(a.get('type') or '').upper() in {'BANK','CREDIT'}]
                if not supported:
                    raise PluggyError('Nenhuma conta de movimentação retornada.')
                aids=set()
                for account in supported:
                    aid=_identity(account)
                    if aid in aids or aid in all_account_ids:
                        raise PluggyError('Conta duplicada na resposta.')
                    aids.add(aid)
                    if str(account['type']).upper()=='CREDIT' and not is_credit_card(account):
                        continue
                    if is_credit_card(account):
                        # Nem todo conector fornece /bills. Uma falha neste
                        # produto não deve esconder as entradas bancárias.
                        try:
                            local_bills[aid]=_rows(client.bills(aid),'faturas')
                        except PluggyError:
                            local_bills[aid]=[]
                            incomplete.add(iid)
                        if not local_bills[aid] and any(b.get('sourceItemId')==iid and b.get('sourceAccountId')==aid for b in old_bills):
                            incomplete.add(iid)
                    try:
                        local_tx[aid]=_rows(client.transactions(aid,date_from),'transações')
                    except PluggyError:
                        incomplete.add(iid)
                        continue
                    if not local_tx[aid] and any(t.get('sourceItemId')==iid and t.get('sourceAccountId') in (None,aid) for t in old_txs+old_entries):
                        incomplete.add(iid)
                if not local_tx:
                    raise PluggyError('Nenhuma lista de movimentações retornada por esta conexão.')
                raw_count=sum(len(ts) for ts in local_tx.values())
                if not raw_count and preliminary.get('exemplo'):
                    raise PluggyError('Nenhuma movimentação retornada; base demonstrativa preservada até obter registros reais.')
                all_account_ids.update(aids)
                accounts_by_item[iid]=supported
                bills_by_account.update(local_bills)
                tx_by_account.update(local_tx)
            except Exception as exc:
                # Falha de conexão ou ausência total de movimentações válidas preserva o histórico.
                message=_short(str(exc),300) if isinstance(exc,PluggyError) else 'Falha ao consultar a conexão.'
                failed.append((iid,name,message))
                rows.append((iid,name,'failed',message))
        if not accounts_by_item:
            raise PluggyError('Todas as conexões falharam; base local preservada.')
        fresh=build_payload(items,accounts_by_item,bills_by_account,tx_by_account,now=clock())
        motor_failed={str(x) for x in fresh.get('failedItemIds',[])}
        incomplete.update(str(x) for x in fresh.get('incompleteItemIds',[]))
        success=set(accounts_by_item)-motor_failed
        for iid in sorted(motor_failed & set(accounts_by_item)):
            message='Sem conversão confiável de registros; dados anteriores mantidos.'
            failed.append((iid,names[iid],message))
            rows.append((iid,names[iid],'failed',message))
        if not success:
            raise PluggyError('Nenhuma conexão produziu dados utilizáveis; base local preservada.')
        fresh['txs']=[t for t in fresh.get('txs',[]) if str(t.get('sourceItemId')) in success]
        fresh['entries']=[e for e in fresh.get('entries',[]) if str(e.get('sourceItemId')) in success]
        fresh['bills']=[b for b in fresh.get('bills',[]) if str(b.get('sourceItemId')) in success]
        fresh['entriesCoverage']['requestedFrom']=date_from
        if failed or incomplete or fresh['entriesCoverage'].get('from') is None:
            fresh['entriesCoverage']['state']='partial'
        filtered_accounts=[]
        for acc in fresh.get('contas',[]):
            valid_ids=[iid for iid in acc.get('sourceItemIds',[]) if str(iid) in success]
            if valid_ids:
                filtered_accounts.append({**acc,'sourceItemIds':valid_ids})
        fresh['contas']=filtered_accounts
        if not filtered_accounts:
            raise PluggyError('Nenhuma conta utilizável após conversão.')
        for iid in sorted(success):
            partial=iid in incomplete
            warning_for_item=any(str(w).startswith(names[iid]+':') for w in fresh.get('avisos',[]))
            message='Resposta incompleta; lançamentos não confirmados foram mantidos.' if partial else ('Movimentações requerem revisão; confira os avisos.' if warning_for_item else '')
            partial=partial or warning_for_item
            rows.append((iid,names[iid],'partial' if partial else 'success',message))
        warning_messages=[_short(f'{name}: {message}',400) for _,name,message in failed]
        if incomplete & success: warning_messages.append('Resposta incompleta de uma ou mais conexões; histórico mantido.')
        if fresh.get('aviso'): warning_messages.append(_short(fresh['aviso'],2000))
        state='partial' if warning_messages else 'success'
        finished=clock().astimezone(BR).isoformat(timespec='seconds')
        message='Sincronização parcial; confira os avisos.' if state=='partial' else 'Sincronização concluída.'

        def transform(previous):
            # Não substituir resultados coletados por uma tentativa mais recente.
            for old in previous.get('syncStatus',{}).get('items',[]):
                if old['itemId'] in attempted_items and old.get('lastSuccessAt','')>started:
                    raise PluggyError('Já existe atualização mais recente para esta conexão; tente novamente.')
            merged=merge_preserving_previous(fresh,previous,success,failed,incomplete)
            merged['exemplo']=False
            if not fresh['txs'] and success <= incomplete and previous.get('atualizado'):
                merged['atualizado']=previous['atualizado']
            # Regras e meta são lidas no momento da commit, não antes da chamada de API.
            rules=previous.get('regras',{})
            normalized={merchant_key(k):v for k,v in rules.items()}
            normalized.update({k:v for k,v in rules.items() if k==merchant_key(k)})
            for tx in merged['txs']:
                key=merchant_key(tx.get('desc',''))
                if key in normalized:
                    tx['cat']=normalized[key]
            if 'wealth' in previous: merged['wealth']=previous['wealth']
            if 'crypto' in previous: merged['crypto']=previous['crypto']
            merged['regras']=rules
            if 'meta' in previous: merged['meta']=previous['meta']
            merged['aviso']='; '.join(dict.fromkeys(warning_messages))[:4000]
            merged['syncStatus']={'state':state,'updatedAt':finished,'message':message,
                                  'items':_status_rows(rows,previous,started,finished)}
            for k in ('observedTxIds','suppressedTxIds','incompleteItemIds','failedItemIds','avisos','invalidatedEntryIds','excludedCardAccounts'):
                merged.pop(k,None)
            return merged

        saved,backup=atomic_update_payload(transform,db_path,backup_fn=create_sqlite_backup,
                                           preserve_rules=True,sync_run=(started,finished,state,message))
        return saved,backup
    except Exception as exc:
        # Falha total não toca nos dados, nem converte a demo em informações reais.
        message=_short(str(exc),1000) if isinstance(exc,PluggyError) else 'Falha na sincronização; dados anteriores preservados.'
        existing_ids={r[0] for r in rows}
        for item in items:
            iid=_identity(item)
            if iid not in existing_ids:
                rows.append((iid,'Banco conectado','failed',message))
        # Se a persistência falhou, nenhuma conexão daquela tentativa foi salva.
        failure_rows=[(iid,name,'failed',msg or message) for iid,name,_,msg in rows]
        try: _record_failed(db_path,failure_rows,started,message,now=clock())
        except Exception: pass  # Manter erro original e a base preservada.
        if isinstance(exc,PluggyError): raise
        raise PluggyError(message) from exc


@contextmanager
def sync_lock(db_path=DB_PATH):
    """Impede execução manual e agendada simultâneas; o SO libera ao encerrar/crash."""
    lock_path=Path(db_path).parent/'sync.lock'
    lock_path.parent.mkdir(parents=True,exist_ok=True)
    with lock_path.open('a+b') as handle:
        # msvcrt precisa de uma região de pelo menos um byte.
        handle.seek(0,os.SEEK_END)
        if handle.tell()==0:
            handle.write(b'\0')
            handle.flush()
        handle.seek(0)
        if os.name=='nt':
            import msvcrt
            try: msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
            except OSError as exc: raise PluggyError('Já existe uma sincronização em execução.') from exc
            try: yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(),msvcrt.LK_UNLCK,1)
        else:
            import fcntl
            try: fcntl.flock(handle.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
            except OSError as exc: raise PluggyError('Já existe uma sincronização em execução.') from exc
            try: yield
            finally: fcntl.flock(handle.fileno(),fcntl.LOCK_UN)
    # O arquivo permanece: removê-lo poderia criar dois inodes com dois locks.


def main():
    with sync_lock(DB_PATH):
        started=datetime.now(BR).isoformat(timespec='seconds')
        try:
            load_env_file()
            client=PluggyClient()
        except Exception as exc:
            message=_short(str(exc),1000) if isinstance(exc,PluggyError) else 'Não foi possível carregar a configuração da Pluggy.'
            try: _record_failed(DB_PATH,[],started,message)
            except Exception: pass
            raise PluggyError(message) from exc
        wanted={x.strip() for x in os.getenv('PLUGGY_ITEM_IDS','').split(',') if x.strip()}
        saved,backup=sync_once(client,DB_PATH,wanted=wanted)
        state=saved['syncStatus']['state']
        print(f"Sincronização {'parcial' if state=='partial' else 'concluída'}: {len(saved['contas'])} contas/bancos, {len(saved['txs'])} lançamentos no histórico.")
        if backup: print(f'Backup automático criado: {backup.name}')
        if saved.get('aviso'): print('Aviso: '+saved['aviso'])
        return 2 if state=='partial' else 0


if __name__=='__main__':
    try: sys.exit(main())
    except Exception as exc:
        print(f'ERRO: {exc}',file=sys.stderr)
        sys.exit(1)
