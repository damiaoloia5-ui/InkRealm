import unittest
import tempfile
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from engine.library import Library, LibraryError, RevisionConflict
from engine.longform_workspaces import LongformWorkspaces
from engine.skill_runtime import SkillRuntime
from tests.test_research_intake import uid


class LongformWorkspaceTests(unittest.TestCase):
    def setUp(self):
        from tests.test_longform_evaluation import LongformEvaluationTests
        self.f=LongformEvaluationTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.study=self.f.freeze();self.p=self.f.p;self.lib=self.f.f.lib;self.runtime=self.f.f.runtime
        self.service=LongformWorkspaces(self.lib,self.runtime)
        self.request={'request_id':uid(),'snapshot_id':self.f.key,'confirmed':True}
    def create(self):return self.service.create(self.p,self.study,self.request)

    def test_exact_original_copy_resume_and_no_source_manuscript_changes(self):
        original=self.lib.list_projects();raw=self.f.f.service.export(self.p,self.f.key)
        plan=self.create();self.assertEqual(plan,self.create())
        self.assertEqual(plan,self.service.create(self.p,self.study,{**self.request,'request_id':uid()}))
        first=self.service.step(self.p,self.study,plan['id'],{'confirmed':True,'max_chapters':1})
        self.assertEqual(first['copied'],1);self.assertFalse(first['complete'])
        reopened=LongformWorkspaces(Library(self.f.f.root/'formal-library'),SkillRuntime(self.f.f.root/'formal-runtime'))
        final=reopened.step(self.p,self.study,plan['id'],{'confirmed':True,'max_chapters':1})
        self.assertTrue(final['complete']);self.assertEqual(final['copied'],2)
        self.assertEqual(reopened.step(self.p,self.study,plan['id'],{'confirmed':True}),final)
        for chapter in plan['chapters']:
            source=self.f.f.service.chapter(self.p,self.f.key,chapter['source_id'])['text']
            self.assertEqual(self.lib.read_version(plan['copy_project_id'],chapter['chapter_id'],chapter['version_id']),source.encode())
        self.assertEqual(self.f.f.service.export(self.p,self.f.key),raw)
        current={p['id']:p for p in self.lib.list_projects()}
        self.assertTrue(all(current[p['id']]==p for p in original))
        self.assertEqual(self.lib.list_chapters(self.p),[])

    def test_confirmation_scope_and_revocation_block_copy(self):
        with self.assertRaises(LibraryError):self.service.create(self.p,self.study,{**self.request,'confirmed':False})
        with self.assertRaises(LibraryError):self.service.create(self.p,self.study,{**self.request,'snapshot_id':'f'*64})
        plan=self.create()
        with self.assertRaises(LibraryError):self.service.step(self.p,self.study,plan['id'],{'confirmed':False})
        with self.assertRaises(LibraryError):self.service.status(self.f.f.other,self.study,plan['id'])
        self.f.f.service.withdraw(self.p,self.f.key,{'request_id':uid(),'reason':'撤回','confirmed':True})
        with self.assertRaises(LibraryError):self.service.step(self.p,self.study,plan['id'],{'confirmed':True})
        self.assertEqual(self.service.status(self.p,self.study,plan['id'])['copied'],0)

    def test_failed_copy_transaction_rolls_back_and_can_resume(self):
        plan=self.create();real=self.lib._change_head;count=0
        def fail(*args,**kwargs):
            nonlocal count
            count+=1
            if count==2:raise OSError('synthetic disk failure')
            return real(*args,**kwargs)
        with patch.object(self.lib,'_change_head',side_effect=fail),self.assertRaises(OSError):
            self.service.step(self.p,self.study,plan['id'],{'confirmed':True})
        self.assertEqual(self.service.status(self.p,self.study,plan['id'])['copied'],0)
        self.assertTrue(self.service.step(self.p,self.study,plan['id'],{'confirmed':True})['complete'])

    def test_lost_progress_receipt_does_not_duplicate_accepted_versions(self):
        plan=self.create();real=self.runtime._event
        def fail(db,kind,entity,detail):
            if kind=='longform_workspace_progress':raise OSError('synthetic receipt loss')
            return real(db,kind,entity,detail)
        with patch.object(self.runtime,'_event',side_effect=fail),self.assertRaises(OSError):
            self.service.step(self.p,self.study,plan['id'],{'confirmed':True})
        self.assertTrue(self.service.step(self.p,self.study,plan['id'],{'confirmed':True})['complete'])
        with self.lib.connection() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM acceptance_events WHERE project_id=?',(plan['copy_project_id'],)).fetchone()[0],2)

    def test_concurrent_steps_and_user_changes_never_overwrite(self):
        plan=self.create()
        with ThreadPoolExecutor(max_workers=2) as pool:
            result=list(pool.map(lambda _:self.service.step(self.p,self.study,plan['id'],{'confirmed':True,'max_chapters':1}),range(2)))
        self.assertEqual(max(v['copied'] for v in result),2)
        self.lib.create_chapter(plan['copy_project_id'],'作者新增')
        with self.assertRaises(RevisionConflict):self.service.step(self.p,self.study,plan['id'],{'confirmed':True})
        self.assertEqual(self.lib.list_chapters(plan['copy_project_id'])[-1]['title'],'作者新增')
        listing=self.service.list(self.p,self.study)
        self.assertIsNone(listing['workspaces'][0]['copied']);self.assertTrue(listing['workspaces'][0]['blocked_reason'])

    def test_workspace_and_resumption_survive_full_backup(self):
        from engine.workspace_backup import create_workspace_backup, restore_workspace_backup
        plan=self.create();self.service.step(self.p,self.study,plan['id'],{'confirmed':True,'max_chapters':1})
        with tempfile.TemporaryDirectory() as external:
            backup=Path(external)/'backup';restored=Path(external)/'restored'
            create_workspace_backup(self.f.f.root,backup);restore_workspace_backup(backup,restored)
            resumed=LongformWorkspaces(Library(restored/'formal-library'),SkillRuntime(restored/'formal-runtime'))
            self.assertTrue(resumed.step(self.p,self.study,plan['id'],{'confirmed':True})['complete'])
