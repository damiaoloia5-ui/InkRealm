"""Source-bound case extraction and author-reviewed immutable knowledge releases."""
import json
from typing import Annotated
from pydantic import Field
from engine.memory_contract import Contract, Id, Text
from engine.research_contract import Hash, Key, ResearchInput
from engine.research_intake import ResearchIntake
from engine.library import LibraryError, RevisionConflict
from engine.context_builder import ContextBudget, ContextBlocked
from engine.scene_runner import SceneRunScope
from engine.skill_registry import canonical, digest
from engine.skill_prompt import build_skill_request
from engine.skill_execution import SkillExecution


class ResearchSelection(Contract):
    chapter_id: Text
    start: Annotated[int,Field(ge=0)]
    end: Annotated[int,Field(ge=1)]


class CaseTask(Contract):
    snapshot_id: Hash
    question: Text
    ranges: Annotated[list[ResearchSelection],Field(min_length=1,max_length=8)]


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
        inputs=ResearchInput(snapshot_id=req.snapshot_id,question=req.question,excerpts=excerpts).model_dump()
        inputs['author_constraints']=[]
        context=self.registry.prepare('corpus_research',inputs);request=build_skill_request(self.registry,context,model)
        checked=ContextBudget.model_validate(budget);estimate=len(request.encoded.encode('utf-8'))
        if estimate>checked.input_tokens:raise ContextBlocked('full_request_budget_exceeded',{'estimated_input_tokens':estimate,'input_limit':checked.input_tokens})
        return SceneRunScope(canonical({'kind':'corpus_research_v1','project_id':project_id,'task_type':'corpus_research',
            'options':{'task':req.model_dump(),'model':model,'budget':checked.model_dump()},'inputs':inputs,
            'source_snapshot_id':manifest.snapshot_id,'estimated_input_tokens':estimate,'request_hash':request.fingerprint}))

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
                'call_id':req.call_id,'request_hash':scope['request_hash'],'semantic_status':'author_reviewed_not_effect_validated'})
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

    def context(self,project,release_id,case_ids,*,remote=False):
        value=self.read(project,release_id)
        if not value['active']:raise LibraryError(value['inactive_reason'])
        if remote:self.intake.require_analysis(project,value['snapshot_id'],remote=True)
        if not isinstance(case_ids,list) or not 1<=len(case_ids)<=3 or len(case_ids)!=len(set(case_ids)):
            raise LibraryError('请选择一至三个不同案例。')
        selected={c['id']:c for c in value['cases']}
        if any(key not in selected for key in case_ids):raise LibraryError('案例不属于固定知识版本。')
        return {'knowledge_release_id':release_id,'content_hash':value['content_hash'],'source_snapshot_id':value['snapshot_id'],
            'kind':'external_observations_not_story_facts','cases':[selected[key] for key in case_ids]}
