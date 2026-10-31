import json
import unittest
from unittest.mock import patch
from engine.library import LibraryError, RevisionConflict
from engine.longform_case_memory import LongformCaseMemory
from engine.longform_workspaces import identity
from engine.story_memory import MemoryStore
from tests import test_longform_execution as fixtures
from tests.test_memory_retirement import uid


class CaseMemoryTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.LongformExecutionTests();self.f._setupAsyncioRunner();self.f.setUp()
        self.addCleanup(self.f._tearDownAsyncioRunner);self.addCleanup(self.f.doCleanups)
        self.lib,self.rt=self.f.lib,self.f.runtime;self.p=self.f.p
        fact=self.f.f.f.fact;hero=self.f.f.f.hero
        self.case={'id':uid(),'snapshot_id':self.f.snapshot,'category':'transfer',
            'source':{'chapter_id':'a','start':1,'end':2,'exact_quote':'有'},'replacement':'失去',
            'affected_ids':[fact['id']],'unaffected_ids':[hero['id']],'annotator':'标注甲','reviewer':'核对乙'}
        self.other={**self.case,'id':uid(),'replacement':'找到'}
        self.f.plan['changes']=[self.case,self.other];self.study=self.f.freeze()
        self.service=LongformCaseMemory(self.lib,self.rt)
        self.request={'request_id':uid(),'case_id':self.case['id'],'baseline_project_id':self.p,'confirmed':True}

    def prepare(self):
        plan=self.service.prepare(self.p,self.study,self.request)
        workspace=self.service.ensure_workspace(self.p,self.study,plan['id'])
        self.service.workspaces.step(self.p,self.study,workspace['id'],{'confirmed':True})
        return plan,workspace

    def test_separate_cases_copy_dependencies_and_keep_baseline_untouched(self):
        before=self.service.gate.state(self.p,self.f.f.b)
        plan,workspace=self.prepare();result=self.service.step(self.p,self.study,plan['id'],{'confirmed':True})
        self.assertTrue(result['complete']);self.assertEqual(result['copied_batches'],1)
        again=self.service.step(self.p,self.study,plan['id'],{'confirmed':True});self.assertEqual(result,again)
        target=workspace['copy_project_id'];branch=workspace['copy_branch_id']
        self.assertFalse(self.service.gate.state(target,branch)['memory_ready'])
        record=MemoryStore(self.lib).record(target,branch,identity(workspace['id'],'memory',self.f.f.f.knowledge['id']))['payload']
        self.assertEqual(record['assertion_id'],identity(workspace['id'],'memory',self.f.f.f.fact['id']))
        self.assertEqual(record['evidence']['chapter_id'],workspace['chapters'][0]['chapter_id'])
        self.assertEqual(record['evidence']['version_id'],workspace['chapters'][0]['version_id'])
        second=self.service.prepare(self.p,self.study,{**self.request,'request_id':uid(),'case_id':self.other['id']})
        other=self.service.ensure_workspace(self.p,self.study,second['id'])
        self.assertNotEqual(target,other['copy_project_id'])
        base=self.service.workspaces.create(self.p,self.study,{'request_id':uid(),'snapshot_id':self.f.snapshot,'confirmed':True})
        self.assertNotEqual(target,base['copy_project_id']);self.assertNotEqual(other['copy_project_id'],base['copy_project_id'])
        self.assertEqual(before,self.service.gate.state(self.p,self.f.f.b))

    def test_lost_copy_receipt_recovers_without_duplicate_batches(self):
        plan,workspace=self.prepare();real=self.rt._event
        def fail(db,kind,entity,detail):
            if kind=='longform_case_memory_progress':raise OSError('synthetic receipt loss')
            return real(db,kind,entity,detail)
        with patch.object(self.rt,'_event',side_effect=fail),self.assertRaises(OSError):
            self.service.step(self.p,self.study,plan['id'],{'confirmed':True})
        self.assertTrue(self.service.step(self.p,self.study,plan['id'],{'confirmed':True})['complete'])
        with self.lib.connection() as db:self.assertEqual(db.execute('SELECT count(*) FROM memory_batches WHERE project_id=?',(workspace['copy_project_id'],)).fetchone()[0],1)

    def test_prepare_receipt_recovers_source_plan_and_rejects_new_basis(self):
        with patch.object(self.service,'ensure_workspace',side_effect=OSError('synthetic interruption')),self.assertRaises(OSError):
            self.service.prepare(self.p,self.study,self.request)
        self.service.prepare(self.p,self.study,self.request)
        self.assertEqual(self.service.workspaces.list(self.p,self.study)['workspaces'][0]['plan']['id'],self.request['request_id'])
        with self.assertRaises(RevisionConflict):self.service.prepare(self.p,self.study,{**self.request,'baseline_project_id':uid()})
        with self.assertRaises(RevisionConflict):self.service.prepare(self.p,self.study,{**self.request,'request_id':uid()})

    def test_source_change_revocation_and_manual_target_change_block(self):
        plan,workspace=self.prepare()
        MemoryStore(self.lib).apply_delta(workspace['copy_project_id'],workspace['copy_branch_id'],{
            'schema_version':'0.1.0','request_id':uid(),'base_revision':1,'expected_memory_revision':0,
            'records':[{'id':uid(),'kind':'entity','entity_type':'character','name':'人工新增'}]},author_confirmed=True)
        with self.assertRaises(RevisionConflict):self.service.step(self.p,self.study,plan['id'],{'confirmed':True})
        self.assertTrue(self.service.list(self.p,self.study)['items'][0]['blocked_reason'])
        self.f.intake.withdraw(self.p,self.f.snapshot,{'request_id':uid(),'reason':'撤回合成授权','confirmed':True})
        with self.assertRaises(LibraryError):self.service.step(self.p,self.study,plan['id'],{'confirmed':True})

    def test_changed_baseline_stops_resume_and_wrong_labels_rejected(self):
        plan,_=self.prepare();self.f.f.f.apply([{'id':uid(),'kind':'entity','entity_type':'place','name':'新地点'}])
        with self.assertRaises(LibraryError):self.service.step(self.p,self.study,plan['id'],{'confirmed':True})
        self.f.f.reviewed();self.f.f.publish()
        with self.assertRaises(RevisionConflict):self.service.step(self.p,self.study,plan['id'],{'confirmed':True})
        self.f.plan['request_id']=uid();self.f.plan['changes'][1]['affected_ids']=[uid()]
        new=self.f.freeze()
        with self.assertRaises(LibraryError):self.service.prepare(self.p,new,{**self.request,'request_id':uid(),'case_id':self.other['id']})

    def test_source_copy_required_and_http_scope(self):
        plan=self.service.prepare(self.p,self.study,self.request)
        with self.assertRaises(LibraryError):self.service.step(self.p,self.study,plan['id'],{'confirmed':True})
        with self.assertRaises(LibraryError):self.service.prepare(self.p,self.study,{**self.request,'confirmed':False})
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from engine.longform_execution_api import longform_execution_router
        app=FastAPI();app.include_router(longform_execution_router(lambda:self.lib,lambda:self.rt,None),prefix='/projects/{project_id}')
        with TestClient(app) as client:
            base='/projects/'+self.p+'/longform-execution/'+self.study+'/case-memory'
            result=client.get(base);self.assertEqual(result.status_code,200,result.text)
            self.assertEqual(len(result.json()['cases']),2)
            self.assertEqual(client.post(base,json=self.request).status_code,200)

    def test_multiple_batches_resume_and_transaction_rollback(self):
        self.f.f.f.apply([{'id':uid(),'kind':'entity','entity_type':'place','name':'远方'}])
        self.f.f.reviewed();self.f.f.publish()
        plan,workspace=self.prepare()
        first=self.service.step(self.p,self.study,plan['id'],{'confirmed':True,'max_batches':1})
        self.assertEqual(first['copied_batches'],1);self.assertFalse(first['complete'])
        real=self.service.memory.apply_delta
        def fail(*args,**kwargs):real(*args,**kwargs);raise OSError('synthetic transaction failure')
        with patch.object(self.service.memory,'apply_delta',side_effect=fail),self.assertRaises(OSError):
            self.service.step(self.p,self.study,plan['id'],{'confirmed':True})
        self.assertEqual(self.service.status(self.p,self.study,plan['id'])['copied_batches'],1)
        reopened=LongformCaseMemory(self.lib,self.rt)
        self.assertTrue(reopened.step(self.p,self.study,plan['id'],{'confirmed':True})['complete'])

    def test_case_workspace_not_reused_for_other_phases(self):
        from pathlib import Path
        from engine.longform_phase_calls import LongformPhaseCalls
        from engine.skill_registry import SkillRegistry
        plan,workspace=self.prepare()
        service=LongformPhaseCalls(self.lib,self.rt,SkillRegistry(Path(__file__).resolve().parents[1]),self.f.policy)
        options=service.options(workspace['copy_project_id'],'memory')
        self.assertEqual([(r['phase'],r['case_id']) for r in options],[('rebuild',self.case['id'])])
        self.assertEqual(service.options(workspace['copy_project_id'],'draft'),[])
