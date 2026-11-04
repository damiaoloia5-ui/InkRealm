"""Plan/memory-bound scene runs; candidate-only, no manuscript acceptance."""
from dataclasses import dataclass
import json
from typing import Annotated

from pydantic import Field, ValidationError, model_validator

from engine.context_builder import ContextBuilder, ContextRequest, ContextBudget, ContextBlocked
from engine.library import LibraryError, RevisionConflict
from engine.memory_contract import Contract, Id, Text
from engine.memory_readiness import MemoryReadiness
from engine.plans import PlanStore
from engine.scene_draft import SceneDraftInput
from engine.skill_execution import SkillExecution
from engine.skill_prompt import build_skill_request
from engine.model_capabilities import request_input_bound
from engine.skill_registry import SkillError, canonical, digest
from engine.story_memory import MemoryStore
from engine.preferences import PreferenceStore
from engine.research_contract import ResearchChoice
from engine.hotspots import HotspotChoice, Hotspots
from engine.writing_rules import WritingRules, rule_constraints


class SceneRunRequest(Contract):
    version_id: Id
    expected_plan_revision: Annotated[int, Field(ge=1)]
    chapter_node_id: Annotated[str, Field(pattern=r'^[a-z][a-z0-9_-]{0,63}$')]
    scene_intent: Text
    target_characters: Annotated[int, Field(ge=100, le=10000)]
    context_request: ContextRequest | None = None
    bootstrap_budget: ContextBudget | None = None
    preference_genres: Annotated[list[Text],Field(max_length=64)] = Field(default_factory=list)
    voice_call_id: Id | None = None
    preferences_enabled: bool = True
    research: ResearchChoice | None = None
    hotspots: HotspotChoice | None = None
    writing_rules_id: Id | None = None

    @model_validator(mode='after')
    def mode(self):
        if (self.context_request is None) == (self.bootstrap_budget is None):
            raise ValueError('须选择已发布记忆上下文或空作品首章预算之一。')
        return self

    def serialized_request(self):
        # Optional additions must not change the persisted shape of existing unassisted runs.
        excluded=set()
        if self.preferences_enabled:excluded.add('preferences_enabled')
        if self.research is None:excluded.add('research')
        if self.hotspots is None:excluded.add('hotspots')
        if self.writing_rules_id is None:excluded.add('writing_rules_id')
        return self.model_dump(exclude=excluded)


@dataclass(frozen=True)
class SceneRunScope:
    encoded: str

    @property
    def record(self): return json.loads(self.encoded)


