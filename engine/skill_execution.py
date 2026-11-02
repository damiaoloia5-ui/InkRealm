"""Experimental role execution through both Skill and subscription admission gates."""
from contextlib import aclosing
import json

from engine.model_adapter import ModelCall
from engine.skill_registry import SkillError, canonical
from engine.skill_prompt import build_skill_request
from engine.skill_outputs import SourceText, OutputError, validate_output, OUTPUT_CONTRACTS
from engine.memory_extraction import ExtractionScope
from engine.library import LibraryError


def bind_output_scope(context, *, source=None, evidence_sources=(), accepted_issues=(),
                      protected_spans=(), known_characters=(), report_reference=None, comparison_source=None, memory_scope=None,
                      voice_owners=None):
    inputs = context.record['inputs']
    if context.record['skills'][0]['id']=='story-workshop':
        return canonical({'workshop_input':{key:value for key,value in inputs.items() if key!='author_constraints'}})
    if context.record['skills'][0]['id'] in ('source-outline-extract','source-continuity-track'):
        return canonical({'outline_input':{key:value for key,value in inputs.items() if key!='author_constraints'}})
    if context.record['skills'][0]['id'] in ('title-generate','synopsis-generate'):
        return canonical({'copy_input':{key:value for key,value in inputs.items() if key!='author_constraints'}})
    if context.record['skills'][0]['id']=='corpus-research':
        return canonical({'research_input':{key:value for key,value in inputs.items() if key!='author_constraints'}})
    if context.record['skills'][0]['id']=='scene-draft':
        return canonical({'drafting_input':{key:value for key,value in inputs.items() if key!='author_constraints'}})
    if context.record['skills'][0]['id']=='story-planning':
        return canonical({'planning_input':{key:value for key,value in inputs.items() if key!='author_constraints'}})
    if context.record['skills'][0]['id']=='canon-propose':
        if not isinstance(memory_scope,ExtractionScope) or inputs.get('extraction_request')!=memory_scope.inputs():
            raise SkillError('记忆提取的发送选区与本地校验范围不一致。')
        return canonical({'memory_scope':memory_scope.encoded})
    sources = {item.source_id:item for item in evidence_sources}
    if len(sources) != len(evidence_sources):
        raise SkillError('校验来源标识重复。')
    for bound in (source,comparison_source):
        if bound:
            if bound.source_id in sources and bound != sources[bound.source_id]:
                raise SkillError('校验来源版本冲突。')
            sources[bound.source_id] = bound
    serialized_sources = [{'source_id':item.source_id,'version_id':item.version_id,
                           'text':item.text,'sha256':item.sha256} for item in sorted(sources.values(),key=lambda item:item.source_id)]
    if inputs.get('evidence_sources') != serialized_sources:
        raise SkillError('实际发送的证据清单与结果校验来源不一致。')
    skill_id = context.record['skills'][0]['id']
    if skill_id in ('narrative-review','article-review') and (source is None or inputs.get('full_scene') != source.text or
            inputs.get('document_hash') != source.sha256 or inputs.get('document_version') != source.version_id):
        raise SkillError('诊断正文与校验基准不一致。')
    if skill_id in ('local-revision','article-local-revision') and (source is None or inputs.get('source_text') != source.text or
            inputs.get('base_hash') != source.sha256 or inputs.get('accepted_issues') != list(accepted_issues) or
            inputs.get('protected_spans') != list(protected_spans)):
        raise SkillError('修订正文、已选问题或保护范围与校验基准不一致。')
    if skill_id=='character-voice' and inputs.get('character_ids') != list(known_characters):
        raise SkillError('人物清单与校验基准不一致。')
    if skill_id=='detection-evidence-review' and inputs.get('raw_report_reference') != report_reference:
        raise SkillError('报告引用与校验基准不一致。')
    if skill_id=='meaning-preservation-review' and (source is None or comparison_source is None or
            inputs.get('before_text') != source.text or inputs.get('after_text') != comparison_source.text or
            inputs.get('before_hash') != source.sha256 or inputs.get('after_hash') != comparison_source.sha256):
        raise SkillError('原意复核的发送文本与校验版本不一致。')
    return canonical({'source_id':source.source_id if source else None,'sources':serialized_sources,
        'comparison_id':comparison_source.source_id if comparison_source else None,
        'accepted_issues':list(accepted_issues),'protected_spans':list(protected_spans),
        'known_characters':list(known_characters),'report_reference':report_reference,'voice_owners':voice_owners})


