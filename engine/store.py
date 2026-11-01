"""Small durable prototype store; no formal canon or AI acceptance yet."""
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import hashlib
from engine import database as sqlite3
import uuid


PROTOTYPE_DDL = '''
                CREATE TABLE IF NOT EXISTS books (
                    id TEXT PRIMARY KEY, title TEXT NOT NULL, premise TEXT NOT NULL,
                    color TEXT NOT NULL, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS drafts (
                    book_id TEXT PRIMARY KEY REFERENCES books(id), revision INTEGER NOT NULL,
                    content TEXT NOT NULL, content_hash TEXT NOT NULL, saved_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS revisions (
                    book_id TEXT NOT NULL, revision INTEGER NOT NULL, content TEXT NOT NULL,
                    content_hash TEXT NOT NULL, saved_at TEXT NOT NULL,
                    PRIMARY KEY(book_id, revision));
                CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            '''


class Conflict(Exception):
    pass


class Store:
    def __init__(self, directory: Path):
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / 'prototype.sqlite3'
        with self.connection() as db:
            db.executescript(PROTOTYPE_DDL)
            db.execute('INSERT OR IGNORE INTO metadata VALUES (?, ?)',
                       ('host_id', 'urn:uuid:' + str(uuid.uuid4())))

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA synchronous=FULL')
        try:
            with db:
                yield db
        finally:
            db.close()

    def host_id(self):
        with self.connection() as db:
            return db.execute("SELECT value FROM metadata WHERE key='host_id'").fetchone()[0]

    def books(self):
        with self.connection() as db:
            return [dict(row) for row in db.execute('''
                SELECT b.*, d.revision, d.saved_at, length(d.content) AS characters
                FROM books b JOIN drafts d ON b.id=d.book_id ORDER BY b.created_at DESC
            ''')]

    def create(self, title, premise):
        book_id = uuid.uuid4().hex
        now = datetime.now(timezone.utc).isoformat()
        digest = hashlib.sha256(b'').hexdigest()
        with self.connection() as db:
            count = db.execute('SELECT count(*) FROM books').fetchone()[0]
            color = ['#285851', '#684840', '#3a4b65', '#6b5d3d'][count % 4]
            db.execute('INSERT INTO books VALUES (?,?,?,?,?)', (book_id, title, premise, color, now))
            db.execute('INSERT INTO drafts VALUES (?,?,?,?,?)', (book_id, 0, '', digest, now))
            db.execute('INSERT INTO revisions VALUES (?,?,?,?,?)', (book_id, 0, '', digest, now))
        return book_id

    def get(self, book_id):
        with self.connection() as db:
            row = db.execute('SELECT * FROM drafts WHERE book_id=?', (book_id,)).fetchone()
            if row is None:
                raise KeyError(book_id)
            return dict(row)

    def save(self, book_id, base_revision, content):
        digest = hashlib.sha256(content.encode('utf-8')).hexdigest()
        now = datetime.now(timezone.utc).isoformat()
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT * FROM drafts WHERE book_id=?', (book_id,)).fetchone()
            if row is None:
                raise KeyError(book_id)
            # Lost ACK may be retried without creating another revision.
            if row['content_hash'] == digest and row['content'] == content:
                return dict(row)
            if row['revision'] != base_revision:
                raise Conflict('草稿已被另一处修改。当前输入仍保留，请先导出恢复副本。')
            revision = base_revision + 1
            db.execute('INSERT INTO revisions VALUES (?,?,?,?,?)',
                       (book_id, revision, content, digest, now))
            db.execute('UPDATE drafts SET revision=?,content=?,content_hash=?,saved_at=? WHERE book_id=?',
                       (revision, content, digest, now, book_id))
        return {'book_id': book_id, 'revision': revision, 'content': content,
                'content_hash': digest, 'saved_at': now}
