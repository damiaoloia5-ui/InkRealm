import copy
import unittest
from unittest.mock import patch
from engine.longform_trials import LongformTrials
from engine.library import LibraryError, RevisionConflict
from tests import test_longform_evaluation as fixtures


class LongformTrialTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.LongformEvaluationTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.service=LongformTrials(self.f.f.lib,self.f.f.runtime);self.p=self.f.p
        self.change={'id':fixtures.fixtures.uid(),'snapshot_id':self.f.key,'category':'transfer','source':self.f.anchor,
            'replacement':'修改内容','affected_ids':[fixtures.fixtures.uid(),fixtures.fixtures.uid()],
            'unaffected_ids':[fixtures.fixtures.uid()],'annotator':'标注者','reviewer':'核对者'}
        self.f.plan['changes']=[self.change];self.key=self.f.freeze()

    def request(self,phase='impact',**kw):
        source=self.f.f.service.read(self.p,self.f.key)['snapshot_id']
        return {'request_id':fixtures.fixtures.uid(),'phase':phase,'case_id':self.change['id'],'status':'completed',
            'input_hash':'2'*64,'artifact':'合成阶段产物','calls':1,'input_tokens':100,'elapsed_seconds':1,'actual_cost_minor':None,
            'selected_record_ids':self.change['affected_ids'],'original_snapshot_before':source,'original_snapshot_after':source,
            'isolated_branch':'合成隔离分支','dirty_gate_observed':True,'old_epoch_released':False,'critical_violations':[],
            'residual_issues':[],'author_edit_seconds':0,'reviewer':'合成核对者','note':'仅测试工具','confirmed':True,**kw}

    def test_phase_slots_include_all_planned_work_and_missing_is_not_success(self):
        report=self.service.report(self.p,self.key)
        self.assertEqual(report['planned'],5);self.assertEqual(report['recorded'],0)
        self.assertFalse(report['complete']);self.assertFalse(report['release_ready'])
        impact=next(r for r in report['phases'] if r['phase']=='impact')
        self.assertEqual(impact['impact']['recall'],0)
        self.assertEqual(report['frozen_thresholds']['impact_recall'],1)

    def test_exact_impact_labels_false_positives_and_original_change_retained(self):
        request=self.request(selected_record_ids=[self.change['affected_ids'][0],*self.change['unaffected_ids']],original_snapshot_after='f'*64)
        self.service.record(self.p,self.key,request);report=self.service.report(self.p,self.key)
        impact=next(r for r in report['phases'] if r['phase']=='impact')
        self.assertEqual(impact['impact']['recall'],0.5);self.assertEqual(impact['impact']['false_positive'],1)
        self.assertFalse(impact['declared_source_preserved']);self.assertEqual(report['original_changed_or_unproven'],2)

    def test_all_phase_costs_include_failed_build_and_unknown_rebuild(self):
        self.f.service.outcome(self.p,self.key,self.f.outcome())
        self.service.record(self.p,self.key,self.request('initial_build',case_id=self.f.key,status='failed',calls=4,input_tokens=None))
        self.service.record(self.p,self.key,self.request('rebuild',status='unknown',calls=3,old_epoch_released=True))
        report=self.service.report(self.p,self.key)
        self.assertEqual(report['costs']['calls'],8);self.assertTrue(report['budget_exceeded'])
        self.assertEqual(report['costs']['unknown_input_attempts'],1);self.assertEqual(report['costs']['unknown_cost_attempts'],3)
        self.assertEqual(report['old_epoch_releases'],1)

    def test_idempotence_and_failed_slot_cannot_be_overwritten(self):
        request=self.request(status='failed');first=self.service.record(self.p,self.key,request)
        self.assertEqual(self.service.record(self.p,self.key,request),first)
        with self.assertRaises(RevisionConflict):self.service.record(self.p,self.key,self.request())
        with self.assertRaises(LibraryError):self.service.record(self.f.f.other,self.key,request)
        with self.assertRaises(LibraryError):self.service.record(self.p,self.key,self.request(case_id=fixtures.fixtures.uid()))

    def test_continuous_order_and_actual_artifact_are_required(self):
        # Use a second controlled plan with contiguous positions in an isolated source snapshot.
        with self.f.f.f.database() as db:db.execute("UPDATE chapters SET position=1 WHERE chapter_id='c'")
        snapshot=self.f.f.capture();plan=copy.deepcopy(self.f.plan);plan['request_id']=fixtures.fixtures.uid()
        plan['manuscripts'][0]['snapshot_id']=snapshot;plan['continuous_snapshot_id']=snapshot;plan['continuous_chapter_ids']=['a','c']
        for q in plan['queries']:q['snapshot_id']=snapshot
        for c in plan['changes']:c['snapshot_id']=snapshot
        key=self.f.service.freeze(self.p,plan)['id']
        with self.assertRaises(LibraryError):self.service.record(self.p,key,self.request('continuous',case_id='c'))
        self.service.record(self.p,key,self.request('continuous',case_id='a'))
        self.service.record(self.p,key,self.request('continuous',case_id='c',critical_violations=['人物提前得知真相']))
        self.assertEqual(self.service.report(self.p,key)['critical_violations'],1)
        with self.assertRaises(ValueError):self.service.record(self.p,self.key,self.request(artifact=''))

    def test_frozen_thresholds_do_not_follow_later_code_changes(self):
        with patch('engine.longform_evaluation.THRESHOLDS',{'impact_recall':0}):
            self.assertEqual(self.service.report(self.p,self.key)['frozen_thresholds']['impact_recall'],1)
