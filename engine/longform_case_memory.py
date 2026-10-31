"""Copy a reviewed memory baseline into a dedicated change-case workspace."""
import copy
import json
import time
from collections import defaultdict
from typing import Annotated

from pydantic import Field
from engine.library import LibraryError, RevisionConflict
from engine.memory_contract import Contract, Id
from engine.memory_readiness import MemoryReadiness
from engine.story_memory import MemoryStore
from engine.retirement_schema import retired_ids
from engine.longform_workspaces import LongformWorkspaces, identity
from engine.skill_registry import canonical, digest


class PrepareCaseMemory(Contract):
    request_id: Id
    case_id: Id
    baseline_project_id: Id
    confirmed: bool


class CopyCaseMemory(Contract):
    confirmed: bool
    max_batches: Annotated[int,Field(ge=1,le=10)] = 5


class LongformCaseMemory:
    def __init__(self, library, runtime):
        self.library,self.runtime=library,runtime
        self.workspaces=LongformWorkspaces(library,runtime)
        self.gate=MemoryReadiness(library);self.memory=MemoryStore(library)

    def _baseline(self,db,project,hashes):
        book=self.library.project(db,project);branch=book['branch_id'];state=self.gate._state(db,project,branch)
        if not state['memory_ready']:raise LibraryError('记忆基线须先完成原文审查、重放和作者发布。')
        chapters=[dict(r) for r in db.execute('SELECT c.id,c.position,h.version_id,v.content_hash FROM chapters c '
            'JOIN chapter_heads h ON h.project_id=c.project_id AND h.chapter_id=c.id JOIN versions v ON v.project_id=c.project_id AND v.id=h.version_id '
            'WHERE c.project_id=? ORDER BY c.position',(project,))]
        if [c['content_hash'] for c in chapters]!=hashes or [c['position'] for c in chapters]!=list(range(1,len(hashes)+1)):
            raise LibraryError('记忆基线的完整章节顺序及原文必须与固定来源相同。')
        for chapter in chapters:self.library.read_blob(project,chapter['content_hash'])
        retired=retired_ids(db,project,branch)
        rows=db.execute('SELECT id,revision,payload FROM memory_records WHERE project_id=? AND branch_id=? ORDER BY revision,rowid LIMIT 50001',(project,branch)).fetchall()
        if len(rows)>50000:raise LibraryError('基线超过五万条记忆，请分层准备，未截断复制。')
        records=[{'revision':r['revision'],'record':json.loads(r['payload'])} for r in rows if r['id'] not in retired]
        identifiers={r['record']['id'] for r in records}
        chapter_versions={c['id']:(c['version_id'],c['content_hash']) for c in chapters};source_cache={}
        for row in records:
            record=row['record'];proposed=record['kind']=='assertion' and record['review_status']=='proposed'
            evidence=record.get('evidence')
            if evidence and chapter_versions.get(evidence['chapter_id'])!=(evidence['version_id'],evidence['text_hash']):
                raise LibraryError('基线含未接受或旧版本来源，请先处理，再复制到独立案例。')
            self.memory._evidence(db,project,record,state['manuscript_revision'],require_accepted=not proposed,cache=source_cache)
            if any(key and key not in identifiers for _,key,_ in self.memory._references(record)):
                raise LibraryError('基线存在缺失或撤回依赖，不能复制为有效记忆。')
        groups=defaultdict(list)
        for row in records:groups[row['revision']].append(row['record'])
        if any(len(group)>256 for group in groups.values()):raise LibraryError('基线记忆批次超过契约上限。')
        proof={'snapshot':state,'chapters':chapters,'records_hash':digest(canonical(records)),
            'record_count':len(records),'batch_revisions':sorted(groups)}
        return proof,groups

    def prepare(self,project,study,request):
        value=self._prepare(project,study,request)
        self.ensure_workspace(project,study,value['id'])
        return value

    def _prepare(self,project,study,request):
        req=PrepareCaseMemory.model_validate(request)
        if not req.confirmed:raise LibraryError('请确认只在该案例独立副本中复制正文和已审记忆，不修改基线作品。')
        with self.runtime._transaction() as db:
            frozen=self.workspaces.evaluation._study(db,project,study)
            old=db.execute("SELECT detail FROM lifecycle_events WHERE kind='longform_case_memory' AND entity=?",(req.request_id,)).fetchone()
            if old:
                value=json.loads(old['detail'])
                if value['request']!=req.model_dump() or (value['project_id'],value['study_id'])!=(project,study):raise RevisionConflict('准备请求已用于其他案例。')
                return value
            case=next((c for c in frozen['request']['changes'] if c['id']==req.case_id),None)
            if not case:raise LibraryError('案例不属于固定验收计划。')
            existing=db.execute("SELECT 1 FROM lifecycle_events WHERE kind='longform_case_memory' AND json_extract(detail,'$.study_id')=? AND json_extract(detail,'$.request.case_id')=?",(study,req.case_id)).fetchone()
            if existing:raise RevisionConflict('该案例已有记忆基线准备，请继续已有任务。')
            existing_copy=db.execute("SELECT entity FROM lifecycle_events WHERE kind='longform_workspace' AND json_extract(detail,'$.study_id')=? AND json_extract(detail,'$.request.case_id')=?",(study,req.case_id)).fetchone()
            if existing_copy and existing_copy['entity']!=req.request_id:
                raise RevisionConflict('该案例已有原文副本，请使用其任务标识继续准备，不新建重复副本。')
            self.workspaces.evaluation.intake._require_analysis(db,project,case['snapshot_id'],purpose='longform_evaluation')
            with self.library.connection() as manuscript:
                manuscript.execute('BEGIN')
                proof,groups=self._baseline(manuscript,req.baseline_project_id,frozen['sources'][case['snapshot_id']]['chapter_hashes'])
            ids={r['id'] for group in groups.values() for r in group}
            if not set(case['affected_ids']+case['unaffected_ids']).issubset(ids):
                raise LibraryError('冻结的受影响/对照标注不是该基线的有效记忆 ID，不能事后猜测或替换答案。')
            value={'id':req.request_id,'project_id':project,'study_id':study,'request':req.model_dump(),
                'snapshot_id':case['snapshot_id'],'baseline':proof}
            self.runtime._event(db,'longform_case_memory',req.request_id,value)
        return value

    def _plan(self,db,project,study,key):
        self.workspaces.evaluation._study(db,project,study)
        row=db.execute("SELECT detail FROM lifecycle_events WHERE kind='longform_case_memory' AND entity=?",(key,)).fetchone()
        if not row:raise LibraryError('找不到案例记忆准备。')
        plan=json.loads(row['detail'])
        if (plan['project_id'],plan['study_id'])!=(project,study):raise LibraryError('记忆准备不属于当前计划。')
        return plan

    def ensure_workspace(self,project,study,key):
        with self.runtime._transaction() as db:plan=self._plan(db,project,study,key)
        return self.workspaces.create(project,study,{'request_id':key,'snapshot_id':plan['snapshot_id'],
            'case_id':plan['request']['case_id'],'confirmed':True})

    def _mapped(self,plan,workspace,groups):
        chapter_map={a['id']:b for a,b in zip(plan['baseline']['chapters'],workspace['chapters'])}
        result=[]
        for revision,records in groups.items():
            batch=[]
            for original in records:
                record=copy.deepcopy(original);record['id']=identity(workspace['id'],'memory',original['id'])
                for field,target,_ in self.memory._references(original):
                    if target is None:continue
                    if isinstance(record[field],list):record[field]=[identity(workspace['id'],'memory',key) for key in original[field]]
                    else:record[field]=identity(workspace['id'],'memory',target)
                if 'evidence' in record:
                    chapter=chapter_map[record['evidence']['chapter_id']]
                    record['evidence'].update(chapter_id=chapter['chapter_id'],version_id=chapter['version_id'])
                batch.append(record)
            result.append({'source_revision':revision,'request_id':identity(workspace['id'],'memory-batch',str(revision)),
                'records':batch})
        return result

    def _progress(self,db,workspace,batches):
        self.workspaces._progress(db,workspace)
        rows=db.execute('SELECT revision,request_id FROM memory_batches WHERE project_id=? AND branch_id=? ORDER BY revision',
            (workspace['copy_project_id'],workspace['copy_branch_id'])).fetchall()
        if len(rows)>len(batches) or any(row['request_id']!=batch['request_id'] for row,batch in zip(rows,batches)):
            raise RevisionConflict('案例记忆已有人工或其他流程改动，停止复制，不覆盖内容。')
        retired=retired_ids(db,workspace['copy_project_id'],workspace['copy_branch_id'])
        if retired:raise RevisionConflict('案例副本已有撤回，不能继续复制覆盖审查结果。')
        actual=[json.loads(r['payload']) for r in db.execute('SELECT payload FROM memory_records WHERE project_id=? ORDER BY revision,rowid',(workspace['copy_project_id'],))]
        expected=[record for batch in batches[:len(rows)] for record in batch['records']]
        if actual!=expected:raise RevisionConflict('案例记忆与已保存的复制批次不一致。')
        return len(rows)

    def step(self,project,study,key,request):
        req=CopyCaseMemory.model_validate(request)
        if not req.confirmed:raise LibraryError('请确认继续复制已审记忆。')
        workspace=self.ensure_workspace(project,study,key)
        with self.runtime._transaction() as db:
            plan=self._plan(db,project,study,key)
            frozen=self.workspaces.evaluation._study(db,project,study)
            self.workspaces.evaluation.intake._require_analysis(db,project,plan['snapshot_id'],purpose='longform_evaluation')
            with self.library.connection() as manuscript:
                manuscript.execute('BEGIN IMMEDIATE')
                if self.workspaces._progress(manuscript,workspace)!=len(workspace['chapters']):raise LibraryError('先完成该案例的原文副本复制。')
                proof,groups=self._baseline(manuscript,plan['request']['baseline_project_id'],frozen['sources'][plan['snapshot_id']]['chapter_hashes'])
                if proof!=plan['baseline']:raise RevisionConflict('基线正文、记忆或审查状态已变化，请重新规划实验，旧准备不覆盖。')
                batches=self._mapped(plan,workspace,groups);count=self._progress(manuscript,workspace,batches);started=time.monotonic()
                for batch in batches[count:count+req.max_batches]:
                    self.memory.apply_delta(workspace['copy_project_id'],workspace['copy_branch_id'],{
                        'schema_version':'0.1.0','request_id':batch['request_id'],'base_revision':len(workspace['chapters']),
                        'expected_memory_revision':count,'records':batch['records']},author_confirmed=True,_db=manuscript)
                    count+=1
                    if time.monotonic()-started>5:break
            self.runtime._event(db,'longform_case_memory_progress',key,{'copied_batches':count,'total_batches':len(batches)})
        return self.status(project,study,key)

    def status(self,project,study,key):
        with self.runtime._transaction() as db:
            plan=self._plan(db,project,study,key);frozen=self.workspaces.evaluation._study(db,project,study)
            workspace=self.workspaces._plan(db,project,study,key)
        with self.library.connection() as manuscript:
            manuscript.execute('BEGIN')
            proof,groups=self._baseline(manuscript,plan['request']['baseline_project_id'],frozen['sources'][plan['snapshot_id']]['chapter_hashes'])
            if proof!=plan['baseline']:raise RevisionConflict('原记忆基线已变化，保留已复制内容但停止继续。')
            batches=self._mapped(plan,workspace,groups);count=self._progress(manuscript,workspace,batches)
        return {'plan':plan,'workspace':workspace,'copied_batches':count,'total_batches':len(batches),
            'complete':count==len(batches),'model_calls':0,
            'boundary':'仅复制已审记忆与来源关系；副本仍须完成来源审查和记忆发布，未自动认可改稿或实验结论。'}

    def list(self,project,study):
        with self.runtime._transaction() as db:
            frozen=self.workspaces.evaluation._study(db,project,study)
            keys=[r['entity'] for r in db.execute("SELECT entity FROM lifecycle_events WHERE kind='longform_case_memory' AND json_extract(detail,'$.study_id')=?",(study,))]
        items=[]
        for key in keys:
            try:items.append(self.status(project,study,key))
            except LibraryError as exc:
                with self.runtime._transaction() as db:plan=self._plan(db,project,study,key)
                items.append({'plan':plan,'blocked_reason':str(exc),'complete':False})
        return {'cases':[{'id':c['id'],'category':c['category'],'snapshot_id':c['snapshot_id']} for c in frozen['request']['changes']],
            'projects':self.library.list_projects(),'items':items}
