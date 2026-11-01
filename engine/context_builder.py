"""Finite, inspectable context packs; readiness and model dispatch remain separate."""
from dataclasses import dataclass
import json
from typing import Annotated

from pydantic import Field, ValidationError, model_validator

from engine.library import LibraryError, RevisionConflict
from engine.memory_contract import Contract, MemoryQuery, Id, Ids, Text, Evidence
from engine.story_memory import MemoryStore
from engine.memory_readiness import MemoryReadiness
from engine.skill_registry import canonical, digest


class ContextBudget(Contract):
    window_tokens: Annotated[int, Field(ge=1, le=4000000)]
    input_tokens: Annotated[int, Field(ge=1, le=2000000)]
    output_tokens: Annotated[int, Field(ge=1)]
    overhead_tokens: Annotated[int, Field(ge=1)]
    safety_tokens: Annotated[int, Field(ge=1)]

    @model_validator(mode='after')
    def fits(self):
        if self.input_tokens+self.output_tokens+self.overhead_tokens+self.safety_tokens>self.window_tokens:
            raise ValueError('输入、输出、消息开销和估算余量合计超出窗口。')
        return self


class SceneDependencies(Contract):
    goal: Text
    entity_ids: Ids
    actions: Annotated[list[Text], Field(max_length=32)]


class ConditionalRule(Contract):
    id: Id
    assertion_id: Id
    when_entities: Ids
    when_actions: Annotated[list[Text], Field(max_length=32)]

    def matches(self, scene):
        return (set(self.when_entities).issubset(scene.entity_ids) and
                set(self.when_actions).issubset(scene.actions))


class OptionalExcerpt(Contract):
    id: Id
    evidence: Evidence


class ContextRequest(Contract):
    query: MemoryQuery
    scene: SceneDependencies
    author_constraints: Annotated[list[Text], Field(max_length=64)]
    required_record_ids: Ids
    rules: Annotated[list[ConditionalRule], Field(max_length=128)]
    optional_excerpts: Annotated[list[OptionalExcerpt], Field(max_length=64)]
    budget: ContextBudget

    @model_validator(mode='after')
    def distinct(self):
        for values in (self.required_record_ids,self.scene.entity_ids,self.scene.actions,
                       [rule.id for rule in self.rules],[item.id for item in self.optional_excerpts]):
            if len(values)!=len(set(values)):
                raise ValueError('上下文范围标识/动作不能重复。')
        if self.query.policy=='character' and self.optional_excerpts:
            raise ValueError('人物包不接收作者原文片段，以免旁白或未来身份泄漏。')
        return self


class ContextBlocked(LibraryError):
    def __init__(self, reason, details):
        self.reason,self.details=reason,details
        super().__init__('上下文构造暂停：'+reason)


def estimate_tokens(payload):
    # Deliberately conservative local proxy, not a tokenizer or a billing value.
    return len(canonical(payload).encode('utf-8'))


@dataclass(frozen=True)
class ContextPack:
    encoded: str

    @property
    def record(self): return json.loads(self.encoded)

    @property
    def fingerprint(self): return digest(self.encoded)

    @property
    def model_payload(self): return self.record['model_payload']

    def require_dispatch(self):
        raise ContextBlocked('formal_dispatch_not_implemented',
            {'generation_ready':False,'next_gate':'M3 workflow binding and final provider request budget'})


