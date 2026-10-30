import copy
import json
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from engine.longform_evaluation import LongformEvaluation, FreezeStudy
from engine.library import LibraryError, RevisionConflict
from engine.skill_runtime import SkillRuntime
from integrations.novel_source import BookManifest, ChapterRef, ChapterText, text_hash
from tests import test_research_intake as fixtures


class LongformEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.ResearchIntakeTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.service=LongformEvaluation(self.f.lib,self.f.runtime);self.p=self.f.p;self.key=self.f.capture()
        self.anchor={'chapter_id':'a','start':2,'end':6,'exact_quote':'原始空格'}
        self.query={'id':fixtures.uid(),'snapshot_id':self.key,'category':'explicit_fact','question':'开篇写了什么？',
            'chapter_id':'c','position':2,'perspective':'作者核对','evidence':[self.anchor],'allowed_answers':['ANSWER-PRIVATE-SENTINEL'],
            'forbidden_claims':['FORBIDDEN-PRIVATE-SENTINEL'],'annotator':'标注者甲','reviewer':'核对者乙','disagreements_resolved':True}
        self.plan={'request_id':fixtures.uid(),'title':'受控长稿流程验收','evidence_kind':'controlled_fixture',
            'manuscripts':[{'snapshot_id':self.key,'authorization_note':'测试生成文本'}],
            'configuration':{'extractor_version':'fixture-v1','rules_version':'fixture-v1','model':'local-test',
                'model_configuration_hash':'1'*64,'max_calls':5,'max_input_tokens':1000,'max_seconds':60},
            'queries':[self.query,{**self.query,'id':fixtures.uid(),'category':'unknown_ambiguous','question':'没有写出的去向是什么？','evidence':[]}],
            'changes':[],'generation_query_ids':[self.query['id']],'continuous_chapter_ids':['a'],
            'continuous_snapshot_id':self.key,'confirmed':True}

    def freeze(self):return self.service.freeze(self.p,self.plan)['id']

    def outcome(self,query_id=None,**kw):return {'request_id':fixtures.uid(),'query_id':query_id or self.query['id'],'status':'completed',
        'input_hash':'2'*64,'output':'有出处的合成回答','retrieved':[self.anchor],'answer_correct':True,'uncertainty_preserved':False,
        'forbidden_leak':False,'reviewer':'结果核对者','note':'合成夹具，不是真实文学评价','calls':1,'input_tokens':100,
        'elapsed_seconds':1,'actual_cost_minor':None,'confirmed':True,**kw}

    def test_freeze_recovery_hash_and_answer_labels_never_enter_task(self):
        key=self.freeze();first=self.service.freeze(self.p,self.plan)
        self.assertEqual(self.service.freeze(self.p,self.plan),first)
        reopened=LongformEvaluation(self.f.lib,SkillRuntime(self.f.root/'formal-runtime'))
        task=reopened.task(self.p,key,self.query['id']);raw=json.dumps(task)
        for forbidden in ('ANSWER-PRIVATE','FORBIDDEN-PRIVATE','exact_quote','annotator','reviewer','evidence','原始空格'):
            self.assertNotIn(forbidden,raw)
        self.assertEqual(task['query']['question'],self.query['question'])
        with self.assertRaises(RevisionConflict):self.service.freeze(self.p,{**self.plan,'title':'替换'})
        with self.assertRaises(LibraryError):self.service.labels(self.f.other,key)

    def test_real_manuscript_thresholds_are_not_weakened_by_fixture(self):
        _,checked=self.service.prepare(self.p,self.plan)
        self.assertFalse(checked['data_requirements_met']);self.assertGreaterEqual(len(checked['missing']),8)
        with self.assertRaises(LibraryError):self.service.freeze(self.p,{**self.plan,'evidence_kind':'authorized_manuscript'})
        report=self.service.report(self.p,self.freeze())
        self.assertEqual(report['status_counts'],{'not_run':2});self.assertFalse(report['release_ready'])

    def test_reserved_book_and_identical_chapters_cannot_be_reused_for_research(self):
        self.freeze()
        with self.assertRaises(LibraryError):self.f.service.require_analysis(self.p,self.key)
        self.f.service.require_analysis(self.p,self.key,purpose='longform_evaluation')
        with self.f.f.database() as db:db.execute("UPDATE books SET remote_id='renamed' WHERE id='local-book'")
        renamed=self.f.capture()
        with self.assertRaises(LibraryError):self.f.service.require_analysis(self.p,renamed)
        self.assertIn('raw',self.f.service.export(self.p,self.key))

    def test_source_quote_position_scope_and_review_are_validated(self):
        for change in ({'position':999},{'evidence':[{**self.anchor,'exact_quote':'伪造'}]},{'snapshot_id':'f'*64}):
            plan=copy.deepcopy(self.plan);plan['queries'][0].update(change)
            with self.assertRaises(LibraryError):self.service.prepare(self.p,plan)
        plan=copy.deepcopy(self.plan);plan['queries'][0]['reviewer']=plan['queries'][0]['annotator']
        with self.assertRaises(ValueError):FreezeStudy.model_validate(plan)
        plan=copy.deepcopy(self.plan);plan['continuous_chapter_ids']=['a','c']
        with self.assertRaises(LibraryError):self.service.prepare(self.p,plan)
        plan=copy.deepcopy(self.plan);plan['queries'][0]['evidence']=[{'chapter_id':'a','start':0,'end':999,
            'exact_quote':self.f.service.chapter(self.p,self.key,'a')['text']}]
        with self.assertRaises(LibraryError):self.service.prepare(self.p,plan)

    def test_failed_unknown_missing_and_costs_remain_in_denominators(self):
        key=self.freeze();request=self.outcome()
        self.service.outcome(self.p,key,request);self.service.outcome(self.p,key,request)
        report=self.service.report(self.p,key)
        self.assertEqual(report['totals']['evidence_recall'],1);self.assertEqual(report['totals']['unknown_preserved'],0)
        self.assertEqual(report['status_counts'],{'completed':1,'not_run':1})
        failed=self.outcome(self.plan['queries'][1]['id'],status='unknown',input_hash=None,output='',retrieved=[],answer_correct=False,input_tokens=None,calls=5)
        self.service.outcome(self.p,key,failed);report=self.service.report(self.p,key)
        self.assertEqual(report['totals']['completed'],1);self.assertEqual(report['costs']['unknown_input_attempts'],1)
        self.assertEqual(report['costs']['unknown_cost_attempts'],2);self.assertTrue(report['budget_exceeded'])
        with self.assertRaises(RevisionConflict):self.service.outcome(self.p,key,self.outcome())

    def test_incomplete_evidence_is_not_counted_as_correct_even_if_claimed(self):
        key=self.freeze();self.service.outcome(self.p,key,self.outcome(retrieved=[{**self.anchor,'end':4,'exact_quote':'原始'}]))
        report=self.service.report(self.p,key)
        self.assertEqual(report['totals']['evidence_recall'],0);self.assertEqual(report['totals']['answer_correct'],0)

    def test_freeze_failure_rolls_back_reservations_and_revocation_blocks_task(self):
        real=self.f.runtime._event
        def fail(db,kind,entity,detail):
            if kind=='longform_study':raise OSError('simulated storage failure')
            real(db,kind,entity,detail)
        with patch.object(self.f.runtime,'_event',side_effect=fail):
            with self.assertRaises(OSError):self.freeze()
        self.f.service.require_analysis(self.p,self.key)
        key=self.freeze()
        self.f.service.withdraw(self.p,self.key,{'request_id':fixtures.uid(),'reason':'暂停研究','confirmed':True})
        with self.assertRaises(LibraryError):self.service.task(self.p,key,self.query['id'])
        self.service.outcome(self.p,key,self.outcome(status='cancelled',answer_correct=False,output='',input_hash=None,retrieved=[]))
        self.assertEqual(self.service.report(self.p,key)['status_counts']['cancelled'],1)

    def test_full_sized_synthetic_plan_exercises_counts_distance_and_categories_without_real_claim(self):
        corpora={};plan=copy.deepcopy(self.plan);plan['manuscripts']=[];plan['queries']=[];plan['changes']=[]
        for n,char in enumerate(('甲','乙')):
            key=str(n+1)*64;text=char*84000
            chapters=tuple(ChapterRef(str(i),i,str(i),text_hash(text)) for i in range(1,13))
            manifest=BookManifest('synthetic','test',str(n),key,'合成长稿'+str(n),'test','local:test',datetime.now(timezone.utc),
                'unknown',False,12,True,False,chapters)
            texts={c.chapter_id:ChapterText('synthetic','test',str(n),key,c.chapter_id,text) for c in chapters}
            corpora[key]=(manifest,texts);plan['manuscripts'].append({'snapshot_id':key,'authorization_note':'合成容量夹具'})
            for i in range(120):
                category=('explicit_fact','event_relation','story_time','character_knowledge','alias_identity','unknown_ambiguous')[i%6]
                plan['queries'].append({**self.query,'id':fixtures.uid(),'snapshot_id':key,'category':category,'question':f'合成问题{n}-{i}',
                    'chapter_id':'12','position':100,'evidence':[] if category=='unknown_ambiguous' else [{'chapter_id':'1','start':0,'end':1,'exact_quote':char}]})
            for i in range(20):
                plan['changes'].append({'id':fixtures.uid(),'snapshot_id':key,'category':('transfer','ability','identity','time','relationship')[i%5],
                    'source':{'chapter_id':'1','start':i,'end':i+1,'exact_quote':char},'replacement':'修订','affected_ids':[fixtures.uid()],
                    'unaffected_ids':[fixtures.uid()],'annotator':'合成标注角色','reviewer':'合成核对角色'})
        plan['generation_query_ids']=[q['id'] for q in plan['queries'][:20]]
        plan['continuous_snapshot_id']='1'*64;plan['continuous_chapter_ids']=[str(i) for i in range(1,11)]
        with patch.object(self.service.intake,'require_analysis',side_effect=lambda _p,key,**_kw:corpora[key]):
            req,checked=self.service.prepare(self.p,plan)
        self.assertTrue(checked['data_requirements_met']);self.assertEqual(req.evidence_kind,'controlled_fixture')
        self.assertEqual(sum(s['long_distance'] for s in checked['query_statistics'].values()),200)
        self.assertEqual(checked['sources']['1'*64]['nonspace_characters'],1008000)

    def test_http_preview_freeze_task_and_result_routes(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from engine.studio_api import studio_router
        app=FastAPI();app.include_router(studio_router(self.f.root,lambda:self.f.lib,None))
        base=f'/studio/projects/{self.p}/longform-evaluations'
        with TestClient(app) as client:
            self.assertFalse(client.post(base+'/preview',json=self.plan).json()['data_requirements_met'])
            response=client.post(base,json=self.plan);self.assertEqual(response.status_code,200);key=response.json()['id']
            self.assertEqual(client.get(base).json()[0]['id'],key)
            self.assertNotIn('allowed_answers',json.dumps(client.get(base+'/'+key+'/tasks/'+self.query['id']).json()))
            self.assertEqual(client.post(base+'/'+key+'/outcomes',json=self.outcome()).status_code,200)
            self.assertEqual(client.get(base+'/'+key).json()['totals']['completed'],1)