class SceneRunner:
    def __init__(self, library, registry, runtime=None):
        self.library, self.registry = library, registry
        self.runtime=runtime
        self.plans, self.builder = PlanStore(library), ContextBuilder(library)

    def prepare(self, project_id, branch_id, raw, *, model):
        try:
            request = SceneRunRequest.model_validate(raw)
        except ValidationError as exc:
            raise LibraryError('场景运行请求字段无效。') from exc
        if request.voice_call_id is not None:
            if self.runtime is None: raise LibraryError('读取人物声音结果需要原 Skill 运行库。')
            from engine.scene_voice import SceneVoice
            base=self.prepare(project_id,branch_id,{**request.model_dump(),'voice_call_id':None},model=model)
            voices,voice_hash=SceneVoice(self.library,self.registry,self.runtime).resolve(self.runtime,request.voice_call_id,base)
            record=base.record
            context=self.registry.prepare('scene_draft',{**record['skill_context']['inputs'],'voice_constraints':voices})
            outgoing=build_skill_request(self.registry,context,model)
            estimate=request_input_bound(outgoing)
            if estimate>record['budget']['input_tokens']:
                raise ContextBlocked('full_request_budget_exceeded',{'estimated_input_tokens':estimate,'input_limit':record['budget']['input_tokens']})
            record.update(request=request.serialized_request(),skill_context=context.record,request_hash=outgoing.fingerprint,
                          voice_scope_hash=voice_hash)
            record['budget']['estimated_input_tokens']=estimate
            encoded=canonical(record)
            if len(encoded.encode('utf-8'))>2_000_000: raise LibraryError('声音与正文运行快照超过上限。')
            return SceneRunScope(encoded)
        reference = self.plans.generation_reference(project_id,branch_id,version_id=request.version_id,
            expected_plan_revision=request.expected_plan_revision,chapter_node_id=request.chapter_node_id)
        context = None
        readiness = MemoryReadiness(self.library).state(project_id,branch_id)
        if request.bootstrap_budget is not None:
            state = MemoryStore(self.library).state(project_id,branch_id)
            if (state['base_revision'] or state['memory_revision'] or state['counts'] or readiness['epoch'] or
                    reference['chapter']['position'] != 1 or reference['chapter']['depends_on']):
                raise LibraryError('空作品入口仅用于从未接受正文、没有记忆的第一章。')
            budget = request.bootstrap_budget
            material = {'scene':{'goal':request.scene_intent,'entity_ids':[],'actions':[]},
                'author_constraints':reference['protected_constraints'],'visibility':'author_audit',
                'facts':[],'claims':[],'knowledge':[],'triggered_rules':[],'optional_excerpts':[],
                'absence_means':'unknown_not_false'}
            mode = 'empty_story_first_chapter'
        else:
            context = self.builder.build(project_id,branch_id,request.context_request.model_dump())
            readiness = self.builder.require_memory_ready(context)
            material = context.model_payload
            if request.context_request.query.narrative.chapter != reference['chapter']['position']:
                raise LibraryError('叙述查询位置与目标章纲不一致。')
            budget = request.context_request.budget
            mode = 'published_memory'
        research_context=None
        if request.research is not None:
            if self.runtime is None:raise LibraryError('引用研究案例需要原 Skill 运行库。')
            from engine.research_cases import ResearchCases
            choice=request.research
            research_context={**ResearchCases(self.library,self.registry,self.runtime).context(project_id,choice.release_id,choice.case_ids,remote=True,detail_level=choice.detail_level),
                'selection_reason':choice.selection_reason}
            material={**material,'external_research':research_context}
        hotspot_context=None
        if request.hotspots is not None:
            if self.runtime is None:raise LibraryError('引用热点素材需要原 Skill 运行库。')
            hotspot_context=Hotspots(self.library,self.runtime).context(project_id,request.hotspots.model_dump())
            material={**material,'external_hotspots':hotspot_context}
        preferences=PreferenceStore(self.library).recall(project_id,{
            'entities':material['scene']['entity_ids'],'scenes':[reference['chapter']['id']],
            'genres':request.preference_genres})
        applied_preferences = preferences['included'] if request.preferences_enabled else []
        preference_rules=(["以下写作偏好不能覆盖已确认事实和人物认知。"] if applied_preferences else [])
        preference_rules += [item['payload']['rule_text'] for item in applied_preferences]
        constraints = list(dict.fromkeys([*reference['protected_constraints'],*material['author_constraints'],*preference_rules]))
        base_constraints = list(constraints)
        writing_rules = None
        if request.writing_rules_id:
            if self.runtime is None:raise LibraryError('使用作品规则需要原运行资料库。')
            writing_rules = WritingRules(self.library,self.runtime).resolve(project_id,{
                'version_id':request.writing_rules_id,'stage':'draft','chapter_position':reference['chapter']['position']})
            constraints = list(dict.fromkeys([*constraints,*rule_constraints(writing_rules)]))
        inputs = SceneDraftInput.model_validate({'plan_version_id':reference['version_id'],
            'chapter':reference['chapter'],'direction':reference['direction'],'context_hash':digest(canonical(material)),
            'context_material':material,'scene_intent':request.scene_intent,'target_characters':request.target_characters}).model_dump()
        skill_context = self.registry.prepare('scene_draft',{**inputs,'author_constraints':constraints})
        outgoing = build_skill_request(self.registry,skill_context,model)
        estimate = request_input_bound(outgoing)
        if estimate > budget.input_tokens:
            raise ContextBlocked('full_request_budget_exceeded',{'estimated_input_tokens':estimate,
                'input_limit':budget.input_tokens,'action':'split_scene_or_increase_verified_budget',
                'dropped_required_records':[]})
        # A fresh check after preparation catches concurrent source edits before a run is reserved.
        self.plans.recheck_reference(reference)
        MemoryReadiness(self.library).recheck(readiness)
        if PreferenceStore(self.library).recall(project_id,preferences['context'])!=preferences:
            raise RevisionConflict('准备期间作者偏好已变化，请重新准备。')
        if research_context is not None:
            current={**ResearchCases(self.library,self.registry,self.runtime).context(project_id,request.research.release_id,request.research.case_ids,remote=True,detail_level=request.research.detail_level),
                'selection_reason':request.research.selection_reason}
            if current!=research_context:raise RevisionConflict('准备期间研究案例已变化，请重新准备。')
        if hotspot_context is not None and Hotspots(self.library,self.runtime).context(project_id,request.hotspots.model_dump())!=hotspot_context:
            raise RevisionConflict('准备期间热点素材已变化。')
        record = {'kind':'scene_draft_run_v1','project_id':project_id,'branch_id':branch_id,
            'request':request.serialized_request(),'model':model,'mode':mode,'plan_reference':reference,
            'readiness_snapshot':readiness,'context_pack':context.record if context else None,
            'preference_snapshot':preferences,
            'skill_context':skill_context.record,'request_hash':outgoing.fingerprint,
            'budget':{**budget.model_dump(),'estimated_input_tokens':estimate,'estimator':'utf8_bytes_v1',
                'provider_tokenizer_verified':False,'provider_output_cap_enforced':False},
            'acceptance_allowed':False,'source_manifest_visibility':'author_only'}
        if writing_rules is not None:
            record['writing_rules_snapshot']=writing_rules
            record['base_author_constraints']=base_constraints
        encoded = canonical(record)
        if len(encoded.encode('utf-8')) > 2_000_000: raise LibraryError('运行快照超过本地记录上限。')
        return SceneRunScope(encoded)

    def recheck(self, scope):
        record = scope.record
        current = self.prepare(record['project_id'],record['branch_id'],record['request'],model=record['model'])
        if current.encoded != scope.encoded:
            raise RevisionConflict('场景规划、记忆、Skill 或请求预算已变化，须重新准备。')
        return True

    def execution(self, scope, runtime, policy, adapter, *, profile_id, run_id, request_key):
        checker=SceneRunner(self.library,self.registry,runtime)
        checker.recheck(scope)
        record = scope.record
        context = self.registry.prepare('scene_draft',record['skill_context']['inputs'])
        return SkillExecution(runtime,self.registry,policy,adapter,context,profile_id=profile_id,
            project_id=record['project_id'],model=record['model'],run_id=run_id,request_key=request_key,
            estimated_input=record['budget']['estimated_input_tokens'],scope_check=lambda:checker.recheck(scope),
            workflow_scope=record)

    def result(self, runtime, call_id):
        """Recover output with a *current* source check; never automatically replay a call."""
        receipt = runtime.execution_record(call_id)
        scopes = [e['detail'] for e in receipt['events'] if e['kind']=='workflow_scope']
        checked = [e['detail'] for e in receipt['events'] if e['kind']=='output_checked']
        current = False
        if len(scopes)==1 and scopes[0].get('kind')=='scene_draft_run_v1' and len(checked)==1:
            try:
                scope = SceneRunScope(canonical(scopes[0]))
                SceneRunner(self.library,self.registry,runtime).recheck(scope)
                context = self.registry.prepare('scene_draft',scopes[0]['skill_context']['inputs'])
                current = runtime.result_eligible(self.registry,context,call_id)
            except (LibraryError,SkillError):
                current = False
        return {**receipt,'workflow_current':current,'proposal':checked[0] if len(checked)==1 else None,
                'acceptance_allowed':False,'automatic_replay':False}
