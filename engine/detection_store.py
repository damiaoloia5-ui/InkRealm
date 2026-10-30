"""Immutable report originals, server-owned source binding, explicit import receipts."""
import base64
import binascii
from datetime import datetime, timezone
import json
from pathlib import PurePosixPath, PureWindowsPath
from typing import Annotated, Literal

from pydantic import Field, model_validator

from engine.detection_evidence import Contract, ImportRequest, digest, preview
from engine.detection_comparison import ComparisonRequest, compare_records
from engine.detection_contract import EvidenceMetadata, export_record, read_legacy
from engine.documents import DocumentStore
from engine.library import LibraryError, RevisionConflict
from engine.memory_contract import Id
from engine.skill_registry import canonical


class ReportImport(Contract):
    document_id: Id | None = None
    version_id: Id | None = None
    filename: Annotated[str, Field(min_length=1, max_length=200)]
    format: Literal['json', 'png', 'jpeg', 'pdf']
    report_base64: Annotated[str, Field(min_length=1, max_length=11_000_000)]
    submission_text: Annotated[str, Field(max_length=200000)] = ''
    mapping: ImportRequest | None = None
    transcription: Annotated[str, Field(max_length=200000)] = ''
    transcription_reviewed: bool = False
    reviewer: Annotated[str, Field(max_length=200)] = ''
    note: Annotated[str, Field(max_length=4000)] = ''
    evidence: EvidenceMetadata | None = None
    legacy_v01: bool = False

    @model_validator(mode='after')
    def pair(self):
        if (self.document_id is None) != (self.version_id is None):
            raise ValueError('文档和版本必须同时指定或同时留空。')
        if self.transcription_reviewed and (not self.transcription or not self.reviewer.strip()):
            raise ValueError('转录复核必须有内容和复核人。')
        if self.legacy_v01 and (self.format != 'json' or self.mapping or self.submission_text or self.transcription):
            raise ValueError('旧格式记录仅迁移原有声明，不能同时加入新字段映射或提交文本。')
        return self

    def stable_dump(self, **kwargs):
        # Preserve fingerprints and preview receipts produced before metadata existed.
        exclude = set(kwargs.pop('exclude', set()))
        if self.evidence is None: exclude.add('evidence')
        if not self.legacy_v01: exclude.add('legacy_v01')
        return self.model_dump(exclude=exclude, **kwargs)


class SaveReport(Contract):
    request_id: Id
    preview_hash: Annotated[str, Field(pattern=r'^[a-f0-9]{64}$')]
    author_confirmed: bool
    report: ReportImport


