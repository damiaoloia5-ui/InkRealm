"""Indexed SQLCipher runtime; lazy mappings preserve the serialized policy API."""
from collections.abc import MutableMapping
from contextlib import contextmanager
import json
import os
import zlib

from sqlcipher3 import dbapi2 as sql
from engine.credential_vault import VaultFailure


class Records(MutableMapping):
    def __init__(self, ledger, table, db=None):
        self.ledger, self.table, self.db = ledger, table, db
        self.cache, self.deleted = {}, set()

    def __getitem__(self, key):
        if key in self.deleted: raise KeyError(key)
        if key not in self.cache:
            with self.ledger.connection(self.db) as db:
                row = db.execute(f'SELECT payload FROM {self.table} WHERE id=?', (key,)).fetchone()
            if row is None: raise KeyError(key)
            self.cache[key] = json.loads(zlib.decompress(row[0]))
        return self.cache[key]

    def __setitem__(self, key, value): self.deleted.discard(key); self.cache[key] = value
    def __delitem__(self, key): self[key]; self.deleted.add(key); self.cache.pop(key, None)
    def __iter__(self):
        with self.ledger.connection(self.db) as db:
            keys = {row[0] for row in db.execute(f'SELECT id FROM {self.table}')}
        return iter((keys | self.cache.keys()) - self.deleted)
    def __len__(self):
        with self.ledger.connection(self.db) as db:
            count = db.execute(f'SELECT count(*) FROM {self.table}').fetchone()[0]
            existing = {k for k in self.cache.keys() | self.deleted if db.execute(f'SELECT 1 FROM {self.table} WHERE id=?', (k,)).fetchone()}
        return count + len(self.cache.keys() - existing) - len(self.deleted & existing)

    def select(self, **filters):
        if self.table != 'calls' or set(filters) - {'budget_id', 'connection_id', 'request_key', 'state'}:
            raise ValueError('unsupported ledger query')
        where = ' AND '.join(f'{key}=?' for key in filters) or '1'
        with self.ledger.connection(self.db) as db:
            keys = [row[0] for row in db.execute('SELECT id FROM calls WHERE ' + where, tuple(filters.values()))]
        for key in dict.fromkeys([*keys, *self.cache]):
            if key in self.deleted: continue
            value = self[key]
            if all(value.get(k) == v for k, v in filters.items()): yield value

    def flush(self, db):
        for key in self.deleted: db.execute(f'DELETE FROM {self.table} WHERE id=?', (key,))
        for key, value in self.cache.items(): self.ledger.put(db, self.table, key, value)
        self.deleted.clear()


class UsageLedger:
    def __init__(self, vault):
        self.vault = vault
        self.path = vault.directory / 'usage.sqlite3'
        self.key_path = vault.directory / 'usage-key.dpapi'

    def _key(self, create=False):
        from engine.secure_storage import atomic_write
        if not self.key_path.exists():
            if not create: raise VaultFailure('调用记录密钥缺失，请保留资料并恢复完整备份。')
            atomic_write(self.key_path, self.vault.protector.protect(os.urandom(32)))
        key = self.vault.protector.unprotect(self.key_path.read_bytes())
        if len(key) != 32: raise VaultFailure('调用记录密钥无效。')
        return key

    @contextmanager
    def connection(self, existing=None, *, create=False):
        if existing is not None:
            yield existing; return
        if not create and not self.path.is_file(): raise VaultFailure('调用记录已丢失，禁止重新创建或自动重发。')
        db = sql.connect(str(self.path), isolation_level=None, timeout=25)
        try:
            db.execute('PRAGMA key = "x\'' + self._key(create).hex() + '\'"')
            db.execute('PRAGMA temp_store=MEMORY'); db.execute('PRAGMA synchronous=FULL')
            if create:
                db.execute('CREATE TABLE IF NOT EXISTS metadata(id INTEGER PRIMARY KEY,payload BLOB NOT NULL)')
                db.execute('CREATE TABLE IF NOT EXISTS budgets(id TEXT PRIMARY KEY,payload BLOB NOT NULL)')
                db.execute('''CREATE TABLE IF NOT EXISTS calls(id TEXT PRIMARY KEY,connection_id TEXT,budget_id TEXT,
                    request_key TEXT,state TEXT,archived INTEGER,payload BLOB NOT NULL)''')
                db.execute('CREATE INDEX IF NOT EXISTS ledger_budget ON calls(budget_id)')
                db.execute('CREATE INDEX IF NOT EXISTS ledger_request ON calls(connection_id,request_key)')
                db.execute('CREATE INDEX IF NOT EXISTS ledger_pending ON calls(connection_id,state)')
            yield db
        except sql.Error as exc: raise VaultFailure('调用记录无法读写，请保留资料并检查磁盘。') from exc
        finally: db.close()

    def load(self, db=None):
        with self.connection(db) as current:
            row = current.execute('SELECT payload FROM metadata WHERE id=1').fetchone()
            if row is None: raise VaultFailure('调用记录迁移未完成，禁止派发。')
            value = json.loads(self.vault.protector.unprotect(row[0]))
        value['calls'], value['budgets'] = Records(self, 'calls', db), Records(self, 'budgets', db)
        return value

    @staticmethod
    def put(db, table, key, value):
        payload = zlib.compress(json.dumps(value, ensure_ascii=False).encode())
        if table == 'calls':
            archived = value.get('state') not in ('reserved', 'dispatched', 'outcome_unknown')
            db.execute('INSERT OR REPLACE INTO calls VALUES(?,?,?,?,?,?,?)',
                       (key, value.get('connection_id'), value.get('budget_id'), value.get('request_key'),
                        value.get('state'), int(archived), payload))
        else: db.execute('INSERT OR REPLACE INTO budgets VALUES(?,?)', (key, payload))

    def save(self, db, value):
        for table in ('calls', 'budgets'):
            records = value[table]
            if isinstance(records, Records): records.flush(db)
            else:
                db.execute(f'DELETE FROM {table}')
                for key, item in records.items(): self.put(db, table, key, item)
        meta = {key: item for key, item in value.items() if key not in ('calls', 'budgets')}
        db.execute('INSERT OR REPLACE INTO metadata VALUES(1,?)',
                   (self.vault.protector.protect(json.dumps(meta, ensure_ascii=False).encode()),))

    def migrate(self, value):
        from engine.secure_storage import atomic_write
        backup = self.vault.directory / 'connections.pre-ledger.dpapi'
        if not backup.exists() and self.vault.path.exists(): atomic_write(backup, self.vault.path.read_bytes())
        with self.connection(create=True) as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                self.save(db, value)
                if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok': raise VaultFailure('调用记录迁移校验失败。')
                db.commit()
            except BaseException: db.rollback(); raise
        # Only after the committed ledger exists: older applications reject v2.
        self.vault._write_file({'version': 2, 'storage': 'indexed-ledger'})


def calls(snapshot, **filters):
    values = snapshot['calls']
    if isinstance(values, Records): return values.select(**filters)
    return (v for v in values.values() if all(v.get(k) == x for k, x in filters.items()))
