"""Independent text documents and fixed-source refinement task storage."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import PurePosixPath, PureWindowsPath
import uuid

from pydantic import ValidationError
from engine.library import LibraryError, RevisionConflict, IntegrityError
from engine.text_import import decode_source, original_byte_span
from engine.refinement_contract import RefinementTask


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _hash(data):
    return hashlib.sha256(data).hexdigest()


# Only verified hashes are retained, never manuscript text or decrypted bytes.
_verified_mappings = {}


def _remember_mapping(key):
    if len(_verified_mappings) >= 64:
        _verified_mappings.pop(next(iter(_verified_mappings)), None)
    _verified_mappings[key] = True


class DocumentStore:
    def __init__(self, library):
        self.library = library

    def import_article(self, project_id, *, document_id, title, data, filename, encoding='utf-8'):
        self.library.identifier(document_id)
        title = self.library.title(title)
        if (not isinstance(filename, str) or not filename.strip() or len(filename) > 200
                or PureWindowsPath(filename).name != filename or PurePosixPath(filename).name != filename
                or PureWindowsPath(filename).suffix.lower() not in ('.txt', '.md', '.markdown')):
            raise LibraryError('仅支持 TXT/Markdown 文件名，不保存绝对路径；粘贴内容可命名为 pasted.txt。')
        text, mapping = decode_source(data, encoding)
        text_bytes = text.encode('utf-8')
        metadata = {'filename': filename, **mapping}
        raw_hash, text_hash = _hash(data), _hash(text_bytes)
        fingerprint = _hash(_json({'title': title, 'original_hash': raw_hash, 'text_hash': text_hash,
                                   'metadata': metadata}).encode())
        with self.library.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            self.library.project(db, project_id)
            old = db.execute('SELECT * FROM document_imports WHERE document_id=?', (document_id,)).fetchone()
            if old:
                old_metadata = json.loads(old['metadata'])
                if old_metadata.get('mapping_version') == 1:
                    _, legacy = decode_source(data, encoding, mapping_version=1)
                    fingerprint = _hash(_json({'title': title, 'original_hash': raw_hash, 'text_hash': text_hash,
                                               'metadata': {'filename': filename, **legacy}}).encode())
                if old['project_id'] != project_id or old['fingerprint'] != fingerprint:
                    raise RevisionConflict('文档 ID 已用于其他导入；重复请求须保留原件和导入参数。')
                self.library.read_blob(project_id, raw_hash)
                self.library.read_blob(project_id, text_hash)
                return self._article(db, project_id, document_id)
            if db.execute('SELECT 1 FROM chapters WHERE document_id=?', (document_id,)).fetchone():
                raise RevisionConflict('文档 ID 已属于小说章节。')
            self.library.write_blob(project_id, data)
            self.library.write_blob(project_id, text_bytes)
            import_id, version_id = uuid.uuid4().hex, uuid.uuid4().hex
            db.execute('INSERT INTO text_documents VALUES (?,?,?,?,0)', (document_id, project_id, 'article', title))
            db.execute('INSERT INTO document_imports VALUES (?,?,?,?,?,?,?,?)',
                       (import_id, project_id, document_id, raw_hash, text_hash, _json(metadata),
                        fingerprint, datetime.now(timezone.utc).isoformat()))
            db.execute('INSERT INTO document_versions VALUES (?,?,?,?,?,?)',
                       (version_id, project_id, document_id, text_hash, import_id, 'original'))
            result = self._article(db, project_id, document_id)
        return result

    def _article(self, db, project_id, document_id):
        row = db.execute('SELECT d.*,i.original_hash,i.text_hash,i.metadata,v.id AS version_id '
                         'FROM text_documents d JOIN document_imports i ON i.project_id=d.project_id AND i.document_id=d.id '
                         'JOIN document_versions v ON v.project_id=d.project_id AND v.document_id=d.id AND v.import_id=i.id '
                         "WHERE d.project_id=? AND d.id=? AND v.status='original'", (project_id, document_id)).fetchone()
        if row is None:
            raise LibraryError('独立文章不属于该作品。')
        result = dict(row)
        result['metadata'] = json.loads(result['metadata'])
        return result

    def list_documents(self, project_id):
        with self.library.connection() as db:
            db.execute('BEGIN')
            project = self.library.project(db, project_id)
            articles = [dict(row) for row in db.execute('SELECT * FROM text_documents WHERE project_id=? ORDER BY rowid',
                                                        (project_id,))]
            chapters = [dict(id=row['document_id'], project_id=project_id, document_kind='chapter',
                             chapter_id=row['id'], title=row['title'], active_revision=project['active_revision'])
                        for row in db.execute('SELECT * FROM chapters WHERE project_id=? ORDER BY position', (project_id,))]
            return articles + chapters

    def article(self, project_id, document_id):
        with self.library.connection() as db:
            self.library.project(db, project_id)
            self.library.identifier(document_id)
            return self._article(db, project_id, document_id)

    def read_article(self, project_id, document_id, *, original=False):
        article = self.article(project_id, document_id)
        return self.library.read_blob(project_id, article['original_hash' if original else 'text_hash'])

    def current_article(self,db,project_id,document_id):
        self._article(db,project_id,document_id)
        # Appended on acceptance in the same transaction; independent of system clock changes.
        return db.execute('SELECT id FROM document_versions WHERE project_id=? AND document_id=? ORDER BY rowid DESC LIMIT 1',
            (project_id,document_id)).fetchone()['id']

    def article_versions(self,project_id,document_id):
        with self.library.connection() as db:
            db.execute('BEGIN')
            current=self.current_article(db,project_id,document_id)
            rows=db.execute('SELECT id,content_hash,status FROM document_versions WHERE project_id=? AND document_id=? ORDER BY rowid DESC',
                (project_id,document_id)).fetchall()
            return {'current_version_id':current,'versions':[dict(row) for row in rows]}

    def map_span(self, project_id, document_id, start, end):
        article = self.article(project_id, document_id)
        raw = self.library.read_blob(project_id, article['original_hash'])
        normalized = self.library.read_blob(project_id, article['text_hash'])
        mapping = {key: value for key, value in article['metadata'].items() if key != 'filename'}
        key = (article['original_hash'], article['text_hash'], _hash(_json(mapping).encode()))
        if key not in _verified_mappings:
            text, expected = decode_source(raw, mapping['requested_encoding'], mapping_version=mapping['mapping_version'])
            if mapping != expected:
                raise IntegrityError('原件位置映射不一致。')
            if normalized != text.encode('utf-8'):
                raise IntegrityError('处理文本与原件不一致。')
            _remember_mapping(key)
        left, right = original_byte_span(mapping, start, end)
        return {'text_start': start, 'text_end': end, 'byte_start': left, 'byte_end': right,
                'original_hash': article['original_hash'], 'text_hash': article['text_hash']}

    def _source(self, db, project_id, document_id, version_id):
        project = self.library.project(db, project_id)
        self.library.identifier(document_id)
        self.library.identifier(version_id)
        article = db.execute('SELECT active_revision FROM text_documents WHERE project_id=? AND id=?',
                             (project_id, document_id)).fetchone()
        if article:
            imported = db.execute('SELECT original_hash FROM document_imports WHERE project_id=? AND document_id=?',
                                  (project_id, document_id)).fetchone()
            if imported is None:
                raise IntegrityError('文章原件记录缺失。')
            self.library.read_blob(project_id, imported['original_hash'])
            row = db.execute('SELECT * FROM document_versions WHERE project_id=? AND document_id=? AND id=?',
                             (project_id, document_id, version_id)).fetchone()
            if row and row['status']!='original':
                if row['status']=='refined':
                    origin=db.execute('SELECT r.content_hash FROM refinement_candidates r JOIN refinement_jobs j ON j.id=r.job_id '
                        'JOIN refinement_acceptances a ON a.candidate_id=r.id WHERE r.project_id=? AND j.article_document_id=? AND r.id=?',
                        (project_id,document_id,version_id)).fetchone()
                else:
                    origin=db.execute('SELECT o.content_hash FROM longform_outputs o JOIN longform_acceptances a ON a.batch_id=o.batch_id '
                        'WHERE o.project_id=? AND o.document_id=? AND o.id=? AND o.chapter_id IS NULL',
                        (project_id,document_id,version_id)).fetchone()
                if origin is None or origin['content_hash']!=row['content_hash']:raise IntegrityError('文章版本索引与作者接受记录不一致。')
            kind, chapter_id, revision = 'article', None, article['active_revision']
        else:
            chapter = db.execute('SELECT * FROM chapters WHERE project_id=? AND document_id=?',
                                 (project_id, document_id)).fetchone()
            if chapter is None:
                raise LibraryError('文档不属于该作品。')
            chapter_id = chapter['id']
            row = db.execute('SELECT * FROM versions WHERE project_id=? AND chapter_id=? AND id=?',
                             (project_id, chapter_id, version_id)).fetchone()
            kind, revision = 'chapter', project['active_revision']
        if row is None:
            raise LibraryError('来源版本不属于该文档。')
        try:
            # Chapter versions retain their original coordinates, including BOM and CR/LF.
            text = self.library.read_blob(project_id, row['content_hash']).decode('utf-8')
        except UnicodeError as exc:
            raise LibraryError('已有章节版本必须是 UTF-8；其他编码请先作为独立文本显式导入。') from exc
        return {'document_kind': kind, 'chapter_id': chapter_id, 'source_revision': revision,
                'source_hash': row['content_hash'], 'text': text}

    def source(self, project_id, document_id, version_id):
        with self.library.connection() as db:
            db.execute('BEGIN')
            return self._source(db, project_id, document_id, version_id)

    @staticmethod
    def _spans(text, spans):
        previous = -1
        for span in sorted(spans, key=lambda item: item.start):
            if span.start < previous or span.end > len(text) or text[span.start:span.end] != span.exact_quote:
                raise LibraryError('跨度重叠、越界或原句不匹配；请按当前固定版本重新定位。')
            previous = span.end

    def create_job(self, project_id, request):
        try:
            task = RefinementTask.model_validate(request)
        except ValidationError as exc:
            # Avoid echoing an entire manuscript in validation errors.
            fields = ', '.join('.'.join(map(str, item['loc'])) for item in exc.errors(include_input=False))
            raise LibraryError('精修契约字段无效：' + fields) from exc
        payload = task.model_dump()
        fingerprint = _hash(_json(payload).encode())
        with self.library.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            source = self._source(db, project_id, task.document_id, task.source_version)
            old = db.execute('SELECT * FROM refinement_jobs WHERE id=?', (task.job_id,)).fetchone()
            if old:
                if old['project_id'] != project_id or old['fingerprint'] != fingerprint:
                    raise RevisionConflict('精修任务 ID 已绑定其他请求。')
                return self._job_result(old, source)
            if task.source_revision != source['source_revision'] or task.source_hash != source['source_hash']:
                raise RevisionConflict('来源修订或 hash 已变化，请重新配置精修范围。')
            if source['document_kind'] == 'chapter' and task.text_type != 'novel':
                raise LibraryError('小说章节必须使用 novel 类型；一般文章请创建独立文档。')
            self._spans(source['text'], task.scope)
            self._spans(source['text'], task.protected_spans)
            article = source['document_kind'] == 'article'
            db.execute('INSERT INTO refinement_jobs VALUES (?,?,?,?,?,?,?,?,?,?)',
                       (task.job_id, project_id, task.document_id if article else None,
                        task.source_version if article else None, source['chapter_id'],
                        None if article else task.source_version, _json(payload), fingerprint, 'created',
                        datetime.now(timezone.utc).isoformat()))
            result = self._job_result(db.execute('SELECT * FROM refinement_jobs WHERE id=?', (task.job_id,)).fetchone(), source)
        return result

    @staticmethod
    def _job_result(row, source):
        result = dict(row)
        result['payload'] = json.loads(result['payload'])
        result['stale'] = (result['payload']['source_revision'] != source['source_revision']
                           or result['payload']['source_hash'] != source['source_hash'])
        result['executable'] = False
        return result

    def job(self, project_id, job_id):
        with self.library.connection() as db:
            db.execute('BEGIN')
            self.library.project(db, project_id)
            self.library.identifier(job_id)
            row = db.execute('SELECT * FROM refinement_jobs WHERE project_id=? AND id=?', (project_id, job_id)).fetchone()
            if row is None:
                raise LibraryError('精修任务不属于该作品。')
            payload = json.loads(row['payload'])
            source = self._source(db, project_id, payload['document_id'], payload['source_version'])
            return self._job_result(row, source)
