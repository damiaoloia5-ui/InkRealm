import copy
import json
from pathlib import Path
import unittest
import uuid
from unittest.mock import patch

from engine.library import Library, LibraryError, RevisionConflict
from engine.skill_runtime import SkillRuntime
from engine.research_intake import ResearchIntake, restored
from tests import test_opennovel_bridge as fixtures


def uid():return uuid.uuid4().hex


class ResearchIntakeTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.OpenNovelBridgeTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.root=Path(self.f.temp.name);self.lib=Library(self.root/'formal-library')
        self.p=self.lib.create_project('资料接入测试');self.other=self.lib.create_project('隔离作品')
        self.runtime=SkillRuntime(self.root/'formal-runtime');self.service=ResearchIntake(self.lib,self.runtime)

    def request(self,**kw):return {'request_id':uid(),'database':str(self.f.path),'local_book_id':'local-book',
        'analysis_allowed':True,'remote_processing_allowed':False,'confirmed':True,**kw}

    def capture(self,**kw):return self.service.capture(self.p,self.request(**kw))['id']

    def test_restart_exact_original_preview_and_export_without_upstream(self):
        key=self.capture();self.f.path.unlink()
        reopened=ResearchIntake(self.lib,SkillRuntime(self.root/'formal-runtime'))
        report=reopened.read(self.p,key);self.assertEqual(report['saved_chapters'],2);self.assertEqual(report['missing_chapters'],1)
        self.assertEqual(report['coverage'],'partial');self.assertFalse(report['catalog_complete'])
        page=reopened.chapter(self.p,key,'a',2,4)
        self.assertEqual(page['text'],'原始空格');self.assertEqual(page['end'],6)
        saved=reopened.export(self.p,key);self.assertEqual(json.loads(saved['raw']['chapters'][0]['paragraphs'])[0],'  原始空格🙂')
        manifest,texts=reopened.require_analysis(self.p,key)
        self.assertEqual(manifest.snapshot_id,report['snapshot_id']);self.assertEqual(texts['a'].text[6],'🙂')

    def test_lost_receipt_retry_never_rereads_changed_or_missing_source(self):
        req=self.request();first=self.service.capture(self.p,req);self.f.path.unlink()
        self.assertEqual(self.service.capture(self.p,req),first)
        with self.assertRaises(RevisionConflict):self.service.capture(self.other,req)
        with self.assertRaises(RevisionConflict):self.service.capture(self.p,{**req,'analysis_allowed':False})

    def test_dedup_changed_source_new_snapshot_and_independent_project(self):
        first=self.capture();same=self.service.capture(self.p,self.request())
        self.assertEqual(first,same['id']);self.assertTrue(same['reused'])
        with self.f.database() as db:db.execute('UPDATE chapters SET paragraphs=? WHERE chapter_id=?',('["新正文"]','a'))
        new=self.capture();self.assertNotEqual(first,new)
        self.assertEqual(self.service.chapter(self.p,first,'a')['text'][:2],'  ')
        self.assertEqual(self.service.chapter(self.p,new,'a')['text'],'新正文')
        other=self.service.capture(self.other,self.request())['id'];self.assertNotEqual(new,other)
        with self.assertRaises(LibraryError):self.service.export(self.other,new)
        self.assertEqual(self.service.list(self.p,0,1)['total'],2)
        self.assertEqual(len(self.service.list(self.p,1,1)['items']),1)

    def test_analysis_permissions_withdrawal_and_same_snapshot_cannot_reenable(self):
        archived=self.capture(analysis_allowed=False)
        with self.assertRaises(LibraryError):self.service.require_analysis(self.p,archived)
        key=self.capture()
        with self.assertRaises(LibraryError):self.service.require_analysis(self.p,key,remote=True)
        remote=self.capture(remote_processing_allowed=True);self.service.require_analysis(self.p,remote,remote=True)
        request={'request_id':uid(),'reason':'停止后续处理','confirmed':True}
        self.assertTrue(self.service.withdraw(self.p,key,request)['withdrawn'])
        self.assertTrue(self.service.withdraw(self.p,key,request)['withdrawn'])
        with self.assertRaises(LibraryError):self.service.require_analysis(self.p,key)
        self.assertEqual(self.capture(),key)
        self.assertTrue(self.service.read(self.p,key)['withdrawn'])
        self.assertIn('raw',self.service.export(self.p,key))

    def test_invalid_inputs_and_corrupted_snapshots_fail_without_formal_changes(self):
        before=self.lib.list_projects();key=self.capture()
        for request in (self.request(confirmed=False),self.request(analysis_allowed=False,remote_processing_allowed=True)):
            with self.assertRaises(LibraryError):self.service.capture(self.p,request)
        for start,limit in ((-1,20),(0,20001),(999,20)):
            with self.assertRaises(LibraryError):self.service.chapter(self.p,key,'a',start,limit)
        bad=copy.deepcopy(self.service.export(self.p,key));bad['raw']['chapters'][0]['paragraphs']='["篡改"]'
        with self.assertRaises(LibraryError):restored(bad)
        self.assertEqual(before,self.lib.list_projects())

    def test_save_failure_rolls_back_snapshot_and_retry_recovers(self):
        real=self.runtime._event
        def fail(db,kind,entity,detail):
            if kind=='research_capture':raise OSError('simulated write failure')
            real(db,kind,entity,detail)
        req=self.request()
        with patch.object(self.runtime,'_event',side_effect=fail):
            with self.assertRaises(OSError):self.service.capture(self.p,req)
        self.assertEqual(self.service.list(self.p)['total'],0)
        self.service.capture(self.p,req);self.assertEqual(self.service.list(self.p)['total'],1)

    def test_http_routes_and_exact_download(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from engine.studio_api import studio_router
        app=FastAPI();app.include_router(studio_router(self.root,lambda:self.lib,None))
        base=f'/studio/projects/{self.p}/research'
        with TestClient(app) as client:
            self.assertEqual(client.post(base+'/opennovel/books',json={'database':str(self.f.path)}).json()[0]['saved'],2)
            response=client.post(base+'/opennovel/capture',json=self.request());self.assertEqual(response.status_code,200)
            key=response.json()['id'];path=base+'/snapshots/'+key
            self.assertEqual(client.get(base+'/snapshots').json()['total'],1)
            self.assertEqual(client.get(path).json()['saved_chapters'],2)
            self.assertEqual(client.get(path+'/chapter',params={'chapter_id':'a'}).json()['text'][:2],'  ')
            self.assertEqual(client.get(path+'/export').json(),self.service.export(self.p,key))
            response=client.post(path+'/withdraw',json={'request_id':uid(),'reason':'测试撤回','confirmed':True})
            self.assertTrue(response.json()['withdrawn'])
