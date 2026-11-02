"""Evidence-bound voice preparation; no author-side evidence leaks into character sources."""
from dataclasses import dataclass
import json

from engine.context_builder import ContextBudget, ContextBlocked
from engine.library import LibraryError, RevisionConflict
from engine.scene_runner import SceneRunner, SceneRunScope
from engine.skill_execution import SkillExecution
from engine.skill_outputs import SourceText
from engine.skill_prompt import build_skill_request
from engine.model_capabilities import request_input_bound
from engine.skill_registry import canonical, digest
from engine.story_memory import MemoryStore


@dataclass(frozen=True)
class VoiceScope:
    encoded: str

    @property
    def record(self): return json.loads(self.encoded)


class SceneVoice:
    def __init__(self, library, registry, runtime=None):
        self.library,self.registry=library,registry
        self.scenes=SceneRunner(library,registry,runtime)

    def prepare(self, base, *, model, budget):
        root=base.record
        if root['request'].get('voice_call_id') is not None: raise LibraryError('声音准备不能循环引用声音调用。')
        self.scenes.recheck(base)
        budget=ContextBudget.model_validate(budget)
        material=root['skill_context']['inputs']['context_material']
        characters=[]
        memory=MemoryStore(self.library)
        for identifier in material['scene']['entity_ids']:
            entity=memory.record(root['project_id'],root['branch_id'],identifier)
            if entity['payload']['kind']=='entity' and entity['payload']['entity_type']=='character': characters.append(identifier)
        if not characters: raise LibraryError('当前场景没有已登记人物，可先写首章或补充人物记录；不捏造声音依据。')
        statements={r['id']:{k:r[k] for k in ('subject_id','predicate','value','object_id','qualifiers','polarity')}
                    for r in [*material['facts'],*material['claims']]}
        knowledge={}; sources=[]; owners={}
        for character in characters:
            own=[]
            for item in material['knowledge']:
                if item['character_id']!=character: continue
                own.append({k:item[k] for k in ('id','character_id','mode','assertion_id','story','narrative')})
                own[-1]['statement']=item.get('statement',statements.get(item['assertion_id']))
            knowledge[character]=own
            source=SourceText('knowledge:'+character,root['skill_context']['inputs']['context_hash'],canonical(own))
            sources.append({'source_id':source.source_id,'version_id':source.version_id,'text':source.text,'sha256':source.sha256})
            owners[source.source_id]=character
        sources.sort(key=lambda s:s['source_id'])
        inputs={'scene':material['scene'],'character_knowledge':knowledge,'relationship_state':[],
                'author_constraints':root['skill_context']['inputs']['author_constraints'],
                'character_ids':characters,'evidence_sources':sources}
        context=self.registry.prepare('scene_design',inputs); request=build_skill_request(self.registry,context,model)
        estimate=request_input_bound(request)
        if estimate>budget.input_tokens: raise ContextBlocked('full_request_budget_exceeded',{'estimated_input_tokens':estimate,'input_limit':budget.input_tokens})
        record={'kind':'scene_voice_v1','draft_scope':root,'model':model,'budget':budget.model_dump(),
            'estimated_input_tokens':estimate,'skill_context':context.record,'voice_owners':owners,
            'request_hash':request.fingerprint,'acceptance_allowed':False}
        encoded=canonical(record)
        if len(encoded.encode('utf-8'))>2_000_000: raise LibraryError('声音准备快照超过上限。')
        return VoiceScope(encoded)

    def recheck(self, scope):
        record=scope.record
        current=self.prepare(SceneRunScope(canonical(record['draft_scope'])),model=record['model'],budget=record['budget'])
        if current.encoded!=scope.encoded: raise RevisionConflict('人物声音准备依据已变化。')
        return True

    def execution(self, scope, runtime, policy, adapter, *, profile_id, request_key):
        self.recheck(scope); record=scope.record; inputs=record['skill_context']['inputs']
        context=self.registry.prepare('scene_design',inputs)
        sources=[SourceText(s['source_id'],s['version_id'],s['text']) for s in inputs['evidence_sources']]
        return SkillExecution(runtime,self.registry,policy,adapter,context,profile_id=profile_id,
            project_id=record['draft_scope']['project_id'],model=record['model'],run_id='voice-'+digest(canonical(record['draft_scope'])),
            request_key=request_key,estimated_input=record['estimated_input_tokens'],evidence_sources=sources,
            known_characters=inputs['character_ids'],voice_owners=record['voice_owners'],
            scope_check=lambda:self.recheck(scope),workflow_scope=record)

    def resolve(self, runtime, call_id, base):
        receipt=runtime.execution_record(call_id)
        scopes=[e['detail'] for e in receipt['events'] if e['kind']=='workflow_scope']
        checked=[e['detail'] for e in receipt['events'] if e['kind']=='output_checked']
        if len(scopes)!=1 or len(checked)!=1 or scopes[0].get('kind')!='scene_voice_v1':
            raise LibraryError('缺少完整人物声音准备结果。')
        scope=VoiceScope(canonical(scopes[0])); self.recheck(scope)
        if scopes[0]['draft_scope']!=base.record: raise RevisionConflict('声音准备不属于当前场景/规划/偏好。')
        context=self.registry.prepare('scene_design',scopes[0]['skill_context']['inputs'])
        if not runtime.result_eligible(self.registry,context,call_id): raise LibraryError('声音准备结果或授权已失效。')
        return checked[0]['output']['voice_constraints'],digest(scope.encoded)
