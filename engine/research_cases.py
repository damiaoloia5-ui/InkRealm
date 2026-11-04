"""Source-bound case extraction and author-reviewed immutable knowledge releases."""
import json
from typing import Annotated
from pydantic import Field, model_serializer
from engine.memory_contract import Contract, Id, Text
from engine.research_contract import Hash, Key, ResearchInput
from engine.research_intake import ResearchIntake
from engine.library import LibraryError, RevisionConflict
from engine.context_builder import ContextBudget, ContextBlocked
from engine.scene_runner import SceneRunScope
from engine.skill_registry import canonical, digest
from engine.skill_prompt import build_skill_request
from engine.model_capabilities import request_input_bound
from engine.skill_execution import SkillExecution


class ResearchSelection(Contract):
    chapter_id: Text
    start: Annotated[int,Field(ge=0)]
    end: Annotated[int,Field(ge=1)]


class OutlineReference(Contract):
    job_id: Id
    checkpoint_id: Id
    node_ids: Annotated[list[Key],Field(min_length=1,max_length=8)]


class CaseTask(Contract):
    snapshot_id: Hash
    question: Text
    ranges: Annotated[list[ResearchSelection],Field(min_length=1,max_length=8)]
    outline_reference: OutlineReference | None = None

    @model_serializer(mode='wrap')
    def compatible(self, handler):
        result=handler(self)
        if self.outline_reference is None:result.pop('outline_reference',None)
        return result


class AcceptCases(Contract):
    request_id: Id
    call_id: Id
    selected_ids: Annotated[list[Key],Field(min_length=1,max_length=8)]
    review_note: Text
    confirmed: bool = False


class WithdrawCases(Contract):
    request_id: Id
    reason: Text
    confirmed: bool = False


