"""Predeclared local plans and append-only attempts; never dispatch a detector."""
from datetime import datetime, timezone
import json
from typing import Annotated, Literal

from pydantic import Field, model_validator

from engine.detection_evidence import Contract, Span, Text, digest
from engine.detection_store import DetectionStore
from engine.detection_comparison import MetricGoal, compare_records
from engine.library import LibraryError, RevisionConflict
from engine.memory_contract import Id
from engine.skill_registry import canonical

Money = Annotated[int, Field(ge=0, le=10**12)]


class PlannedGoal(MetricGoal):
    field_path: Annotated[list[Text], Field(min_length=1, max_length=16)]
    unit: Literal['percent','probability']


class CreateGroup(Contract):
    request_id: Id
    document_id: Id
    version_id: Id
    provider: Text
    endpoint: Text
    provider_version: Text
    goals: Annotated[list[PlannedGoal], Field(min_length=1, max_length=2)]
    scope: Literal['full_document','segments']
    spans: Annotated[list[Span], Field(min_length=1, max_length=256)]
    max_attempts: Annotated[int, Field(ge=1, le=100)]
    max_cost_minor: Money | None = None
    currency: Literal['CNY','USD'] = 'CNY'
    note: Annotated[str, Field(max_length=4000)] = ''
    author_confirmed: bool

    @model_validator(mode='after')
    def goals_unique(self):
        if len({g.metric for g in self.goals}) != len(self.goals):
            raise ValueError('每个指标只能固定一个目标。')
        if len({(s.start,s.end) for s in self.spans}) != len(self.spans):
            raise ValueError('范围计划不能包含重复片段。')
        return self


class StartAttempt(Contract):
    request_id: Id
    span_index: Annotated[int, Field(ge=0)] = 0
    author_confirmed: bool


class FinishAttempt(Contract):
    request_id: Id
    status: Literal['completed','failed','cancelled','unknown']
    report_ids: Annotated[list[Id], Field(max_length=8)] = Field(default_factory=list)
    actual_cost_minor: Money | None = None
    note: Annotated[str, Field(min_length=1, max_length=4000)]
    author_confirmed: bool

    @model_validator(mode='after')
    def completed_evidence(self):
        if (self.status == 'completed') != bool(self.report_ids):
            raise ValueError('只有完成记录能绑定报告，且完成记录必须有报告。')
        if len(set(self.report_ids)) != len(self.report_ids):
            raise ValueError('报告不能重复绑定。')
        return self


def now(): return datetime.now(timezone.utc).isoformat()
def fingerprint(value): return digest(canonical(value).encode())


