"""Copy a local library snapshot into a clean Kyma workspace in one SQLite transaction.

Run inside the backend Pod after staging a consistent source snapshot on its PVC.
The target database must already exist, have only the seeded agents, and have a backup.
Encrypted connection secrets require a separate key migration and are rejected here.
"""
import argparse
import sqlite3
from contextlib import closing
from pathlib import Path

TABLES = ('entries', 'connections', 'external_tools', 'workflows')


def columns(db, table):
    return [row[1] for row in db.execute(f'PRAGMA table_info({table})')]


def migrate(source_path: Path, target_path: Path, backup_path: Path):
    if not source_path.is_file() or not target_path.is_file() or not backup_path.is_file():
        raise RuntimeError('Source, target, and target backup must all exist.')
    with closing(sqlite3.connect(f'file:{source_path}?mode=ro', uri=True)) as source, \
         closing(sqlite3.connect(target_path, timeout=30)) as target:
        if source.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise RuntimeError('Source database integrity check failed.')
        if source.execute("SELECT COUNT(*) FROM connections WHERE secret <> ''").fetchone()[0]:
            raise RuntimeError('Source has encrypted credentials; migrate the key separately.')
        if target.execute("SELECT COUNT(*) FROM connections WHERE secret <> ''").fetchone()[0]:
            raise RuntimeError('Target has encrypted credentials; migration stopped.')
        if {row[0] for row in target.execute('SELECT id FROM entries')} != {'calculation', 'rules'}:
            raise RuntimeError('Target contains non-default agents; migration stopped.')
        for table in TABLES[1:]:
            if target.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]:
                raise RuntimeError(f'Target {table} table is not empty; migration stopped.')
        for table in TABLES:
            if set(columns(source, table)) != set(columns(target, table)):
                raise RuntimeError(f'{table} schema differs; migration stopped.')
        with target:
            target.execute('BEGIN IMMEDIATE')
            for table in TABLES:
                names = columns(target, table)
                fields = ', '.join(names)
                placeholders = ', '.join('?' for _ in names)
                rows = source.execute(f'SELECT {fields} FROM {table}').fetchall()
                target.execute(f'DELETE FROM {table}')
                target.executemany(f'INSERT INTO {table} ({fields}) VALUES ({placeholders})', rows)
        if target.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise RuntimeError('Target database integrity check failed after migration.')
        print('Migration complete:', ' '.join(
            f'{table}={target.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]}' for table in TABLES))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('source', type=Path)
    parser.add_argument('target', type=Path)
    parser.add_argument('backup', type=Path)
    args = parser.parse_args()
    migrate(args.source, args.target, args.backup)
