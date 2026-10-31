from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import unittest
import uuid

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from engine.library import Library, LibraryError, RevisionConflict
from engine.skill_runtime import SkillRuntime
from engine.foreshadowing import ForeshadowingStore
from engine.memory_readiness import MemoryReadiness
from engine.studio_api import studio_router
from engine.workspace_backup import create_workspace_backup, restore_workspace_backup


def uid():return uuid.uuid4().hex


class ForeshadowingTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.workspace=self.root/'workspace'
        self.lib=Library(self.workspace/'formal-library');self.runtime=SkillRuntime(self.workspace/'formal-runtime')
        self.project=self.lib.create_project('伏笔样本');self.chapter=self.lib.create_chapter(self.project,'铜符')
        self.branch=self.lib.list_projects()[0]['branch_id']
        self.text='\ufeff甲🙂藏起铜符。\r\n乙认出了铜符。'
        self.version=self.lib.add_version(self.project,self.chapter,self.text.encode())
        self.accept(self.version)
        self.store=ForeshadowingStore(self.lib,self.runtime)

    def accept(self,version):
        state=self.lib.acceptance_state(self.project,self.chapter)
        return self.lib.accept(self.project,self.chapter,version['id'],base_revision=state['base_revision'],
            expected_current_version=state['current_version'],candidate_hash=version['content_hash'],
            review={'reviewer':'author','decision':'approved','reviewed_hash':version['content_hash']},request_id=uid(),author_confirmed=True)

    def anchor(self,start=1,end=8):
        return {'chapter_id':self.chapter,'version_id':self.version['id'],'text_hash':self.version['content_hash'],
                'start':start,'end':end,'exact_quote':self.text[start:end]}

    def request(self,**changes):
        return {'request_id':uid(),'tracking_id':uid(),'parent_id':None,
                'base_revision':self.lib.acceptance_state(self.project,self.chapter)['base_revision'],
                'title':'铜符的来历','status':'open','setups':[self.anchor()],'payoffs':[],
                'first_chapter':2,'last_chapter':5,'reviewer':'作者','note':'保留设置原文。','confirmed':True,**changes}

    def test_exact_unicode_sources_no_manuscript_or_memory_mutation(self):
        before=MemoryReadiness(self.lib).state(self.project,self.branch)
        result=self.store.save(self.project,self.request(status='resolved',payoffs=[self.anchor(10,len(self.text))]))
        self.assertFalse(result['semantics_verified']);self.assertFalse(result['needs_review']);self.assertTrue(result['outside_window'])
        self.assertEqual(result['evidence'][0]['source']['exact_quote'],'甲🙂藏起铜符。')
        self.assertEqual(before,MemoryReadiness(self.lib).state(self.project,self.branch))
        self.assertEqual(self.lib.read_version(self.project,self.chapter,self.version['id']),self.text.encode())

    def test_plan_is_not_payoff_and_missing_or_duplicate_evidence_rejected(self):
        planned=self.store.save(self.project,self.request(status='planned',setups=[]))
        self.assertEqual(planned['payoff_count'],0)
        for change in ({'status':'resolved'}, {'status':'open','setups':[]},
                       {'status':'planned'}, {'setups':[self.anchor(),self.anchor()]},
                       {'first_chapter':None}, {'first_chapter':6,'last_chapter':2}):
            with self.subTest(change=change),self.assertRaises(ValidationError):self.store.save(self.project,self.request(**change))
        with self.assertRaises(LibraryError):self.store.save(self.project,self.request(confirmed=False))

    def test_wrong_quote_hash_span_and_foreign_chapter_rejected(self):
        foreign=self.lib.create_project('其他作品');chapter=self.lib.create_chapter(foreign,'其他章节')
        other=self.lib.add_version(foreign,chapter,self.text.encode())
        for changes in ({'exact_quote':'伪造'}, {'text_hash':'0'*64}, {'end':1000}, {'start':8,'end':1},
                        {'chapter_id':chapter,'version_id':other['id']}):
            with self.subTest(changes=changes),self.assertRaises(LibraryError):
                self.store.save(self.project,self.request(setups=[{**self.anchor(),**changes}]))

    def test_candidate_source_cannot_be_accepted_as_current_evidence(self):
        candidate=self.lib.add_version(self.project,self.chapter,self.text.encode())
        with self.assertRaises(RevisionConflict):self.store.save(self.project,self.request(setups=[{**self.anchor(),'version_id':candidate['id']}]))

    def test_stale_source_keeps_history_and_can_be_abandoned(self):
        req=self.request();self.store.save(self.project,req)
        changed=self.lib.add_version(self.project,self.chapter,'甲扔掉了铜符。'.encode());self.accept(changed)
        detail=self.store.detail(self.project,req['tracking_id'])
        self.assertTrue(detail['current']['needs_review'])
        self.assertTrue(self.store.list(self.project)['items'][0]['needs_review'])
        next_req=self.request(tracking_id=req['tracking_id'],parent_id=req['request_id'])
        with self.assertRaises(RevisionConflict):self.store.save(self.project,next_req)
        self.store.save(self.project,{**next_req,'status':'abandoned'})
        detail=self.store.detail(self.project,req['tracking_id'])
        self.assertEqual(detail['total'],2);self.assertEqual(detail['history'][1]['request'],req)
        self.assertEqual(detail['current']['status'],'abandoned')

    def test_retry_after_acceptance_change_and_request_collision(self):
        req=self.request();saved=self.store.save(self.project,req)
        self.accept(self.lib.add_version(self.project,self.chapter,'改后'.encode()))
        replay=self.store.save(self.project,req)
        self.assertEqual(replay['version_id'],saved['version_id']);self.assertTrue(replay['needs_review'])
        self.assertEqual(self.store.detail(self.project,req['tracking_id'])['total'],1)
        with self.assertRaises(RevisionConflict):self.store.save(self.project,{**req,'note':'被替换'})
        with self.assertRaises(RevisionConflict):self.store.save(self.project,self.request(base_revision=0))

    def test_concurrent_updates_have_one_winner(self):
        req=self.request();self.store.save(self.project,req)
        def update(note):
            try:self.store.save(self.project,self.request(tracking_id=req['tracking_id'],parent_id=req['request_id'],note=note));return True
            except RevisionConflict:return False
        with ThreadPoolExecutor(max_workers=2) as workers:self.assertEqual(sorted(workers.map(update,['甲复核','乙复核'])),[False,True])
        self.assertEqual(self.store.detail(self.project,req['tracking_id'])['total'],2)

    def test_source_corruption_is_visible_and_not_silently_confirmed(self):
        req=self.request();self.store.save(self.project,req)
        self.lib.blob_path(self.project,self.version['content_hash']).write_bytes(b'corrupt')
        item=self.store.detail(self.project,req['tracking_id'])['current']
        self.assertTrue(item['needs_review']);self.assertIn('校验失败',item['evidence'][0]['error'])
        with self.assertRaises(LibraryError):self.store.save(self.project,self.request())

    def test_foreign_record_access_denied(self):
        req=self.request();self.store.save(self.project,req);foreign=self.lib.create_project('另一作品')
        self.assertEqual(self.store.list(foreign)['total'],0)
        with self.assertRaises(LibraryError):self.store.detail(foreign,req['tracking_id'])
        with self.assertRaises(LibraryError):self.store.save(foreign,self.request(tracking_id=req['tracking_id'],base_revision=0))

    def test_oversized_source_is_rejected_before_review(self):
        version=self.lib.add_version(self.project,self.chapter,('甲'*200001).encode());self.accept(version)
        anchor={**self.anchor(),'version_id':version['id'],'text_hash':version['content_hash'],'start':0,'end':1,'exact_quote':'甲'}
        with self.assertRaisesRegex(LibraryError,'上限'):self.store.save(self.project,self.request(setups=[anchor]))

    def test_list_and_history_pagination_preserve_versions(self):
        for i in range(51):self.store.save(self.project,self.request(status='planned',setups=[],title=f'待写 {i}'))
        self.assertEqual(len(self.store.list(self.project)['items']),50)
        self.assertEqual(len(self.store.list(self.project,offset=50)['items']),1)
        self.assertEqual(self.store.list(self.project,search='待写 10')['total'],1)
        req=self.request();self.store.save(self.project,req)
        for i in range(21):
            req=self.request(tracking_id=req['tracking_id'],parent_id=req['request_id'],note=f'复核 {i}')
            self.store.save(self.project,req)
        detail=self.store.detail(self.project,req['tracking_id'],offset=20)
        self.assertEqual(detail['total'],22);self.assertEqual(len(detail['history']),2)
        self.assertNotIn('request',self.store.list(self.project)['items'][0])
        with self.assertRaises(LibraryError):self.store.list(self.project,offset=-1)

    def test_http_contract_and_same_runtime(self):
        app=FastAPI();app.include_router(studio_router(self.workspace,lambda:self.lib,None))
        req=self.request();base='/studio/projects/'+self.project+'/foreshadowing'
        with TestClient(app) as client:
            response=client.post(base,json=req);self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(client.get(base).json()['total'],1)
            self.assertEqual(client.get(base+'/'+req['tracking_id']).json()['current']['request'],req)
            self.assertEqual(client.post(base,json={**req,'extra':1}).status_code,422)
        self.assertEqual(self.store.list(self.project)['total'],1)

    def test_whole_workspace_backup_preserves_ledger_and_prose(self):
        req=self.request();self.store.save(self.project,req)
        create_workspace_backup(self.workspace,self.root/'backup')
        restore_workspace_backup(self.root/'backup',self.root/'restored')
        restored=ForeshadowingStore(Library(self.root/'restored'/'formal-library'),SkillRuntime(self.root/'restored'/'formal-runtime'))
        self.assertEqual(restored.detail(self.project,req['tracking_id'])['current']['request'],req)
        self.assertFalse(restored.list(self.project)['items'][0]['needs_review'])
