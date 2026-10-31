import asyncio
import unittest
import httpx
from engine.research_analysis import ResearchAnalysis,AnalysisPlan
from engine.research_schedule import ResearchSchedule,CollectionPlan
from engine.skill_registry import canonical
from engine.model_adapter import SubscriptionTextAdapter
from tests import test_research_cases as fixtures
from tests.test_skill_execution import SubscriptionPolicyFixture,StreamFixture
from tests.test_preference_comparison import uid


class ResearchAnalysisTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.ResearchCaseTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        f=self.f;self.now=[1793400000.0];self.clock=lambda:self.now[0]
        self.schedule=ResearchSchedule(f.f.lib,f.f.runtime,clock=self.clock)
        self.plan=CollectionPlan(enabled=True,books=[{'database':str(f.f.f.path),'local_book_id':'local-book',
            'analysis_allowed':True,'remote_processing_allowed':True}]).model_dump()
        self.schedule.save(f.p,{'request_id':uid(),'expected_revision':0,'plan':self.plan,'confirmed':True})
        self.schedule.tick(f.p)
        self.service=ResearchAnalysis(f.f.lib,f.f.runtime,f.registry,clock=self.clock)
        self.policy=SubscriptionPolicyFixture();self.sent=[]
        self.analysis=AnalysisPlan(enabled=True,model='fixture-model',profile_id=f.profile,connection_id='fixture-account',
            connection_revision=1,mode='subscription',acknowledge_unattended_usage=True,max_calls=1).model_dump()

    def save(self,**kw):
        status=self.service.status(self.f.p)
        return self.service.save(self.f.p,{'request_id':uid(),'expected_revision':status['revision'],'plan':{**self.analysis,**kw},'confirmed':True})

    def tick(self,callback=None,**kw):
        def send(req):
            self.sent.append(req)
            if callback:callback()
            return httpx.Response(200,headers={'content-type':'text/event-stream'},stream=StreamFixture(canonical(self.f.output())))
        return asyncio.run(self.service.tick(self.f.p,self.policy,SubscriptionTextAdapter(transport=httpx.MockTransport(send)),**kw))

    def test_default_off_foreground_and_explicit_bounded_success(self):
        self.assertFalse(self.tick()['worked']);self.save()
        self.assertFalse(self.tick(foreground_busy=True)['worked']);self.tick()
        job=self.service.status(self.f.p)['jobs'][0];self.assertEqual(job['state'],'completed',job)
        self.assertEqual(len(self.sent),1);self.assertIsNotNone(job['call_id'])
        self.assertFalse(self.tick()['worked']);self.assertEqual(self.f.service.list(self.f.p)['total'],0)

    def test_strict_spending_guard_and_account_change_do_not_dispatch(self):
        self.save(mode='strict_plan_only');self.tick()
        self.assertEqual(self.service.status(self.f.p)['jobs'][0]['state'],'paused');self.assertEqual(self.sent,[])
        self.now[0]+=61;self.policy.status=lambda:{'id':'another','revision':1};self.tick();self.assertEqual(self.sent,[])

    def test_api_account_cannot_run_under_subscription_plan_consent(self):
        self.save()
        self.policy.status=lambda:{'id':'fixture-account','revision':1,'billing_route':'deepseek_api'}
        self.tick()
        job=self.service.status(self.f.p)['jobs'][0]
        self.assertEqual(job['state'],'paused');self.assertIn('计费确认',job['reason']);self.assertEqual(self.sent,[])

    def test_disable_during_stream_retains_unusable_output_and_no_retry(self):
        self.save();self.tick(lambda:self.save(enabled=False))
        job=self.service.status(self.f.p)['jobs'][0];self.assertEqual(job['state'],'failed',job)
        self.save();self.tick();self.assertEqual(len(self.sent),1)

    def test_budget_and_crashed_running_job_never_redispatch(self):
        self.save(max_input_tokens=1);self.tick();job=self.service.status(self.f.p)['jobs'][0]
        self.assertEqual(job['state'],'paused_budget');self.assertEqual(self.sent,[])
        # A persisted in-flight checkpoint after a crash is unknown, not a new retry.
        job.update(state='running',expires=self.clock()-1)
        with self.f.f.runtime._transaction() as db:self.f.f.runtime._event(db,'research_analysis_job',job['id'],job)
        self.tick();self.assertEqual(self.service.status(self.f.p)['jobs'][0]['state'],'unknown');self.assertEqual(self.sent,[])

    def test_only_latest_collection_and_unchanged_source_reused_across_weeks(self):
        self.now[0]+=7*86400;self.schedule.tick(self.f.p)
        latest=self.schedule.status(self.f.p)['runs'][0]['id']
        self.save();self.tick()
        self.assertEqual([j['round_id'] for j in self.service.status(self.f.p)['jobs']],[latest])
        self.now[0]+=7*86400;self.schedule.tick(self.f.p);self.tick()
        self.assertEqual(len(self.sent),1)
        self.assertEqual(self.service.status(self.f.p)['jobs'][0]['state'],'reused')

    def test_plan_changes_cannot_reset_current_round_budget(self):
        self.save(max_input_tokens=1);self.tick();self.save(max_input_tokens=500000);self.tick()
        self.assertEqual(self.service.status(self.f.p)['jobs'][0]['state'],'paused_budget')
        self.assertEqual(self.sent,[])

    def test_concurrent_workers_cannot_dispatch_same_snapshot_twice(self):
        from concurrent.futures import ThreadPoolExecutor
        self.save()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda _:self.tick(),range(2)))
        self.assertTrue(any(r['worked'] for r in results));self.assertEqual(len(self.sent),1)
        self.assertEqual(self.service.status(self.f.p)['jobs'][0]['state'],'completed')

    def test_background_lifecycle_runs_without_research_page(self):
        from fastapi.testclient import TestClient
        from unittest.mock import patch
        import threading
        import engine.app as application
        self.save();sent=threading.Event()
        def send(req):
            sent.set()
            return httpx.Response(200,headers={'content-type':'text/event-stream'},stream=StreamFixture(canonical(self.f.output())))
        adapter=SubscriptionTextAdapter(transport=httpx.MockTransport(send))
        with patch('engine.app.UsagePolicy',return_value=self.policy),patch('engine.studio_api.SubscriptionTextAdapter',return_value=adapter):
            app=application.create_app(self.f.f.root,'fixture-session-browser-only',53416,connection_manager=self.policy)
            with TestClient(app,base_url='http://127.0.0.1:53416') as client:
                self.assertTrue(sent.wait(5),'background worker did not dispatch')
                path=f'/workspace/studio/projects/{self.f.p}/research-analysis'
                self.assertEqual(client.get(path).status_code,401)
        self.assertEqual(self.service.status(self.f.p)['jobs'][0]['state'],'completed')
