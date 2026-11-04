"""Versioned event and story-unit proposals over existing plans and memory."""
import copy
import json
import random
from typing import Annotated
from pydantic import Field
from engine.memory_contract import Contract, Id, Text
from engine.library import LibraryError, RevisionConflict
from engine.skill_registry import canonical, digest
from engine.skill_prompt import build_skill_request
from engine.model_capabilities import request_input_bound
from engine.skill_execution import SkillExecution
from engine.scene_runner import SceneRunScope
from engine.context_builder import ContextBuilder, ContextBudget, ContextBlocked
from engine.memory_readiness import MemoryReadiness
from engine.plans import PlanStore
from engine.plan_contract import PlanContent
from engine.writing_rules import WritingRules, rule_constraints
from engine.research_cases import ResearchCases
from engine.world_store import WorldStore
from engine.world_contract import WorldView
from engine.retirement_schema import retired_ids
from engine.atlas_store import AtlasStore
from engine.workshop_contract import (WorkshopTask, WorkshopInput, WorkshopOutput, Key, Hash,
    validate_workshop, unit_narrative)


class SaveWorkshop(Contract):
    request_id: Id
    task: WorkshopTask
    basis_hash: Hash
    output: WorkshopOutput
    call_id: Id | None = None
    note: Text


class AdoptUnit(Contract):
    request_id: Id
    unit_id: Key
    preview_hash: Hash
    chapter_ids: Annotated[list[Key], Field(max_length=100)] = []
    replace_existing: bool = False
    review_note: Text
    confirmed: bool = False


