import asyncio
import copy
import sqlite3
import subprocess
import sys
import json
import unittest
from unittest.mock import patch

from engine.library import Library, LibraryError, RevisionConflict, SchemaError
from engine.library_backup import create_backup, verify_backup, restore_backup
from engine.memory_readiness import MemoryReadiness
from engine.scene_candidates import SceneCandidates
from tests import test_scene_runner as runner_fixture
from tests.test_scene_runner import uid, select_plan


class SceneCandidateTests(unittest.TestCase):
    def setUp(self):
        self.f=runner_fixture.SceneRunnerTests(); self.f.setUp(); self.addCleanup(self.f.doCleanups)
        self.lib,self.p,self.b=self.f.lib,self.f.p,self.f.b
        self.c=self.lib.create_chapter(self.p,'第一章')
        self.service=SceneCandidates(self.lib,self.f.registry,self.f.runtime)
        execution=self.f.execution()
        async def run(): return [e async for e in execution.stream()]
        asyncio.run(run()); self.call=execution.call['id']; self.version=uid()

    def save(self): return self.service.save(self.p,self.c,self.call,version_id=self.version)

    def args(self, bound=None):
        bound=bound or self.save()
        return {'base_revision':0,'expected_current_version':None,'candidate_hash':bound['content_hash'],
            'review':{'decision':'approved','reviewer':'author','reviewed_hash':bound['content_hash'],
                'continuity_checked':True,'voice_checked':True,'seams_checked':True,'note':'作者完整回读当前候选。',
                'resolutions':[{'item':'母亲此前是否见过寄信人，仍待作者确认。','note':'本章保持未知，未暗示母亲已经认出来人。'}]},
            'request_id':uid(),'author_confirmed':True}

    def test_save_is_immutable_idempotent_and_does_not_accept(self):
        bound=self.save(); self.assertEqual(bound,self.save())
        self.assertIsNone(self.lib.acceptance_state(self.p,self.c)['current_version'])
        self.assertEqual(self.lib.read_version(self.p,self.c,self.version).decode(),
                         self.f.runner.result(self.f.runtime,self.call)['proposal']['preview'])
        with self.lib.connection() as db:
            with self.assertRaises(sqlite3.IntegrityError): db.execute('DELETE FROM scene_candidates')
        with self.assertRaises(RevisionConflict): self.service.save(self.p,self.c,self.call,version_id=uid())

    def test_author_accept_binds_sources_and_invalidates_memory_in_same_transaction(self):
        args=self.args(); receipt=self.service.accept(self.p,self.c,self.version,**args)
        self.assertEqual(self.service.accept(self.p,self.c,self.version,**args),receipt)
        state=MemoryReadiness(self.lib).state(self.p,self.b)
        self.assertEqual((state['manuscript_revision'],state['epoch']),(1,1)); self.assertFalse(state['memory_ready'])
        changed=copy.deepcopy(args); changed['review']['note']='改动回执'
        with self.assertRaises(RevisionConflict): self.service.accept(self.p,self.c,self.version,**changed)

    def test_ordinary_accept_cannot_bypass_provenance_even_for_unaccepted_descendant(self):
        args=self.args()
        with self.assertRaises(LibraryError): self.lib.accept(self.p,self.c,self.version,**args)
        child=self.lib.add_version(self.p,self.c,b'author edit',parent_id=self.version)
        args.update(candidate_hash=child['content_hash']); args['review']['reviewed_hash']=child['content_hash']
        with self.assertRaises(LibraryError): self.lib.accept(self.p,self.c,child['id'],**args)
        self.service.accept(self.p,self.c,child['id'],**args)

    def test_author_can_edit_after_generated_version_is_accepted(self):
        self.service.accept(self.p,self.c,self.version,**self.args())
        child=self.lib.add_version(self.p,self.c,b'author edit',parent_id=self.version)
        receipt=self.lib.accept(self.p,self.c,child['id'],base_revision=1,expected_current_version=self.version,
            candidate_hash=child['content_hash'],review={'decision':'approved','reviewer':'author','reviewed_hash':child['content_hash']},
            request_id=uid(),author_confirmed=True)
        self.assertEqual(receipt['revision'],2)

    def test_changed_plan_rejects_acceptance_and_keeps_original_candidate(self):
        args=self.args(); data=self.lib.read_version(self.p,self.c,self.version)
        select_plan(self.lib,self.p,self.b)
        with self.assertRaises(LibraryError): self.service.accept(self.p,self.c,self.version,**args)
        self.assertEqual(self.lib.read_version(self.p,self.c,self.version),data)
        self.assertEqual(self.lib.acceptance_state(self.p,self.c)['base_revision'],0)

    def test_confirmation_unresolved_and_review_hash_cannot_be_skipped(self):
        original=self.args()
        for change in ({'author_confirmed':False},{'review':{**original['review'],'resolutions':[]}},
                       {'review':{**original['review'],'continuity_checked':1}},
                       {'review':{**original['review'],'reviewed_hash':'f'*64}}):
            with self.assertRaises(LibraryError): self.service.accept(self.p,self.c,self.version,**{**original,**change})

    def test_wrong_project_or_chapter_position_cannot_save(self):
        c=self.lib.create_chapter(self.p,'第二章')
        with self.assertRaises(LibraryError): self.service.save(self.p,c,self.call,version_id=self.version)
        p=self.lib.create_project('另一本'); c=self.lib.create_chapter(p,'第一章')
        with self.assertRaises(LibraryError): self.service.save(p,c,self.call,version_id=self.version)

    def test_backup_restore_preserves_provenance_and_original_bytes(self):
        bound=self.save(); create_backup(self.lib.directory,self.f.root/'backup')
        self.assertEqual(verify_backup(self.f.root/'backup')['scene_candidates'],1)
        restore_backup(self.f.root/'backup',self.f.root/'restored')
        restored=Library(self.f.root/'restored')
        service=SceneCandidates(restored,self.f.registry,self.f.runtime)
        self.assertEqual(service.save(self.p,self.c,self.call,version_id=self.version),bound)
        self.assertEqual(restored.read_version(self.p,self.c,self.version),self.lib.read_version(self.p,self.c,self.version))

    def test_v11_requires_explicit_upgrade_and_creates_backup(self):
        with self.lib.connection() as db:
            from tests.article_schema_fixture import restore_v16_version_table
            restore_v16_version_table(db)
            for table in ('longform_acceptances','longform_outputs','longform_events','longform_sources','longform_batches','detection_attempt_reports','detection_outcomes','detection_attempts','detection_groups'):
                db.execute('DROP TABLE ' + table)
            db.execute('DROP TABLE detection_reports')
            db.execute('DROP TABLE refinement_acceptances')
            db.execute('DROP TABLE refinement_candidates')
            db.execute('DROP TABLE scene_candidates'); db.execute('PRAGMA user_version=11')
        with self.assertRaises(SchemaError): Library(self.lib.directory)
        upgraded=Library(self.lib.directory,upgrade=True)
        self.assertEqual(verify_backup(next((self.lib.directory/'schema-backups').iterdir()))['schema_version'],11)
        with upgraded.connection() as db: self.assertEqual(db.execute('SELECT count(*) FROM scene_candidates').fetchone()[0],0)

    def test_failure_during_invalidation_rolls_back_acceptance(self):
        args=self.args()
        with patch('engine.library.invalidate',side_effect=LibraryError('fixture transaction failure')):
            with self.assertRaises(LibraryError): self.service.accept(self.p,self.c,self.version,**args)
        self.assertEqual(self.lib.acceptance_state(self.p,self.c)['events'],[])
        self.assertEqual(MemoryReadiness(self.lib).state(self.p,self.b)['epoch'],0)
        self.service.accept(self.p,self.c,self.version,**args)

    def test_cli_save_and_accept_need_separate_author_confirmation(self):
        path=self.f.root/'candidate.json'
        def run(command,data,confirm=False):
            path.write_text(json.dumps(data,ensure_ascii=False),encoding='utf-8')
            args=[sys.executable,'-m','engine.library_cli','--directory',str(self.lib.directory),command,self.p,self.c,
                  str(path),'--runtime-directory',str(self.f.root/'runtime')]
            if confirm: args.append('--confirm-author')
            result=subprocess.run(args,capture_output=True,encoding='utf-8',timeout=30)
            return result.returncode,json.loads(result.stdout)
        code,bound=run('scene-save',{'call_id':self.call,'version_id':self.version})
        self.assertEqual(code,0)
        request={k:v for k,v in self.args(bound).items() if k!='author_confirmed'}
        request['version_id']=self.version
        self.assertEqual(run('scene-accept',request)[0],1)
        self.assertEqual(run('scene-accept',request,True)[0],0)


if __name__=='__main__': unittest.main()
