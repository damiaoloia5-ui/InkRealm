"""M1 immutable manuscript storage. No automatic acceptance or M0 migration."""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import re
import sqlite3
import uuid


class LibraryError(Exception):
    pass


class SchemaError(LibraryError):
    pass


class IntegrityError(LibraryError):
    pass


SCHEMA_VERSION = 1
DDL = [
    '''CREATE TABLE projects (id TEXT PRIMARY KEY, title TEXT NOT NULL,
       branch_id TEXT NOT NULL, active_revision INTEGER NOT NULL DEFAULT 0)''',
    '''CREATE TABLE chapters (id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id),
       document_id TEXT NOT NULL UNIQUE, title TEXT NOT NULL, position INTEGER NOT NULL,
       UNIQUE(project_id, position), UNIQUE(project_id, id))''',
    '''CREATE TABLE versions (id TEXT PRIMARY KEY, project_id TEXT NOT NULL,
       chapter_id TEXT NOT NULL, parent_id TEXT, content_hash TEXT NOT NULL,
       status TEXT NOT NULL CHECK(status IN ('original','candidate')), created_by TEXT NOT NULL,
       created_at TEXT NOT NULL, UNIQUE(project_id, chapter_id, id),
       FOREIGN KEY(project_id, chapter_id) REFERENCES chapters(project_id, id),
       FOREIGN KEY(project_id, chapter_id, parent_id) REFERENCES versions(project_id, chapter_id, id))''',
    '''CREATE TRIGGER versions_no_update BEFORE UPDATE ON versions
       BEGIN SELECT RAISE(ABORT, 'versions are immutable'); END''',
    '''CREATE TRIGGER versions_no_delete BEFORE DELETE ON versions
       BEGIN SELECT RAISE(ABORT, 'versions are immutable'); END''',
]


