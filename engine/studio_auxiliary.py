"""Version-bound planning and incremental memory calls for the studio."""
from engine.library import LibraryError, RevisionConflict
from engine.plans import PlanStore
from engine.plan_contract import PlanningInput
from engine.memory_extraction import MemoryExtractor, ExtractionScope
from engine.scene_runner import SceneRunScope
from engine.context_builder import ContextBudget, ContextBlocked
from engine.skill_registry import canonical, digest
from engine.skill_prompt import build_skill_request
from engine.model_capabilities import request_input_bound
from engine.skill_execution import SkillExecution
from engine.writing_rules import WritingRules, rule_constraints
from engine.research_contract import ResearchChoice
from engine.research_cases import ResearchCases


class StudioAuxiliary:
    def __init__(self, library, registry, runtime):
        self.library, self.registry, self.runtime = library, registry, runtime

    def prepare(self, project_id, branch_id, *, stage, model, budget, seed=None, audience=None, chapter_id=None, version_id=None, ranges=None, existing_ids=None, writing_rules_id=None, research_choice=None):
        options = dict(stage=stage, model=model, budget=budget, seed=seed, audience=audience, chapter_id=chapter_id, version_id=version_id, ranges=ranges, existing_ids=existing_ids)
        if writing_rules_id is not None:options['writing_rules_id']=writing_rules_id
        if research_choice is not None: options['research_choice'] = ResearchChoice.model_validate(research_choice).model_dump()
        writing_rules=None
        if stage == 'planning':
            basis = PlanStore(self.library).state(project_id, branch_id)
            inputs = PlanningInput.model_validate({'seed': seed, 'audience': audience, 'current_plan': basis['selected']['content'] if basis['selected'] else None}).model_dump()
            inputs['author_constraints'] = basis['selected']['content']['protected_constraints'] if basis['selected'] else []
            if research_choice:
                choice = ResearchChoice.model_validate(research_choice)
                inputs['research'] = ResearchCases(self.library,self.registry,self.runtime).context(project_id,choice.release_id,choice.case_ids,remote=True,detail_level=choice.detail_level) | {'selection_reason':choice.selection_reason}
                inputs['author_constraints'] = [*inputs['author_constraints'], '借鉴仅限案例机制与适用条件；围绕作者自己的诉求、人物选择和后果重新设计，不照搬原作情节链，不把外部人物关系写为本作事实。']
            if writing_rules_id:
                writing_rules=WritingRules(self.library,self.runtime).resolve(project_id,{'version_id':writing_rules_id,
                    'stage':'planning','chapter_position':1 if basis['manuscript_revision']==0 else None})
                inputs['author_constraints']=[*inputs['author_constraints'],*rule_constraints(writing_rules)]
            task_type = 'story_planning'; extraction = None
        elif stage == 'memory':
            if research_choice: raise LibraryError('外部研究案例不得作为本作事实提取输入。')
            extracted = MemoryExtractor(self.library).prepare(project_id, branch_id, chapter_id, version_id, ranges=ranges, existing_ids=existing_ids or []).record
            # Stable proposal identity across prepare/dispatch and lost-ACK retry.
            extracted.pop('proposal_id'); extracted['proposal_id'] = digest(canonical(extracted))[:32]
            extraction = ExtractionScope(canonical(extracted))
            basis = extraction.record; inputs = {'extraction_request': extraction.inputs(), 'author_constraints': []}; task_type = 'memory_extract'
        else: raise LibraryError('不支持的辅助工作流。')
        context = self.registry.prepare(task_type, inputs); request = build_skill_request(self.registry, context, model)
        checked = ContextBudget.model_validate(budget); estimate = request_input_bound(request)
        if estimate > checked.input_tokens: raise ContextBlocked('full_request_budget_exceeded', {'estimated_input_tokens': estimate, 'input_limit': checked.input_tokens})
        record={'kind': 'studio_auxiliary_v1', 'project_id': project_id, 'branch_id': branch_id,
            'options': options, 'basis': basis, 'inputs': inputs, 'task_type': task_type, 'estimated_input_tokens': estimate,
            'request_hash': request.fingerprint, 'extraction': extraction.encoded if extraction else None}
        if writing_rules is not None:record['writing_rules_snapshot']=writing_rules
        return SceneRunScope(canonical(record))

    def recheck(self, scope):
        r = scope.record
        current = self.prepare(r['project_id'], r['branch_id'], **r['options'])
        if current.encoded != scope.encoded: raise RevisionConflict('规划或增量记忆来源已变化。')

    def execution(self, scope, runtime, policy, adapter, *, profile_id, request_key):
        self.recheck(scope); r = scope.record
        validation = {'memory_scope': ExtractionScope(r['extraction'])} if r['extraction'] else {}
        return SkillExecution(runtime, self.registry, policy, adapter, self.registry.prepare(r['task_type'], r['inputs']),
            profile_id=profile_id, project_id=r['project_id'], model=r['options']['model'], run_id='aux-' + digest(canonical(r['basis'])),
            request_key=request_key, estimated_input=r['estimated_input_tokens'], scope_check=lambda: self.recheck(scope), workflow_scope=r, **validation)

    def result(self, project_id, call_id, *, check_current=True):
        receipt = self.runtime.execution_record(call_id)
        scopes = [e['detail'] for e in receipt['events'] if e['kind'] == 'workflow_scope']
        outputs = [e['detail'] for e in receipt['events'] if e['kind'] == 'output_checked']
        if len(scopes) != 1 or len(outputs) != 1 or scopes[0].get('kind') != 'studio_auxiliary_v1' or scopes[0]['project_id'] != project_id:
            raise LibraryError('没有属于当前作品的完整辅助工作流结果。')
        r = scopes[0]
        if check_current:
            self.recheck(SceneRunScope(canonical(r)))
            if not self.runtime.result_eligible(self.registry, self.registry.prepare(r['task_type'], r['inputs']), call_id): raise LibraryError('辅助结果的授权已失效。')
        return r, outputs[0]

    def save_plan(self, project_id, call_id, *, version_id):
        r, output = self.result(project_id, call_id, check_current=False)
        if r['options']['stage'] != 'planning': raise LibraryError('该结果不是规划候选。')
        with self.library.connection() as db:
            old = db.execute('SELECT source_run_id FROM plan_versions WHERE project_id=? AND id=?', (project_id, version_id)).fetchone()
        if not old: self.result(project_id, call_id)
        elif old['source_run_id'] != call_id: raise RevisionConflict('规划候选 ID 已属于其他调用。')
        return PlanStore(self.library).save(project_id, r['branch_id'], version_id=version_id, parent_id=r['basis']['version_id'],
            expected_plan_revision=r['basis']['revision'], expected_manuscript_revision=r['basis']['manuscript_revision'],
            content=output['output']['plan_candidate'], created_by='model', source_run_id=call_id)

    def accept_memory(self, project_id, call_id, *, selected_ids, confirm_assertion_ids=(), author_confirmed=False):
        r, output = self.result(project_id, call_id, check_current=False)
        if r['options']['stage'] != 'memory': raise LibraryError('该结果不是记忆提议。')
        with self.library.connection() as db:
            old = db.execute('SELECT 1 FROM memory_batches WHERE project_id=? AND branch_id=? AND request_id=?',
                (project_id, r['branch_id'], r['basis']['proposal_id'])).fetchone()
        if not old: self.result(project_id, call_id)
        return MemoryExtractor(self.library).accept(ExtractionScope(r['extraction']), output['output'], selected_ids=selected_ids,
            confirm_assertion_ids=confirm_assertion_ids, author_confirmed=author_confirmed)