class ContextBuilder:
    def __init__(self, library):
        self.library=library
        self.memory=MemoryStore(library)

    def _source(self, project_id, branch_id, record_id):
        with self.library.connection() as db:
            row=db.execute('SELECT payload FROM memory_records WHERE project_id=? AND branch_id=? AND id=?',
                           (project_id,branch_id,record_id)).fetchone()
            if not row: raise LibraryError('上下文来源记录不属于作品。')
            record=json.loads(row['payload'])
            return record.get('evidence')

    def _excerpt(self, project_id, branch_id, request, item):
        with self.library.connection() as db:
            self.memory._branch(db,project_id,branch_id)
            evidence=item.evidence.model_dump()
            chapter=self.library.chapter(db,project_id,evidence['chapter_id'])
            record={'kind':'assertion','evidence':evidence,'narrative':{'chapter':chapter['position'],'scene':1}}
            self.memory._evidence(db,project_id,record,request.query.base_revision)
        return {'id':item.id,'evidence':evidence}

    def build(self, project_id, branch_id, raw):
        try:
            request=ContextRequest.model_validate(raw)
        except ValidationError as exc:
            raise LibraryError('上下文请求字段无效。') from exc
        before=self.memory.state(project_id,branch_id)
        readiness=MemoryReadiness(self.library).state(project_id,branch_id)
        query=request.query.model_dump()
        if (query['base_revision'],query['memory_revision'])!=(before['base_revision'],before['memory_revision']):
            raise RevisionConflict('上下文须绑定当前正文和记忆修订；历史审查请使用 memory-query。')
        active=[rule for rule in request.rules if rule.matches(request.scene)]
        if query['policy']=='author_audit':
            entities=set(query['entity_ids'])|set(request.scene.entity_ids)
            for rule in active:
                item=self.memory.record(project_id,branch_id,rule.assertion_id)['payload']
                if item['kind']!='assertion': raise LibraryError('条件规则必须引用声明。')
                entities.add(item['subject_id'])
            if len(entities)>64: raise ContextBlocked('dependency_scope_too_large',{'entities':len(entities)})
            query['entity_ids']=sorted(entities)
        else:
            # These are matching selectors only; do not read their author-side states.
            with self.library.connection() as db:
                self.memory._branch(db,project_id,branch_id)
                for identifier in request.scene.entity_ids:
                    row=db.execute('SELECT kind FROM memory_records WHERE project_id=? AND branch_id=? AND id=?',
                                   (project_id,branch_id,identifier)).fetchone()
                    if not row or row['kind']!='entity': raise LibraryError('场景实体不属于作品/分支。')
        result=self.memory.query(project_id,branch_id,query)
        if result['unresolved']:
            raise ContextBlocked('unresolved_memory',{'records':result['unresolved']})
        visible={item['id']:item for group in ('facts','claims','knowledge') for item in result[group]}
        missing=set(request.required_record_ids)-set(visible)
        if missing:
            raise ContextBlocked('required_memory_unavailable',{'record_ids':sorted(missing),'absence_means':'unknown_not_false'})
        selected_rules=[]
        for rule in active:
            if query['policy']=='author_audit':
                matches=[item['id'] for item in result['facts'] if item['id']==rule.assertion_id]
            else:
                matches=[item['id'] for item in result['knowledge'] if item['assertion_id']==rule.assertion_id]
            if not matches:
                raise ContextBlocked('rule_source_unavailable',{'rule_id':rule.id,'absence_means':'unknown_not_false'})
            selected_rules.append({'id':rule.id,'record_ids':sorted(matches)})
        payload={'scene':request.scene.model_dump(),'author_constraints':request.author_constraints,
            'visibility':query['policy'],'facts':result['facts'],'claims':result['claims'],'knowledge':result['knowledge'],
            'triggered_rules':selected_rules,'optional_excerpts':[], 'absence_means':'unknown_not_false'}
        from engine.world_store import WorldStore
        world=WorldStore(self.library).context(project_id,branch_id,query,request.scene.entity_ids,request.scene.actions)
        if world is not None:payload['author_settings']=world['projection']
        required_cost=estimate_tokens(payload)
        if required_cost>request.budget.input_tokens:
            raise ContextBlocked('required_budget_exceeded',{'estimated_input_tokens':required_cost,
                'input_limit':request.budget.input_tokens,'token_count_quality':'estimated',
                'action':'split_scene_or_increase_verified_budget','dropped_required_records':[]})
        manifest=[{'record_id':key,'source':self._source(project_id,branch_id,key),'required':True} for key in sorted(visible)]
        omitted=[]
        for item in request.optional_excerpts:
            excerpt=self._excerpt(project_id,branch_id,request,item)
            candidate={**payload,'optional_excerpts':[*payload['optional_excerpts'],excerpt]}
            if estimate_tokens(candidate)>request.budget.input_tokens:
                omitted.append({'id':item.id,'reason':'optional_budget_exceeded'})
            else:
                payload=candidate
                manifest.append({'excerpt_id':item.id,'source':item.evidence.model_dump(),'required':False})
        after=self.memory.state(project_id,branch_id)
        if before!=after: raise RevisionConflict('构造期间正文或记忆变化，请重建上下文。')
        MemoryReadiness(self.library).recheck(readiness)
        if world is not None and WorldStore(self.library).context(project_id,branch_id,query,request.scene.entity_ids,request.scene.actions)!=world:
            raise RevisionConflict('构造期间世界设定或披露条件变化。')
        record={'schema_version':'0.1.0','project_id':project_id,'branch_id':branch_id,
            'request':request.model_dump(),'resolved_query':query,'model_payload':payload,
            'model_payload_hash':digest(canonical(payload)),'source_manifest':manifest,
            'omitted':omitted,'untriggered_rule_ids':[rule.id for rule in request.rules if rule not in active],
            'budget':{**request.budget.model_dump(),'estimated_input_tokens':estimate_tokens(payload),
                'token_count_quality':'estimated','estimator':'utf8_bytes_v1','provider_tokenizer_verified':False},
            'generation_ready':False,'readiness_snapshot':readiness,'assembly_status':'complete','absence_means':'unknown_not_false',
            'source_manifest_visibility':'author_only'}
        if world is not None:record['world_snapshot']={'revision':world['revision'],'version_id':world['version_id']}
        return ContextPack(canonical(record))

    def recheck(self, pack):
        record=pack.record
        current=self.build(record['project_id'],record['branch_id'],record['request'])
        if current.encoded!=pack.encoded:
            raise RevisionConflict('上下文内容或来源已变化。')
        return True

    def require_memory_ready(self, pack):
        self.recheck(pack)
        record=pack.record
        state=MemoryReadiness(self.library).require_ready(record['project_id'],record['branch_id'])
        if state!=record['readiness_snapshot']:
            raise RevisionConflict('上下文绑定的记忆发布记录已变化。')
        return state
