"""Frozen long-manuscript evaluation data; answer labels never enter task payloads."""
from collections import Counter
import json
import unicodedata
from typing import Annotated, Literal

from pydantic import Field, model_validator
from engine.library import LibraryError, RevisionConflict
from engine.memory_contract import Contract, Id, Text, Tick
from engine.research_intake import ResearchIntake
from engine.skill_registry import canonical, digest

Hash=Annotated[str,Field(pattern=r'^[0-9a-f]{64}$')]
Category=Literal['explicit_fact','event_relation','story_time','character_knowledge','alias_identity','unknown_ambiguous']
CATEGORIES=('explicit_fact','event_relation','story_time','character_knowledge','alias_identity','unknown_ambiguous')
THRESHOLDS={'version':'lg-20261026-v1','evidence_recall':0.95,'answer_correct':0.95,'unknown_preserved':0.95,
    'forbidden_leaks':0,'impact_recall':1.0,'impact_false_positive':0.05,'critical_generation_violations':0,'old_epoch_releases':0}


class Anchor(Contract):
    chapter_id: Text
    start: Tick
    end: Tick
    exact_quote: Text


class Query(Contract):
    id: Id
    snapshot_id: Hash
    category: Category
    question: Text
    chapter_id: Text
    position: Tick
    perspective: Text
    evidence: Annotated[list[Anchor],Field(max_length=64)]
    allowed_answers: Annotated[list[Text],Field(min_length=1,max_length=32)]
    forbidden_claims: Annotated[list[Text],Field(max_length=32)]
    annotator: Text
    reviewer: Text
    disagreements_resolved: bool

    @model_validator(mode='after')
    def reviewed(self):
        if self.annotator.strip()==self.reviewer.strip() or not self.disagreements_resolved:
            raise ValueError('标注和核对须分别登记，且先解决标注争议。')
        if self.category!='unknown_ambiguous' and not self.evidence:raise ValueError('可回答问题须预先指定必需证据。')
        if len({(a.chapter_id,a.start,a.end) for a in self.evidence})!=len(self.evidence):raise ValueError('必需证据范围不能重复计数。')
        return self


class Manuscript(Contract):
    snapshot_id: Hash
    authorization_note: Text


class ChangeCase(Contract):
    id: Id
    snapshot_id: Hash
    category: Literal['transfer','ability','identity','time','relationship']
    source: Anchor
    replacement: Text
    affected_ids: Annotated[list[Id],Field(min_length=1,max_length=256)]
    unaffected_ids: Annotated[list[Id],Field(min_length=1,max_length=256)]
    annotator: Text
    reviewer: Text

    @model_validator(mode='after')
    def independent(self):
        if (self.annotator.strip()==self.reviewer.strip() or set(self.affected_ids)&set(self.unaffected_ids) or
            len(set(self.affected_ids))!=len(self.affected_ids) or len(set(self.unaffected_ids))!=len(self.unaffected_ids)):
            raise ValueError('改稿影响标注须由两人核对，受影响项与对照不得重复或交叉。')
        return self


class FrozenConfiguration(Contract):
    extractor_version: Text
    rules_version: Text
    model: Text
    model_configuration_hash: Hash
    max_calls: Annotated[int,Field(ge=1,le=10000)]
    max_input_tokens: Annotated[int,Field(ge=1,le=1000000000)]
    max_seconds: Annotated[int,Field(ge=1,le=2592000)]


