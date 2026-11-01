import unittest
from engine.workshop_reconcile import WorkshopReconcile
from engine.library import LibraryError
from tests.test_story_workshop import WorkshopTests
from tests.test_scene_runner import uid


class ActualTests(unittest.TestCase):
    def setUp(self):
        f=WorkshopTests();f.setUp();self.addCleanup(f.doCleanups);self.f=f
        v=f.candidate();preview=f.service.adoption_preview(f.project,v['id'],'quiet-visit')
        f.service.adopt(f.project,v['id'],{'request_id':uid(),'unit_id':'quiet-visit','preview_hash':preview['preview_hash'],'review_note':'采用方案','confirmed':True})
        self.chapter=f.lib.create_chapter(f.project,'归还');self.text='🌊他归还了旧书。对方愿意听他解释。'
        self.version=f.lib.add_version(f.project,self.chapter,self.text.encode());self.accept(self.version)
        self.service=WorkshopReconcile(f.lib,f.runtime)

    def accept(self,version):
        f=self.f;state=f.lib.acceptance_state(f.project,self.chapter)
        f.lib.accept(f.project,self.chapter,version['id'],base_revision=state['base_revision'],expected_current_version=state['current_version'],candidate_hash=version['content_hash'],request_id=uid(),author_confirmed=True,review={'reviewer':'author','decision':'approved','reviewed_hash':version['content_hash']})

    def request(self):
        basis=self.service.basis(self.f.project,'quiet-visit');quote='对方愿意听他解释。';start=self.text.index(quote)
        return {'request_id':uid(),'plan_version_id':basis['plan']['version_id'],'plan_revision':basis['plan']['revision'],'unit_id':'quiet-visit','reviewed_chapter_ids':[self.chapter],
            'entries':[{'change_id':'trust','status':'occurred','note':'目前仅愿意听完，尚不代表完全信任。','evidence':[{'chapter_id':self.chapter,'version_id':self.version['id'],'text_hash':self.version['content_hash'],'start':start,'end':start+len(quote),'exact_quote':quote}]}],'confirmed':True}

    def test_partial_prose_review_does_not_settle_and_stales_after_edit(self):
        request=self.request();saved=self.service.save(self.f.project,request)
        self.assertEqual(saved,self.service.save(self.f.project,request));self.assertTrue(self.service.history(self.f.project,'quiet-visit')['items'][0]['current'])
        with self.f.lib.connection() as db:self.assertEqual(db.execute('SELECT count(*) FROM memory_records').fetchone()[0],0)
        new=self.f.lib.add_version(self.f.project,self.chapter,'他拒绝见面。'.encode());self.accept(new)
        self.assertFalse(self.service.history(self.f.project,'quiet-visit')['items'][0]['current'])

    def test_wrong_evidence_and_missing_changes_rejected(self):
        request=self.request();request['entries'][0]['evidence'][0]['exact_quote']='不存在的引文'
        with self.assertRaises(LibraryError):self.service.save(self.f.project,request)
        request=self.request();request['entries'][0]['evidence']=[]
        with self.assertRaises(LibraryError):self.service.save(self.f.project,request)
        request=self.request();request['entries']=[]
        with self.assertRaises(LibraryError):self.service.save(self.f.project,request)

    def test_archived_review_readable_after_plan_withdrawal(self):
        from engine.workshop_planning import WorkshopPlanning
        f=self.f;saved=self.service.save(f.project,self.request());basis=self.service.basis(f.project,'quiet-visit')
        planner=WorkshopPlanning(f.lib,f.registry,f.runtime)
        request={'unit_id':'quiet-visit','operation':'withdraw','chapter_ids':basis['binding']['chapter_ids']}
        preview=planner.mapping_preview(f.project,request)
        planner.apply_mapping(f.project,request|{'request_id':uid(),'preview_hash':preview['preview_hash'],'confirmed':True})
        archive=self.service.archive(f.project,'quiet-visit')
        self.assertEqual(archive['items'][0]['id'],saved['id']);self.assertFalse(archive['items'][0]['current'])
        self.assertEqual(f.lib.acceptance_state(f.project,self.chapter)['current_version'],self.version['id'])