class Library:
    def __init__(self, directory: Path):
        self.directory = Path(directory).resolve()
        # Never silently turn a prototype folder into the formal library.
        if (self.directory / 'prototype.sqlite3').exists():
            raise SchemaError('请选择独立正式资料目录；M0 原型迁移尚未实现。')
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / 'library.sqlite3'
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version not in (0, SCHEMA_VERSION):
                raise SchemaError('数据库版本不受支持，拒绝升级或降级写入。')
            if version == 0:
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone():
                    raise SchemaError('未标记版本的已有数据库不能自动初始化。')
                for statement in DDL:
                    db.execute(statement)
                db.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
        with self.connection() as db:
            db.execute('PRAGMA journal_mode=WAL')
        self.blobs = self.directory / 'blobs'
        self.blobs.mkdir(exist_ok=True)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA synchronous=FULL')
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def title(value):
        if not isinstance(value, str) or not value.strip() or len(value) > 200:
            raise LibraryError('名称不能为空，且不得超过 200 字符。')
        return value.strip()

    @staticmethod
    def identifier(value):
        if not isinstance(value, str) or not re.fullmatch('[0-9a-f]{32}', value):
            raise LibraryError('标识无效。')
        return value

    def project(self, db, project_id):
        self.identifier(project_id)
        row = db.execute('SELECT * FROM projects WHERE id=?', (project_id,)).fetchone()
        if row is None:
            raise LibraryError('作品不存在。')
        return row

    def chapter(self, db, project_id, chapter_id):
        self.project(db, project_id)
        row = db.execute('SELECT * FROM chapters WHERE project_id=? AND id=?',
                         (project_id, chapter_id)).fetchone()
        if row is None:
            raise LibraryError('章节不属于该作品。')
        return row

    def create_project(self, title):
        project_id = uuid.uuid4().hex
        with self.connection() as db:
            db.execute('INSERT INTO projects VALUES (?,?,?,0)',
                       (project_id, self.title(title), uuid.uuid4().hex))
        return project_id

    def create_chapter(self, project_id, title):
        chapter_id = uuid.uuid4().hex
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            self.project(db, project_id)
            position = db.execute('SELECT coalesce(max(position),0)+1 FROM chapters WHERE project_id=?',
                                  (project_id,)).fetchone()[0]
            db.execute('INSERT INTO chapters VALUES (?,?,?,?,?)',
                       (chapter_id, project_id, uuid.uuid4().hex, self.title(title), position))
        return chapter_id

    def list_projects(self):
        with self.connection() as db:
            return [dict(row) for row in db.execute('SELECT * FROM projects ORDER BY rowid')]

    def list_chapters(self, project_id):
        with self.connection() as db:
            self.project(db, project_id)
            return [dict(row) for row in db.execute(
                'SELECT * FROM chapters WHERE project_id=? ORDER BY position', (project_id,))]

    def blob_path(self, project_id, digest):
        self.identifier(project_id)
        if not re.fullmatch('[0-9a-f]{64}', digest):
            raise IntegrityError('正文 hash 无效。')
        path = self.blobs / project_id / digest
        if not path.resolve().is_relative_to(self.blobs.resolve()):
            raise IntegrityError('正文路径越界。')
        return path

    def read_blob(self, project_id, digest):
        path = self.blob_path(project_id, digest)
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise IntegrityError('正文文件缺失或不可读。') from exc
        if hashlib.sha256(data).hexdigest() != digest:
            raise IntegrityError('正文文件校验失败，拒绝返回损坏内容。')
        return data

    def write_blob(self, project_id, data):
        digest = hashlib.sha256(data).hexdigest()
        target = self.blob_path(project_id, digest)
        target.parent.mkdir(exist_ok=True)
        if target.exists():
            if self.read_blob(project_id, digest) != data:
                raise IntegrityError('正文内容不匹配。')
            return digest
        temporary = target.parent / ('.pending-' + uuid.uuid4().hex)
        with temporary.open('xb') as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        if hashlib.sha256(temporary.read_bytes()).hexdigest() != digest:
            raise IntegrityError('临时正文校验失败，未提交版本。')
        # Writers are serialized by BEGIN IMMEDIATE; publish only after the file is durable.
        try:
            os.rename(temporary, target)
        except FileExistsError:
            self.read_blob(project_id, digest)
            temporary.unlink()
        return digest

    def add_version(self, project_id, chapter_id, data: bytes, *, parent_id=None,
                    status='candidate', created_by='author'):
        if not isinstance(data, bytes):
            raise LibraryError('正文必须以原始 bytes 提交。')
        if status not in ('original', 'candidate') or not created_by.strip():
            raise LibraryError('只允许原件或候选版本；作者接受事务尚未开放。')
        if status == 'original' and parent_id is not None:
            raise LibraryError('原件不能引用父版本。')
        version_id = uuid.uuid4().hex
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            chapter = self.chapter(db, project_id, chapter_id)
            if parent_id is not None and db.execute(
                    'SELECT 1 FROM versions WHERE project_id=? AND chapter_id=? AND id=?',
                    (project_id, chapter_id, parent_id)).fetchone() is None:
                raise LibraryError('父版本不属于该章节。')
            digest = self.write_blob(project_id, data)
            db.execute('INSERT INTO versions VALUES (?,?,?,?,?,?,?,?)',
                       (version_id, project_id, chapter_id, parent_id, digest, status,
                        created_by, datetime.now(timezone.utc).isoformat()))
        return {'id': version_id, 'document_id': chapter['document_id'], 'content_hash': digest,
                'status': status, 'project_id': project_id, 'chapter_id': chapter_id}

    def read_version(self, project_id, chapter_id, version_id):
        with self.connection() as db:
            self.chapter(db, project_id, chapter_id)
            row = db.execute('SELECT * FROM versions WHERE project_id=? AND chapter_id=? AND id=?',
                             (project_id, chapter_id, version_id)).fetchone()
            if row is None:
                raise LibraryError('版本不属于该章节。')
        return self.read_blob(project_id, row['content_hash'])

    def list_versions(self, project_id, chapter_id):
        with self.connection() as db:
            self.chapter(db, project_id, chapter_id)
            return [dict(row) for row in db.execute(
                'SELECT * FROM versions WHERE project_id=? AND chapter_id=? ORDER BY rowid',
                (project_id, chapter_id))]

    def audit(self):
        """Report recovery work without mutating originals or accepting candidates."""
        with self.connection() as db:
            rows = db.execute('SELECT DISTINCT project_id,content_hash FROM versions').fetchall()
            database = [row[0] for row in db.execute('PRAGMA integrity_check')]
            foreign_keys = [tuple(row) for row in db.execute('PRAGMA foreign_key_check')]
        referenced, damaged = set(), []
        for row in rows:
            relative = row['project_id'] + '/' + row['content_hash']
            referenced.add(relative)
            try:
                self.read_blob(row['project_id'], row['content_hash'])
            except IntegrityError:
                damaged.append(relative)
        files = {p.relative_to(self.blobs).as_posix() for p in self.blobs.glob('*/*') if p.is_file()}
        pending = sorted(p for p in files if p.split('/')[-1].startswith('.pending-'))
        unreferenced = sorted(files - referenced - set(pending))
        return {'database': database, 'foreign_keys': foreign_keys, 'damaged': damaged,
                'unreferenced': unreferenced, 'pending': pending,
                'recovery_required': bool(damaged or pending or unreferenced or foreign_keys or database != ['ok']),
                'healthy': database == ['ok'] and not foreign_keys and not damaged}
