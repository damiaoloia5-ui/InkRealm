"""M1 immutable manuscript storage. No automatic acceptance or M0 migration."""
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
from engine import database as sqlite3
from engine.secure_storage import read_file, protect_file
import uuid
from engine.preference_schema import PREFERENCE_DDL
from engine.document_schema import DOCUMENT_DDL, DOCUMENT_BLOB_QUERY
from engine.memory_schema import MEMORY_DDL
from engine.plan_schema import PLAN_DDL
from engine.readiness_schema import READINESS_DDL, seed_existing, invalidate
from engine.rebuild_review_schema import REBUILD_REVIEW_DDL
from engine.retirement_schema import RETIREMENT_DDL
from engine.ready_release_schema import READY_RELEASE_DDL
from engine.scene_candidate_schema import SCENE_CANDIDATE_DDL
from engine.refinement_schema import REFINEMENT_DDL
from engine.detection_schema import DETECTION_DDL, DETECTION_BLOB_QUERY
from engine.detection_attempt_schema import ATTEMPT_DDL
from engine.longform_schema import LONGFORM_DDL, LONGFORM_BLOB_QUERY
from engine.article_revision_schema import replace_version_table, backfill_article_versions
from engine.world_schema import WORLD_DDL


class LibraryError(Exception):
    pass


class SchemaError(LibraryError):
    pass


class IntegrityError(LibraryError):
    pass


class RevisionConflict(LibraryError):
    pass


SCHEMA_VERSION = 18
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

ACCEPTANCE_DDL = [
    '''CREATE TABLE chapter_heads (project_id TEXT NOT NULL, chapter_id TEXT NOT NULL,
       version_id TEXT, PRIMARY KEY(project_id, chapter_id),
       FOREIGN KEY(project_id,chapter_id) REFERENCES chapters(project_id,id),
       FOREIGN KEY(project_id,chapter_id,version_id) REFERENCES versions(project_id,chapter_id,id))''',
    '''CREATE TABLE acceptance_events (id TEXT PRIMARY KEY, project_id TEXT NOT NULL,
       chapter_id TEXT NOT NULL, revision INTEGER NOT NULL, request_id TEXT NOT NULL,
       fingerprint TEXT NOT NULL, operation TEXT NOT NULL CHECK(operation IN ('accept','withdraw')),
       previous_version TEXT, version_id TEXT, target_event TEXT REFERENCES acceptance_events(id),
       review TEXT NOT NULL, created_at TEXT NOT NULL,
       UNIQUE(project_id,revision), UNIQUE(project_id,request_id),
       FOREIGN KEY(project_id,chapter_id) REFERENCES chapters(project_id,id),
       FOREIGN KEY(project_id,chapter_id,previous_version) REFERENCES versions(project_id,chapter_id,id),
       FOREIGN KEY(project_id,chapter_id,version_id) REFERENCES versions(project_id,chapter_id,id))''',
    '''CREATE TRIGGER acceptance_no_update BEFORE UPDATE ON acceptance_events
       BEGIN SELECT RAISE(ABORT,'acceptance events are immutable'); END''',
    '''CREATE TRIGGER acceptance_no_delete BEFORE DELETE ON acceptance_events
       BEGIN SELECT RAISE(ABORT,'acceptance events are immutable'); END''',
]


