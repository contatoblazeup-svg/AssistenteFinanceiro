"""Ferramentas locais para exportar, importar, criar e restaurar backups SQLite."""
from __future__ import annotations
import argparse
import json
import sqlite3
import tempfile
from contextlib import closing
from datetime import datetime
from pathlib import Path

from storage import DB_PATH, connect, export_payload, validate_payload, atomic_update_payload

BACKUP_DIR = DB_PATH.parent / 'backups'
BACKUP_LIMIT = 20


def backup_database(db_path: Path = DB_PATH) -> Path:
    """Cria backup consistente usando a API online do SQLite."""
    db_path = Path(db_path)
    if not db_path.exists():
        raise FileNotFoundError('Banco ainda não existe. Inicie o servidor primeiro.')
    backup_dir = db_path.parent / 'backups'
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    dest = backup_dir / f'painel-{stamp}.sqlite3'
    src = sqlite3.connect(db_path)
    out = sqlite3.connect(dest)
    try:
        src.backup(out)
        result = out.execute('PRAGMA integrity_check').fetchone()[0]
        if result != 'ok':
            raise RuntimeError(f'Backup não passou na verificação: {result}')
    except Exception:
        out.close(); src.close()
        dest.unlink(missing_ok=True)
        raise
    out.close(); src.close()
    backups = sorted(backup_dir.glob('painel-*.sqlite3'), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in backups[BACKUP_LIMIT:]:
        old.unlink(missing_ok=True)
    return dest


def _readonly(path: Path):
    return sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True, timeout=30)


def _validate_sqlite(path: Path) -> None:
    required = {
        'accounts': {'bank','name','due_date','has_card'},
        'transactions': {'id','bank','bill_month','date','description','amount','origin','type',
                         'category','status','provider_id','raw_json'},
        'category_rules': {'normalized_description','category'},
        'settings': {'key','value'},
    }
    try:
        with closing(_readonly(path)) as con:
            con.execute('PRAGMA trusted_schema=OFF')
            result = con.execute('PRAGMA integrity_check').fetchone()[0]
            if result != 'ok':
                raise ValueError(f'Arquivo SQLite inválido: {result}')
            if con.execute("SELECT 1 FROM sqlite_master WHERE type IN ('trigger','view') OR upper(sql) LIKE '%CREATE VIRTUAL TABLE%'").fetchone():
                raise ValueError('Backup contém objetos SQLite inesperados')
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not required.keys() <= tables:
                raise ValueError('O arquivo não parece ser um backup deste Painel Financeiro.')
            for table, cols in required.items():
                actual = {r[1] for r in con.execute(f'PRAGMA table_info({table})')}
                if not cols <= actual:
                    raise ValueError(f'Backup com tabela incompatível: {table}')
    except sqlite3.Error as exc:
        raise ValueError('Arquivo de backup SQLite inválido') from exc


def restore_database(source: Path, db_path: Path = DB_PATH) -> Path | None:
    """Valida e migra cópia temporária; troca os dados dentro de uma transação."""
    source, db_path = Path(source), Path(db_path)
    if not source.is_file():
        raise FileNotFoundError(f'Backup não encontrado: {source}')
    if source.resolve() == db_path.resolve() or (db_path.exists() and source.samefile(db_path)):
        raise ValueError('Escolha um arquivo de backup diferente do banco em uso.')
    _validate_sqlite(source)
    # A cópia temporária protege a fonte da migração e de eventual rotação dos backups.
    with tempfile.TemporaryDirectory(prefix='painel-restauracao-') as directory:
        stage = Path(directory)/'restore.sqlite3'
        with closing(_readonly(source)) as src, closing(sqlite3.connect(stage)) as dst:
            src.backup(dst)
        _validate_sqlite(stage)
        try:
            validate_payload(export_payload(stage))
        except (sqlite3.Error, ValueError, TypeError, KeyError) as exc:
            raise ValueError('Backup possui dados incompatíveis com o Painel Financeiro') from exc
        existed = db_path.exists()
        con = connect(db_path)
        try:
            # Copia apenas as tabelas próprias; nunca restaura objetos SQL arbitrários.
            con.execute('ATTACH DATABASE ? AS restored',(str(stage),))
            with con:
                con.execute('BEGIN IMMEDIATE')
                safety_copy = backup_database(db_path) if existed else None
                columns = {
                    'accounts':'bank,name,due_date,has_card,source_item_ids',
                    'transactions':'id,bank,bill_month,date,description,amount,amount_cents,origin,type,category,status,provider_id,source_item_id,source_account_id,raw_json',
                    'category_rules':'normalized_description,category',
                    'settings':'key,value',
                    'sync_runs':'id,started_at,finished_at,status,message',
                }
                for table, cols in columns.items():
                    con.execute(f'DELETE FROM main.{table}')
                    con.execute(f'INSERT INTO main.{table} ({cols}) SELECT {cols} FROM restored.{table}')
                result = con.execute('PRAGMA main.integrity_check').fetchone()[0]
                if result != 'ok':
                    raise RuntimeError('Restauração não passou na verificação')
            return safety_copy
        finally:
            con.close()


def import_payload_with_backup(payload, db_path: Path = DB_PATH) -> int:
    clean = validate_payload(payload)
    saved,_ = atomic_update_payload(lambda previous:clean,db_path,backup_fn=backup_database)
    return len(saved['txs'])


def import_json_file(filename: Path, db_path: Path = DB_PATH) -> int:
    data = json.loads(Path(filename).read_text(encoding='utf-8'))
    return import_payload_with_backup(data, db_path)


def main() -> None:
    parser = argparse.ArgumentParser(description='Gerenciador local do Painel Financeiro')
    sub = parser.add_subparsers(dest='cmd', required=True)
    sub.add_parser('exportar', help='Exporta os dados atuais para JSON')
    sub.add_parser('backup', help='Cria uma cópia consistente do banco SQLite')
    sub.add_parser('listar-backups', help='Lista os backups disponíveis')
    imp = sub.add_parser('importar', help='Importa JSON; cria backup antes de substituir os dados')
    imp.add_argument('arquivo')
    restore = sub.add_parser('restaurar', help='Restaura um backup SQLite com verificação')
    restore.add_argument('arquivo')
    args = parser.parse_args()

    if args.cmd == 'exportar':
        print(json.dumps(export_payload(), ensure_ascii=False, indent=2))
    elif args.cmd == 'backup':
        print('Backup criado:', backup_database())
    elif args.cmd == 'listar-backups':
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        items = sorted(BACKUP_DIR.glob('painel-*.sqlite3'), key=lambda p: p.stat().st_mtime, reverse=True)
        if not items:
            print('Nenhum backup encontrado.')
        for item in items:
            print(f'{item.name} ({item.stat().st_size:,} bytes)')
    elif args.cmd == 'importar':
        count = import_json_file(Path(args.arquivo))
        print(f'Importados {count} lançamentos. Backup anterior preservado em data/backups/.')
    elif args.cmd == 'restaurar':
        safety = restore_database(Path(args.arquivo))
        print('Backup restaurado com sucesso.')
        if safety:
            print('Banco anterior preservado em:', safety)


if __name__ == '__main__':
    main()
