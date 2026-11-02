"""Human-reviewed improvement workflow; consented references and holdout separation."""
import hashlib
import json
from typing import Annotated, Literal
from fastapi import APIRouter, Header, HTTPException, Path
from pydantic import Field, StrictStr
from cloud.contracts import Contract, Feature
from cloud.privacy import document, put, visible
from engine.rule_protocol import ADVICE, verify_rules
from engine.update_protocol import canonical

Key = Annotated[StrictStr, Field(pattern=r'^[0-9a-f]{32}$')]
Short = Annotated[StrictStr, Field(min_length=1, max_length=1000)]
RouteId = Annotated[str, Path(pattern=r'^[0-9a-f]{32}$')]


class Case(Contract):
    id: Key
    split: Literal['development', 'holdout']
    origin: Literal['synthetic', 'consented']
    feature_id: Feature
    genre: Annotated[StrictStr, Field(min_length=1, max_length=80)]
    synthetic_group: Annotated[StrictStr, Field(max_length=80)] = ''
    source_id: Key | None = None
    input_text: Annotated[StrictStr, Field(max_length=4000)] = ''
    rubric: Short


class Improvement(Contract):
    id: Key
    summary: Short
    feature_id: Feature
    genre: Annotated[StrictStr, Field(min_length=1, max_length=80)]
    source_ids: list[Key] = Field(max_length=10)
    feedback_ids: list[Key] = Field(default_factory=list, max_length=10)
    rule_ids: list[StrictStr] = Field(min_length=1, max_length=6)
    development_case_ids: list[Key] = Field(min_length=1, max_length=30)
    holdout_case_ids: list[Key] = Field(min_length=2, max_length=30)


class Comparison(Contract):
    case_id: Key
    before_text: Annotated[StrictStr, Field(min_length=1, max_length=6000)]
    after_text: Annotated[StrictStr, Field(min_length=1, max_length=6000)]
    before_pass: bool
    after_pass: bool
    reason: Short


class Evaluation(Contract):
    id: Key
    improvement_id: Key
    comparisons: list[Comparison] = Field(min_length=2, max_length=30)
    independent_review_confirmed: Literal[True]
    decision: Literal['approve', 'reject']
    limitations: Short


class Publish(Contract):
    expected_revision: int = Field(ge=1)
    state: Literal['published', 'paused', 'withdrawn']
    public_notes_reviewed: Literal[True]


def source_ids_present(db, ids):
    for id in ids:
        row = document(db, 'sample', id)
        if not row or json.loads(row['payload']).get('purpose') != 'internal_evaluation_only':
            raise HTTPException(409, '获准样例已撤回或不可用。')


def create_case(db, payload, actor, now):
    value = payload.model_dump(); source_ids = []
    if payload.origin == 'consented':
        if not payload.source_id or payload.input_text or payload.synthetic_group:
            raise HTTPException(422, '获准样例只保存引用，不能额外夹带未授权正文。')
        source_ids_present(db, [payload.source_id]); source = document(db, 'sample', payload.source_id)
        if json.loads(source['payload'])['feature_id'] != payload.feature_id: raise HTTPException(422, '样例功能分类不一致。')
        group = source['owner']; source_ids = [payload.source_id]
    else:
        if payload.source_id or not payload.synthetic_group.strip() or not payload.input_text.strip():
            raise HTTPException(422, '合成样例需要内容和独立分组，不能引用真实分享。')
        group = 'synthetic:' + payload.synthetic_group.strip().casefold()
    value.update(source_ids=source_ids, group=hashlib.sha256(group.encode()).hexdigest(), created_by=actor)
    old = document(db, 'evaluation_case', payload.id)
    if old:
        if json.loads(old['payload']) != value: raise HTTPException(409, '固定样例不可覆盖，请创建新编号。')
    else: put(db, 'evaluation_case', payload.id, actor, value, now)
    return value


