"""Encrypted cloud repository with atomic migrations and encrypted snapshots."""
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import stat
import uuid

from sqlcipher3 import dbapi2 as sql
from cloud.settings import Settings


APP_ID = 0x4952434c
SCHEMA = 1
DDL = (
    'CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)',
    '''CREATE TABLE accounts (id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL,
       verified INTEGER NOT NULL DEFAULT 0, disabled INTEGER NOT NULL DEFAULT 0,
       roles TEXT NOT NULL DEFAULT '[]', revision INTEGER NOT NULL DEFAULT 1,
       totp_secret BLOB, totp_counter INTEGER NOT NULL DEFAULT -1, created REAL NOT NULL)''',
    '''CREATE TABLE sessions (id TEXT PRIMARY KEY, token_hash TEXT UNIQUE NOT NULL,
       user_id TEXT NOT NULL REFERENCES accounts(id), revision INTEGER NOT NULL,
       expires REAL NOT NULL, mfa_at REAL, revoked INTEGER NOT NULL DEFAULT 0)''',
    '''CREATE TABLE actions (token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES accounts(id),
       purpose TEXT NOT NULL, expires REAL NOT NULL, used INTEGER NOT NULL DEFAULT 0)''',
    '''CREATE TABLE throttle (scope TEXT PRIMARY KEY, start REAL NOT NULL, count INTEGER NOT NULL)''',
    '''CREATE TABLE audit (sequence INTEGER PRIMARY KEY AUTOINCREMENT, actor TEXT NOT NULL,
       action TEXT NOT NULL, object_id TEXT NOT NULL, outcome TEXT NOT NULL, created REAL NOT NULL)''',
    '''CREATE TABLE documents (kind TEXT NOT NULL, id TEXT NOT NULL, owner TEXT NOT NULL,
       revision INTEGER NOT NULL, state TEXT NOT NULL, payload TEXT NOT NULL,
       created REAL NOT NULL, updated REAL NOT NULL, PRIMARY KEY(kind,id))''',
    '''CREATE TABLE outbox (id TEXT PRIMARY KEY, recipient TEXT NOT NULL, purpose TEXT NOT NULL,
       token TEXT NOT NULL, expires REAL NOT NULL, state TEXT NOT NULL DEFAULT 'pending')''',
)


class StoreError(RuntimeError):
    pass


def safe_path(path):
    path = Path(path).absolute()
    for part in (path, *path.parents):
        if part.exists() or part.is_symlink():
            info = part.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
                raise StoreError('云服务数据路径不能经过链接。')
    return path


class CloudStore:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.root = safe_path(settings.directory)
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = safe_path(self.root / 'cloud.sqlite3')
        existed = self.path.exists()
        with self.transaction(initialize=True) as db:
            app_id = db.execute('PRAGMA application_id').fetchone()[0]
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if app_id == 0 and version == 0:
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone():
                    raise StoreError('未知数据库，拒绝覆盖。')
                for statement in DDL:
                    db.execute(statement)
                db.execute('INSERT INTO metadata VALUES (?,?)', ('environment', settings.environment))
                db.execute(f'PRAGMA application_id={APP_ID}')
                db.execute(f'PRAGMA user_version={SCHEMA}')
            elif app_id != APP_ID or version != SCHEMA:
                raise StoreError('云服务数据库版本不兼容，未改写。')
            self._verify(db)

        from cloud.erasure import replay
        replay(self)
        from cloud.data_export import install
        install(self, backup=existed)

    def _connect(self, path):
        safe_path(path)
        db = sql.connect(str(path), isolation_level=None, timeout=10)
        try:
            if not db.execute('PRAGMA cipher_version').fetchone():
                raise StoreError('数据库加密不可用。')
            db.execute('PRAGMA key = "x\'' + self.settings.encryption_key.hex() + '\'"')
            db.execute('PRAGMA temp_store=MEMORY')
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('PRAGMA synchronous=FULL')
            db.row_factory = sql.Row
            return db
        except BaseException:
            db.close()
            raise

    def _verify(self, db):
        if (db.execute('PRAGMA application_id').fetchone()[0] != APP_ID
                or db.execute('PRAGMA user_version').fetchone()[0] != SCHEMA):
            raise StoreError('云服务数据库标识或版本不匹配。')
        row = db.execute('SELECT value FROM metadata WHERE key=?', ('environment',)).fetchone()
        if not row or row[0] != self.settings.environment:
            raise StoreError('禁止在其他环境打开此数据库。')

    @contextmanager
    def transaction(self, initialize=False):
        if not initialize and not self.path.is_file():
            raise StoreError('数据库已丢失，拒绝静默创建。')
        db = self._connect(self.path)
        try:
            db.execute('BEGIN IMMEDIATE')
            if not initialize:
                self._verify(db)
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def audit(db, actor, action, object_id, outcome='ok', now=None):
        db.execute('INSERT INTO audit(actor,action,object_id,outcome,created) VALUES (?,?,?,?,?)',
                   (actor, action, object_id, outcome, now if now is not None else datetime.now(timezone.utc).timestamp()))

    def backup(self):
        folder = safe_path(self.root / 'backups')
        folder.mkdir(exist_ok=True)
        target = folder / (uuid.uuid4().hex + '.sqlite3')
        source = self._connect(self.path)
        destination = self._connect(target)
        try:
            self._verify(source)
            source.backup(destination)
            self._verify(destination)
            if destination.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise StoreError('备份完整性检查失败。')
        finally:
            source.close()
            destination.close()
        return target

    def restore_copy(self, backup, destination):
        backup = safe_path(backup)
        destination = safe_path(destination)
        if not backup.is_file() or not backup.is_relative_to(self.root / 'backups'):
            raise StoreError('只能恢复当前服务备份目录中的文件。')
        if destination.exists():
            raise StoreError('恢复目标必须是新目录，不能覆盖已有资料。')
        source = self._connect(backup)
        try:
            self._verify(source)
            if source.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise StoreError('备份已损坏。')
            destination.mkdir(parents=True, exist_ok=False)
            target = self._connect(destination / 'cloud.sqlite3')
            try:
                source.backup(target)
                self._verify(target)
                # Restored credentials must not resurrect previously revoked access.
                target.execute('BEGIN IMMEDIATE')
                target.execute('UPDATE sessions SET revoked=1')
                target.execute('UPDATE actions SET used=1')
                target.execute("UPDATE outbox SET state='cancelled'")
                from cloud.erasure import copy_and_purge
                copy_and_purge(self, destination, target)
                target.commit()
            finally:
                target.close()
        finally:
            source.close()
        return destination
