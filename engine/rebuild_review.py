"""Bounded author review evidence; coverage is not a semantic or ready certificate."""
from collections import defaultdict, deque
from datetime import datetime, timezone
import hashlib
import json
from typing import Annotated, Literal

from pydantic import Field, ValidationError
from engine.library import LibraryError, RevisionConflict
from engine.memory_contract import Contract, Id, Text, Tick
from engine.memory_readiness import MemoryReadiness
from engine.story_memory import MemoryStore
from engine.skill_registry import canonical, digest
from engine.retirement_schema import retired_ids

Hash = Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')]


class ReviewScope(Contract):
    project_id: Id
    branch_id: Id
    epoch: Annotated[int, Field(ge=1)]
    manuscript_revision: Tick
    memory_revision: Tick
    chapter_id: Id
    version_id: Id
    text_hash: Hash
    text_length: Annotated[int, Field(ge=0, le=200000)]
    start: Tick
    end: Tick
    selection_hash: Hash


class ReviewIssue(Contract):
    start: Tick
    end: Tick
    exact_quote: Text
    description: Text


class ReviewInput(Contract):
    request_id: Id
    scope: ReviewScope
    supersedes: Id | None
    memory_review: Literal['checked', 'no_relevant_memory']
    continuity_review: Literal['checked']
    note: Text
    unresolved: Annotated[list[ReviewIssue], Field(max_length=64)]
    resolution_note: Text | None


def validate(model, value):
    try:
        return model.model_validate(value)
    except ValidationError as exc:
        raise LibraryError('重建审查字段无效。') from exc