def improvement_router(store, identity):
    from cloud.app import bearer
    from cloud.releases import trust_policy
    router = APIRouter()

    @router.get('/v1/admin/improvements')
    def listing(authorization: str | None = Header(default=None)):
        with store.transaction() as db:
            identity.authorize(db, bearer(authorization), 'evaluation.edit')
            return {'rules': ADVICE, **{kind: [visible(r) for r in db.execute('SELECT * FROM documents WHERE kind=? ORDER BY created DESC LIMIT 100',(kind,))]
                    for kind in ('evaluation_case','improvement','evaluation_run','rule_release')}}

    @router.post('/v1/admin/evaluation-cases')
    def case(payload: Case, authorization: str | None = Header(default=None)):
        with store.transaction() as db:
            actor = identity.authorize(db, bearer(authorization), 'evaluation.edit')
            result = create_case(db, payload, actor['id'], identity.clock())
            store.audit(db, actor['id'], 'evaluation.case_created', payload.id)
            return result

    @router.post('/v1/admin/improvements')
    def candidate(payload: Improvement, authorization: str | None = Header(default=None)):
        if len(set(payload.rule_ids)) != len(payload.rule_ids) or not set(payload.rule_ids).issubset(ADVICE):
            raise HTTPException(422, '只能选择程序内已有的建议。')
        with store.transaction() as db:
            actor = identity.authorize(db, bearer(authorization), 'evaluation.edit')
            source_ids_present(db, payload.source_ids)
            for id in payload.feedback_ids:
                if not document(db, 'feedback', id): raise HTTPException(409, '问题反馈已删除或不存在。')
            development = []; holdout = []; case_hashes = {}; sources = set(payload.source_ids)
            for split, ids, target in [('development', payload.development_case_ids, development), ('holdout', payload.holdout_case_ids, holdout)]:
                if len(set(ids)) != len(ids): raise HTTPException(422, '样例编号不能重复。')
                for id in ids:
                    row = document(db, 'evaluation_case', id)
                    if not row: raise HTTPException(409, '固定样例不存在。')
                    value = json.loads(row['payload'])
                    if value['split'] != split: raise HTTPException(409, '调试和独立评测样例必须分开。')
                    source_ids_present(db, value['source_ids']); sources.update(value['source_ids'])
                    target.append(value['group']); case_hashes[id] = hashlib.sha256(canonical(value)).hexdigest()
            # Entire author groups are isolated, stronger than only separating adjacent chapters.
            source_groups = {hashlib.sha256(document(db,'sample',id)['owner'].encode()).hexdigest() for id in payload.source_ids}
            if (set(development) | source_groups).intersection(holdout): raise HTTPException(409, '同一作者或合成分组不能同时用于调试和独立评测。')
            value = payload.model_dump() | {'source_ids': sorted(sources), 'case_hashes': case_hashes, 'created_by': actor['id']}
            old = document(db, 'improvement', payload.id)
            if old and json.loads(old['payload']) != value: raise HTTPException(409, '候选已冻结，请创建新编号。')
            if not old: put(db, 'improvement', payload.id, actor['id'], value, identity.clock(), 'candidate')
            store.audit(db, actor['id'], 'improvement.created', payload.id)
            return {'id': payload.id, 'frozen': True}

    @router.post('/v1/admin/evaluations')
    def evaluate(payload: Evaluation, authorization: str | None = Header(default=None)):
        with store.transaction() as db:
            actor = identity.authorize(db, bearer(authorization), 'evaluation.edit')
            row = document(db, 'improvement', payload.improvement_id)
            if not row: raise HTTPException(404, '候选不存在或引用样例已被删除。')
            candidate = json.loads(row['payload']); source_ids_present(db, candidate['source_ids'])
            if candidate['created_by'] == actor['id']: raise HTTPException(409, '请由另一位评审账号独立比较结果。')
            ids = [c.case_id for c in payload.comparisons]
            if len(set(ids)) != len(ids) or set(ids) != set(candidate['holdout_case_ids']): raise HTTPException(409, '必须完整比较冻结的独立评测集。')
            cases = []
            for id in ids:
                case = document(db, 'evaluation_case', id)
                if not case: raise HTTPException(409, '评测样例已失效。')
                value = json.loads(case['payload']); cases.append(value)
                if hashlib.sha256(canonical(value)).hexdigest() != candidate['case_hashes'][id]: raise HTTPException(409, '冻结样例已改变。')
            regressions = sum(c.before_pass and not c.after_pass for c in payload.comparisons)
            gains = sum(not c.before_pass and c.after_pass for c in payload.comparisons)
            if payload.decision == 'approve' and (regressions or not gains or not all(c.after_pass for c in payload.comparisons)):
                raise HTTPException(409, '出现退步、未通过样例或没有改善，不能批准发布。')
            value = payload.model_dump() | {'source_ids': candidate['source_ids'], 'reviewed_by': actor['id'],
                'feedback_ids': candidate['feedback_ids'],
                'sample_count': len(cases), 'genres': sorted({c['genre'] for c in cases}),
                'origin_counts': {k: sum(c['origin'] == k for c in cases) for k in ('synthetic','consented')},
                'regressions': regressions, 'gains': gains}
            old = document(db, 'evaluation_run', payload.id)
            if old and json.loads(old['payload']) != value: raise HTTPException(409, '评测结果不可覆盖。')
            if not old: put(db, 'evaluation_run', payload.id, actor['id'], value, identity.clock(), payload.decision)
            store.audit(db, actor['id'], 'evaluation.' + payload.decision, payload.id)
            return value

    @router.put('/v1/admin/rules/{release_id}')
    def publish(payload: Publish, release_id: str, authorization: str | None = Header(default=None)):
        with store.transaction() as db:
            actor = identity.authorize(db, bearer(authorization), 'release.publish' if payload.state == 'published' else 'release.pause')
            row = document(db, 'rule_release', release_id)
            if not row: raise HTTPException(404, '请先离线签名并暂存建议包。')
            if row['revision'] != payload.expected_revision or row['state'] == 'withdrawn': raise HTTPException(409, '发布状态已改变。')
            value = json.loads(row['payload']); bundle = value['envelope']['signed']
            if payload.state == 'published':
                _, policy = trust_policy(store, identity.clock())
                verify_rules(value['envelope'], policy, identity.clock())
                require_approval(db, bundle, store.settings.environment)
            put(db, 'rule_release', release_id, row['owner'], value, identity.clock(), payload.state, row['revision'] + 1)
            store.audit(db, actor['id'], 'rules.' + payload.state, release_id)
            return {'saved': True}

    @router.get('/v1/public/rules/latest')
    def latest():
        with store.transaction() as db:
            rows = db.execute("SELECT payload FROM documents WHERE kind='rule_release' AND state='published'").fetchall()
            if not rows: return {'release': None}
            _, policy = trust_policy(store, identity.clock()); valid = []
            for row in rows:
                value = json.loads(row['payload'])
                try:
                    bundle = verify_rules(value['envelope'], policy, identity.clock())
                    require_approval(db, bundle.model_dump(), store.settings.environment)
                    valid.append(value['envelope'])
                except (HTTPException, ValueError): continue
            return {'release': max(valid, key=lambda x:x['signed']['sequence']) if valid else None}
    return router


