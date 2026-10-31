"""Apply one frozen edit to its isolated case copy and retain observed impact evidence."""
from datetime import datetime, timezone
import json
import math
import time
from engine.library import LibraryError, RevisionConflict
from engine.memory_contract import Contract, Id
from engine.longform_evaluation import Hash
from engine.longform_case_memory import LongformCaseMemory
from engine.longform_workspaces import identity
from engine.memory_impact import MemoryImpact
from engine.skill_registry import canonical, digest


class ApplyCaseChange(Contract):
    request_id: Id
    preparation_id: Id
    preview_hash: Hash
    confirmed: bool


class LongformChanges:
    def __init__(self,library,runtime):
        self.library,self.runtime=library,runtime
        self.copies=LongformCaseMemory(library,runtime)

    def _preview(self,db,manuscript,project,study,key):
        plan=self.copies._plan(db,project,study,key)
        workspace=self.copies.workspaces._plan(db,project,study,key)
        frozen=self.copies.workspaces.evaluation._study(db,project,study)
        case=next(c for c in frozen['request']['changes'] if c['id']==plan['request']['case_id'])
        manifest,texts=self.copies.workspaces.evaluation.intake._require_analysis(db,project,plan['snapshot_id'],purpose='longform_evaluation')
        proof,groups=self.copies._baseline(manuscript,plan['request']['baseline_project_id'],frozen['sources'][plan['snapshot_id']]['chapter_hashes'])
        if proof!=plan['baseline']:raise RevisionConflict('原稿记忆基线已变化，请重新规划实验。')
        batches=self.copies._mapped(plan,workspace,groups)
        if self.copies._progress(manuscript,workspace,batches)!=len(batches):raise LibraryError('先完成案例原文与记忆基线复制。')
        state=self.copies.gate._state(manuscript,workspace['copy_project_id'],workspace['copy_branch_id'])
        if not state['memory_ready']:raise LibraryError('先在案例副本完成来源审查、重放及记忆发布，再观察改稿失效。')
        anchor=case['source'];chapter=next(c for c in workspace['chapters'] if c['source_id']==anchor['chapter_id'])
        impact=MemoryImpact(self.library).preview(workspace['copy_project_id'],workspace['copy_branch_id'],{
            'chapter_id':chapter['chapter_id'],'version_id':chapter['version_id'],
            'ranges':[{k:anchor[k] for k in ('start','end','exact_quote')}]},_db=manuscript)
        mapping={identity(key,'memory',r['id']):r['id'] for records in groups.values() for r in records}
        if any(r['record_id'] not in mapping for r in impact['affected']):raise LibraryError('实际影响项超出固定记忆映射。')
        original=texts[anchor['chapter_id']].text
        changed=original[:anchor['start']]+case['replacement']+original[anchor['end']:]
        if digest(changed)==chapter['hash']:raise LibraryError('固定修改没有改变正文，不能伪装为改稿实验。')
        body={'project_id':project,'study_id':study,'preparation_id':key,'case_id':case['id'],
            'workspace':workspace,'baseline':proof,'before':state,'chapter':chapter,'source':anchor,
            'replacement':case['replacement'],'changed_hash':digest(changed),'impact':impact,
            'selected_record_ids':sorted(mapping[r['record_id']] for r in impact['affected']),
            'original_snapshot':manifest.snapshot_id}
        if len(canonical(body).encode())>2000000:raise LibraryError('改稿影响证据超过 2 MB，请拆分验收计划，未截断影响项。')
        return {'preview_hash':digest(canonical(body)),'evidence':body},changed

    def preview(self,project,study,key):
        with self.runtime._transaction() as db,self.library.connection() as manuscript:
            manuscript.execute('BEGIN')
            return self._preview(db,manuscript,project,study,key)[0]

    def apply(self,project,study,request):
        req=ApplyCaseChange.model_validate(request)
        if not req.confirmed:raise LibraryError('请确认只在指定案例副本接受这一个冻结修改，不改变原稿。')
        with self.runtime._transaction() as db:
            frozen=self.copies.workspaces.evaluation._study(db,project,study)
            old=db.execute("SELECT detail FROM lifecycle_events WHERE kind='longform_change_intent' AND entity=?",(req.request_id,)).fetchone()
            if old:
                intent=json.loads(old['detail'])
                if intent['request']!=req.model_dump() or (intent['project_id'],intent['study_id'])!=(project,study):raise RevisionConflict('改稿请求已用于其他内容。')
            else:
                with self.library.connection() as manuscript:
                    manuscript.execute('BEGIN');preview,_=self._preview(db,manuscript,project,study,req.preparation_id)
                if preview['preview_hash']!=req.preview_hash:raise RevisionConflict('改稿预览或记忆状态已变化，请重新查看并确认。')
                case=preview['evidence']['case_id']
                if db.execute("SELECT 1 FROM lifecycle_events WHERE (kind='longform_change_intent' AND json_extract(detail,'$.study_id')=? AND json_extract(detail,'$.preview.evidence.case_id')=?) OR (kind='longform_phase_outcome' AND entity=? AND json_extract(detail,'$.slot')=?)",(study,case,study,'impact:'+case)).fetchone():
                    raise RevisionConflict('此固定案例已有改稿或影响结果，不能重抽替换。')
                from engine.longform_execution import LongformExecution
                runs,usage=LongformExecution(self.library,self.runtime,None)._usage(db,project,study)
                if usage['phase_pending'] or any(v['state'] in ('running','unknown') for v in runs.values()) or usage['seconds']>=frozen['request']['configuration']['max_seconds']:
                    raise LibraryError('先处理未结束调用或时间预算，尚未改稿。')
                intent={'project_id':project,'study_id':study,'request':req.model_dump(),'preview':preview,'started_at':time.time()}
                self.runtime._event(db,'longform_change_intent',req.request_id,intent)
        with self.runtime._transaction() as db:
            done=db.execute("SELECT detail FROM lifecycle_events WHERE kind='longform_change_result' AND entity=?",(req.request_id,)).fetchone()
            if done:return json.loads(done['detail'])
            evidence=intent['preview']['evidence'];workspace=evidence['workspace'];chapter=evidence['chapter']
            manifest,texts=self.copies.workspaces.evaluation.intake._require_analysis(db,project,workspace['request']['snapshot_id'],purpose='longform_evaluation')
            if manifest.snapshot_id!=evidence['original_snapshot']:raise RevisionConflict('固定原稿来源已变化。')
            original=texts[chapter['source_id']].text;anchor=evidence['source']
            changed=original[:anchor['start']]+evidence['replacement']+original[anchor['end']:]
            version=identity(req.request_id,'change-version');accept_id=identity(req.request_id,'change-accept')
            with self.library.connection() as manuscript:
                manuscript.execute('BEGIN IMMEDIATE')
                receipt=manuscript.execute('SELECT * FROM acceptance_events WHERE project_id=? AND request_id=?',(workspace['copy_project_id'],accept_id)).fetchone()
                if not receipt:
                    if db.execute("SELECT 1 FROM lifecycle_events WHERE kind='longform_phase_outcome' AND entity=? AND json_extract(detail,'$.slot')=?",(study,'impact:'+evidence['case_id'])).fetchone():
                        raise LibraryError('该影响阶段已结算，不继续执行未完成改稿。')
                    from engine.longform_execution import LongformExecution
                    runs,usage=LongformExecution(self.library,self.runtime,None)._usage(db,project,study)
                    remaining=frozen['request']['configuration']['max_seconds']-usage['seconds']
                    if usage['phase_pending'] or any(v['state'] in ('running','unknown') for v in runs.values()) or time.time()-intent['started_at']>=remaining:
                        raise LibraryError('有未结束调用或已到时间上限，尚未修改副本。')
                    fresh,_=self._preview(db,manuscript,project,study,req.preparation_id)
                    if fresh!=intent['preview']:raise RevisionConflict('准备后正文或记忆发生变化，未覆盖任何修改。')
                    content_hash=self.library.write_blob(workspace['copy_project_id'],changed.encode())
                    if content_hash!=evidence['changed_hash']:raise LibraryError('改稿字节不一致。')
                    manuscript.execute('INSERT INTO versions VALUES (?,?,?,?,?,?,?,?)',(version,workspace['copy_project_id'],chapter['chapter_id'],
                        chapter['version_id'],content_hash,'candidate','longform_frozen_change',datetime.now(timezone.utc).isoformat()))
                    receipt=self.library._change_head(workspace['copy_project_id'],chapter['chapter_id'],'accept',version,
                        evidence['before']['manuscript_revision'],chapter['version_id'],content_hash,
                        {'decision':'approved','reviewer':'author_authorized_case_change','reviewed_hash':content_hash,
                         'scope':'fixed_test_edit_only_not_literary_acceptance'},accept_id,True,_db=manuscript)
                current=self.copies.gate._state(manuscript,workspace['copy_project_id'],workspace['copy_branch_id'])
                # A recovered receipt remains historical; later author edits are never overwritten.
                head=manuscript.execute('SELECT version_id FROM chapter_heads WHERE project_id=? AND chapter_id=?',(workspace['copy_project_id'],chapter['chapter_id'])).fetchone()
                if not head or head['version_id']!=version or current['manuscript_revision']!=evidence['before']['manuscript_revision']+1:
                    raise RevisionConflict('改稿已保存，但副本后来又变化；保留历史回执，不覆盖新稿。')
                baseline=self.library.project(manuscript,evidence['baseline']['snapshot']['project_id'])
                if baseline['active_revision']!=evidence['baseline']['snapshot']['manuscript_revision']:
                    raise RevisionConflict('原稿接受修订已变化，不能声明原稿未动。')
            dirty=not current['memory_ready'] and current['epoch']>evidence['before']['epoch']
            result={'project_id':project,'study_id':study,'case_id':evidence['case_id'],'request':req.model_dump(),
                'version_id':version,'acceptance':dict(receipt),'before':evidence['before'],'after':current,
                'evidence':evidence,'input_hash':req.preview_hash,
                'artifact':canonical({'kind':'longform_recorded_impact_v1','preview_hash':req.preview_hash,
                    'impact_hash':evidence['impact']['preview_hash'],'accepted_version':version}),
                'calls':0,'input_tokens':0,'actual_cost_minor':0,'elapsed_seconds':math.ceil(time.time()-intent['started_at']),
                'selected_record_ids':evidence['selected_record_ids'],'original_snapshot_before':manifest.snapshot_id,
                'original_snapshot_after':manifest.snapshot_id,'isolated_branch':workspace['copy_branch_id'],
                'dirty_gate_observed':dirty,'old_epoch_released':False,'semantics_verified':False}
            self.runtime._event(db,'longform_change_result',req.request_id,result)
            return result

    def report(self,project,study):
        with self.runtime._transaction() as db:
            self.copies.workspaces.evaluation._study(db,project,study)
            return {'results':[json.loads(r['detail']) for r in db.execute("SELECT detail FROM lifecycle_events WHERE kind='longform_change_result' AND json_extract(detail,'$.study_id')=?",(study,))]}

    @staticmethod
    def verify_outcome(db,study,payload):
        if payload['phase']!='impact':return False
        intents=db.execute("SELECT entity FROM lifecycle_events WHERE kind='longform_change_intent' AND json_extract(detail,'$.study_id')=? AND json_extract(detail,'$.preview.evidence.case_id')=?",(study,payload['case_id'])).fetchall()
        if not intents:return False
        row=db.execute("SELECT detail FROM lifecycle_events WHERE kind='longform_change_result' AND entity=?",(intents[0]['entity'],)).fetchone()
        if not row:
            if payload['status']!='completed':return False
            raise LibraryError('改稿操作尚未取得完整回执，不能填报为已验证影响。')
        result=json.loads(row['detail'])
        for key in ('input_hash','artifact','calls','input_tokens','elapsed_seconds','actual_cost_minor','selected_record_ids',
                    'original_snapshot_before','original_snapshot_after','isolated_branch','dirty_gate_observed','old_epoch_released'):
            if payload[key]!=result[key]:raise LibraryError('影响结果与实际改稿、依赖范围或用量记录不一致。')
        if payload['status']=='completed' and not result['dirty_gate_observed']:raise LibraryError('未观察到旧记忆失效，不能声明阶段完成。')
        return True