class DetectionStore:
    def __init__(self, library):
        self.library = library

    def _source(self, db, project_id, document_id, version_id):
        # Article refinement candidates live outside document_versions in V13.
        refined = db.execute('SELECT r.content_hash FROM refinement_candidates r JOIN refinement_jobs j ON j.id=r.job_id '
                             'WHERE r.project_id=? AND r.id=? AND j.article_document_id=?',
                             (project_id, version_id, document_id)).fetchone()
        if refined:
            source = {'document_kind': 'article', 'chapter_id': None, 'source_hash': refined['content_hash'],
                      'text': self.library.read_blob(project_id, refined['content_hash']).decode('utf-8')}
        else:
            source = DocumentStore(self.library)._source(db, project_id, document_id, version_id)
        if source['document_kind'] == 'chapter':
            current = db.execute('SELECT version_id FROM chapter_heads WHERE project_id=? AND chapter_id=?',
                                 (project_id, source['chapter_id'])).fetchone()
            current_id = current['version_id'] if current else None
        else:
            current = db.execute('SELECT r.id FROM refinement_acceptances a JOIN refinement_candidates r ON r.id=a.candidate_id '
                                 'JOIN refinement_jobs j ON j.id=r.job_id WHERE a.project_id=? AND j.article_document_id=? '
                                 'ORDER BY a.rowid DESC LIMIT 1', (project_id, document_id)).fetchone()
            if current:
                current_id = current['id']
            else:
                original = db.execute('SELECT id FROM document_versions WHERE project_id=? AND document_id=?',
                                      (project_id, document_id)).fetchone()
                current_id = original['id'] if original else None
        return {**source, 'current_version_id': current_id}

    def sources(self, project_id):
        with self.library.connection() as db:
            self.library.project(db, project_id)
            rows = db.execute("SELECT c.document_id,v.id AS version_id,c.title,'chapter' AS kind FROM chapters c "
                              'JOIN versions v ON v.chapter_id=c.id WHERE c.project_id=? UNION ALL '
                              "SELECT d.id,v.id,d.title,'article' FROM text_documents d JOIN document_versions v ON v.document_id=d.id WHERE d.project_id=? UNION ALL "
                              "SELECT d.id,r.id,d.title,'article' FROM text_documents d JOIN refinement_jobs j ON j.article_document_id=d.id "
                              'JOIN refinement_candidates r ON r.job_id=j.id WHERE d.project_id=? LIMIT 1001', (project_id,)*3).fetchall()
            if len(rows) > 1000:
                raise LibraryError('版本超过当前选择器上限，请使用指定文档接口读取。')
            return [dict(r) for r in rows]

    def source(self, project_id, document_id, version_id):
        with self.library.connection() as db:
            db.execute('BEGIN')
            self.library.project(db, project_id)
            return self._source(db, project_id, document_id, version_id)

    def _prepare(self, db, project_id, req):
        self.library.project(db, project_id)
        if (PureWindowsPath(req.filename).name != req.filename or PurePosixPath(req.filename).name != req.filename
                or any(ord(c) < 32 for c in req.filename)):
            raise LibraryError('报告文件名不能含路径或控制字符。')
        try:
            raw = base64.b64decode(req.report_base64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise LibraryError('报告原件编码无效。') from exc
        if not 0 < len(raw) <= 8_000_000:
            raise LibraryError('报告原件必须非空且不超过 8 MB。')
        signatures = {'png': b'\x89PNG\r\n\x1a\n', 'jpeg': b'\xff\xd8\xff', 'pdf': b'%PDF-'}
        if req.format in signatures and not raw.startswith(signatures[req.format]):
            raise LibraryError('原件内容与声明格式不一致。')
        # JSON syntax errors must not become successful zero results, but raw bytes may still be archived unlinked.
        source = self._source(db, project_id, req.document_id, req.version_id) if req.document_id else None
        output = {'status': 'unlinked', 'goal_result': 'not_evaluated', 'reason': '未提供完整文本绑定和字段映射。',
                  'service_verified': False, 'persisted': False}
        if req.mapping and source:
            if req.mapping.document_version != req.version_id:
                raise LibraryError('映射版本与所选正文版本不一致。')
            mapped_raw = raw
            mapping = req.mapping.model_dump()
            if req.format != 'json':
                if not req.transcription_reviewed:
                    output['reason'] = '图片/PDF 转录未复核，原件可保存但不判定目标。'
                    mapped_raw = None
                elif mapping['raw_report_hash'] != digest(raw):
                    raise LibraryError('转录必须绑定原始图片/PDF 哈希。')
                else:
                    mapped_raw = req.transcription.encode('utf-8')
                    mapping['raw_report_hash'] = digest(mapped_raw)
            if mapped_raw is not None:
                try:
                    output = preview(mapping, source_text=source['text'], submission_text=req.submission_text,
                                     raw_report=mapped_raw, current_source_hash=source['source_hash'])
                except (ValueError, RecursionError) as exc:
                    raise LibraryError('报告预览失败：' + str(exc)) from exc
                output['raw_report_hash'] = digest(raw)
            if source['current_version_id'] != req.version_id:
                output.update(status='stale', goal_result='not_evaluated', reason='所选版本不是当前正式版本，保留为历史或候选证据。')
        if req.mapping and not source:
            raise LibraryError('字段映射必须指定所属文档及版本。')
        legacy = None
        if req.legacy_v01:
            try: legacy = read_legacy(raw)
            except (ValueError, RecursionError) as exc: raise LibraryError('旧格式记录无效：' + str(exc)) from exc
            output['reason'] = '旧记录声明已保留；原端点、字段含义及实际报告未重新核验，不继承旧达标结论。'
        if req.evidence and req.evidence.derived_from_report_id:
            parent = db.execute('SELECT id FROM detection_reports WHERE project_id=? AND id=?',
                (project_id,req.evidence.derived_from_report_id)).fetchone()
            if not parent: raise LibraryError('派生报告的原件记录不属于当前作品。')
        record = req.stable_dump(exclude={'report_base64', 'submission_text'})
        if legacy is not None: record['legacy_claims'] = legacy
        record.update(report_hash=digest(raw), source_hash=source['source_hash'] if source else None,
                      submission_hash=digest(req.submission_text.encode()) if req.submission_text else None,
                      current_version_id=source['current_version_id'] if source else None, preview=output)
        return record, raw, source

    def prepare(self, project_id, request):
        req = ReportImport.model_validate(request)
        with self.library.connection() as db:
            db.execute('BEGIN')
            record, _, _ = self._prepare(db, project_id, req)
        return {'preview_hash': digest(canonical(record).encode()), 'record': record}

    def save(self, project_id, request):
        command = SaveReport.model_validate(request)
        if not command.author_confirmed:
            raise LibraryError('保存报告需要作者确认预览。')
        fingerprint = digest(canonical(command.report.stable_dump()).encode())
        with self.library.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            self.library.project(db, project_id)
            old = db.execute('SELECT * FROM detection_reports WHERE id=?', (command.request_id,)).fetchone()
            if old:
                if old['project_id'] != project_id or old['fingerprint'] != fingerprint:
                    raise RevisionConflict('请求 ID 已绑定其他报告。')
                for key in ('report_hash', 'source_hash', 'submission_hash'):
                    if old[key]: self.library.read_blob(project_id, old[key])
                return {'id': old['id'], 'fingerprint': old['fingerprint'], 'created_at': old['created_at']}
            record, raw, source = self._prepare(db, project_id, command.report)
            if digest(canonical(record).encode()) != command.preview_hash:
                raise RevisionConflict('正文或预览内容已变化，请重新预览。')
            self.library.write_blob(project_id, raw)
            if source: self.library.write_blob(project_id, source['text'].encode())
            if command.report.submission_text:
                self.library.write_blob(project_id, command.report.submission_text.encode())
            now = datetime.now(timezone.utc).isoformat()
            db.execute('INSERT INTO detection_reports VALUES (?,?,?,?,?,?,?,?,?,?)',
                       (command.request_id, project_id, command.report.document_id, command.report.version_id,
                        record['source_hash'], record['submission_hash'], record['report_hash'], canonical(record), fingerprint, now))
            return {'id': command.request_id, 'fingerprint': fingerprint, 'created_at': now}

    def _record(self, db, project_id, report_id):
        self.library.project(db, project_id)
        row = db.execute('SELECT * FROM detection_reports WHERE project_id=? AND id=?', (project_id, report_id)).fetchone()
        if not row: raise LibraryError('报告不属于当前作品。')
        result = dict(row); payload = json.loads(row['payload'])
        for key in ('report_hash', 'source_hash', 'submission_hash'):
            if row[key]: self.library.read_blob(project_id, row[key])
        result['payload'] = payload
        current = dict(payload['preview']); current['persisted'] = True
        if row['document_id']:
            source = self._source(db, project_id, row['document_id'], row['version_id'])
            if source['current_version_id'] != row['version_id']:
                current.update(status='stale', goal_result='not_evaluated', reason='当前版本已变化，旧报告保留但不沿用结论。')
        result['current_result'] = current
        return result

    def get(self, project_id, report_id):
        with self.library.connection() as db:
            db.execute('BEGIN')
            return self._record(db, project_id, report_id)

    def list(self, project_id, offset=0):
        if type(offset) is not int or offset < 0: raise LibraryError('分页位置无效。')
        with self.library.connection() as db:
            db.execute('BEGIN'); self.library.project(db, project_id)
            ids = db.execute('SELECT id FROM detection_reports WHERE project_id=? ORDER BY rowid DESC LIMIT 51 OFFSET ?', (project_id, offset)).fetchall()
            return {'items': [self._record(db, project_id, r['id']) for r in ids[:50]],
                    'next_offset': offset + 50 if len(ids) > 50 else None}

    def compare(self, project_id, request):
        request = ComparisonRequest.model_validate(request)
        with self.library.connection() as db:
            db.execute('BEGIN')
            self.library.project(db, project_id)
            records = [self._record(db, project_id, report_id) for report_id in request.report_ids]
            return compare_records(records, request.goals)

    def export(self, project_id, report_id):
        with self.library.connection() as db:
            db.execute('BEGIN')
            record = self._record(db, project_id, report_id)
            return export_record(record, lambda sha: self.library.read_blob(project_id, sha))
