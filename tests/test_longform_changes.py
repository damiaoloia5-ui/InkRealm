import json
import unittest
from unittest.mock import patch
from engine.library import LibraryError, RevisionConflict
from engine.longform_changes import LongformChanges
from engine.longform_trials import LongformTrials
from engine.rebuild_review import RebuildReview
from engine.memory_replay import MemoryReplay
from engine.memory_release import MemoryRelease
from tests import test_longform_case_memory as fixtures
from tests.test_memory_retirement import uid


class ChangeTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.CaseMemoryTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.lib,self.rt,self.p,self.study=self.f.lib,self.f.rt,self.f.p,self.f.study
        self.plan,self.workspace=self.f.prepare()
        self.f.service.step(self.p,self.study,self.plan['id'],{'confirmed':True})
        self.service=LongformChanges(self.lib,self.rt)

    def publish_copy(self):
        p=self.workspace['copy_project_id'];b=self.workspace['copy_branch_id'];c=self.workspace['chapters'][0]
        epoch=self.f.service.gate.state(p,b)['epoch'];reviews=RebuildReview(self.lib)
        scope=reviews.prepare(p,b,epoch=epoch,chapter_id=c['chapter_id'],start=0,end=5)['scope']
        reviews.submit(p,b,{'request_id':uid(),'scope':scope,'supersedes':None,'memory_review':'checked',
            'continuity_review':'checked','note':'合成完整回读','unresolved':[],'resolution_note':None},author_confirmed=True)
        replay=MemoryReplay(self.lib).run(p,b,epoch=epoch)
        MemoryRelease(self.lib).publish(p,b,{'request_id':uid(),'epoch':epoch,'replay_hash':replay['replay_hash'],'author_note':'合成副本已审'},author_confirmed=True)

    def request(self):
        self.publish_copy();self.preview=self.service.preview(self.p,self.study,self.plan['id'])
        return {'request_id':uid(),'preparation_id':self.plan['id'],'preview_hash':self.preview['preview_hash'],'confirmed':True}

    def outcome(self,result):
        keys=('input_hash','artifact','calls','input_tokens','elapsed_seconds','actual_cost_minor','selected_record_ids',
            'original_snapshot_before','original_snapshot_after','isolated_branch','dirty_gate_observed','old_epoch_released')
        return {'request_id':uid(),'phase':'impact','case_id':self.f.case['id'],'status':'completed',
            **{k:result[k] for k in keys},'reviewer':'独立核对','note':'合成影响记录','confirmed':True}

    def test_exact_edit_preserves_original_and_binds_observed_outcome(self):
        req=self.request();original=self.lib.read_version(self.p,self.f.f.f.f.c,self.f.f.f.f.v['id'])
        result=self.service.apply(self.p,self.study,req)
        self.assertEqual(self.lib.read_version(self.workspace['copy_project_id'],self.workspace['chapters'][0]['chapter_id'],result['version_id']).decode(),'甲失去铜符。')
        self.assertEqual(original,self.lib.read_version(self.p,self.f.f.f.f.c,self.f.f.f.f.v['id']))
        self.assertTrue(result['dirty_gate_observed']);self.assertFalse(result['after']['memory_ready'])
        self.assertEqual(result,self.service.apply(self.p,self.study,req));self.assertEqual(result['calls'],0)
        # The synthetic source span misses the labelled fact: do not substitute the answer key.
        self.assertEqual(result['selected_record_ids'],[])
        trials=LongformTrials(self.lib,self.rt);outcome=self.outcome(result)
        for change in ({'selected_record_ids':[uid()]},{'dirty_gate_observed':False},{'artifact':'改成好结果'},{'calls':1}):
            with self.assertRaises(LibraryError):trials.record(self.p,self.study,{**outcome,**change})
        seconds=self.f.f.service._usage
        with self.rt._transaction() as db:before=seconds(db,self.p,self.study)[1]['seconds']
        trials.record(self.p,self.study,outcome)
        with self.rt._transaction() as db:after=seconds(db,self.p,self.study)[1]['seconds']
        self.assertEqual(before,after);self.assertEqual(before,result['elapsed_seconds'])
        report=trials.report(self.p,self.study)
        self.assertEqual(next(r for r in report['phases'] if r['phase']=='impact' and r['case_id']==self.f.case['id'])['impact']['recall'],0)

    def test_unpublished_copy_changed_preview_and_confirmation_rejected(self):
        with self.assertRaises(LibraryError):self.service.preview(self.p,self.study,self.plan['id'])
        req=self.request()
        with self.assertRaises(LibraryError):self.service.apply(self.p,self.study,{**req,'confirmed':False})
        with self.assertRaises(RevisionConflict):self.service.apply(self.p,self.study,{**req,'preview_hash':'f'*64})
        self.f.service.gate.checkpoint(self.workspace['copy_project_id'],self.workspace['copy_branch_id'],epoch=self.preview['evidence']['before']['epoch'],expected_seq=0,status='needs_input',checkpoint={'reason':'新疑点'})
        with self.assertRaises(LibraryError):self.service.apply(self.p,self.study,req)

    def test_lost_result_receipt_does_not_duplicate_acceptance(self):
        req=self.request();real=self.rt._event
        def fail(db,kind,entity,detail):
            if kind=='longform_change_result':raise OSError('synthetic receipt loss')
            return real(db,kind,entity,detail)
        with patch.object(self.rt,'_event',side_effect=fail),self.assertRaises(OSError):self.service.apply(self.p,self.study,req)
        result=self.service.apply(self.p,self.study,req)
        self.assertTrue(result['dirty_gate_observed'])
        with self.lib.connection() as db:self.assertEqual(db.execute('SELECT count(*) FROM acceptance_events WHERE project_id=?',(self.workspace['copy_project_id'],)).fetchone()[0],2)

    def test_original_authorization_withdrawal_and_different_case_request_rejected(self):
        req=self.request()
        self.f.f.intake.withdraw(self.p,self.f.f.snapshot,{'request_id':uid(),'reason':'撤回实验授权','confirmed':True})
        with self.assertRaises(LibraryError):self.service.apply(self.p,self.study,req)
        self.assertEqual(self.lib.acceptance_state(self.workspace['copy_project_id'],self.workspace['chapters'][0]['chapter_id'])['base_revision'],1)

    def test_duplicate_case_cannot_replace_first_trial_and_later_author_edit_is_preserved(self):
        req=self.request();result=self.service.apply(self.p,self.study,req)
        with self.assertRaises(LibraryError):self.service.apply(self.p,self.study,{**req,'request_id':uid()})
        p=self.workspace['copy_project_id'];c=self.workspace['chapters'][0]['chapter_id']
        version=self.lib.add_version(p,c,'作者后续修改。'.encode(),parent_id=result['version_id']);state=self.lib.acceptance_state(p,c)
        self.lib.accept(p,c,version['id'],base_revision=state['base_revision'],expected_current_version=state['current_version'],
            candidate_hash=version['content_hash'],review={'decision':'approved','reviewer':'author','reviewed_hash':version['content_hash']},request_id=uid(),author_confirmed=True)
        self.assertEqual(self.service.apply(self.p,self.study,req),result)
        self.assertEqual(self.lib.acceptance_state(p,c)['current_version'],version['id'])

    def test_change_transaction_failure_rolls_back_then_retries_same_intent(self):
        req=self.request();real=self.lib._change_head
        def fail(*args,**kwargs):real(*args,**kwargs);raise OSError('synthetic disk failure')
        with patch.object(self.lib,'_change_head',side_effect=fail),self.assertRaises(OSError):self.service.apply(self.p,self.study,req)
        self.assertEqual(self.lib.acceptance_state(self.workspace['copy_project_id'],self.workspace['chapters'][0]['chapter_id'])['base_revision'],1)
        self.assertTrue(self.service.apply(self.p,self.study,req)['dirty_gate_observed'])

    def test_time_expiry_before_mutation_keeps_original_and_can_record_failure(self):
        req=self.request()
        real=self.rt._event
        def expire(db,kind,entity,detail):
            if kind=='longform_change_intent':detail['started_at']-=1000
            return real(db,kind,entity,detail)
        with patch.object(self.rt,'_event',side_effect=expire),self.assertRaises(LibraryError):self.service.apply(self.p,self.study,req)
        self.assertEqual(self.lib.acceptance_state(self.workspace['copy_project_id'],self.workspace['chapters'][0]['chapter_id'])['base_revision'],1)
        LongformTrials(self.lib,self.rt).record(self.p,self.study,{'request_id':uid(),'phase':'impact','case_id':self.f.case['id'],'status':'budget_skipped',
            'calls':0,'input_tokens':0,'elapsed_seconds':60,'actual_cost_minor':0,'reviewer':'核对者','note':'时间到，未修改副本','confirmed':True})
        with self.assertRaises(LibraryError):self.service.apply(self.p,self.study,req)

    def test_unknown_query_blocks_edit_before_intent(self):
        req=self.request()
        from engine.longform_execution import LongformExecution
        with patch.object(LongformExecution,'_usage',return_value=({'query':{'state':'unknown'}},{'phase_pending':False,'seconds':0})),self.assertRaises(LibraryError):
            self.service.apply(self.p,self.study,req)
        self.assertEqual(self.service.report(self.p,self.study)['results'],[])

    def test_observed_change_can_proceed_to_budgeted_rebuild_call(self):
        import asyncio
        import httpx
        from pathlib import Path
        from engine.longform_phase_calls import LongformPhaseCalls
        from engine.skill_registry import SkillRegistry,canonical
        from engine.studio_auxiliary import StudioAuxiliary
        from engine.model_adapter import SubscriptionTextAdapter
        from tests.test_skill_execution import StreamFixture
        result=self.service.apply(self.p,self.study,self.request())
        LongformTrials(self.lib,self.rt).record(self.p,self.study,self.outcome(result))
        registry=SkillRegistry(Path(__file__).resolve().parents[1]);rows=self.rt.register(registry)
        p=self.workspace['copy_project_id'];b=self.workspace['copy_branch_id'];c=self.workspace['chapters'][0]
        profile=self.rt.authorize(registry,project_id=p,task_types=['memory_extract'],models=['fixture-model'],
            skill_keys=[r['key'] for r in rows if r['skill_id']=='canon-propose'],max_calls=4,max_input_tokens=100000,confirmed=True)
        aux=StudioAuxiliary(self.lib,registry,self.rt)
        scope=aux.prepare(p,b,stage='memory',model='fixture-model',budget=self.f.f.context['budget'],chapter_id=c['chapter_id'],
            version_id=result['version_id'],existing_ids=[])
        sent=[]
        def send(request):
            sent.append(request)
            return httpx.Response(200,headers={'content-type':'text/event-stream'},stream=StreamFixture(canonical(
                {'memory_candidate':{'records':[],'entity_sources':[],'unresolved':['合成重建提议，尚待人工回读']}})))
        policy=self.f.f.policy;phases=LongformPhaseCalls(self.lib,self.rt,registry,policy)
        phases.freeze(self.p,self.study,True)
        execution=aux.execution(scope,self.rt,policy,SubscriptionTextAdapter(transport=httpx.MockTransport(send)),profile_id=profile,request_key=uid())
        bound=phases.bind({'project_id':self.p,'study_id':self.study,'phase':'rebuild','case_id':self.f.case['id']},execution,scope.record)
        async def collect():return [event async for event in phases.stream(bound,execution,scope.record)]
        events=asyncio.run(collect());self.assertEqual(events[-1]['type'],'completed',events)
        self.assertEqual(len(sent),1);self.assertNotIn('PRIVATE-',sent[0].content.decode())
        with self.rt._transaction() as db:usage=self.f.f.service._usage(db,self.p,self.study)[1]
        self.assertEqual(usage['calls'],1);self.assertGreaterEqual(usage['seconds'],result['elapsed_seconds'])
