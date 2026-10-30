import copy
import unittest

from engine.library import LibraryError
from engine.longform_batch import LongformBatch
from engine.longform_refinement import LongformRefinement
from tests import test_refinement_workflow as fixtures


class LongformModelTests(unittest.TestCase):
    prepare=fixtures.RefinementTests.prepare
    execute=fixtures.RefinementTests.execute
    revision=fixtures.RefinementTests.revision
    meaning=fixtures.RefinementTests.meaning

    def setUp(self):
        fixtures.RefinementTests.setUp(self)
        del self.request
        self.batches=LongformBatch(self.lib)
        result=self.batches.create(self.project,{'request_id':fixtures.uid(),'title':'模型分块',
            'sources':[{'document_id':self.article['id'],'version_id':self.article['version_id'],
                'source_hash':self.article['text_hash'],'protected':[]}],
            'chunk_characters':256,'text_type':'essay','mode':'style_preserving','goals':['保留原意'],'confirmed':True})
        self.batch=result['id'];self.job=self.batches.get(self.project,self.batch)['blocks'][0]['id']
        self.service=LongformRefinement(self.lib,self.registry,self.runtime,self.batch)

    def request(self,revision,meaning,patches=None):
        return {'request_id':fixtures.uid(),'expected_revision':0,'confirmed':True,'block_id':self.job,
            'revision_call_id':revision,'meaning_call_id':meaning,'selected_patches':patches or [0],'note':'已选定当前补丁'}

    def review(self,resolutions=None):
        block=self.batches.block(self.project,self.batch,self.job)
        return self.batches.review(self.project,self.batch,{'request_id':fixtures.uid(),'expected_revision':block['revision'],
            'confirmed':True,'block_id':self.job,'reviewed_hash':block['content_hash'],'context_hash':block['context_hash'],
            'meaning_checked':True,'seams_checked':True,'constraints_checked':True,'note':'作者回读','resolutions':resolutions or {}})

    def accept(self,guard=True):
        state=self.batches.get(self.project,self.batch)
        return self.batches.accept(self.project,self.batch,{'request_id':fixtures.uid(),'expected_revision':state['revision'],
            'confirmed':True,'assembly_hash':state['assembly_hash'],'overall_checked':True,'note':'整体回读'},
            model_guard=self.service.acceptance_guard if guard else None)

    def test_model_chain_apply_idempotency_and_explicit_review_acceptance(self):
        revision=self.revision();meaning=self.meaning(revision,[0]);req=self.request(revision,meaning)
        applied=self.service.apply(self.project,self.batch,req)
        self.assertEqual(applied,self.service.apply(self.project,self.batch,req))
        block=self.batches.block(self.project,self.batch,self.job)
        self.assertTrue(block['text'].startswith('那个人'));self.assertEqual(len(block['model_traces']),1)
        self.assertIsNone(block['review'])
        with self.assertRaises(LibraryError):self.accept()
        self.review()
        with self.assertRaises(LibraryError):self.accept(False)
        self.accept();self.assertEqual(self.docs.read_article(self.project,self.article['id'],original=True),self.text.encode())
        self.assertTrue(self.lib.audit()['healthy'])
        self.assertEqual(applied,self.service.apply(self.project,self.batch,req))

    def test_wrong_meaning_selection_and_cross_batch_rejected(self):
        revision=self.revision();meaning=self.meaning(revision,[1]);req=self.request(revision,meaning)
        with self.assertRaises(LibraryError):self.service.apply(self.project,self.batch,req)
        with self.assertRaises(LibraryError):self.service.apply(self.project,fixtures.uid(),req)
        self.assertEqual(self.batches.get(self.project,self.batch)['revision'],0)

    def test_branch_change_invalidates_model_results(self):
        revision=self.revision();meaning=self.meaning(revision,[0]);req=self.request(revision,meaning)
        self.review()
        with self.assertRaises(LibraryError):self.service.apply(self.project,self.batch,req)

    def test_stopped_authorization_after_apply_prevents_formal_acceptance(self):
        revision=self.revision();meaning=self.meaning(revision,[0])
        self.service.apply(self.project,self.batch,self.request(revision,meaning));self.review()
        self.runtime.stop_experiment(self.profile)
        with self.assertRaises(LibraryError):self.accept()
        self.assertIsNone(self.batches.get(self.project,self.batch)['acceptance'])

    def test_unresolved_issues_require_exact_author_resolutions(self):
        original_execute=self.execute
        def execute(scope,output):
            output=copy.deepcopy(output)
            if 'revision_candidate' in output:output['revision_candidate']['unresolved_issues']=['条件尚需作者核对']
            return original_execute(scope,output)
        self.execute=execute
        revision=self.revision();meaning=self.meaning(revision,[0])
        self.service.apply(self.project,self.batch,self.request(revision,meaning))
        with self.assertRaises(LibraryError):self.review()
        block=self.batches.block(self.project,self.batch,self.job)
        self.review({w['code']:'已对照原文保留条件' for w in block['warnings']});self.accept()

    def test_lexical_change_cues_need_author_disposition_even_when_model_lists_no_risk(self):
        original_execute=self.execute
        def execute(scope,output):
            output=copy.deepcopy(output)
            if 'revision_candidate' in output:output['revision_candidate']['patches'][0]['replacement']='10'
            return original_execute(scope,output)
        self.execute=execute
        revision=self.revision();meaning=self.meaning(revision,[0])
        self.service.apply(self.project,self.batch,self.request(revision,meaning))
        block=self.batches.block(self.project,self.batch,self.job)
        self.assertTrue(any(w['code'].endswith(':signal:number_or_unit') for w in block['warnings']))
        with self.assertRaises(LibraryError):self.review()
        self.review({w['code']:'已修正并核对数字含义' for w in block['warnings']})

    def test_article_rejects_novel_context_and_empty_block_skips_model(self):
        block=self.batches.block(self.project,self.batch,self.job)
        self.batches.edit(self.project,self.batch,{'request_id':fixtures.uid(),'expected_revision':0,'confirmed':True,
            'block_id':self.job,'source_hash':block['content_hash'],'note':'作者删除本块',
            'patches':[{'start':0,'end':len(self.text),'exact_quote':self.text,'replacement':''}]})
        with self.assertRaises(LibraryError):self.prepare()
        self.review()

    def test_readonly_context_is_not_revision_target_and_is_bounded(self):
        text=self.text*500
        article=self.docs.import_article(self.project,document_id=fixtures.uid(),title='长文',data=text.encode(),filename='long.txt')
        result=self.batches.create(self.project,{'request_id':fixtures.uid(),'title':'有前后文',
            'sources':[{'document_id':article['id'],'version_id':article['version_id'],'source_hash':article['text_hash'],'protected':[]}],
            'chunk_characters':256,'text_type':'essay','mode':'style_preserving','goals':['保留原意'],'confirmed':True})
        self.batch=result['id'];blocks=self.batches.get(self.project,self.batch)['blocks'];self.job=blocks[0]['id'];self.review()
        self.job=blocks[1]['id'];self.service=LongformRefinement(self.lib,self.registry,self.runtime,self.batch)
        self.text=self.batches.block(self.project,self.batch,self.job)['text']
        scope=self.prepare();sources=scope.record['inputs']['evidence_sources']
        self.assertEqual(len(sources),3)
        self.assertTrue(all(len(s['text'])<=4000 for s in sources))
        revision=self.revision();meaning=self.meaning(revision,[0]);req=self.request(revision,meaning);req['expected_revision']=1
        self.service.apply(self.project,self.batch,req)
        exported=self.batches.export(self.project,self.batch)['documents'][0]['text']
        self.assertEqual(exported[:blocks[1]['start']],text[:blocks[1]['start']])
        self.assertEqual(exported[-500:],text[-500:])

    def test_novel_requires_current_memory_scope_and_exact_chapter_position(self):
        from tests.test_context_builder import ContextTests
        from engine.memory_readiness import MemoryReadiness
        from engine.rebuild_review import RebuildReview
        from engine.memory_replay import MemoryReplay
        from engine.memory_release import MemoryRelease
        f=ContextTests();f.setUp();self.addCleanup(f.doCleanups)
        batches=LongformBatch(f.lib);source=batches.source_options(f.project)[0]
        batch=batches.create(f.project,{'request_id':fixtures.uid(),'title':'小说块',
            'sources':[{k:source[k] for k in ('document_id','version_id','source_hash')}],
            'chunk_characters':256,'text_type':'novel','mode':'style_preserving','goals':['核对人物所知'],'confirmed':True})['id']
        block=batches.get(f.project,batch)['blocks'][0]['id']
        service=LongformRefinement(f.lib,self.registry,self.runtime,batch)
        with self.assertRaises(LibraryError):service.basis(f.project,block)
        request=f.character();service=LongformRefinement(f.lib,self.registry,self.runtime,batch,request)
        with self.assertRaises(LibraryError):service.basis(f.project,block)
        epoch=MemoryReadiness(f.lib).state(f.project,f.branch)['epoch']
        review=RebuildReview(f.lib);scope=review.prepare(f.project,f.branch,epoch=epoch,chapter_id=f.chapter,start=0,end=len(f.text))['scope']
        review.submit(f.project,f.branch,{'request_id':fixtures.uid(),'scope':scope,'supersedes':None,
            'memory_review':'no_relevant_memory','continuity_review':'checked','note':'合成作者回读','unresolved':[],'resolution_note':None},author_confirmed=True)
        replay=MemoryReplay(f.lib).run(f.project,f.branch,epoch=epoch)
        MemoryRelease(f.lib).publish(f.project,f.branch,{'request_id':fixtures.uid(),'epoch':epoch,'replay_hash':replay['replay_hash'],'author_note':'合成发布'},author_confirmed=True)
        request=f.character();service=LongformRefinement(f.lib,self.registry,self.runtime,batch,request)
        basis=service.basis(f.project,block)
        self.assertEqual(basis['claim_map'],[basis['context_pack']['model_payload']])
        self.assertNotIn('source_manifest',basis['claim_map'][0])
        request['query']['narrative']['chapter']=2
        with self.assertRaises(LibraryError):LongformRefinement(f.lib,self.registry,self.runtime,batch,request).basis(f.project,block)

    def test_http_prepare_result_recovery_and_apply_retry(self):
        import shutil
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from engine.studio_api import studio_router
        runtime_root=self.root/'formal-runtime';shutil.copytree(self.runtime.directory,runtime_root)
        self.runtime=fixtures.SkillRuntime(runtime_root)
        self.service=LongformRefinement(self.lib,self.registry,self.runtime,self.batch)
        revision=self.revision();meaning=self.meaning(revision,[0])
        app=FastAPI();app.include_router(studio_router(self.root,lambda:self.lib,self.policy))
        with TestClient(app) as client:
            base='/studio/projects/'+self.project
            prepared=client.post(base+'/runs/prepare',json={'stage':'batch_meaning_review','batch_id':self.batch,'block_id':self.job,
                'model':'fixture-model','budget':fixtures.BUDGET,'parent_call_id':revision,'selected_patches':[0]})
            self.assertEqual(prepared.status_code,200,prepared.text);self.assertFalse(prepared.json()['dispatched'])
            restored=client.get(base+'/runs/'+meaning);self.assertTrue(restored.json()['workflow_current'])
            req=self.request(revision,meaning);path=base+'/longform-batches/'+self.batch+'/model-candidate'
            result=client.post(path,json=req);self.assertEqual(result.status_code,200,result.text)
            self.assertEqual(result.json(),client.post(path,json=req).json())
            self.assertFalse(client.get(base+'/runs/'+meaning).json()['workflow_current'])
