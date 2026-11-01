"""Explicit merge and mapping changes over immutable workshop and plan versions."""
import copy
from typing import Annotated,Literal
from pydantic import Field
from engine.memory_contract import Contract,Id,Text
from engine.workshop_contract import Key,Hash,StoryUnit
from engine.story_workshop import StoryWorkshop
from engine.plan_contract import PlanContent
from engine.plan_impact import compare_plans
from engine.memory_readiness import MemoryReadiness
from engine.library import LibraryError,RevisionConflict
from engine.skill_registry import canonical,digest


class MergeUnits(Contract):
    left_id: Id
    right_id: Id
    unit_id: Key
    right_fields: Annotated[list[str],Field(max_length=32)]
    review_note: Text


class ChangeMapping(Contract):
    operation: Literal['remap','withdraw']
    unit_id: Key
    chapter_ids: Annotated[list[Key],Field(max_length=100)]


class ApplyMapping(ChangeMapping):
    request_id: Id
    preview_hash: Hash
    confirmed: bool=False


class WorkshopPlanning:
    def __init__(self,library,registry,runtime):
        self.workshop=StoryWorkshop(library,registry,runtime);self.library=library;self.plans=self.workshop.plans

    def merge_preview(self,project,request):
        req=MergeUnits.model_validate(request)
        left=self.workshop.read(project,req.left_id);right=self.workshop.read(project,req.right_id)
        a=next((u for u in left['output']['candidates'] if u['id']==req.unit_id),None)
        b=next((u for u in right['output']['candidates'] if u['id']==req.unit_id),None)
        if a is None or b is None:raise LibraryError('请选择同一剧情单元的两个备选版本。')
        allowed=set(StoryUnit.model_fields)-{'id'}
        if not req.right_fields or set(req.right_fields)-allowed or len(set(req.right_fields))!=len(req.right_fields):raise LibraryError('请明确选择从右侧合并的有效字段。')
        for value in (left,right):
            if self.workshop.basis(project,value['request']['task'])['basis_hash']!=value['basis']['basis_hash']:
                raise RevisionConflict('备选依据已变化，请先以当前故事另存复核版本，再合并。')
        protected=set(left['request']['task']['locked_fields'])|set(right['request']['task']['locked_fields'])
        if any(a[f]!=b[f] for f in set(req.right_fields)&protected):raise LibraryError('合并会改变锁定字段，请先明确修改保护方案。')
        merged=copy.deepcopy(a)
        for field in req.right_fields:merged[field]=copy.deepcopy(b[field])
        task=copy.deepcopy(left['request']['task'])
        task.update(operation='variant',parent_id=req.left_id,unit_id=req.unit_id,candidate_count=1,editable_fields=req.right_fields,locked_fields=sorted(protected-set(req.right_fields)))
        basis=self.workshop.basis(project,task)
        changed=[f for f in allowed if a[f]!=b[f]]
        differences=[{'field':f,'left':a[f],'right':b[f],'choice':'right' if f in req.right_fields else 'left'} for f in sorted(changed)]
        warnings=['备选合并仅生成候选，不结算任何结果。请核对目标、规则、资格、秘密和互斥后果。',req.review_note]
        return {'task':task,'basis':basis,'output':{'basis_hash':basis['basis_hash'],'candidates':[merged],
            'differences':['从右侧采用字段：'+', '.join(req.right_fields),'合并来源版本：'+req.left_id+' / '+req.right_id],'impacts':[req.review_note],'warnings':warnings,'no_solution':''},'differences':differences}

    def mapping_preview(self,project,request):
        req=ChangeMapping.model_validate(request);book=self.workshop._project(project);plan=self.plans.state(project,book['branch_id'])
        if not plan['selected']:raise LibraryError('尚未选用规划。')
        content=copy.deepcopy(plan['selected']['content']);before=copy.deepcopy(content)
        units=content.get('story_units',[]);unit=next((u for u in units if u['unit']['id']==req.unit_id),None)
        if unit is None:raise LibraryError('当前规划没有此单元。')
        chapters={c['id']:c for c in content['chapters']}
        if len(req.chapter_ids)!=len(set(req.chapter_ids)) or set(req.chapter_ids)-chapters.keys():raise LibraryError('章纲关联不存在或重复。')
        if req.operation=='remap':
            if not req.chapter_ids:raise LibraryError('重新关联至少保留一章。')
            unit['chapter_ids']=list(req.chapter_ids)
        else:
            if not req.chapter_ids or set(req.chapter_ids)-set(unit['chapter_ids']):raise LibraryError('请明确选择从本单元撤回的章纲关联。')
            unit['chapter_ids']=[c for c in unit['chapter_ids'] if c not in req.chapter_ids]
            if not unit['chapter_ids']:content['story_units']=[u for u in units if u is not unit]
        content=PlanContent.model_validate(content).model_dump()
        original=next(u for u in before['story_units'] if u['unit']['id']==req.unit_id)
        touched=set(original['chapter_ids'])|set(req.chapter_ids)
        downstream=set(touched)
        while True:
            more={c['id'] for c in chapters.values() if set(c.get('depends_on',[]))&downstream}-downstream
            if not more:break
            downstream|=more
        positions={chapters[c]['position'] for c in downstream}
        with self.library.connection() as db:
            accepted=[dict(r) for r in db.execute('SELECT c.id,c.title,c.position,h.version_id FROM chapters c JOIN chapter_heads h ON h.chapter_id=c.id WHERE c.project_id=? AND h.version_id IS NOT NULL',(project,)) if r['position'] in positions]
        value={'request':req.model_dump(),'plan':plan,'content':content,'memory':MemoryReadiness(self.library).state(project,book['branch_id']),
            'affected_chapters':[chapters[i] for i in sorted(downstream,key=lambda k:chapters[k]['position'])],
            'accepted_at_positions':accepted,'impact':compare_plans(before,content),
            'boundary':'仅改变单元与章纲的关联。章纲内容、接受正文和事实均保留；正文按章位提示复核，不声称位置相同即语义对应。'}
        return value|{'preview_hash':digest(canonical(value))}

    def apply_mapping(self,project,request):
        req=ApplyMapping.model_validate(request)
        if not req.confirmed:raise LibraryError('请确认章纲关联与后续影响。')
        branch=self.workshop._project(project)['branch_id'];version=digest(canonical(['workshop-mapping',req.model_dump()]))[:32]
        with self.library.connection() as db:
            old=db.execute('SELECT * FROM plan_selections WHERE project_id=? AND request_id=?',(project,req.request_id)).fetchone()
            if old:
                if old['version_id']!=version:raise RevisionConflict('请求标识已用于其他规划变更。')
                return dict(old)
        preview=self.mapping_preview(project,req.model_dump(include={'operation','unit_id','chapter_ids'}))
        if preview['preview_hash']!=req.preview_hash:raise RevisionConflict('规划、记忆或正文已变化，请重新预览。')
        p=preview['plan']
        with self.library.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            if MemoryReadiness(self.library)._state(db,project,branch)!=preview['memory']:raise RevisionConflict('记忆基准已变化。')
            self.plans.save(project,branch,version_id=version,parent_id=p['version_id'],expected_plan_revision=p['revision'],expected_manuscript_revision=p['manuscript_revision'],content=preview['content'],_db=db)
            return self.plans.select(project,branch,version_id=version,expected_plan_revision=p['revision'],expected_current_version=p['version_id'],expected_manuscript_revision=p['manuscript_revision'],request_id=req.request_id,author_confirmed=True,_db=db)
