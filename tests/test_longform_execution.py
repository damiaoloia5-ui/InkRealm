import asyncio
import copy
import json
import unittest
import time
from unittest.mock import patch

import httpx

from engine.library import LibraryError, RevisionConflict
from engine.longform_execution import LongformExecution
from engine.longform_evaluation import LongformEvaluation
from engine.model_adapter import SubscriptionTextAdapter
from engine.research_intake import ResearchIntake
from engine.skill_runtime import SkillRuntime
from tests.test_memory_retirement import uid
from tests.test_skill_execution import SubscriptionPolicyFixture, StreamFixture


class LongformExecutionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from tests.test_memory_release import ReleaseTests
        from tests.test_opennovel_bridge import OpenNovelBridgeTests
        self.f=ReleaseTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.source=OpenNovelBridgeTests();self.source.setUp();self.addCleanup(self.source.doCleanups)
        self.f.reviewed();self.f.publish();self.p=self.f.p;self.lib=self.f.lib
        self.runtime=SkillRuntime(self.f.f.root/'runtime');self.policy=SubscriptionPolicyFixture();self.sent=[]
        self.ending=True;self.callback=None;self.delay=0
        def send(request):
            self.sent.append(request)
            if self.callback:self.callback()
            return httpx.Response(200,headers={'content-type':'text/event-stream'},
                stream=StreamFixture('甲持有铜符。',ending=self.ending,delay=self.delay))
        self.service=LongformExecution(self.lib,self.runtime,self.policy,SubscriptionTextAdapter(transport=httpx.MockTransport(send)))
        self.intake=ResearchIntake(self.lib,self.runtime)
        with self.source.database() as db:
            db.execute("DELETE FROM chapters WHERE chapter_id='c'")
            db.execute("UPDATE chapters SET paragraphs=? WHERE chapter_id='a'",(json.dumps(['甲有铜符。']),))
            db.execute('UPDATE books SET total=1')
        self.snapshot=self.intake.capture(self.p,{'request_id':uid(),'database':str(self.source.path),'local_book_id':'local-book',
            'analysis_allowed':True,'remote_processing_allowed':True,'confirmed':True})['id']
        self.query={'id':uid(),'snapshot_id':self.snapshot,'category':'explicit_fact','question':'甲持有什么？','chapter_id':'a',
            'position':5,'perspective':'作者核对','evidence':[{'chapter_id':'a','start':0,'end':1,'exact_quote':'甲'}],
            'allowed_answers':['PRIVATE-ANSWER-SENTINEL'],'forbidden_claims':['PRIVATE-FORBIDDEN-SENTINEL'],
            'annotator':'标注甲','reviewer':'核对乙','disagreements_resolved':True}
        self.plan={'request_id':uid(),'title':'合成实际查询','evidence_kind':'controlled_fixture',
            'manuscripts':[{'snapshot_id':self.snapshot,'authorization_note':'合成材料'}],
            'configuration':{'extractor_version':'fixture','rules_version':'fixture','model':'fixture-model',
                'model_configuration_hash':self.service.configuration('fixture-model',6000)['model_configuration_hash'],
                'max_calls':4,'max_input_tokens':100000,'max_seconds':60},
            'queries':[self.query,{**self.query,'id':uid(),'question':'铜符在哪里？'}],
            'changes':[],'generation_query_ids':[],'continuous_chapter_ids':[],
            'continuous_snapshot_id':self.snapshot,'confirmed':True}
        self.evaluation=LongformEvaluation(self.lib,self.runtime)
        memory=self.f.f.memory.state(self.p,self.f.b)
        self.context={'query':{'base_revision':memory['base_revision'],'memory_revision':memory['memory_revision'],
            'story_axis':'main','story_at':2,'narrative':{'chapter':1,'scene':1},'policy':'author_audit',
            'character_id':None,'entity_ids':[self.f.f.hero['id']]},
            'scene':{'goal':self.query['question'],'entity_ids':[self.f.f.hero['id']],'actions':[]},
            'author_constraints':[],'required_record_ids':[],'rules':[],'optional_excerpts':[],
            'budget':{'window_tokens':32000,'input_tokens':24000,'output_tokens':6000,'overhead_tokens':1000,'safety_tokens':1000}}

    def freeze(self):self.key=self.evaluation.freeze(self.p,self.plan)['id'];return self.key
    def request(self,index=0):
        q=self.plan['queries'][index];context=copy.deepcopy(self.context);context['scene']['goal']=q['question']
        return {'query_id':q['id'],'memory_project_id':self.p,'context':context}
    def prepared(self,index=0):
        req=self.request(index);prepared,_=self.service.prepare(self.p,self.key,req)
        return {**req,'scope_hash':prepared['scope_hash'],'confirmed':True}
    def outcome(self,run):
        return {'request_id':uid(),'query_id':run['query_id'],'status':'completed',
            **{k:run[k] for k in ('input_hash','output','retrieved','calls','input_tokens','elapsed_seconds','actual_cost_minor')},
            'answer_correct':True,'uncertainty_preserved':False,'forbidden_leak':False,'reviewer':'独立核对丙','note':'只测试调用证据','confirmed':True}

    async def test_real_request_provenance_labels_isolated_and_review_cannot_replace_evidence(self):
        self.freeze();req=self.prepared();before=self.lib.read_version(self.p,self.f.f.c,self.f.f.v['id'])
        run=await self.service.execute(self.p,self.key,req)
        self.assertEqual(run['state'],'completed');self.assertEqual(run['input_tokens'],10)
        self.assertEqual(await self.service.execute(self.p,self.key,req),run);self.assertEqual(len(self.sent),1)
        wire=self.sent[0].content.decode();self.assertNotIn('PRIVATE-',wire);self.assertNotIn('source_manifest',wire)
        self.assertEqual(run['retrieved'],[{'chapter_id':'a','start':0,'end':1,'exact_quote':'甲'}])
        result=self.outcome(run)
        for changes in ({'output':'换成更好的回答'},{'input_tokens':0},{'retrieved':[]},{'calls':0},{'input_hash':'f'*64}):
            with self.assertRaises(LibraryError):self.evaluation.outcome(self.p,self.key,{**result,**changes})
        self.evaluation.outcome(self.p,self.key,result)
        self.assertEqual(self.service.report(self.p,self.key)['budget_accounting']['calls'],1)
        self.assertEqual(self.evaluation.report(self.p,self.key)['totals']['completed'],1)
        self.assertEqual(self.lib.read_version(self.p,self.f.f.c,self.f.f.v['id']),before)

    async def test_budget_and_concurrent_requests_reserve_before_network(self):
        self.plan['configuration']['max_calls']=1;self.freeze();req=self.prepared();self.delay=.05
        first,second=await asyncio.gather(self.service.execute(self.p,self.key,req),self.service.execute(self.p,self.key,req))
        self.assertEqual(first['scope_hash'],second['scope_hash']);self.assertEqual(len(self.sent),1)
        with self.assertRaises(LibraryError):await self.service.execute(self.p,self.key,self.prepared(1))
        self.assertEqual(self.policy.sends,1)

    async def test_unknown_preserved_and_recovery_never_replays(self):
        self.freeze();self.ending=False;req=self.prepared()
        run=await self.service.execute(self.p,self.key,req);self.assertEqual(run['state'],'unknown')
        with self.assertRaises(LibraryError):await self.service.execute(self.p,self.key,self.prepared(1))
        self.service.acknowledge(self.p,self.key,self.query['id'],True)
        self.assertEqual((await self.service.execute(self.p,self.key,req))['state'],'unknown_acknowledged')
        self.assertEqual(len(self.sent),1)

    async def test_source_permissions_context_limits_and_config_changes_block_without_send(self):
        self.freeze();request=self.request()
        for change in ('hint','position','budget'):
            bad=copy.deepcopy(request)
            if change=='hint':bad['context']['author_constraints']=['PRIVATE-ANSWER-SENTINEL']
            if change=='position':bad['context']['query']['narrative']['chapter']=2
            if change=='budget':bad['context']['budget']['input_tokens']=1
            with self.assertRaises(LibraryError):self.service.prepare(self.p,self.key,bad)
        with patch.object(self.policy,'status',return_value={'id':'new-account','revision':1}):
            changed=self.prepared()
        with self.assertRaises(RevisionConflict):await self.service.execute(self.p,self.key,changed)
        self.intake.withdraw(self.p,self.snapshot,{'request_id':uid(),'reason':'撤回测试','confirmed':True})
        with self.assertRaises(LibraryError):self.service.prepare(self.p,self.key,request)
        self.assertEqual(self.sent,[])

    async def test_changed_memory_during_stream_keeps_stale_output(self):
        self.freeze();req=self.prepared();self.callback=self.f.f.withdraw
        result=await self.service.execute(self.p,self.key,req)
        self.assertEqual(result['state'],'stale');self.assertTrue(result['output'])
        with self.assertRaises(LibraryError):self.evaluation.outcome(self.p,self.key,self.outcome(result))

    async def test_inflight_recovery_and_backup_rejected_then_crash_is_unknown(self):
        self.freeze();req=self.prepared();seen=[]
        def during():
            with self.assertRaises(LibraryError):self.service.acknowledge(self.p,self.key,self.query['id'],True)
            from engine.workspace_backup import _runtime_info
            with self.assertRaises(LibraryError):_runtime_info(self.runtime.path)
            seen.append(True)
        self.callback=during
        result=await self.service.execute(self.p,self.key,req)
        self.assertEqual(seen,[True]);self.assertEqual(result['state'],'completed')

    async def test_existing_imported_result_cannot_get_second_attempt(self):
        self.freeze();request=self.prepared()
        self.evaluation.outcome(self.p,self.key,{'request_id':uid(),'query_id':self.query['id'],'status':'failed',
            'input_hash':None,'output':'','retrieved':[],'answer_correct':False,'uncertainty_preserved':False,'forbidden_leak':False,
            'reviewer':'合成核对','note':'原失败保留','calls':1,'input_tokens':20,'elapsed_seconds':1,'actual_cost_minor':None,'confirmed':True})
        with self.assertRaises(LibraryError):await self.service.execute(self.p,self.key,request)
        self.assertEqual(self.sent,[])

    async def test_full_input_and_elapsed_budgets_block_before_reservation(self):
        self.plan['configuration']['max_input_tokens']=1;self.freeze()
        with self.assertRaises(LibraryError):await self.service.execute(self.p,self.key,self.prepared())
        self.assertEqual(self.policy.sends,0)
        self.assertEqual(self.service.report(self.p,self.key)['runs'],[])

    async def test_subscription_output_is_locally_bounded_without_claiming_complete(self):
        self.freeze()
        self.service.adapter=SubscriptionTextAdapter(transport=httpx.MockTransport(lambda request:httpx.Response(
            200,headers={'content-type':'text/event-stream'},stream=StreamFixture('甲'*3000))))
        with self.assertRaises(LibraryError):await self.service.execute(self.p,self.key,self.prepared())
        run=self.service.report(self.p,self.key)['runs'][0]
        self.assertEqual(run['state'],'unknown');self.assertEqual(len(run['output'].encode()),6000)
        self.assertEqual(self.policy.state,'outcome_unknown');self.assertIsNone(run['input_tokens'])

    async def test_frozen_configuration_and_entire_source_must_match(self):
        self.freeze();bad=self.request();bad['context']['budget']['output_tokens']=5000
        with self.assertRaises(LibraryError):self.service.prepare(self.p,self.key,bad)
        self.lib.create_chapter(self.p,'尚未写好的后章')
        with self.assertRaises(LibraryError):self.service.prepare(self.p,self.key,self.request())
        self.assertEqual(self.sent,[])

    async def test_pre_dispatch_preparation_counts_toward_time_limit(self):
        self.plan['configuration']['max_seconds']=1;self.freeze();req=self.prepared()
        real=self.service.prepare;count=0
        def slow(*args):
            nonlocal count
            count+=1;value=real(*args)
            if count==2:time.sleep(1.05)
            return value
        with patch.object(self.service,'prepare',side_effect=slow),self.assertRaises(LibraryError):
            await self.service.execute(self.p,self.key,req)
        run=self.service.report(self.p,self.key)['runs'][0]
        self.assertEqual(run['state'],'cancelled');self.assertGreaterEqual(run['elapsed_seconds'],1)
        self.assertEqual(run['calls'],0)
        self.assertEqual(self.policy.sends,0)

    async def test_account_switch_at_model_reservation_is_rejected(self):
        self.freeze();req=self.prepared();real=self.policy.status;count=0
        def status():
            nonlocal count
            count+=1
            # Two prepares read config and account each, then ModelCall captures the connection.
            return {'id':'different-account','revision':1} if count==5 else real()
        from engine.subscription import AuthFailure
        with patch.object(self.policy,'status',side_effect=status),self.assertRaises(AuthFailure):
            await self.service.execute(self.p,self.key,req)
        self.assertEqual(self.policy.sends,0)
        self.assertEqual(self.service.report(self.p,self.key)['runs'][0]['state'],'cancelled')

    async def test_crash_recovery_and_late_response_keep_settled_unknown_immutable(self):
        self.freeze();self.ending=False;run=await self.service.execute(self.p,self.key,self.prepared())
        running={**run,'state':'running','recover_after':run['created_at']-1}
        self.service._save(self.key,running)
        acknowledged=self.service.acknowledge(self.p,self.key,self.query['id'],True)
        late={**run,'state':'completed','output':'迟到成功不得替换未知'}
        self.service._save(self.key,late)
        self.assertEqual(self.service.report(self.p,self.key)['runs'][0],acknowledged)
        with self.runtime._transaction() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM lifecycle_events WHERE kind='longform_query_late'").fetchone()[0],1)

    async def test_runtime_http_routes_preserve_prepare_execute_and_report(self):
        from fastapi import FastAPI
        from engine.longform_execution_api import longform_execution_router
        self.freeze();app=FastAPI()
        app.include_router(longform_execution_router(lambda:self.lib,lambda:self.runtime,self.policy),
                           prefix='/studio/projects/{project_id}')
        transport=httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport,base_url='http://test') as client:
            base=f'/studio/projects/{self.p}/longform-execution'
            config=await client.post(base+'/configuration',json={'model':'fixture-model','output_tokens':6000})
            self.assertEqual(config.status_code,200)
            response=await client.post(base+'/'+self.key+'/prepare',json=self.request())
            self.assertEqual(response.status_code,200)
            with patch('engine.longform_execution_api.LongformExecution',return_value=self.service):
                response=await client.post(base+'/'+self.key+'/execute',json=self.prepared())
            self.assertEqual(response.status_code,200)
            report=await client.get(base+'/'+self.key)
            self.assertEqual(report.json()['runs'][0]['state'],'completed')