class ResearchCases:
    def __init__(self,library,registry,runtime):
        self.intake=ResearchIntake(library,runtime);self.registry=registry;self.runtime=runtime

    def prepare(self,project_id,*,task,model,budget):
        req=CaseTask.model_validate(task)
        manifest,texts=self.intake.require_analysis(project_id,req.snapshot_id,remote=True)
        excerpts=[]
        for item in req.ranges:
            text=texts.get(item.chapter_id)
            if not text or not 0<=item.start<item.end<=len(text.text):raise LibraryError('研究选区超出已取得章节。')
            excerpts.append({'chapter_id':item.chapter_id,'chapter_hash':digest(text.text),'start':item.start,'text':text.text[item.start:item.end]})
        outline_context=None
        if req.outline_reference:
            state,point=self._outline_reference(project_id,req.outline_reference)
            if state['request']['snapshot_id']!=req.snapshot_id:raise LibraryError('所选拆解与研究正文不属于同一快照。')
            nodes=[n for n in point['output']['nodes'] if n['id'] in req.outline_reference.node_ids]
            for node in nodes:
                for e in node['evidence']:
                    if not any(r.chapter_id==e['chapter_id'] and r.start<=e['start']<e['end']<=r.end for r in req.ranges):
                        raise LibraryError('研究选区须覆盖所选拆解项的全部原文依据。')
            outline_context=canonical({'checkpoint_id':point['id'],'nodes':nodes,'boundary':'原作研究候选，不是本作事实；写法机制仍须原文核对与列出反例。'})
        inputs=ResearchInput(snapshot_id=req.snapshot_id,question=req.question,excerpts=excerpts,outline_context=outline_context).model_dump()
        inputs['author_constraints']=[]
        context=self.registry.prepare('corpus_research',inputs);request=build_skill_request(self.registry,context,model)
        checked=ContextBudget.model_validate(budget);estimate=request_input_bound(request)
        if estimate>checked.input_tokens:raise ContextBlocked('full_request_budget_exceeded',{'estimated_input_tokens':estimate,'input_limit':checked.input_tokens})
        return SceneRunScope(canonical({'kind':'corpus_research_v1','project_id':project_id,'task_type':'corpus_research',
            'options':{'task':req.model_dump(),'model':model,'budget':checked.model_dump()},'inputs':inputs,
            'source_snapshot_id':manifest.snapshot_id,'estimated_input_tokens':estimate,'request_hash':request.fingerprint}))

    def _outline_reference(self,project,reference):
        from engine.source_outlines import SourceOutlines
        service=SourceOutlines(self.intake.library,self.registry,self.runtime)
        state=service.state(project,reference.job_id);point=service.checkpoint(project,reference.job_id,reference.checkpoint_id)
        unit=next(t for t in state['tasks'] if t['id']==point['unit_id'])
        if not unit['current'] or unit['checkpoint_id']!=point['id']:raise RevisionConflict('案例依赖的拆解已更新或待复查。')
        if len(reference.node_ids)!=len(set(reference.node_ids)) or set(reference.node_ids)-{n['id'] for n in point['output']['nodes']}:
            raise LibraryError('所选拆解项重复或不存在。')
        return state,point

    def recheck(self,scope):
        r=scope.record
        if self.prepare(r['project_id'],**r['options']).encoded!=scope.encoded:raise RevisionConflict('研究来源、权限或 Skill 已变化。')

    def execution(self,scope,runtime,policy,adapter,*,profile_id,request_key):
        self.recheck(scope);r=scope.record
        # Conservative reservation happens before dispatch; even interrupted/failed analysis cannot become a fresh holdout.
        with runtime._transaction() as db:
            manifest,_=self.intake._require_analysis(db,r['project_id'],r['options']['task']['snapshot_id'],remote=True)
            identity=digest(canonical([manifest.source_id,manifest.platform_id,manifest.book_id]))
            if not db.execute("SELECT 1 FROM lifecycle_events WHERE kind='research_source_reserved' AND entity=? AND json_extract(detail,'$.snapshot_id')=?",
                (identity,r['options']['task']['snapshot_id'])).fetchone():
                runtime._event(db,'research_source_reserved',identity,{'project_id':r['project_id'],'snapshot_id':r['options']['task']['snapshot_id'],
                    'chapter_hashes':[c.text_sha256 for c in manifest.chapters],'reason':'reserved_before_research_dispatch'})
        return SkillExecution(runtime,self.registry,policy,adapter,self.registry.prepare('corpus_research',r['inputs']),
            profile_id=profile_id,project_id=r['project_id'],model=r['options']['model'],run_id='research-'+digest(scope.encoded),
            request_key=request_key,estimated_input=r['estimated_input_tokens'],scope_check=lambda:self.recheck(scope),workflow_scope=r)

    def result(self,project,call_id,*,current=True):
        receipt=self.runtime.execution_record(call_id)
        scopes=[e['detail'] for e in receipt['events'] if e['kind']=='workflow_scope']
        outputs=[e['detail'] for e in receipt['events'] if e['kind']=='output_checked']
        if len(scopes)!=1 or len(outputs)!=1 or scopes[0].get('kind')!='corpus_research_v1' or scopes[0]['project_id']!=project:
            raise LibraryError('没有属于当前作品的完整案例研究结果。')
        r=scopes[0]
        if current:
            self.recheck(SceneRunScope(canonical(r)))
            if not self.runtime.result_eligible(self.registry,self.registry.prepare('corpus_research',r['inputs']),call_id):
                raise LibraryError('该案例研究的运行授权已经失效。')
        return r,outputs[0]

    def _release(self,db,project,key):
        row=db.execute("SELECT detail FROM lifecycle_events WHERE kind='research_case_release' AND entity=?",(key,)).fetchone()
        if not row:raise LibraryError('找不到这份研究案例版本。')
        value=json.loads(row['detail'])
        if value['project_id']!=project:raise LibraryError('案例版本不属于当前作品。')
        return value

    def accept(self,project,request):
        self.intake._project(project);req=AcceptCases.model_validate(request);payload=req.model_dump()
        if not req.confirmed:raise LibraryError('请回读原文并确认所选案例、题材边界和反例。')
        if len(req.selected_ids)!=len(set(req.selected_ids)):raise LibraryError('所选案例重复。')
        with self.runtime._transaction() as db:
            old=db.execute("SELECT detail FROM lifecycle_events WHERE kind='research_case_release' AND entity=?",(req.request_id,)).fetchone()
            if old:
                value=json.loads(old['detail'])
                if value['project_id']!=project or value['request']!=payload:raise RevisionConflict('知识版本标识已用于其他内容。')
                return {'id':req.request_id}
        scope,output=self.result(project,req.call_id);cases={c['id']:c for c in output['output']['cases']}
        if any(key not in cases for key in req.selected_ids):raise LibraryError('所选案例不属于本次模型结果。')
        with self.runtime._transaction() as db:
            old=db.execute("SELECT detail FROM lifecycle_events WHERE kind='research_case_release' AND entity=?",(req.request_id,)).fetchone()
            if old:
                value=json.loads(old['detail'])
                if value['project_id']!=project or value['request']!=payload:raise RevisionConflict('知识版本标识已用于其他内容。')
                return {'id':req.request_id}
            self.intake._require_analysis(db,project,scope['options']['task']['snapshot_id'])
            selected=[cases[key] for key in req.selected_ids]
            self.runtime._event(db,'research_case_release',req.request_id,{'project_id':project,'request':payload,
                'snapshot_id':scope['options']['task']['snapshot_id'],'cases':selected,'content_hash':digest(canonical(selected)),
                'call_id':req.call_id,'request_hash':scope['request_hash'],'semantic_status':'author_reviewed_not_effect_validated',
                **({'outline_reference':scope['options']['task']['outline_reference']} if scope['options']['task'].get('outline_reference') else {})})
        return {'id':req.request_id}

    def read(self,project,key):
        self.intake._project(project)
        with self.runtime._transaction() as db:
            value=self._release(db,project,key)
            if digest(canonical(value['cases']))!=value['content_hash']:raise LibraryError('案例内容校验失败。')
            withdrawn=bool(db.execute("SELECT 1 FROM lifecycle_events WHERE kind='research_case_withdrawn' AND entity=?",(key,)).fetchone())
            reason='该案例版本已撤回。' if withdrawn else None
            if not reason:
                try:self.intake._require_analysis(db,project,value['snapshot_id'])
                except LibraryError as exc:reason=str(exc)
            if not reason:
                changed=self.intake.changed_chapters(db,project,value['snapshot_id'],{e['chapter_id'] for c in value['cases'] for e in c['evidence']})
                if changed:reason='来源章文、章序或标题已更新，案例保留历史但须重新提炼核对：'+', '.join(sorted(changed))
        if not reason and value.get('outline_reference'):
            try:self._outline_reference(project,OutlineReference.model_validate(value['outline_reference']))
            except LibraryError as exc:reason=str(exc)
        return {**value,'id':key,'active':reason is None,'inactive_reason':reason}

    def list(self,project,offset=0,limit=20):
        self.intake._project(project)
        if type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=100:raise LibraryError('案例分页范围无效。')
        with self.runtime._transaction() as db:
            where="kind='research_case_release' AND json_extract(detail,'$.project_id')=?"
            total=db.execute('SELECT count(*) FROM lifecycle_events WHERE '+where,(project,)).fetchone()[0]
            rows=db.execute('SELECT entity FROM lifecycle_events WHERE '+where+' ORDER BY sequence DESC LIMIT ? OFFSET ?',(project,limit,offset)).fetchall()
        return {'total':total,'offset':offset,'items':[self.read(project,r['entity']) for r in rows]}

    def withdraw(self,project,key,request):
        self.intake._project(project);req=WithdrawCases.model_validate(request);payload=req.model_dump()
        if not req.confirmed:raise LibraryError('请确认停用这份研究案例版本。')
        with self.runtime._transaction() as db:
            self._release(db,project,key)
            row=db.execute("SELECT detail FROM lifecycle_events WHERE kind='research_case_withdrawn' AND entity=?",(key,)).fetchone()
            if row:
                if json.loads(row['detail'])!=payload:raise RevisionConflict('案例版本已撤回，保留原撤回说明。')
            else:self.runtime._event(db,'research_case_withdrawn',key,payload)
        return {'id':key,'withdrawn':True}

    def context(self,project,release_id,case_ids,*,remote=False,detail_level='full'):
        value=self.read(project,release_id)
        if not value['active']:raise LibraryError(value['inactive_reason'])
        if remote:self.intake.require_analysis(project,value['snapshot_id'],remote=True)
        if not isinstance(case_ids,list) or not 1<=len(case_ids)<=3 or len(case_ids)!=len(set(case_ids)):
            raise LibraryError('请选择一至三个不同案例。')
        selected={c['id']:c for c in value['cases']}
        if any(key not in selected for key in case_ids):raise LibraryError('案例不属于固定知识版本。')
        if detail_level not in ('full', 'mechanism'):raise LibraryError('知识引用方式无效。')
        result = {'knowledge_release_id':release_id,'content_hash':value['content_hash'],'source_snapshot_id':value['snapshot_id'],
            'kind':'external_observations_not_story_facts','cases':[selected[key] for key in case_ids]}

        if detail_level == 'mechanism':
            result['representation'] = 'mechanism_v1'
            result['cases'] = [{k: c[k] for k in ('id','mechanism','applicable_context','genre_scope','counterexample','unknowns')} |
                {'evidence_refs': [{k: e[k] for k in ('chapter_id','chapter_hash','start','end')} for e in c['evidence']]}
                for c in result['cases']]
            if len(canonical(result)) > 12000:
                raise LibraryError('所选写法超过精简材料上限，请减少条数或选择完整依据模式。')
        return result
