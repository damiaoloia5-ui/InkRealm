"""Durable draft protocol; no model calls, UI timers, or automatic acceptance."""
from datetime import datetime, timezone
import hashlib
import uuid

from engine.library import LibraryError, RevisionConflict, IntegrityError


class DraftStore:
    def __init__(self, library):
        self.library = library

    @staticmethod
    def sequence(value, *, allow_zero=False):
        if type(value) is not int or value < (0 if allow_zero else 1) or value > 2**53 - 1:
            raise LibraryError('序号必须是安全范围内的整数。')

    def _draft(self, db, project_id, chapter_id, draft_id):
        self.library.chapter(db, project_id, chapter_id)
        self.library.identifier(draft_id)
        row = db.execute('SELECT * FROM draft_sessions WHERE project_id=? AND chapter_id=? AND id=?',
                         (project_id, chapter_id, draft_id)).fetchone()
        if row is None:
            raise LibraryError('草稿不属于该章节。')
        return row

    def _state(self, db, draft):
        project = self.library.project(db, draft['project_id'])
        head = db.execute('SELECT version_id FROM chapter_heads WHERE project_id=? AND chapter_id=?',
                          (draft['project_id'], draft['chapter_id'])).fetchone()
        current = head['version_id'] if head else None
        return {**dict(draft), 'current_revision': project['active_revision'],
                'current_accepted_version': current,
                'base_conflict': project['active_revision'] != draft['base_accepted_revision']
                                 or current != draft['base_version_id']}

    @staticmethod
    def _receipt(receipt, draft):
        return {**dict(receipt), 'ack_seq': receipt['edit_seq'],
                **{key: draft[key] for key in ('document_id', 'branch_id', 'writer_session_id',
                                               'writer_kind', 'base_accepted_revision')}}

    def create(self, project_id, chapter_id, *, draft_id, writer_session_id, writer_kind,
               base_accepted_revision, expected_current_version):
        self.library.identifier(draft_id)
        self.library.identifier(writer_session_id)
        self.sequence(base_accepted_revision, allow_zero=True)
        if writer_kind not in ('author', 'model'):
            raise LibraryError('草稿写者类型无效。')
        with self.library.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            chapter = self.library.chapter(db, project_id, chapter_id)
            project = self.library.project(db, project_id)
            existing = db.execute('SELECT * FROM draft_sessions WHERE id=?', (draft_id,)).fetchone()
            if existing:
                expected = (project_id, chapter_id, writer_session_id, writer_kind,
                            base_accepted_revision, expected_current_version)
                actual = tuple(existing[key] for key in ('project_id', 'chapter_id', 'writer_session_id',
                                                         'writer_kind', 'base_accepted_revision', 'base_version_id'))
                if actual != expected:
                    raise RevisionConflict('草稿 ID 已绑定其他写者或基准。')
                return self._state(db, existing)
            head = db.execute('SELECT version_id FROM chapter_heads WHERE project_id=? AND chapter_id=?',
                              (project_id, chapter_id)).fetchone()
            current = head['version_id'] if head else None
            if project['active_revision'] != base_accepted_revision or current != expected_current_version:
                raise RevisionConflict('正式基准已变化，请重新读取后创建草稿。')
            db.execute('INSERT INTO draft_sessions '
                       '(id,project_id,chapter_id,document_id,branch_id,base_accepted_revision,base_version_id,'
                       'writer_session_id,writer_kind) VALUES (?,?,?,?,?,?,?,?,?)',
                       (draft_id, project_id, chapter_id, chapter['document_id'], project['branch_id'],
                        base_accepted_revision, current, writer_session_id, writer_kind))
            result = self._state(db, self._draft(db, project_id, chapter_id, draft_id))
        return result

    def save(self, project_id, chapter_id, draft_id, data: bytes, *, writer_session_id, writer_kind,
             base_accepted_revision, edit_seq, content_hash, composition_pending=False):
        self.sequence(edit_seq)
        self.sequence(base_accepted_revision, allow_zero=True)
        if composition_pending is not False:
            raise LibraryError('不能保存未提交的输入法组合文本；请提交稳定快照。')
        if not isinstance(data, bytes) or hashlib.sha256(data).hexdigest() != content_hash:
            raise IntegrityError('草稿正文与请求 hash 不一致。')
        with self.library.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            draft = self._draft(db, project_id, chapter_id, draft_id)
            if (draft['writer_session_id'] != writer_session_id or draft['writer_kind'] != writer_kind
                    or draft['base_accepted_revision'] != base_accepted_revision):
                raise RevisionConflict('写者或草稿基准不匹配；请保留原缓冲。')
            previous = db.execute('SELECT * FROM draft_saves WHERE project_id=? AND chapter_id=? AND draft_id=? AND edit_seq=?',
                                  (project_id, chapter_id, draft_id, edit_seq)).fetchone()
            if previous:
                if previous['content_hash'] != content_hash:
                    raise RevisionConflict('同一编辑序号不能保存不同内容。')
                self.library.read_blob(project_id, content_hash)
                result = {'ack': self._receipt(previous, draft), 'state': self._state(db, draft)}
            else:
                if edit_seq <= draft['ack_seq']:
                    raise RevisionConflict('旧序号不能倒写草稿。')
                digest = self.library.write_blob(project_id, data)
                persisted_at = datetime.now(timezone.utc).isoformat()
                db.execute('INSERT INTO draft_saves VALUES (?,?,?,?,?,?)',
                           (project_id, chapter_id, draft_id, edit_seq, digest, persisted_at))
                db.execute('UPDATE draft_sessions SET edit_seq=?,ack_seq=?,content_hash=?,persisted_at=? WHERE id=?',
                           (edit_seq, edit_seq, digest, persisted_at, draft_id))
                receipt = dict(db.execute('SELECT * FROM draft_saves WHERE project_id=? AND chapter_id=? AND draft_id=? AND edit_seq=?',
                                          (project_id, chapter_id, draft_id, edit_seq)).fetchone())
                result = {'ack': self._receipt(receipt, draft),
                          'state': self._state(db, self._draft(db, project_id, chapter_id, draft_id))}
        # Do not deliver ACK before the context manager commits successfully.
        return result

    def state(self, project_id, chapter_id, draft_id):
        with self.library.connection() as db:
            db.execute('BEGIN')
            draft = self._draft(db, project_id, chapter_id, draft_id)
            result = self._state(db, draft)
            result['recoverable'] = False
            if draft['content_hash'] is not None:
                try:
                    self.library.read_blob(project_id, draft['content_hash'])
                    result['recoverable'] = True
                except IntegrityError:
                    result['integrity_error'] = '草稿正文损坏或缺失。'
        return result

    def list(self, project_id, chapter_id):
        with self.library.connection() as db:
            self.library.chapter(db, project_id, chapter_id)
            ids = [row['id'] for row in db.execute('SELECT id FROM draft_sessions WHERE project_id=? AND chapter_id=? '
                                                 'ORDER BY rowid', (project_id, chapter_id))]
        return [self.state(project_id, chapter_id, draft_id) for draft_id in ids]

    def preview(self, project_id, chapter_id, draft_id, *, edit_seq):
        self.sequence(edit_seq)
        with self.library.connection() as db:
            self._draft(db, project_id, chapter_id, draft_id)
            receipt = db.execute('SELECT * FROM draft_saves WHERE project_id=? AND chapter_id=? AND draft_id=? AND edit_seq=?',
                                 (project_id, chapter_id, draft_id, edit_seq)).fetchone()
            if receipt is None:
                raise LibraryError('该序号没有持久化回执。')
        return self.library.read_blob(project_id, receipt['content_hash'])

    def recover(self, project_id, chapter_id, draft_id, *, edit_seq, content_hash, author_confirmed=False):
        self.sequence(edit_seq)
        if author_confirmed is not True:
            raise LibraryError('恢复为候选需要作者明确确认。')
        with self.library.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            draft = self._draft(db, project_id, chapter_id, draft_id)
            if draft['ack_seq'] != edit_seq or draft['content_hash'] != content_hash:
                raise RevisionConflict('草稿已变化，请重新预览后恢复。')
            self.library.read_blob(project_id, content_hash)
            previous = db.execute('SELECT version_id FROM draft_recoveries WHERE project_id=? AND chapter_id=? AND draft_id=? AND edit_seq=?',
                                  (project_id, chapter_id, draft_id, edit_seq)).fetchone()
            if previous:
                version_id = previous['version_id']
            else:
                version_id = uuid.uuid4().hex
                db.execute('INSERT INTO versions VALUES (?,?,?,?,?,?,?,?)',
                           (version_id, project_id, chapter_id, draft['base_version_id'], content_hash,
                            'candidate', 'draft-recovery:' + draft['writer_kind'], datetime.now(timezone.utc).isoformat()))
                db.execute('INSERT INTO draft_recoveries VALUES (?,?,?,?,?)',
                           (project_id, chapter_id, draft_id, edit_seq, version_id))
            result = {'version_id': version_id, 'status': 'candidate', 'state': self._state(db, draft)}
        return result