def require_approval(db, bundle, environment):
    issue = document(db, 'improvement', bundle['improvement_id']); evaluation = document(db, 'evaluation_run', bundle['evaluation_id'])
    if not issue or not evaluation or evaluation['state'] != 'approve': raise HTTPException(409, '缺少有效的候选和批准评测。')
    candidate = json.loads(issue['payload']); result = json.loads(evaluation['payload'])
    source_ids_present(db, result['source_ids'])
    if result['improvement_id'] != issue['id'] or candidate['rule_ids'] != bundle['rule_ids']: raise HTTPException(409, '签名包与评测候选不一致。')
    if environment == 'production' and not result['origin_counts']['consented']:
        raise HTTPException(409, '只有合成演练证据，尚不能面向正式用户发布。')


def stage_rules(store, envelope, now):
    from cloud.releases import trust_policy
    _, policy = trust_policy(store, now); bundle = verify_rules(envelope, policy, now)
    with store.transaction() as db:
        require_approval(db, bundle.model_dump(), store.settings.environment)
        if document(db, 'rule_release', bundle.id): raise HTTPException(409, '建议包编号已存在，禁止覆盖。')
        rows = db.execute("SELECT payload FROM documents WHERE kind='rule_release'").fetchall()
        if any(json.loads(r['payload'])['envelope']['signed']['sequence'] >= bundle.sequence for r in rows):
            raise HTTPException(409, '建议包序号必须递增。')
        put(db, 'rule_release', bundle.id, 'offline-operator', {'envelope': envelope}, now, 'draft')
    return {'id': bundle.id, 'state': 'draft'}