class RebuildReview:
    def __init__(self, library):
        self.library = library
        self.gate = MemoryReadiness(library)

    def _target(self, db, project_id, branch_id, epoch):
        if type(epoch) is not int or epoch < 1:
            raise LibraryError('需要有效的重建 epoch。')
        state = self.gate._state(db, project_id, branch_id)
        job = db.execute('SELECT * FROM memory_rebuilds WHERE project_id=? AND branch_id=? AND epoch=?',
                         (project_id, branch_id, epoch)).fetchone()
        if (not job or state['epoch'] != epoch or job['status']=='superseded' or
                (job['target_revision'],job['target_memory_revision']) !=
                (state['manuscript_revision'],state['memory_revision'])):
            raise RevisionConflict('重建目标已过期；请读取当前待办。')
        return state

    def _prepare(self, db, project_id, branch_id, *, epoch, chapter_id, start, end):
        state = self._target(db, project_id, branch_id, epoch)
        self.library.identifier(chapter_id)
        row = db.execute('SELECT v.id,v.content_hash FROM chapter_heads h JOIN versions v '
                         'ON h.project_id=v.project_id AND h.chapter_id=v.chapter_id AND h.version_id=v.id '
                         'WHERE h.project_id=? AND h.chapter_id=?', (project_id,chapter_id)).fetchone()
        if not row: raise LibraryError('审查只能读取当前已接受章节。')
        if type(start) is not int or type(end) is not int or start < 0 or end < start or end-start > 30000:
            raise LibraryError('每次审查须明确指定不超过 30000 字符的选区。')
        path = self.library.blob_path(project_id,row['content_hash'])
        if path.stat().st_size > 800000:
            raise LibraryError('单章超过审查上限，请先拆分章节。')
        text = self.library.read_blob(project_id,row['content_hash']).decode('utf-8')
        if len(text)>200000 or end>len(text) or (start==end and text):
            raise LibraryError('审查范围越界或为空。')
        selection = text[start:end]
        scope = {'project_id':project_id,'branch_id':branch_id,'epoch':epoch,
                 'manuscript_revision':state['manuscript_revision'],'memory_revision':state['memory_revision'],
                 'chapter_id':chapter_id,'version_id':row['id'],'text_hash':row['content_hash'],
                 'text_length':len(text),'start':start,'end':end,
                 'selection_hash':hashlib.sha256(selection.encode('utf-8')).hexdigest()}
        return {'scope':scope,'text':selection,'generation_ready':False}

    def prepare(self, project_id, branch_id, *, epoch, chapter_id, start, end):
        with self.library.connection() as db:
            db.execute('BEGIN')
            return self._prepare(db,project_id,branch_id,epoch=epoch,chapter_id=chapter_id,start=start,end=end)

    @staticmethod
    def _receipt(row):
        return {'request':json.loads(row['payload']),'created_at':row['created_at'],
                'current_status_not_asserted':True,'generation_ready':False}

    def history(self, project_id, branch_id, *, epoch):
        if type(epoch) is not int or epoch<1: raise LibraryError('重建 epoch 无效。')
        with self.library.connection() as db:
            db.execute('BEGIN')
            self.gate._branch(db,project_id,branch_id)
            if not db.execute('SELECT 1 FROM memory_rebuilds WHERE project_id=? AND branch_id=? AND epoch=?',
                              (project_id,branch_id,epoch)).fetchone():
                raise LibraryError('重建批次不存在。')
            rows=self._bounded(db,'SELECT * FROM rebuild_reviews WHERE project_id=? AND branch_id=? AND epoch=? '
                'ORDER BY rowid',(project_id,branch_id,epoch),100000)
            return [self._receipt(row) for row in rows]

    def submit(self, project_id, branch_id, request, *, author_confirmed=False):
        if author_confirmed is not True:
            raise LibraryError('作者必须明确确认选区审查；模型输出不能自行提交。')
        data = validate(ReviewInput,request)
        scope = data.scope
        if (scope.project_id,scope.branch_id)!=(project_id,branch_id):
            raise LibraryError('审查范围不属于该作品/分支。')
        encoded = canonical(data.model_dump()); fingerprint = digest(encoded)
        with self.library.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            self.gate._branch(db,project_id,branch_id)
            previous = db.execute('SELECT * FROM rebuild_reviews WHERE project_id=? AND branch_id=? AND request_id=?',
                                  (project_id,branch_id,data.request_id)).fetchone()
            if previous:
                if previous['fingerprint']!=fingerprint: raise RevisionConflict('请求 ID 已用于不同审查。')
                return self._receipt(previous)
            actual = self._prepare(db,project_id,branch_id,epoch=scope.epoch,chapter_id=scope.chapter_id,
                                   start=scope.start,end=scope.end)
            if actual['scope']!=scope.model_dump(): raise RevisionConflict('审查快照与当前来源不符。')
            for issue in data.unresolved:
                if not scope.start <= issue.start < issue.end <= scope.end or (
                        actual['text'][issue.start-scope.start:issue.end-scope.start]!=issue.exact_quote):
                    raise LibraryError('冲突出处必须精确位于本次审查选区。')
            old = db.execute('SELECT r.* FROM rebuild_reviews r WHERE project_id=? AND branch_id=? AND epoch=? '
                             'AND chapter_id=? AND start_offset=? AND end_offset=? AND NOT EXISTS '
                             '(SELECT 1 FROM rebuild_reviews s WHERE s.project_id=r.project_id AND '
                             's.branch_id=r.branch_id AND s.supersedes=r.request_id)',
                             (project_id,branch_id,scope.epoch,scope.chapter_id,scope.start,scope.end)).fetchone()
            if (old['request_id'] if old else None)!=data.supersedes:
                raise RevisionConflict('该选区审查已变化；替换须指定当前回执。')
            if old and json.loads(old['payload'])['unresolved'] and not data.resolution_note:
                raise LibraryError('重新处理已有冲突须填写处置说明，不能静默清空。')
            db.execute('INSERT INTO rebuild_reviews VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                       (project_id,branch_id,scope.epoch,data.request_id,fingerprint,scope.chapter_id,scope.version_id,
                        scope.start,scope.end,data.supersedes,encoded,datetime.now(timezone.utc).isoformat()))
            return self._receipt(db.execute('SELECT * FROM rebuild_reviews WHERE project_id=? AND branch_id=? AND request_id=?',
                                           (project_id,branch_id,data.request_id)).fetchone())

    @staticmethod
    def _bounded(db, sql, params, limit):
        rows = db.execute(sql+' LIMIT ?',(*params,limit+1)).fetchall()
        if len(rows)>limit:
            raise LibraryError('重建审查元数据超过单次上限；需分层审查，未截断依赖。')
        return rows

    def report(self, project_id, branch_id, *, epoch):
        """Metadata-only audit: does not reread every manuscript or run a model."""
        with self.library.connection() as db:
            db.execute('BEGIN')
            state = self._target(db,project_id,branch_id,epoch)
            chapters = self._bounded(db,'SELECT c.id,c.position,c.title,h.version_id,v.content_hash FROM chapters c '
                'JOIN chapter_heads h ON h.project_id=c.project_id AND h.chapter_id=c.id '
                'JOIN versions v ON v.id=h.version_id WHERE c.project_id=? ORDER BY c.position',(project_id,),10000)
            records = {row['id']:json.loads(row['payload']) for row in self._bounded(db,
                'SELECT id,payload FROM memory_records WHERE project_id=? AND branch_id=? ORDER BY rowid',
                (project_id,branch_id),50000)}
            retired=retired_ids(db,project_id,branch_id)
            records={key:value for key,value in records.items() if key not in retired}
            rows = self._bounded(db,'SELECT * FROM rebuild_reviews WHERE project_id=? AND branch_id=? AND epoch=? '
                'ORDER BY rowid',(project_id,branch_id,epoch),100000)
            superseded = {row['supersedes'] for row in rows if row['supersedes']}
            active = [json.loads(row['payload']) for row in rows if row['request_id'] not in superseded]
            by_chapter = defaultdict(list)
            for item in active:
                by_chapter[item['scope']['chapter_id']].append(item)
            heads = {row['id']:row for row in chapters}
            invalid = {}; dependents = defaultdict(list)
            for key, record in records.items():
                evidence = record.get('evidence')
                if evidence:
                    head = heads.get(evidence['chapter_id'])
                    if not head or (head['version_id'],head['content_hash'])!=(evidence['version_id'],evidence['text_hash']):
                        invalid[key] = {'reason':'source_not_current','via':None}
                for _, target, _ in MemoryStore._references(record):
                    if target is not None:
                        dependents[target].append(key)
                        if target not in records: invalid[key] = {'reason':'missing_dependency','via':target}
            queue = deque(invalid)
            while queue:
                source = queue.popleft()
                for target in dependents[source]:
                    if target not in invalid:
                        invalid[target] = {'reason':'dependency_not_current','via':source}; queue.append(target)
            findings = [{'record_id':key,'kind':records[key]['kind'],**invalid[key],
                         'evidence':records[key].get('evidence')} for key in sorted(invalid)]
            covered = []; author_issues = []
            for chapter in chapters:
                relevant = by_chapter[chapter['id']]
                length = relevant[0]['scope']['text_length'] if relevant else None
                cursor = 0; gaps = []
                for item in sorted(relevant,key=lambda x:x['scope']['start']):
                    scope = item['scope']
                    if scope['start']>cursor: gaps.append([cursor,scope['start']])
                    cursor = max(cursor,scope['end'])
                    author_issues.extend({'review_id':item['request_id'],'chapter_id':chapter['id'],
                                          'version_id':chapter['version_id'],**issue} for issue in item['unresolved'])
                if length is not None and cursor<length: gaps.append([cursor,length])
                covered.append({**dict(chapter),'text_length':length,'gaps':gaps,
                                'reviewed':length is not None and not gaps,'review_count':len(relevant)})
            complete = bool(covered) and all(item['reviewed'] for item in covered)
            return {'snapshot':state,'chapters':covered,'coverage_complete':complete,'source_findings':findings,
                    'review_manifest_hash':digest(canonical(active)),
                    'author_issues':author_issues,'active_reviews':len(active),
                    'status':'blocked' if findings or author_issues else 'reviewed_not_ready' if complete else 'coverage_incomplete',
                    'generation_ready':False,'source_integrity_checked':False,'semantic_consistency_verified':False}
