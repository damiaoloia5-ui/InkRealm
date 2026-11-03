"""Encrypted, paged shelf. Content is read only when opening a file."""
import base64
from contextlib import contextmanager
import json
from pathlib import Path
import time
import uuid
import re

from engine import database
from engine.credential_vault import VaultFailure
from engine.library import RevisionConflict, LibraryError
from engine.secure_storage import protector_for, read_file


class ExportStore:
    def __init__(self, directory):
        self.root = Path(directory)
        self.path = self.root / 'exports.sqlite3'

    @contextmanager
    def transaction(self):
        if not protector_for(self.path): raise VaultFailure('请先解锁加密资料库。')
        db = database.connect(self.path, isolation_level=None, timeout=15)
        db.row_factory = database.Row
        try:
            db.execute('PRAGMA synchronous=FULL')
            db.execute('BEGIN IMMEDIATE')
            db.execute('CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,state TEXT NOT NULL,info TEXT NOT NULL)')
            db.execute('''CREATE TABLE IF NOT EXISTS files(id TEXT PRIMARY KEY,name TEXT NOT NULL,mime TEXT NOT NULL,
                size INTEGER NOT NULL,created_at REAL NOT NULL,content BLOB NOT NULL,job TEXT)''')
            db.execute('CREATE INDEX IF NOT EXISTS shelf_order ON files(created_at DESC,id)')
            db.execute('CREATE TABLE IF NOT EXISTS legacy(id TEXT PRIMARY KEY,size INTEGER,modified INTEGER)')
            yield db
            db.commit()
        except BaseException:
            db.rollback(); raise
        finally: db.close()

    @staticmethod
    def insert(db, name, mime, raw, *, identifier=None, job=None, created=None):
        identifier = identifier or uuid.uuid4().hex
        db.execute('INSERT INTO files VALUES(?,?,?,?,?,?,?)',
                   (identifier, name, mime, len(raw), created or time.time(), raw, job))
        return {'id': identifier, 'name': name, 'saved': True}

    def save(self, name, mime, raw, request_id=None):
        if request_id is not None and not re.fullmatch('[0-9a-f]{32}', request_id):
            raise LibraryError('保存请求编号无效。')
        with self.transaction() as db:
            if request_id:
                old = db.execute('SELECT name,mime,content,job FROM files WHERE id=?', (request_id,)).fetchone()
                if old:
                    if old['name'] != name or old['mime'] != mime or old['content'] != raw or old['job'] is not None:
                        raise RevisionConflict('此保存请求已用于其他文件，未覆盖已保存内容。')
                    return {'id': request_id, 'name': name, 'saved': True}
            return self.insert(db, name, mime, raw, identifier=request_id)

    def _legacy(self, db):
        # Preserve originals. A transactional index makes a failed/repeated import safe.
        for path in (self.root / 'exports').glob('*.irdata'):
            stat = path.stat()
            old = db.execute('SELECT size,modified FROM legacy WHERE id=?', (path.stem,)).fetchone()
            if old and tuple(old) == (stat.st_size, stat.st_mtime_ns): continue
            value = json.loads(read_file(path))
            raw = base64.b64decode(value['content'], validate=True)
            db.execute('DELETE FROM files WHERE id=? AND job IS NULL', (path.stem,))
            self.insert(db, value['name'], value['mime'], raw, identifier=path.stem, created=value['created_at'])
            db.execute('INSERT OR REPLACE INTO legacy VALUES(?,?,?)', (path.stem, stat.st_size, stat.st_mtime_ns))

    def list(self, offset=0, limit=50):
        with self.transaction() as db:
            self._legacy(db)
            where = "job IS NULL OR job IN (SELECT id FROM jobs WHERE state='complete')"
            total = db.execute('SELECT count(*) FROM files WHERE ' + where).fetchone()[0]
            rows = db.execute('SELECT id,name,mime,size,created_at FROM files WHERE ' + where +
                              ' ORDER BY created_at DESC,id LIMIT ? OFFSET ?', (limit, offset))
            return {'items': [dict(row) for row in rows], 'total': total, 'offset': offset}

    def read(self, identifier):
        with self.transaction() as db:
            self._legacy(db)
            row = db.execute("SELECT * FROM files WHERE id=? AND (job IS NULL OR job IN (SELECT id FROM jobs WHERE state='complete'))", (identifier,)).fetchone()
            if not row: raise KeyError(identifier)
            value = dict(row); value.pop('job')
            value['content'] = base64.b64encode(value['content']).decode()
            return value