class StoryWorkshop:
    def __init__(self, library, registry, runtime):
        self.library, self.registry, self.runtime=library,registry,runtime
        self.plans=PlanStore(library)

    def _project(self, project):
        with self.library.connection() as db:return dict(self.library.project(db,project))

    @staticmethod
    def _row(db, key):
        row=db.execute("SELECT detail FROM lifecycle_events WHERE kind='story_workshop_version' AND entity=?",(key,)).fetchone()
        return json.loads(row['detail']) if row else None

    def read(self, project, key):
        self._project(project); self.library.identifier(key)
        with self.runtime._transaction() as db:value=self._row(db,key)
        if not value or value['project_id']!=project:raise LibraryError('方案版本不属于当前作品。')
        if digest(canonical(value['output']))!=value['output_hash']:raise LibraryError('方案内容校验失败。')
        return value

    def list(self, project, offset=0):
        self._project(project)
        if type(offset)!=int or not 0<=offset<=50000:raise LibraryError('分页无效。')
        with self.runtime._transaction() as db:
            rows=db.execute("SELECT entity,detail FROM lifecycle_events WHERE kind='story_workshop_version' AND json_extract(detail,'$.project_id')=? ORDER BY sequence DESC LIMIT 21 OFFSET ?",(project,offset)).fetchall()
        return {'items':[{'id':r['entity'],'titles':[c['title'] for c in json.loads(r['detail'])['output']['candidates']],
            'note':json.loads(r['detail'])['request']['note']} for r in rows[:20]],'has_more':len(rows)>20,'offset':offset}

    def basis(self, project, task, *, remote=False):
        task=WorkshopTask.model_validate(task); book=self._project(project); branch=book['branch_id']
        plan=self.plans.state(project,branch); memory=MemoryReadiness(self.library).state(project,branch)
        current=None
        if task.parent_id:
            parent=self.read(project,task.parent_id)
            current=next((c for c in parent['output']['candidates'] if c['id']==task.unit_id),None)
            if current is None:raise LibraryError('所选副本不属于父版本。')
        context={'purpose':'author_planning_only','manuscript_revision':plan['manuscript_revision'],
            'plan_revision':plan['revision'],'selected_plan':plan['selected']['content'] if plan['selected'] else None,
            'memory':None,'gaps':[]}
        if task.context_request:
            if task.context_request.query.policy!='author_audit':raise LibraryError('工坊只生成作者方案；人物正文须另建受限上下文。')
            pack=ContextBuilder(self.library).build(project,branch,task.context_request.model_dump())
            context['memory']=pack.model_payload
        elif task.mode!='free':
            context['gaps'].append('尚未选择当前人物、时间及正式记忆上下文；可存候选，不能直接采用。')
        research=None
        if task.research_choice:
            choice=task.research_choice
            research=ResearchCases(self.library,self.registry,self.runtime).context(project,choice.release_id,choice.case_ids,remote=remote,detail_level=choice.detail_level)
            research=research | {'selection_reason':choice.selection_reason}
        rules=WritingRules(self.library,self.runtime).resolve(project,{'version_id':task.writing_rules_id,'stage':'planning','chapter_position':task.story_position}) if task.writing_rules_id else None
        context['writing_rules']=rules
        world=WorldStore(self.library).state(project,branch)
        context['author_world']=world['selected']['document'] if world['selected'] else None
        atlas=AtlasStore(self.library,self.runtime).state(project)
        if atlas['current']:
            doc=copy.deepcopy(atlas['current']['document'])
            for sheet in doc['maps']:
                sheet.pop('image_base64',None);sheet.pop('image_sha256',None)
            context['author_atlas']={'revision':atlas['revision'],'document':doc,'boundary':'作者规划参考；布局不代表距离，封闭及未知路线不可默认可通行。'}
        # Seed reproduces only local prompt cues, not provider-generated prose.
        cues=random.Random(task.seed).sample(['通过行动交换信息','目标暂时不一致','保留退出路径','以关系缓冲接续','有限资源下的选择','暂不新增危机'],3)
        stamp={'project_id':project,'branch_id':branch,'plan_revision':plan['revision'],'plan_version_id':plan['version_id'],
            'manuscript_revision':plan['manuscript_revision'],'memory':memory,'task':task.model_dump(),
            'current_unit':current,'context':context,'research':research,'cue_pool_version':'1','local_cues':cues}
        fingerprint=digest(canonical(stamp))
        inputs=WorkshopInput(task=task,basis_hash=fingerprint,current_unit=current,context=context,research=research,local_cues=cues).model_dump()
        return {'stamp':stamp,'basis_hash':fingerprint,'inputs':inputs}

    def prepare(self, project_id, *, task, model, budget):
        basis=self.basis(project_id,task,remote=True)
        constraints=[*basis['inputs']['task']['semantic_locks'],*rule_constraints(basis['inputs']['context']['writing_rules'])]
        inputs=basis['inputs'] | {'author_constraints':constraints}
        context=self.registry.prepare('story_workshop',inputs); request=build_skill_request(self.registry,context,model)
        checked=ContextBudget.model_validate(budget); estimate=request_input_bound(request)
        if estimate>checked.input_tokens:raise ContextBlocked('full_request_budget_exceeded',{'estimated_input_tokens':estimate,'input_limit':checked.input_tokens})
        return SceneRunScope(canonical({'kind':'story_workshop_v3','project_id':project_id,'basis':basis,'inputs':inputs,
            'task_type':'story_workshop','options':{'task':basis['inputs']['task'],'model':model,'budget':checked.model_dump()},
            'request_hash':request.fingerprint,'estimated_input_tokens':estimate}))

    def recheck(self, scope):
        r=scope.record
        if self.prepare(r['project_id'],**r['options']).encoded!=scope.encoded:raise RevisionConflict('正文、规划、记忆、来源或 Skill 已变化；方案保留待复核。')

    def execution(self, scope, runtime, policy, adapter, *, profile_id, request_key):
        self.recheck(scope); r=scope.record
        with runtime._transaction() as db:
            rows=db.execute("SELECT c.state,c.request_key FROM lifecycle_events e JOIN skill_calls c ON c.id=e.entity WHERE e.kind='workflow_scope' AND json_extract(e.detail,'$.kind')='story_workshop_v3' AND json_extract(e.detail,'$.project_id')=? AND json_extract(e.detail,'$.basis.basis_hash')=?",(r['project_id'],r['basis']['basis_hash'])).fetchall()
            if any(row['state'] in ('reserved','preparing','dispatched','outcome_unknown') and row['request_key']!=request_key for row in rows):
                raise LibraryError('此任务仍有未结算调用；请恢复或明确确认中断，不能另开授权重复派发。')
        return SkillExecution(runtime,self.registry,policy,adapter,self.registry.prepare('story_workshop',r['inputs']),
            profile_id=profile_id,project_id=r['project_id'],model=r['options']['model'],run_id='workshop-'+digest(canonical([scope.encoded,request_key])),
            request_key=request_key,estimated_input=r['estimated_input_tokens'],scope_check=lambda:self.recheck(scope),workflow_scope=r)

    def result(self, project, call_id, *, current=True):
        receipt=self.runtime.execution_record(call_id)
        scopes=[e['detail'] for e in receipt['events'] if e['kind']=='workflow_scope']; outputs=[e['detail'] for e in receipt['events'] if e['kind']=='output_checked']
        if len(scopes)!=1 or len(outputs)!=1 or scopes[0].get('kind')!='story_workshop_v3' or scopes[0]['project_id']!=project:
            raise LibraryError('没有属于当前作品的完整工坊结果。')
        r=scopes[0]
        if current:
            self.recheck(SceneRunScope(canonical(r)))
            if not self.runtime.result_eligible(self.registry,self.registry.prepare('story_workshop',r['inputs']),call_id):raise LibraryError('工坊结果的授权已失效。')
        return r,outputs[0]

    def save(self, project, request):
        req=SaveWorkshop.model_validate(request); payload=req.model_dump()
        with self.runtime._transaction() as db:
            prior=self._row(db,req.request_id)
            if prior:
                if prior['project_id']!=project or prior['request']!=payload:raise RevisionConflict('保存请求标识已用于其他方案。')
                return prior
        basis=self.basis(project,req.task.model_dump())
        if basis['basis_hash']!=req.basis_hash:raise RevisionConflict('依据已经变化，请刷新并审阅后另存。')
        validate_workshop(req.output.model_dump(),basis['inputs']); origin='author'
        expected_ids={i for u in req.output.candidates for c in u.expected_changes for i in c.entity_ids}
        if expected_ids:
            with self.library.connection() as db:
                known={r['id'] for r in db.execute("SELECT id FROM memory_records WHERE project_id=? AND branch_id=? AND kind='entity'",(project,basis['stamp']['branch_id']))}
                known-=retired_ids(db,project,basis['stamp']['branch_id'])
            if expected_ids-known:raise LibraryError('预期变化只能关联本作有效实体，不能引用已撤回、他作或虚构标识。')
        if req.call_id:
            scope,checked=self.result(project,req.call_id)
            if scope['basis']!=basis:raise RevisionConflict('模型输出与保存依据不一致。')
            origin='model' if checked['output']==req.output.model_dump() else 'author_edited_model'
        value={'id':req.request_id,'project_id':project,'branch_id':basis['stamp']['branch_id'],'request':payload,'basis':basis,
            'output':req.output.model_dump(),'output_hash':digest(canonical(req.output.model_dump())),'origin':origin,'status':'candidate','is_canon':False}
        if basis['inputs']['current_unit']:
            old=basis['inputs']['current_unit']
            value['local_differences']=[{'unit_id':unit.id,'fields':{k:{'before':old[k],'after':v} for k,v in unit.model_dump().items() if old[k]!=v}} for unit in req.output.candidates]
        with self.runtime._transaction() as db:
            prior=self._row(db,req.request_id)
            if prior:
                if prior!=value:raise RevisionConflict('方案并发保存冲突。')
                return prior
            self.runtime._event(db,'story_workshop_version',req.request_id,value)
        return value

    def adoption_preview(self, project, key, unit_id, chapter_ids=(), replace_existing=False):
        value=self.read(project,key); stamp=value['basis']['stamp']; branch=stamp['branch_id']
        unit=next((c for c in value['output']['candidates'] if c['id']==unit_id),None)
        if unit is None:raise LibraryError('此版本没有所选副本。')
        current=self.basis(project,value['request']['task']); blockers=[]
        if current['basis_hash']!=value['basis']['basis_hash']:blockers.append('方案依据过期，须基于当前故事另存复核版本。')
        blockers.extend(current['inputs']['context']['gaps']); blockers.extend(unit['unresolved'])
        if value['request']['task']['operation'] in ('simulate','review','reconcile'):
            blockers.append('预演或复核只提供审阅意见；请采用原方案或另存明确修改的候选。')
        view=WorldView(policy='author',story_axis=unit['story_time']['axis'],story_at=unit['story_time']['start'],
            narrative={'chapter':value['request']['task']['story_position'],'scene':1})
        with self.library.connection() as db:removed=retired_ids(db,project,branch)
        for card in (current['inputs']['context'].get('author_world') or {}).get('cards',[]):
            if card['entity_id'] in removed or card['status']!='author_confirmed' or not card['rule']:continue
            if not set(card['rule']['forbidden_action_tags'])&set(unit['action_sequence']):continue
            if WorldStore._at(card['story'],card['narrative'],view):
                blockers.append('动作清单与作者世界规则精确标签冲突：'+card['name'])
            elif card['story']['axis'] is None or view.story_axis is None or view.story_at is None or card['story']['axis']!=view.story_axis:
                blockers.append('动作标签命中世界规则，但适用时间尚未核定：'+card['name'])
        plan=self.plans.state(project,branch)
        if plan['selected']:
            content=copy.deepcopy(plan['selected']['content'])
            if content['chosen_direction_id'] is None:blockers.append('现有规划尚未选定故事方向。')
        else:
            content={'title':unit['title'],'audience':value['request']['task']['audience'],
                'directions':[{'id':'workshop-direction','title':unit['title'],'premise':unit['entry'],'reader_promise':unit['goal'],
                    'central_conflict':unit['cost'],'emotional_cost':unit['relationship']}],
                'chosen_direction_id':'workshop-direction','arcs':[],'chapters':[],'protected_constraints':[], 'unresolved':[]}
        existing=next((u for u in content.get('story_units',[]) if u['unit']['id']==unit_id),None)
        if existing and not replace_existing:blockers.append('同一副本已在规划中，须明确选择替换。')
        chapter_ids=list(chapter_ids)
        if not chapter_ids and existing:chapter_ids=list(existing['chapter_ids'])
        if chapter_ids:
            if len(chapter_ids)!=len(set(chapter_ids)) or set(chapter_ids)-{c['id'] for c in content['chapters']}:raise LibraryError('映射章纲不存在或重复。')
        else:
            suffix=digest(key+unit_id)[:16]; arc_id='unit-'+suffix; chapter_id='chapter-'+suffix
            position=max([c['position'] for c in content['chapters']]+[value['request']['task']['story_position']-1])+1
            content['arcs'].append({'id':arc_id,'title':unit['title'],'narrative':unit['entry']+'\n'+unit['mainline'],
                'turning_points':unit['action_sequence'] or [unit['goal']]})
            content['chapters'].append({'id':chapter_id,'position':position,'arc_id':arc_id,'title':unit['title'],
                'narrative':unit['goal']+'\n'+unit['carry_in']+'\n'+unit['carry_out'],
                'scene_beats':unit['action_sequence'] or [unit['goal']],'depends_on':[]})
            chapter_ids=[chapter_id]
        content['story_units']=[u for u in content.get('story_units',[]) if u['unit']['id']!=unit_id]+[{'version_id':key,'unit':unit,'chapter_ids':chapter_ids}]
        content=PlanContent.model_validate(content).model_dump()
        with self.library.connection() as db:
            accepted=[dict(r) for r in db.execute('SELECT c.id,c.position,h.version_id FROM chapters c JOIN chapter_heads h ON c.id=h.chapter_id WHERE c.project_id=? AND h.version_id IS NOT NULL',(project,))]
        result={'version_id':key,'unit_id':unit_id,'chapter_ids':chapter_ids,'replace_existing':replace_existing,'plan':plan,
            'memory':current['stamp']['memory'],'content':content,'blockers':blockers,'warnings':value['output']['warnings'],
            'accepted_chapters':accepted,'boundary':'只修改规划。已有正文、人物认知与资源状态不会改变。'}
        return result | {'preview_hash':digest(canonical(result))}

    def adopt(self, project, key, request):
        req=AdoptUnit.model_validate(request)
        if not req.confirmed:raise LibraryError('请确认规划影响并明确采用。')
        value=self.read(project,key); branch=value['branch_id']; fingerprint=digest(canonical({'key':key,'request':req.model_dump()}))
        # A content-bound deterministic version makes selection retries checkable without inventing a model run.
        version_id=digest(req.request_id+fingerprint)[:32]
        with self.library.connection() as db:
            old=db.execute('SELECT source_run_id FROM plan_versions WHERE id=? AND project_id=? AND branch_id=?',(version_id,project,branch)).fetchone()
            selection=db.execute('SELECT * FROM plan_selections WHERE request_id=? AND project_id=?',(req.request_id,project)).fetchone()
        if selection:
            if not old or selection['version_id']!=version_id:raise RevisionConflict('采用请求已用于不同内容。')
            return dict(selection)
        preview=self.adoption_preview(project,key,req.unit_id,req.chapter_ids,req.replace_existing)
        if preview['preview_hash']!=req.preview_hash:raise RevisionConflict('采用预览已变化。')
        if preview['blockers']:raise LibraryError('尚不能采用：'+'；'.join(preview['blockers']))
        with self.library.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            if MemoryReadiness(self.library)._state(db,project,branch)!=preview['memory']:raise RevisionConflict('记忆基准已变化。')
            plan=preview['plan']
            self.plans.save(project,branch,version_id=version_id,parent_id=plan['version_id'],expected_plan_revision=plan['revision'],
                expected_manuscript_revision=plan['manuscript_revision'],content=preview['content'],_db=db)
            return self.plans.select(project,branch,version_id=version_id,expected_plan_revision=plan['revision'],
                expected_current_version=plan['version_id'],expected_manuscript_revision=plan['manuscript_revision'],
                request_id=req.request_id,author_confirmed=True,_db=db)

    def export(self, project, key):
        value=self.read(project,key)
        return {'data':value,'markdown':'\n\n---\n\n'.join(unit_narrative(c) for c in value['output']['candidates']) or value['output']['no_solution']}