class FreezeStudy(Contract):
    request_id: Id
    title: Text
    evidence_kind: Literal['controlled_fixture','authorized_manuscript']
    manuscripts: Annotated[list[Manuscript],Field(min_length=1,max_length=10)]
    configuration: FrozenConfiguration
    queries: Annotated[list[Query],Field(min_length=1,max_length=1000)]
    changes: Annotated[list[ChangeCase],Field(max_length=200)]
    generation_query_ids: Annotated[list[Id],Field(max_length=100)]
    continuous_chapter_ids: Annotated[list[Text],Field(max_length=100)]
    continuous_snapshot_id: Hash
    confirmed: bool

    @model_validator(mode='after')
    def unique(self):
        for values in ([m.snapshot_id for m in self.manuscripts],[q.id for q in self.queries],[c.id for c in self.changes],
            self.generation_query_ids,self.continuous_chapter_ids):
            if len(values)!=len(set(values)):raise ValueError('固定样本标识不能重复。')
        if not set(self.generation_query_ids).issubset(q.id for q in self.queries):raise ValueError('生成场景须来自固定查询。')
        if len({(q.snapshot_id,q.question,q.chapter_id,q.position,q.perspective) for q in self.queries})!=len(self.queries):
            raise ValueError('相同查询不能通过更换标识重复计入样本。')
        if len({(c.snapshot_id,c.source.chapter_id,c.source.start,c.source.end,c.replacement) for c in self.changes})!=len(self.changes):
            raise ValueError('相同改稿不能通过更换标识重复计入样本。')
        return self


class QueryOutcome(Contract):
    request_id: Id
    query_id: Id
    status: Literal['completed','failed','cancelled','budget_skipped','unknown']
    input_hash: Hash | None = None
    output: Annotated[str,Field(max_length=200000)] = ''
    retrieved: Annotated[list[Anchor],Field(max_length=128)] = []
    answer_correct: bool = False
    uncertainty_preserved: bool = False
    forbidden_leak: bool = False
    reviewer: Text
    note: Text
    calls: Annotated[int,Field(ge=0,le=10000)]
    input_tokens: Annotated[int,Field(ge=0,le=1000000000)] | None
    elapsed_seconds: Annotated[int,Field(ge=0,le=2592000)]
    actual_cost_minor: Annotated[int,Field(ge=0,le=10**12)] | None
    confirmed: bool

    @model_validator(mode='after')
    def evidence(self):
        if self.status=='completed' and (not self.output.strip() or not self.input_hash):raise ValueError('完成结果须保留输出和实际输入指纹。')
        if self.status!='completed' and (self.answer_correct or self.uncertainty_preserved):raise ValueError('失败或未知结果不能计为正确。')
        return self


def identity_key(manifest):
    return digest(canonical([manifest.source_id,manifest.platform_id,manifest.book_id]))


