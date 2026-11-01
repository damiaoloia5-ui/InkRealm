"""Evidence-bound comparison of planned changes with accepted prose; no settlement."""
import json
from typing import Annotated,Literal
from pydantic import Field
from engine.memory_contract import Contract,Id,Text,Evidence
from engine.library import LibraryError,RevisionConflict
from engine.plans import PlanStore
from engine.story_memory import MemoryStore
from engine.skill_registry import canonical,digest


class ActualChange(Contract):
    change_id: str
    status: Literal['occurred','not_observed','changed','undetermined']
    note: Text
    evidence: Annotated[list[Evidence],Field(max_length=8)] = []


class ReconcileRequest(Contract):
    request_id: Id
    plan_version_id: Id
    plan_revision: Annotated[int,Field(ge=1)]
    unit_id: str
    reviewed_chapter_ids: Annotated[list[Id],Field(min_length=1,max_length=32)]
    entries: Annotated[list[ActualChange],Field(max_length=32)]
    confirmed: bool=False


class WorkshopReconcile:
    def __init__(self,library,runtime):self.library,self.runtime=library,runtime

    def basis(self,project,unit_id):
        with self.library.connection() as db:book=dict(self.library.project(db,project))
        plan=PlanStore(self.library).state(project,book['branch_id'])
        if not plan['selected']:raise LibraryError('请先采用带有剧情单元的规划。')
        binding=next((b for b in plan['selected']['content'].get('story_units',[]) if b['unit']['id']==unit_id),None)
        if not binding:raise LibraryError('当前规划不包含该单元。')
        with self.library.connection() as db:
            chapters=[dict(r) for r in db.execute('SELECT c.id,c.position,c.title,h.version_id FROM chapters c JOIN chapter_heads h ON c.id=h.chapter_id WHERE c.project_id=? AND h.version_id IS NOT NULL ORDER BY c.position',(project,))]
        return {'project_id':project,'branch_id':book['branch_id'],'plan':plan,'binding':binding,'accepted_chapters':chapters,
            'boundary':'只核查作者选择的已接受正文；不会重复增加资源、伤势、认知或事实。'}

    def save(self,project,request):
        req=ReconcileRequest.model_validate(request);payload=req.model_dump()
        if not req.confirmed:raise LibraryError('实际对照须作者核对后确认。')
        with self.runtime._transaction() as db:
            prior=db.execute("SELECT detail FROM lifecycle_events WHERE kind='workshop_actual_review' AND entity=?",(req.request_id,)).fetchone()
            if prior:
                value=json.loads(prior['detail'])
                if value['project_id']!=project or value['request']!=payload:raise RevisionConflict('实际核查请求标识冲突。')
                return value
        basis=self.basis(project,req.unit_id);plan=basis['plan']
        if (req.plan_version_id,req.plan_revision)!=(plan['version_id'],plan['revision']):raise RevisionConflict('当前采用规划已变化。')
        expected={c['id'] for c in basis['binding']['unit']['expected_changes']}
        if len({e.change_id for e in req.entries})!=len(req.entries) or {e.change_id for e in req.entries}!=expected:raise LibraryError('请逐项标记全部预期变化；不确定的保留未判定。')
        if len(set(req.reviewed_chapter_ids))!=len(req.reviewed_chapter_ids):raise LibraryError('核查章节重复。')
        selected={c['id']:c for c in basis['accepted_chapters'] if c['id'] in req.reviewed_chapter_ids}
        if set(selected)!=set(req.reviewed_chapter_ids):raise LibraryError('只能核查已有接受版本的章节。')
        with self.library.connection() as db:
            db.execute('BEGIN');book=self.library.project(db,project)
            if book['active_revision']!=plan['manuscript_revision']:raise RevisionConflict('核查期间正文已改变。')
            for entry in req.entries:
                if entry.status in ('occurred','changed') and not entry.evidence:raise LibraryError('已发生或发生变化须给出已接受正文依据。')
                for proof in entry.evidence:
                    c=selected.get(proof.chapter_id)
                    if not c or c['version_id']!=proof.version_id:raise LibraryError('引文不属于本次核查章节的已接受版本。')
                    MemoryStore(self.library)._evidence(db,project,{'kind':'assertion','evidence':proof.model_dump(),'narrative':{'chapter':c['position'],'scene':1}},book['active_revision'])
        value={'id':req.request_id,'project_id':project,'branch_id':basis['branch_id'],'request':payload,'unit_version_id':basis['binding']['version_id'],
            'chapters':list(selected.values()),'base_revision':plan['manuscript_revision'],'judgement':'author_reviewed_selected_chapters_only','writes_canon':False}
        with self.runtime._transaction() as db:
            prior=db.execute("SELECT detail FROM lifecycle_events WHERE kind='workshop_actual_review' AND entity=?",(req.request_id,)).fetchone()
            if prior:
                if json.loads(prior['detail'])!=value:raise RevisionConflict('核查并发保存冲突。')
            else:self.runtime._event(db,'workshop_actual_review',req.request_id,value)
        return value

    def history(self,project,unit_id):
        basis=self.basis(project,unit_id)
        with self.runtime._transaction() as db:
            rows=db.execute("SELECT detail FROM lifecycle_events WHERE kind='workshop_actual_review' AND json_extract(detail,'$.project_id')=? AND json_extract(detail,'$.request.unit_id')=? ORDER BY sequence DESC LIMIT 100",(project,unit_id)).fetchall()
        result=[];heads={c['id']:c['version_id'] for c in basis['accepted_chapters']}
        for row in rows:
            value=json.loads(row['detail']);current=value['request']['plan_version_id']==basis['plan']['version_id'] and all(heads.get(c['id'])==c['version_id'] for c in value['chapters'])
            result.append(value|{'current':current,'needs_review':not current})
        return {'basis':basis,'items':result,'limit':100}

    def archive(self,project,unit_id):
        """Historical evidence remains readable after a unit is withdrawn from the plan."""
        with self.library.connection() as db:self.library.project(db,project)
        with self.runtime._transaction() as db:
            rows=db.execute("SELECT detail FROM lifecycle_events WHERE kind='workshop_actual_review' AND json_extract(detail,'$.project_id')=? AND json_extract(detail,'$.request.unit_id')=? ORDER BY sequence DESC LIMIT 100",(project,unit_id)).fetchall()
        return {'items':[json.loads(r['detail'])|{'current':False,'needs_review':True} for r in rows],
            'boundary':'历史核查原件；不表示当前规划仍采用此单元，不能凭历史记录再次结算事实。'}