class SkillExecution:
    def __init__(self, runtime, registry, policy, adapter, context, *, profile_id, project_id, model,
                 run_id, request_key, estimated_input, scope_check=None, workflow_scope=None, **validation):
        self.runtime, self.registry, self.policy, self.adapter = runtime, registry, policy, adapter
        self.context = context
        self.request = build_skill_request(registry,context,model)
        self.scope = bind_output_scope(context, **validation)
        if (scope_check is None) != (workflow_scope is None):
            raise SkillError('工作流校验器和来源快照须同时提供。')
        self.scope_check = scope_check
        self.workflow_scope = canonical(workflow_scope) if workflow_scope is not None else None
        if self.workflow_scope is not None:
            if len(self.workflow_scope.encode('utf-8')) > 2_000_000:
                raise SkillError('工作流来源快照超过记录上限。')
            scope_check()
        self.call = runtime.reserve(registry,context,profile_id=profile_id,project_id=project_id,model=model,
            run_id=run_id,request_key=request_key,estimated_input=estimated_input)
        self.estimated_input = estimated_input
        self.experimental = not json.loads(self.call['admission']).get('release_id')
        self.started = False
        self.local_output_bytes = None
        self.expected_connection = None

    def _output_limit(self):
        scope=json.loads(self.workflow_scope) if self.workflow_scope else {}
        budgets=[scope.get('budget',{}),scope.get('budget_request',{}),scope.get('options',{}).get('budget',{}),
                 scope.get('basis',{}).get('task',{}).get('budget') or {}]
        limits=[8192]
        for budget in budgets:
            for key in ('output_tokens','max_output_tokens'):
                value=budget.get(key)
                if type(value) is int and value>0:limits.append(value)
        return min(limits)

    def _check(self, raw):
        scope = json.loads(self.scope)
        if 'workshop_input' in scope:
            return validate_output('story-workshop',raw,workshop_input=scope['workshop_input'])
        if 'outline_input' in scope:
            return validate_output(self.context.record['skills'][0]['id'],raw,outline_input=scope['outline_input'])
        if 'copy_input' in scope:
            return validate_output(self.context.record['skills'][0]['id'],raw,copy_input=scope['copy_input'])
        if 'research_input' in scope:
            return validate_output('corpus-research',raw,research_input=scope['research_input'])
        if 'drafting_input' in scope:
            return validate_output('scene-draft',raw,drafting_input=scope['drafting_input'])
        if 'planning_input' in scope:
            return validate_output('story-planning',raw,planning_input=scope['planning_input'])
        if 'memory_scope' in scope:
            return validate_output('canon-propose',raw,memory_scope=ExtractionScope(scope['memory_scope']))
        sources = {item['source_id']:SourceText(item['source_id'],item['version_id'],item['text']) for item in scope['sources']}
        return validate_output(self.context.record['skills'][0]['id'],raw,
            source=sources.get(scope['source_id']), evidence_sources=tuple(sources.values()),
            comparison_source=sources.get(scope['comparison_id']),
            accepted_issues=scope['accepted_issues'], protected_spans=scope['protected_spans'],
            known_characters=scope['known_characters'], report_reference=scope['report_reference'],voice_owners=scope.get('voice_owners'))

    async def stream(self):
        if self.started:
            raise SkillError('同一 Skill 执行器不能重复消费。')
        self.started = True
        owner = self.runtime.claim_execution(self.registry,self.context,self.call['id'],self.request.fingerprint)
        model_call = None
        dispatched = settled = model_started = False
        raw_parts = []
        received_bytes = 0
        try:
            if self.scope_check:
                self.scope_check()
                self.runtime.checkpoint(self.call['id'],owner=owner,kind='workflow_scope',
                                        payload=json.loads(self.workflow_scope))
            model_call = ModelCall(self.policy,self.adapter,self.request,estimated_input_tokens=self.estimated_input,
                                   request_key='skill-'+self.call['id'],output_limit=self._output_limit(),expected_connection=self.expected_connection,
                                   output_schema=OUTPUT_CONTRACTS[self.context.record['skills'][0]['id']].model_json_schema())
            model_call.coalesce_deltas = True
            self.runtime.checkpoint(self.call['id'],owner=owner,kind='execution_link',
                                    payload={'model_call_id':model_call.reservation['id'],
                                        'adapter_profile':model_call.adapter_profile,'wire_request_hash':model_call.request.fingerprint,
                                        'adaptation':model_call.request.body.get('_adaptation')})
            if self.scope_check: self.scope_check()
            self.runtime.dispatch(self.registry,self.context,self.call['id'],owner=owner)
            dispatched = True
            async with aclosing(model_call.stream()) as events:
                model_started = True
                async for item in events:
                    if item['type']=='delta':
                        text=item['text'];piece=text.encode('utf-8')
                        exceeded=self.local_output_bytes is not None and received_bytes+len(piece)>self.local_output_bytes
                        if exceeded:text=piece[:max(0,self.local_output_bytes-received_bytes)].decode('utf-8',errors='ignore')
                        received_bytes+=len(text.encode('utf-8'));raw_parts.append(text)
                        from engine.stream_buffer import durable
                        await durable(self.runtime.checkpoint,self.call['id'],owner=owner,kind='output_chunk',payload={'text':text})
                        yield {**item,'text':text,'skill_call_id':self.call['id'],'experimental':self.experimental}
                        if exceeded:raise LibraryError('阶段输出达到本地上限，保留部分输出及未知用量，不重发。')
                        continue
                    proposal, state = None, item['outcome']
                    if state=='completed':
                        try:
                            proposal = self._check(''.join(raw_parts))
                        except OutputError:
                            state = 'failed'
                            self.runtime.checkpoint(self.call['id'],owner=owner,kind='output_rejected',
                                                    payload={'reason':'structure_or_anchors','raw_preserved':True})
                        else:
                            self.runtime.checkpoint(self.call['id'],owner=owner,kind='output_checked',payload=proposal.record)
                    self.runtime.finish(self.call['id'],state,actual_input=(item.get('usage') or {}).get('input_tokens'))
                    settled = True
                    eligible = False
                    if proposal:
                        try:
                            eligible = self.runtime.result_eligible(self.registry,self.context,self.call['id'])
                        except SkillError:
                            eligible = False
                        if self.scope_check:
                            try:
                                self.scope_check()
                            except (LibraryError,SkillError):
                                eligible = False
                                self.runtime.checkpoint(self.call['id'],owner=owner,kind='workflow_stale',
                                    payload={'reason':'source_snapshot_changed','raw_preserved':True})
                    yield {**item, 'type':'completed' if proposal and eligible else 'incomplete' if state in ('completed','incomplete','outcome_unknown') else 'failed',
                        'outcome':state,'skill_call_id':self.call['id'],'experimental':self.experimental,'proposal':proposal.record if proposal else None,
                        'experiment_eligible':eligible,'acceptance_allowed':False,
                        'message':('实验结果已保留，仍需后续审查。' if self.experimental else '限定默认配置的结果已保留，仍需作者审查。') if proposal and eligible else '结果未通过当前完整性或授权检查；保留原始输出。'}
                    return
        finally:
            if not settled:
                self.runtime.finish(self.call['id'],'outcome_unknown' if dispatched else 'cancelled_before_dispatch')
            if model_call is not None and not model_started:
                # Reservation is owned by this execution; no network dispatch occurred.
                self.policy.finish(model_call.reservation['id'],'cancelled_before_dispatch')