class DetectionAttempts:
    def __init__(self, library):
        self.library = library
        self.reports = DetectionStore(library)

    def _group(self, db, project, group_id):
        self.library.project(db, project)
        row = db.execute('SELECT * FROM detection_groups WHERE id=? AND project_id=?', (group_id,project)).fetchone()
        if not row: raise LibraryError('检测计划不属于当前作品。')
        return {**dict(row), 'payload':json.loads(row['payload'])}

    def create(self, project, request):
        req = CreateGroup.model_validate(request)
        if not req.author_confirmed: raise LibraryError('请确认检测计划、次数和费用上限。')
        payload = req.model_dump(); fp = fingerprint(payload)
        with self.library.connection() as db:
            db.execute('BEGIN IMMEDIATE'); self.library.project(db,project)
            old = db.execute('SELECT * FROM detection_groups WHERE id=?',(req.request_id,)).fetchone()
            if old:
                if old['project_id'] != project or old['fingerprint'] != fp: raise RevisionConflict('计划请求 ID 已用于其他内容。')
                return {'id':old['id'],'fingerprint':fp,'created_at':old['created_at']}
            source = self.reports._source(db,project,req.document_id,req.version_id)
            length = len(source['text'])
            if req.scope == 'full_document' and [(s.start,s.end) for s in req.spans] != [(0,length)]:
                raise LibraryError('全文计划必须精确覆盖所选稿件。')
            if any(s.start >= s.end or s.end > length for s in req.spans): raise LibraryError('计划范围超出原稿。')
            payload['source_hash'] = source['source_hash']; payload['source_characters'] = length
            created = now()
            db.execute('INSERT INTO detection_groups VALUES (?,?,?,?,?)', (req.request_id,project,canonical(payload),fp,created))
            return {'id':req.request_id,'fingerprint':fp,'created_at':created}

    def start(self, project, group_id, request):
        req = StartAttempt.model_validate(request)
        if not req.author_confirmed: raise LibraryError('登记尝试需要作者确认；本操作不会上传正文。')
        fp = fingerprint(req.model_dump())
        with self.library.connection() as db:
            db.execute('BEGIN IMMEDIATE'); group = self._group(db,project,group_id)
            old = db.execute('SELECT * FROM detection_attempts WHERE id=?',(req.request_id,)).fetchone()
            if old:
                if old['group_id'] != group_id or old['fingerprint'] != fp: raise RevisionConflict('尝试请求 ID 已用于其他内容。')
                return {'id':old['id'],'created_at':old['created_at']}
            state = self._state(db,project,group)
            if not state['can_start']: raise LibraryError(state['stop_reason'])
            plan = group['payload']
            if req.span_index >= len(plan['spans']): raise LibraryError('所选片段不在固定计划中。')
            source = self.reports._source(db,project,plan['document_id'],plan['version_id'])
            span = plan['spans'][req.span_index]
            text = source['text'][span['start']:span['end']]
            payload = {**req.model_dump(), 'submission_hash':digest(text.encode()), 'span':span}
            created = now()
            db.execute('INSERT INTO detection_attempts VALUES (?,?,?,?,?)', (req.request_id,group_id,canonical(payload),fp,created))
            return {'id':req.request_id,'created_at':created}

    def finish(self, project, group_id, attempt_id, request):
        req = FinishAttempt.model_validate(request)
        if not req.author_confirmed: raise LibraryError('记录结果需要作者确认。')
        fp = fingerprint(req.model_dump())
        with self.library.connection() as db:
            db.execute('BEGIN IMMEDIATE'); group = self._group(db,project,group_id)
            attempt = db.execute('SELECT * FROM detection_attempts WHERE id=? AND group_id=?',(attempt_id,group_id)).fetchone()
            if not attempt: raise LibraryError('尝试不属于这个计划。')
            old = db.execute('SELECT * FROM detection_outcomes WHERE id=?',(req.request_id,)).fetchone()
            if old:
                if old['attempt_id'] != attempt_id or old['fingerprint'] != fp: raise RevisionConflict('结果请求 ID 已用于其他内容。')
                return {'id':old['id'],'created_at':old['created_at']}
            if db.execute('SELECT 1 FROM detection_outcomes WHERE attempt_id=?',(attempt_id,)).fetchone():
                raise RevisionConflict('这次尝试已有不可变结果；复检请登记新尝试。')
            plan = group['payload']; started = json.loads(attempt['payload'])
            for report_id in req.report_ids:
                report = self.reports._record(db,project,report_id); mapping = report['payload']['mapping']
                expected = (plan['document_id'],plan['version_id'],plan['source_hash'],started['submission_hash'])
                actual = tuple(report[k] for k in ('document_id','version_id','source_hash','submission_hash'))
                if actual != expected or not mapping: raise LibraryError('报告不对应这次尝试的固定正文与提交文本。')
                if any(mapping[k] != plan[k] for k in ('provider','endpoint','provider_version','scope')):
                    raise LibraryError('报告的服务端点或检测范围与计划不同。')
                if mapping['spans'] != [started['span']]: raise LibraryError('报告片段与本次尝试不一致。')
                goal = next((g for g in plan['goals'] if g['metric']==mapping['metric']), None)
                if not goal or any(mapping[k] != goal[k] for k in ('field_path','unit','goal')):
                    raise LibraryError('报告指标或目标口径不在事先固定的计划中。')
                if report['created_at'] < attempt['created_at']:
                    raise LibraryError('该报告早于本地尝试登记；只能用于历史比较。')
                if db.execute('SELECT 1 FROM detection_attempt_reports WHERE report_id=?',(report_id,)).fetchone():
                    raise LibraryError('同一归档记录不能算作两次检测尝试。')
            created = now()
            db.execute('INSERT INTO detection_outcomes VALUES (?,?,?,?,?)',(req.request_id,attempt_id,canonical(req.model_dump()),fp,created))
            for report_id in req.report_ids:
                db.execute('INSERT INTO detection_attempt_reports VALUES (?,?)',(attempt_id,report_id))
            return {'id':req.request_id,'created_at':created}

    def _state(self, db, project, group):
        plan = group['payload']; attempts = []
        counts = dict(pending=0,completed=0,failed=0,cancelled=0,unknown=0,met=0,not_met=0,indeterminate=0)
        spent = 0; unknown_cost = 0
        for row in db.execute('SELECT a.*,o.payload AS outcome,o.id AS outcome_id FROM detection_attempts a '
                'LEFT JOIN detection_outcomes o ON o.attempt_id=a.id WHERE a.group_id=? ORDER BY a.rowid',(group['id'],)):
            outcome = json.loads(row['outcome']) if row['outcome'] else None
            status = outcome['status'] if outcome else 'pending'; counts[status] += 1
            cost = outcome['actual_cost_minor'] if outcome else None
            if cost is None: unknown_cost += 1
            else: spent += cost
            verdict = 'not_evaluated'
            if status == 'completed':
                records = [self.reports._record(db,project,r) for r in outcome['report_ids']]
                groups = compare_records(records,[MetricGoal.model_validate({k:g[k] for k in ('metric','goal')}) for g in plan['goals']])['groups']
                verdict = groups[0]['selected_reports_result'] if len(groups)==1 else 'indeterminate'
                counts[verdict] += 1
            attempts.append({'id':row['id'],'created_at':row['created_at'],'start':json.loads(row['payload']),
                             'outcome':outcome,'outcome_id':row['outcome_id'],'status':status,'goal_result':verdict})
        reason = ''
        if len(attempts) >= plan['max_attempts']: reason = '已达到固定尝试次数上限。'
        elif plan['max_cost_minor'] is not None:
            if unknown_cost: reason = '存在费用未知或尚未结束的尝试，费用上限无法保证，暂停新增。'
            elif spent >= plan['max_cost_minor']: reason = '已达到固定费用上限。'
        return {'group':group,'attempts':attempts,'counts':counts,'total_attempts':len(attempts),
                'known_cost_minor':spent,'unknown_cost_attempts':unknown_cost,'can_start':not reason,
                'stop_reason':reason,'service_verified':False,
                'note':'本地登记不证明外部调用时间或实际服务请求；失败、取消、未知和待完成尝试都计入总数。'}

    def get(self, project, group_id):
        with self.library.connection() as db:
            db.execute('BEGIN')
            return self._state(db,project,self._group(db,project,group_id))

    def list(self, project):
        with self.library.connection() as db:
            self.library.project(db,project)
            return [dict(r) for r in db.execute('SELECT id,created_at FROM detection_groups WHERE project_id=? ORDER BY rowid DESC LIMIT 200',(project,))]