DRAFT_DDL = [
    '''CREATE TABLE draft_sessions (id TEXT PRIMARY KEY, project_id TEXT NOT NULL,
       chapter_id TEXT NOT NULL, document_id TEXT NOT NULL REFERENCES chapters(document_id),
       branch_id TEXT NOT NULL, base_accepted_revision INTEGER NOT NULL CHECK(base_accepted_revision>=0),
       base_version_id TEXT, writer_session_id TEXT NOT NULL,
       writer_kind TEXT NOT NULL CHECK(writer_kind IN ('author','model')),
       edit_seq INTEGER NOT NULL DEFAULT 0, ack_seq INTEGER NOT NULL DEFAULT 0,
       content_hash TEXT, persisted_at TEXT, composition_pending INTEGER NOT NULL DEFAULT 0 CHECK(composition_pending=0),
       CHECK(edit_seq=ack_seq AND ack_seq>=0),
       CHECK((ack_seq=0 AND content_hash IS NULL AND persisted_at IS NULL) OR
             (ack_seq>0 AND content_hash IS NOT NULL AND persisted_at IS NOT NULL)),
       UNIQUE(project_id,chapter_id,id),
       FOREIGN KEY(project_id,chapter_id) REFERENCES chapters(project_id,id),
       FOREIGN KEY(project_id,chapter_id,base_version_id) REFERENCES versions(project_id,chapter_id,id))''',
    '''CREATE TABLE draft_saves (project_id TEXT NOT NULL, chapter_id TEXT NOT NULL,
       draft_id TEXT NOT NULL, edit_seq INTEGER NOT NULL CHECK(edit_seq>0),
       content_hash TEXT NOT NULL, persisted_at TEXT NOT NULL,
       PRIMARY KEY(project_id,chapter_id,draft_id,edit_seq),
       FOREIGN KEY(project_id,chapter_id,draft_id) REFERENCES draft_sessions(project_id,chapter_id,id))''',
    '''CREATE TABLE draft_recoveries (project_id TEXT NOT NULL, chapter_id TEXT NOT NULL,
       draft_id TEXT NOT NULL, edit_seq INTEGER NOT NULL, version_id TEXT NOT NULL,
       PRIMARY KEY(project_id,chapter_id,draft_id,edit_seq),
       FOREIGN KEY(project_id,chapter_id,draft_id,edit_seq) REFERENCES draft_saves(project_id,chapter_id,draft_id,edit_seq),
       FOREIGN KEY(project_id,chapter_id,version_id) REFERENCES versions(project_id,chapter_id,id))''',
    '''CREATE TRIGGER draft_identity_no_update BEFORE UPDATE OF id,project_id,chapter_id,document_id,
       branch_id,base_accepted_revision,base_version_id,writer_session_id,writer_kind ON draft_sessions
       BEGIN SELECT RAISE(ABORT,'draft identity is immutable'); END''',
    '''CREATE TRIGGER draft_no_delete BEFORE DELETE ON draft_sessions
       BEGIN SELECT RAISE(ABORT,'draft sessions are retained'); END''',
    '''CREATE TRIGGER draft_saves_no_update BEFORE UPDATE ON draft_saves
       BEGIN SELECT RAISE(ABORT,'draft receipts are immutable'); END''',
    '''CREATE TRIGGER draft_saves_no_delete BEFORE DELETE ON draft_saves
       BEGIN SELECT RAISE(ABORT,'draft receipts are immutable'); END''',
    '''CREATE TRIGGER draft_recoveries_no_update BEFORE UPDATE ON draft_recoveries
       BEGIN SELECT RAISE(ABORT,'draft recovery receipts are immutable'); END''',
    '''CREATE TRIGGER draft_recoveries_no_delete BEFORE DELETE ON draft_recoveries
       BEGIN SELECT RAISE(ABORT,'draft recovery receipts are immutable'); END''',
]


