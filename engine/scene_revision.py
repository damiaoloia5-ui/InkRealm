"""Source-bound review/revision steps over stored scene candidates."""
from dataclasses import dataclass
import json

from pydantic import ValidationError

from engine.context_builder import ContextBudget, ContextBlocked
from engine.library import LibraryError, RevisionConflict
from engine.scene_runner import SceneRunner
from engine.scene_backcheck import SceneBackcheck
from engine.skill_execution import SkillExecution
from engine.skill_outputs import SourceText, Evidence, check_evidence
from engine.skill_prompt import build_skill_request
from engine.model_capabilities import request_input_bound
from engine.skill_registry import SkillError, canonical, digest
from engine.writing_rules import WritingRules, rule_constraints, opening_window


@dataclass(frozen=True)
class SceneEditScope:
    encoded: str

    @property
    def record(self): return json.loads(self.encoded)


def source_record(source):
    return {'source_id':source.source_id,'version_id':source.version_id,'text':source.text,'sha256':source.sha256}


class SceneRevision:
    def __init__(self, library, registry):
        self.registry = registry
        self.scenes = SceneRunner(library,registry)

    def _node(self, runtime, call_id, depth=0):
        if depth>6: raise LibraryError('场景修订链超过有界深度。')
        receipt = runtime.execution_record(call_id)
        scopes = [e['detail'] for e in receipt['events'] if e['kind']=='workflow_scope']
        if len(scopes)!=1: raise LibraryError('候选没有唯一的生成来源。')
        scope = scopes[0]
        if scope.get('kind')=='scene_draft_run_v1':
            result = self.scenes.result(runtime,call_id)
            if not result['workflow_current']: raise RevisionConflict('初稿来源或授权已变化。')
            draft = result['proposal']['output']['draft_candidate']
            return {'root':call_id,'root_scope':scope,'text':draft['content'],'unresolved':draft['unresolved'],
                    'round':0,'stage':'draft','protected_spans':[],'proposal':result['proposal'],
                    'call_id':call_id,'scope':scope}
        if scope.get('kind')!='scene_edit_run_v1': raise LibraryError('不是场景审查或修订运行。')
        parent = self._node(runtime,scope['parent_call_id'],depth+1)
        rebuilt = self._prepare(parent,scope['stage'],scope['model'],scope['budget_request'],
                                scope['selected_issue_codes'],scope['added_protected_spans'],runtime)
        if rebuilt.encoded!=canonical(scope): raise RevisionConflict('修订链的输入依据已变化。')
        context = self.registry.prepare(scope['task_type'],scope['skill_context']['inputs'])
        checked = [e['detail'] for e in receipt['events'] if e['kind']=='output_checked']
        if len(checked)!=1 or not runtime.result_eligible(self.registry,context,call_id):
            raise LibraryError('审查或修订没有可用的完整结果。')
        proposal = checked[0]
        text = proposal['preview'] if scope['stage']=='revision' else parent['text']
        protected = scope['protected_spans']
        unresolved = parent['unresolved']
        if scope['stage']=='review':
            unresolved=list(dict.fromkeys([*unresolved,*scope['backcheck']['author_only']['unresolved']]))
        if scope['stage']=='revision':
            revised = proposal['output']['revision_candidate']
            unresolved = list(dict.fromkeys([*unresolved,*revised['unresolved_issues']]))
            mapped=[]
            for item in protected:
                span=item['codepoint_span']
                shift=sum(len(p['replacement'])-(p['codepoint_span']['end']-p['codepoint_span']['start'])
                          for p in revised['patches'] if p['codepoint_span']['end']<=span['start'])
                mapped.append({**item,'source_hash':digest(text),
                               'codepoint_span':{'start':span['start']+shift,'end':span['end']+shift}})
            protected=mapped
        return {**parent,'text':text,'unresolved':unresolved,'round':scope['round'],'stage':scope['stage'],
                'protected_spans':protected,'proposal':proposal,'call_id':call_id,'scope':scope}

    def _prepare(self, parent, stage, model, raw_budget, selected, added_protected, runtime=None):
        if stage not in ('review','revision'): raise LibraryError('未知场景编辑阶段。')
        if (stage=='review' and parent['stage'] not in ('draft','revision')) or (stage=='revision' and parent['stage']!='review'):
            raise LibraryError('须按初稿/修订稿 → 诊断 → 作者选问题 → 局部修订推进。')
        if (not isinstance(selected,list) or len(selected)>128 or
                any(not isinstance(code,str) for code in selected) or len(selected)!=len(set(selected))):
            raise LibraryError('已选问题代码无效。')
        if not isinstance(added_protected,list) or len(added_protected)>128:
            raise LibraryError('新增保护区须为有限列表。')
        if stage=='review' and selected: raise LibraryError('诊断阶段不能预选尚未产生的问题。')
        if stage=='revision' and (not selected or added_protected):
            raise LibraryError('修订须明确选定诊断问题；保护区须在诊断准备时固定。')
        round_number=parent['round']+(stage=='revision')
        if round_number>2: raise LibraryError('同一初稿最多两轮局部修订，不能自动循环。')
        try:
            budget=ContextBudget.model_validate(raw_budget)
            source=SourceText('scene:'+parent['root'],parent['call_id'],parent['text'])
            protected=[*parent['protected_spans'],*added_protected]
            if len(protected)>128: raise LibraryError('累计保护区超过上限。')
            for item in protected:
                evidence=Evidence.model_validate(item)
                if evidence.source_id!=source.source_id: raise LibraryError('保护区必须对应当前候选。')
                check_evidence(evidence,{source.source_id:source})
        except ValidationError as exc:
            raise LibraryError('预算或保护区字段无效。') from exc
        root=parent['root_scope']; basis=root['skill_context']['inputs']
        backcheck=(SceneBackcheck(self.scenes.library).scan(root,source) if stage=='review' else parent['scope']['backcheck'])
        material=backcheck['model_context'] or basis['context_material']
        material_hash=digest(canonical(material))
        reference=SourceText('context:'+material_hash,material_hash,canonical(material))
        sources=sorted([source_record(source),source_record(reference)],key=lambda s:s['source_id'])
        common={'adjacent_context':reference.text,'author_constraints':basis['author_constraints'],
                'evidence_sources':sources,'protected_spans':protected,'unresolved':parent['unresolved'],
                'voice_constraints':basis.get('voice_constraints',[]),'continuity_hints':backcheck['model_hints']}
        if root.get('writing_rules_snapshot'):
            if runtime is None:raise LibraryError('诊断作品规则需要原运行资料库。')
            rules=WritingRules(self.scenes.library,runtime).resolve(root['project_id'],{
                'version_id':root['writing_rules_snapshot']['version_id'],'stage':stage,
                'chapter_position':root['plan_reference']['chapter']['position']})
            common['author_constraints']=[*root['base_author_constraints'],*rule_constraints(rules)]
            common['writing_rules_snapshot']=rules
            if any(r['key']=='urban_opening' for r in rules['included']):
                common['opening_check_range']=opening_window(source.text)
        issues=[]
        if stage=='review':
            task='review'
            inputs={**common,'document_version':source.version_id,'document_hash':source.sha256,'full_scene':source.text}
        else:
            task='local_revision'
            available={i['code']:i for i in parent['proposal']['output']['issues']}
            if set(selected)-set(available): raise LibraryError('只能修订当前诊断中明确选定的问题。')
            issues=[available[code] for code in selected]
            inputs={**common,'base_hash':source.sha256,'source_text':source.text,'accepted_issues':issues}
        context=self.registry.prepare(task,inputs)
        request=build_skill_request(self.registry,context,model)
        estimate=request_input_bound(request)
        if estimate>budget.input_tokens:
            raise ContextBlocked('full_request_budget_exceeded',{'estimated_input_tokens':estimate,'input_limit':budget.input_tokens})
        record={'kind':'scene_edit_run_v1','parent_call_id':parent['call_id'],'root_call_id':parent['root'],
            'stage':stage,'round':int(round_number),'model':model,'task_type':task,
            'selected_issue_codes':selected,'added_protected_spans':added_protected,'protected_spans':protected,
            'budget_request':budget.model_dump(),'estimated_input_tokens':estimate,'request_hash':request.fingerprint,
            'skill_context':context.record,'source':source_record(source),'evidence_sources':sources,
            'backcheck':backcheck,
            'accepted_issues':issues,'acceptance_allowed':False,'semantic_status':'not_verified'}
        encoded=canonical(record)
        if len(encoded.encode('utf-8'))>2_000_000: raise LibraryError('编辑快照超过本地记录上限。')
        return SceneEditScope(encoded)

    def prepare(self, runtime, parent_call_id, *, stage, model, budget, selected_issue_codes=None, protected_spans=None):
        parent=self._node(runtime,parent_call_id)
        scope=self._prepare(parent,stage,model,budget,
                            [] if selected_issue_codes is None else selected_issue_codes,
                            [] if protected_spans is None else protected_spans,runtime)
        self.recheck(runtime,scope)
        return scope

    def recheck(self, runtime, scope):
        record=scope.record
        parent=self._node(runtime,record['parent_call_id'])
        current=self._prepare(parent,record['stage'],record['model'],record['budget_request'],
                              record['selected_issue_codes'],record['added_protected_spans'],runtime)
        if current.encoded!=scope.encoded: raise RevisionConflict('编辑候选依据已变化。')
        return True

    def execution(self, runtime, scope, policy, adapter, *, profile_id, request_key):
        self.recheck(runtime,scope); record=scope.record
        parent=self._node(runtime,record['parent_call_id'])
        context=self.registry.prepare(record['task_type'],record['skill_context']['inputs'])
        sources=[SourceText(s['source_id'],s['version_id'],s['text']) for s in record['evidence_sources']]
        source=next(s for s in sources if s.source_id==record['source']['source_id'])
        return SkillExecution(runtime,self.registry,policy,adapter,context,profile_id=profile_id,
            project_id=parent['root_scope']['project_id'],model=record['model'],run_id='scene-'+record['root_call_id'],
            request_key=request_key,estimated_input=record['estimated_input_tokens'],source=source,evidence_sources=sources,
            accepted_issues=record['accepted_issues'],protected_spans=record['protected_spans'],
            scope_check=lambda:self.recheck(runtime,scope),workflow_scope=record)

    def result(self, runtime, call_id):
        receipt=runtime.execution_record(call_id)
        checked=[e['detail'] for e in receipt['events'] if e['kind']=='output_checked']
        try:
            node=self._node(runtime,call_id)
            return {**receipt,'workflow_current':True,'preview':node['text'],'unresolved':node['unresolved'],
                    'protected_spans':node['protected_spans'],'stage':node['stage'],'round':node['round'],
                    'acceptance_allowed':False}
        except (LibraryError,SkillError):
            return {**receipt,'workflow_current':False,'proposal':checked[0] if len(checked)==1 else None,
                    'acceptance_allowed':False}