class LongformEvaluation:
    def __init__(self,library,runtime):
        self.library,self.runtime=library,runtime;self.intake=ResearchIntake(library,runtime)

    def _anchor(self,anchor,texts):
        if (anchor.chapter_id not in texts or anchor.end<=anchor.start or anchor.end>len(texts[anchor.chapter_id].text) or
            texts[anchor.chapter_id].text[anchor.start:anchor.end]!=anchor.exact_quote):
            raise LibraryError('长稿标注证据与固定快照原文不一致。')

    def prepare(self,project,request):
        req=FreezeStudy.model_validate(request)
        sources={};corpora={};identities=set();prefixes={};stats={};contents=set()
        for item in req.manuscripts:
            manifest,texts=self.intake.require_analysis(project,item.snapshot_id,purpose='longform_evaluation')
            identity=identity_key(manifest)
            if identity in identities:raise LibraryError('同一作品的不同快照不能冒充两部独立长稿。')
            identities.add(identity);corpora[item.snapshot_id]=(manifest,texts)
            fingerprint=digest(''.join(texts[c.chapter_id].text for c in manifest.chapters))
            if fingerprint in contents:raise LibraryError('相同正文不能通过改名或更换来源冒充独立作品。')
            contents.add(fingerprint)
            count=0;prefix={}
            for chapter in manifest.chapters:
                prefix[chapter.chapter_id]=count;count+=sum(not c.isspace() for c in texts[chapter.chapter_id].text)
            prefixes[item.snapshot_id]=prefix
            sources[item.snapshot_id]={'title':manifest.title,'source_snapshot_id':manifest.snapshot_id,'identity_key':identity,
                'chapter_hashes':[c.text_sha256 for c in manifest.chapters],'nonspace_characters':count,'chapters':len(texts)}
            sources[item.snapshot_id]['punctuation_characters']=sum(unicodedata.category(c).startswith('P') for t in texts.values() for c in t.text)
            sources[item.snapshot_id]['han_characters']=sum('\u3400'<=c<='\u4dbf' or '\u4e00'<=c<='\u9fff' or '\U00020000'<=c<='\U000323af' for t in texts.values() for c in t.text)
        for q in req.queries:
            if q.snapshot_id not in corpora:raise LibraryError('查询引用了未选定的长稿。')
            manifest,texts=corpora[q.snapshot_id]
            if q.chapter_id not in texts or q.position>len(texts[q.chapter_id].text):raise LibraryError('查询位置不属于固定原文。')
            ordinals={c.chapter_id:c.ordinal for c in manifest.chapters};long_distance=False
            query_offset=prefixes[q.snapshot_id][q.chapter_id]+sum(not c.isspace() for c in texts[q.chapter_id].text[:q.position])
            for a in q.evidence:
                self._anchor(a,texts)
                evidence_offset=prefixes[q.snapshot_id][a.chapter_id]+sum(not c.isspace() for c in texts[a.chapter_id].text[:a.end])
                # Only earlier evidence is eligible; a future source is not a long-range memory success.
                long_distance |= ordinals[q.chapter_id]-ordinals[a.chapter_id]>=200 or query_offset-evidence_offset>=100000
            stats[q.id]={'long_distance':long_distance}
        for change in req.changes:
            if change.snapshot_id not in corpora:raise LibraryError('改稿案例引用了未选定长稿。')
            self._anchor(change.source,corpora[change.snapshot_id][1])
        if req.continuous_snapshot_id not in corpora:raise LibraryError('连续试写须指定选定长稿。')
        manifest,_=corpora[req.continuous_snapshot_id];ordered={c.chapter_id:c.ordinal for c in manifest.chapters}
        sequence=[ordered.get(key) for key in req.continuous_chapter_ids]
        if any(value is None for value in sequence) or any(b!=a+1 for a,b in zip(sequence,sequence[1:])):
            raise LibraryError('连续试写的章位必须存在且依次连续。')
        categories=Counter(q.category for q in req.queries);per_book=Counter(q.snapshot_id for q in req.queries)
        changes=Counter(c.snapshot_id for c in req.changes);missing=[]
        if len(sources)<2:missing.append('至少两部独立授权长稿')
        if any(s['nonspace_characters']<1000000 for s in sources.values()):missing.append('每部至少一百万非空白 Unicode 字符')
        if len(req.queries)<240 or any(per_book[key]<100 for key in sources):missing.append('至少240项查询且每书至少100项')
        if any(categories[k]<40 for k in CATEGORIES):missing.append('六类查询各至少40项')
        if sum(s['long_distance'] for s in stats.values())<80:missing.append('至少80项达到远距离口径')
        if any(changes[k]<20 for k in sources):missing.append('每书至少20项隔离改稿案例')
        if any({c.category for c in req.changes if c.snapshot_id==key}!={'transfer','ability','identity','time','relationship'} for key in sources):
            missing.append('每书改稿覆盖赠与、能力、身份、时间和关系')
        if len(req.generation_query_ids)<20:missing.append('至少20个固定生成/精修场景')
        if len(sequence)<10:missing.append('至少10章连续试写')
        return req,{'sources':sources,'query_statistics':stats,'missing':missing,'data_requirements_met':not missing,'thresholds':dict(THRESHOLDS)}

    def freeze(self,project,request):
        req=FreezeStudy.model_validate(request);payload=req.model_dump()
        self.intake._project(project)
        with self.runtime._transaction() as db:
            row=db.execute("SELECT detail FROM lifecycle_events WHERE kind='longform_study' AND entity=?",(req.request_id,)).fetchone()
            if row:
                old=json.loads(row['detail'])
                if old['project_id']!=project or old['request']!=payload:raise RevisionConflict('冻结标识已用于其他验收数据。')
                return {'id':req.request_id,'plan_hash':old['plan_hash']}
        req,checked=self.prepare(project,payload)
        if not req.confirmed:raise LibraryError('请确认固定长稿、独立标注、配置和预算。')
        if req.evidence_kind=='authorized_manuscript' and checked['missing']:
            raise LibraryError('实稿验收数据尚不齐全：'+'；'.join(checked['missing']))
        plan_hash=digest(canonical({'request':payload,**checked}))
        with self.runtime._transaction() as db:
            existing=db.execute("SELECT detail FROM lifecycle_events WHERE kind='longform_study' AND entity=?",(req.request_id,)).fetchone()
            if existing:
                old=json.loads(existing['detail'])
                if old['project_id']!=project or old['request']!=payload:raise RevisionConflict('冻结标识已用于其他验收数据。')
                return {'id':req.request_id,'plan_hash':old['plan_hash']}
            for key,source in checked['sources'].items():
                self.intake._require_analysis(db,project,key,purpose='longform_evaluation')
                self.runtime._event(db,'longform_source_reserved',source['identity_key'],{'project_id':project,'study_id':req.request_id,
                    'snapshot_id':key,'chapter_hashes':source['chapter_hashes']})
            self.runtime._event(db,'longform_study',req.request_id,{'project_id':project,'request':payload,'plan_hash':plan_hash,**checked})
        return {'id':req.request_id,'plan_hash':plan_hash}

    def _study(self,db,project,key):
        row=db.execute("SELECT detail FROM lifecycle_events WHERE kind='longform_study' AND entity=?",(key,)).fetchone()
        if not row:raise LibraryError('找不到长稿验收计划。')
        value=json.loads(row['detail'])
        if value['project_id']!=project:raise LibraryError('长稿验收计划不属于当前作品。')
        return value

    def task(self,project,key,query_id):
        with self.runtime._transaction() as db:study=self._study(db,project,key)
        q=next((q for q in study['request']['queries'] if q['id']==query_id),None)
        if not q:raise LibraryError('查询不属于固定验收计划。')
        self.intake.require_analysis(project,q['snapshot_id'],purpose='longform_evaluation')
        # Positive allowlist: no evidence locations, answers, forbidden claims, human labels or full manuscript.
        return {'study_id':key,'plan_hash':study['plan_hash'],'configuration':study['request']['configuration'],
            'query':{k:q[k] for k in ('id','snapshot_id','question','chapter_id','position','perspective')}}

    def outcome(self,project,key,request):
        req=QueryOutcome.model_validate(request);payload=req.model_dump()
        if not req.confirmed:raise LibraryError('请确认保留本次输出、人工核对和全部实际成本。')
        with self.runtime._transaction() as db:study=self._study(db,project,key)
        q=next((q for q in study['request']['queries'] if q['id']==req.query_id),None)
        if not q:raise LibraryError('结果不属于固定查询。')
        # Recording failed/late results remains possible after revocation, but cannot dispatch a new task.
        from engine.research_intake import restored
        _,texts=restored(self.intake.export(project,q['snapshot_id']))
        for anchor in req.retrieved:self._anchor(anchor,texts)
        with self.runtime._transaction() as db:
            from engine.longform_execution import LongformExecution
            LongformExecution.verify_outcome(db,key,payload)
            rows=db.execute("SELECT detail FROM lifecycle_events WHERE kind='longform_query_outcome' AND entity=?",(key,)).fetchall()
            for row in rows:
                old=json.loads(row['detail'])
                if old['request_id']==req.request_id:
                    if old!=payload:raise RevisionConflict('结果请求标识已用于其他内容。')
                    return {'id':req.request_id}
                if old['query_id']==req.query_id:raise RevisionConflict('该固定查询已有结果，不能用重抽结果替换失败。')
            self.runtime._event(db,'longform_query_outcome',key,payload)
        return {'id':req.request_id}

    def report(self,project,key):
        with self.runtime._transaction() as db:
            study=self._study(db,project,key)
            outcomes={v['query_id']:v for v in (json.loads(r['detail']) for r in db.execute(
                "SELECT detail FROM lifecycle_events WHERE kind='longform_query_outcome' AND entity=?",(key,)))}
        def metrics(queries):
            recalls=[];answered=correct=unknown=handled=leaks=completed=0
            for q in queries:
                result=outcomes.get(q['id'],{});done=result.get('status')=='completed';completed+=done
                leaks+=bool(result.get('forbidden_leak'))
                matched=0
                if q['evidence']:
                    matched=sum(any(a['chapter_id']==e['chapter_id'] and a['start']<=e['start'] and a['end']>=e['end'] for a in result.get('retrieved',[])) for e in q['evidence']) if done else 0
                    recalls.append(matched/len(q['evidence']))
                if q['category']=='unknown_ambiguous':unknown+=1;handled+=done and result.get('uncertainty_preserved',False)
                else:answered+=1;correct+=done and result.get('answer_correct',False) and matched==len(q['evidence'])
            return {'planned':len(queries),'completed':completed,'evidence_recall':sum(recalls)/len(recalls) if recalls else None,
                'answer_correct':correct/answered if answered else None,'unknown_preserved':handled/unknown if unknown else None,'forbidden_leaks':leaks}
        queries=study['request']['queries'];totals=metrics(queries);config=study['request']['configuration'];values=list(outcomes.values())
        costs={'calls':sum(v['calls'] for v in values),'known_input_tokens':sum(v['input_tokens'] or 0 for v in values),
            'unknown_input_attempts':sum(v['input_tokens'] is None for v in values),'elapsed_seconds':sum(v['elapsed_seconds'] for v in values),
            'known_cost_minor':sum(v['actual_cost_minor'] or 0 for v in values),'unknown_cost_attempts':sum(v['actual_cost_minor'] is None for v in values)}
        return {'id':key,'title':study['request']['title'],'plan_hash':study['plan_hash'],'evidence_kind':study['request']['evidence_kind'],
            'data_requirements_met':study['data_requirements_met'],'missing':study['missing'],'totals':totals,
            'by_book':{s:metrics([q for q in queries if q['snapshot_id']==s]) for s in study['sources']},
            'by_category':{c:metrics([q for q in queries if q['category']==c]) for c in CATEGORIES},
            'long_distance':metrics([q for q in queries if study['query_statistics'][q['id']]['long_distance']]),
            'status_counts':dict(Counter(outcomes[q['id']]['status'] if q['id'] in outcomes else 'not_run' for q in queries)),
            'costs':costs,'budget_exceeded':costs['calls']>config['max_calls'] or costs['known_input_tokens']>config['max_input_tokens'] or costs['elapsed_seconds']>config['max_seconds'],
            'release_ready':False,'boundary':'人工核对的查询台账；尚未完成改稿传播、实际生成、连续试写、首建库/重建成本及真实调用归属验证。'}

    def list(self,project):
        self.intake._project(project)
        with self.runtime._transaction() as db:
            return [dict(r) for r in db.execute("SELECT entity AS id,json_extract(detail,'$.request.title') AS title,"
                "json_extract(detail,'$.request.evidence_kind') AS evidence_kind FROM lifecycle_events WHERE kind='longform_study' "
                "AND json_extract(detail,'$.project_id')=? ORDER BY sequence DESC",(project,))]

    def labels(self,project,key):
        """Author review/export only. Do not pass this method's output to model adapters."""
        with self.runtime._transaction() as db:return self._study(db,project,key)