class Library:
    def __init__(self, directory: Path, *, upgrade=False):
        self.directory = Path(directory).resolve()
        if any((self.directory / name).exists() for name in ('RESTORE_INCOMPLETE', 'BACKUP_INCOMPLETE', 'COMPLETE')):
            raise IntegrityError('未完成资料或备份包不能直接打开；请恢复到新目录。')
        # Never silently turn a prototype folder into the formal library.
        if (self.directory / 'prototype.sqlite3').exists():
            raise SchemaError('请选择独立正式资料目录；M0 原型迁移尚未实现。')
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / 'library.sqlite3'
        with self.connection() as db:
            if upgrade:db.execute('PRAGMA foreign_keys=OFF')
            db.execute('BEGIN IMMEDIATE')
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version not in (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, SCHEMA_VERSION):
                raise SchemaError('数据库版本不受支持，拒绝升级或降级写入。')
            if 0 < version < SCHEMA_VERSION:
                if not upgrade:
                    raise SchemaError(f'需要显式 migrate 升级 v{version}；升级前将保存完整快照。')
                backup_dir = self.directory / 'schema-backups'
                backup_dir.mkdir(exist_ok=True)
                from engine.library_backup import create_backup
                # Hold writers until the database and every referenced blob are safe.
                create_backup(self.directory, backup_dir / (f'v{version}-' + uuid.uuid4().hex))
            if version == 0:
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone():
                    raise SchemaError('未标记版本的已有数据库不能自动初始化。')
                for statement in DDL:
                    db.execute(statement)
            if version < 2:
                for statement in ACCEPTANCE_DDL:
                    db.execute(statement)
            if version < 3:
                for statement in DRAFT_DDL:
                    db.execute(statement)
            if version < 4:
                for statement in PREFERENCE_DDL:
                    db.execute(statement)
            if version < 5:
                for statement in DOCUMENT_DDL:
                    db.execute(statement)
            if version < 6:
                for statement in MEMORY_DDL:
                    db.execute(statement)
            if version < 7:
                for statement in PLAN_DDL:
                    db.execute(statement)
            if version < 8:
                for statement in READINESS_DDL:
                    db.execute(statement)
                seed_existing(db)
            if version < 9:
                for statement in REBUILD_REVIEW_DDL:
                    db.execute(statement)
            if version < 10:
                for statement in RETIREMENT_DDL:
                    db.execute(statement)
            if version < 11:
                for statement in READY_RELEASE_DDL:
                    db.execute(statement)
            if version < 12:
                for statement in SCENE_CANDIDATE_DDL:
                    db.execute(statement)
            if version < 13:
                for statement in REFINEMENT_DDL:
                    db.execute(statement)
            if version < 14:
                for statement in DETECTION_DDL:
                    db.execute(statement)
            if version < 15:
                for statement in ATTEMPT_DDL:
                    db.execute(statement)
            if version < 16:
                for statement in LONGFORM_DDL:
                    db.execute(statement)
            if version < 17:
                replace_version_table(db)
                try:backfill_article_versions(db)
                except (ValueError,KeyError,TypeError) as exc:
                    raise IntegrityError('旧文章接受记录不完整，已回滚升级并保留升级前备份。') from exc
                if db.execute('PRAGMA foreign_key_check').fetchone():
                    raise IntegrityError('文章版本升级的引用检查失败，已回滚升级。')
            if version < 18:
                for statement in WORLD_DDL:db.execute(statement)
            if version < SCHEMA_VERSION:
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
            data = read_file(path)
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
            file.write(protect_file(temporary, data))
            file.flush()
            os.fsync(file.fileno())
        if hashlib.sha256(read_file(temporary)).hexdigest() != digest:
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
            raise LibraryError('导入只允许原件或候选；正式稿通过独立接受事务推进。')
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

    def acceptance_state(self, project_id, chapter_id):
        with self.connection() as db:
            db.execute('BEGIN')
            project = self.project(db, project_id)
            self.chapter(db, project_id, chapter_id)
            head = db.execute('SELECT version_id FROM chapter_heads WHERE project_id=? AND chapter_id=?',
                              (project_id, chapter_id)).fetchone()
            events = [dict(row) for row in db.execute(
                'SELECT * FROM acceptance_events WHERE project_id=? AND chapter_id=? ORDER BY revision',
                (project_id, chapter_id))]
        return {'base_revision': project['active_revision'],
                'current_version': head['version_id'] if head else None, 'events': events}

    def accept(self, project_id, chapter_id, version_id, *, base_revision,
               expected_current_version, candidate_hash, review, request_id, author_confirmed=False):
        if (not isinstance(review, dict) or review.get('decision') != 'approved'
                or review.get('reviewer') != 'author' or review.get('reviewed_hash') != candidate_hash):
            raise LibraryError('需要作者对当前候选 hash 的明确审查确认。')
        return self._change_head(project_id, chapter_id, 'accept', version_id,
                                 base_revision, expected_current_version, candidate_hash,
                                 review, request_id, author_confirmed)

    def withdraw(self, project_id, chapter_id, event_id, *, base_revision,
                 expected_current_version, reason, request_id, author_confirmed=False):
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 2000:
            raise LibraryError('撤回必须填写原因（最多 2000 字符）。')
        return self._change_head(project_id, chapter_id, 'withdraw', event_id,
                                 base_revision, expected_current_version, None,
                                 {'reason': reason}, request_id, author_confirmed)

    def refinement_ancestor(self, db, project_id, chapter_id, version_id):
        seen = set()
        while version_id is not None:
            if version_id in seen or len(seen) > 1024: raise IntegrityError('版本父链循环或过长。')
            seen.add(version_id)
            if db.execute("SELECT 1 FROM acceptance_events WHERE project_id=? AND chapter_id=? AND version_id=? AND operation='accept'", (project_id, chapter_id, version_id)).fetchone():
                return None
            bound = db.execute('SELECT * FROM refinement_candidates WHERE project_id=? AND chapter_id=? AND chapter_version_id=?', (project_id, chapter_id, version_id)).fetchone()
            if bound: return dict(bound)
            row = db.execute('SELECT parent_id FROM versions WHERE project_id=? AND chapter_id=? AND id=?', (project_id, chapter_id, version_id)).fetchone()
            if row is None: raise LibraryError('版本父链不属于本章节。')
            version_id = row['parent_id']
        return None

    def scene_ancestor(self, db, project_id, chapter_id, version_id):
        current=version_id
        for _ in range(4096):
            if current is None: return None
            # An accepted ancestor is now an author-editable manuscript baseline.
            if current!=version_id and db.execute("SELECT 1 FROM acceptance_events WHERE project_id=? AND chapter_id=? "
                    "AND version_id=? AND operation='accept' LIMIT 1",(project_id,chapter_id,current)).fetchone():
                return None
            bound=db.execute('SELECT * FROM scene_candidates WHERE project_id=? AND chapter_id=? AND version_id=?',
                             (project_id,chapter_id,current)).fetchone()
            if bound: return dict(bound)
            row=db.execute('SELECT parent_id FROM versions WHERE project_id=? AND chapter_id=? AND id=?',
                           (project_id,chapter_id,current)).fetchone()
            if row is None: raise LibraryError('候选祖先版本不存在。')
            current=row['parent_id']
        raise LibraryError('候选祖先链超过检查上限。')

    def batch_ancestor(self, db, project_id, chapter_id, version_id):
        seen=set()
        while version_id is not None:
            if version_id in seen or len(seen)>4096: raise IntegrityError('批次候选父链循环或过长。')
            seen.add(version_id)
            if db.execute("SELECT 1 FROM acceptance_events WHERE project_id=? AND chapter_id=? AND version_id=? AND operation='accept'",
                    (project_id,chapter_id,version_id)).fetchone(): return None
            bound=db.execute('SELECT * FROM longform_outputs WHERE project_id=? AND chapter_id=? AND chapter_version_id=?',
                (project_id,chapter_id,version_id)).fetchone()
            if bound: return dict(bound)
            row=db.execute('SELECT parent_id FROM versions WHERE project_id=? AND chapter_id=? AND id=?',
                (project_id,chapter_id,version_id)).fetchone()
            if row is None: raise LibraryError('批次候选父链不属于本章节。')
            version_id=row['parent_id']
        return None

    def _change_head(self, project_id, chapter_id, operation, target, base_revision,
                     expected, digest, review, request_id, author_confirmed, *, scene_guard=None, refinement_guard=None,
                     batch_guard=None, _db=None):
        if author_confirmed is not True:
            raise LibraryError('未确认作者操作；候选不会自动接受。')
        if type(base_revision) is not int or base_revision < 0:
            raise LibraryError('base_revision 必须为非负整数。')
        self.identifier(request_id)
        payload = json.dumps([chapter_id, operation, target, base_revision, expected, digest, review],
                             sort_keys=True, ensure_ascii=False, separators=(',', ':'))
        fingerprint = hashlib.sha256(payload.encode()).hexdigest()
        with (self.connection() if _db is None else nullcontext(_db)) as db:
            if _db is None: db.execute('BEGIN IMMEDIATE')
            project = self.project(db, project_id)
            self.chapter(db, project_id, chapter_id)
            previous = db.execute('SELECT * FROM acceptance_events WHERE project_id=? AND request_id=?',
                                  (project_id, request_id)).fetchone()
            if previous:
                if previous['fingerprint'] != fingerprint:
                    raise RevisionConflict('该请求 ID 已用于不同操作。')
                return dict(previous)  # Historical receipt, not a claim about the current head.
            head = db.execute('SELECT version_id FROM chapter_heads WHERE project_id=? AND chapter_id=?',
                              (project_id, chapter_id)).fetchone()
            current = head['version_id'] if head else None
            if project['active_revision'] != base_revision or current != expected:
                raise RevisionConflict('正式稿已变化，请重新读取并审查；未覆盖当前稿。')
            target_event = None
            new_version = target
            if operation == 'withdraw':
                last = db.execute('SELECT * FROM acceptance_events WHERE project_id=? AND chapter_id=? '
                                  'ORDER BY revision DESC LIMIT 1', (project_id, chapter_id)).fetchone()
                if not last or last['id'] != target or last['operation'] != 'accept':
                    raise RevisionConflict('只能撤回该章节最近一次仍生效的接受。')
                target_event, new_version = target, last['previous_version']
            if new_version is not None:
                version = db.execute('SELECT * FROM versions WHERE project_id=? AND chapter_id=? AND id=?',
                                     (project_id, chapter_id, new_version)).fetchone()
                if version is None:
                    raise LibraryError('版本不属于该章节。')
                if operation == 'accept' and version['content_hash'] != digest:
                    raise RevisionConflict('候选 hash 与已审查内容不一致。')
                self.read_blob(project_id, version['content_hash'])
                if operation == 'accept':
                    batched=self.batch_ancestor(db,project_id,chapter_id,new_version)
                    if batched is not None:
                        if batch_guard is None: raise LibraryError('多章精修候选须经过批次回读与接受入口。')
                        batch_guard(db,batched)
                    refined = self.refinement_ancestor(db, project_id, chapter_id, new_version)
                    if refined is not None:
                        if refinement_guard is None: raise LibraryError('精修候选须经过来源绑定的精修接受入口。')
                        refinement_guard(db, refined)
                    provenance=self.scene_ancestor(db,project_id,chapter_id,new_version)
                    if provenance is not None:
                        if scene_guard is None: raise LibraryError('生成候选须经过来源绑定的场景接受入口。')
                        scene_guard(db,provenance)
            if operation == 'accept' and new_version == current:
                raise RevisionConflict('该版本已是正式稿，无需重复接受。')
            event_id, revision = uuid.uuid4().hex, base_revision + 1
            db.execute('INSERT INTO acceptance_events VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                       (event_id, project_id, chapter_id, revision, request_id, fingerprint,
                        operation, current, new_version, target_event,
                        json.dumps(review, ensure_ascii=False, sort_keys=True),
                        datetime.now(timezone.utc).isoformat()))
            db.execute('INSERT INTO chapter_heads VALUES (?,?,?) ON CONFLICT(project_id,chapter_id) '
                       'DO UPDATE SET version_id=excluded.version_id', (project_id, chapter_id, new_version))
            changed = db.execute('UPDATE projects SET active_revision=? WHERE id=? AND active_revision=?',
                                 (revision, project_id, base_revision))
            if changed.rowcount != 1:
                raise RevisionConflict('作品修订冲突。')
            memory = db.execute('SELECT revision FROM memory_heads WHERE project_id=? AND branch_id=?',
                                (project_id, project['branch_id'])).fetchone()
            chapter = self.chapter(db, project_id, chapter_id)
            invalidate(db, project_id, project['branch_id'], revision=revision,
                       memory_revision=memory['revision'] if memory else 0, dirty_from=chapter['position'],
                       cause='manuscript_'+operation, source_ref=event_id)
            receipt = dict(db.execute('SELECT * FROM acceptance_events WHERE id=?', (event_id,)).fetchone())
        return receipt

    def audit(self):
        """Report recovery work without mutating originals or accepting candidates."""
        with self.connection() as db:
            rows = db.execute('SELECT project_id,content_hash FROM versions UNION '
                              'SELECT project_id,content_hash FROM draft_saves UNION ' + DOCUMENT_BLOB_QUERY +
                              ' UNION SELECT project_id,content_hash FROM refinement_candidates UNION ' + DETECTION_BLOB_QUERY +
                              ' UNION ' + LONGFORM_BLOB_QUERY).fetchall()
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
