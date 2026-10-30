import asyncio
import unittest
import httpx
from engine.scene_runner import SceneRunner
from engine.library import LibraryError
from engine.context_builder import ContextBlocked
from engine.skill_registry import canonical
from engine.model_adapter import SubscriptionTextAdapter
from tests import test_research_cases as fixtures
from tests.test_scene_runner import select_plan
from tests.test_scene_draft import candidate
from tests.test_skill_execution import SubscriptionPolicyFixture,StreamFixture


class SceneResearchTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.ResearchCaseTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        call,_=self.f.execute();self.research_call=call;self.release=self.f.service.accept(self.f.p,self.f.accept(call))['id']
        self.lib=self.f.f.lib;self.runtime=self.f.f.runtime;self.p=self.f.p;self.registry=self.f.registry
        self.branch=next(p['branch_id'] for p in self.lib.list_projects() if p['id']==self.p)
        self.raw=select_plan(self.lib,self.p,self.branch);self.runner=SceneRunner(self.lib,self.registry,self.runtime)
        self.choice={'release_id':self.release,'case_ids':['case-a'],'selection_reason':'对照当前人物犹豫时的动作作用'}
        rows=self.runtime.register(self.registry)
        self.profile=self.runtime.authorize(self.registry,project_id=self.p,task_types=['scene_draft'],models=['fixture-model'],
            skill_keys=[r['key'] for r in rows if r['skill_id']=='scene-draft'],max_calls=4,max_input_tokens=1000000,confirmed=True)
        self.policy=SubscriptionPolicyFixture();self.sent=[]

    def prepare(self,**changes):return self.runner.prepare(self.p,self.branch,{**self.raw,'research':self.choice,**changes},model='fixture-model')

    def execution(self,scope,callback=None):
        def send(request):
            self.sent.append(request)
            if callback:callback()
            return httpx.Response(200,headers={'content-type':'text/event-stream'},stream=StreamFixture(canonical(candidate(scope.record['skill_context']['inputs']))))
        return self.runner.execution(scope,self.runtime,self.policy,SubscriptionTextAdapter(transport=httpx.MockTransport(send)),
            profile_id=self.profile,run_id=fixtures.fixtures.uid(),request_key=fixtures.fixtures.uid())

    def withdraw(self):self.f.service.withdraw(self.p,self.release,{'request_id':fixtures.fixtures.uid(),'reason':'测试撤回','confirmed':True})

    def test_explicit_selected_release_is_separate_from_facts_and_in_context_hash(self):
        scope=self.prepare();plain=self.prepare(research=None)
        material=scope.record['skill_context']['inputs']['context_material']
        self.assertEqual(material['facts'],[]);self.assertEqual(material['knowledge'],[])
        self.assertEqual(material['external_research']['knowledge_release_id'],self.release)
        self.assertEqual(material['external_research']['selection_reason'],self.choice['selection_reason'])
        self.assertNotEqual(scope.record['skill_context']['inputs']['context_hash'],plain.record['skill_context']['inputs']['context_hash'])
        self.assertNotIn('external_research',plain.record['skill_context']['inputs']['context_material'])
        self.assertNotIn('research',plain.record['request']);self.assertEqual(plain.encoded,self.runner.prepare(self.p,self.branch,self.raw,model='fixture-model').encoded)

    def test_new_release_does_not_mutate_pinned_run_and_budget_includes_cases(self):
        scope=self.prepare();self.f.service.accept(self.p,self.f.accept(self.research_call))
        self.assertEqual(scope.encoded,self.prepare().encoded);self.runner.recheck(scope)
        plain=self.prepare(research=None);limit=plain.record['budget']['estimated_input_tokens']
        with self.assertRaises(ContextBlocked):self.prepare(bootstrap_budget={**self.raw['bootstrap_budget'],'input_tokens':limit})

    def test_revoke_before_dispatch_denies_without_model_send(self):
        scope=self.prepare();self.withdraw()
        with self.assertRaises(LibraryError):self.execution(scope)
        self.assertEqual(self.sent,[])

    def test_revoke_during_stream_keeps_output_but_marks_ineligible(self):
        execution=self.execution(self.prepare(),self.withdraw)
        async def run():return [e async for e in execution.stream()]
        events=asyncio.run(run());self.assertFalse(events[-1]['experiment_eligible'])
        self.assertEqual(events[-1]['type'],'incomplete');self.assertTrue(events[-1]['proposal'])
        self.assertFalse(self.runner.result(self.runtime,execution.call['id'])['workflow_current'])

    def test_wrong_project_duplicate_and_source_withdrawal_denied(self):
        with self.assertRaises(LibraryError):self.prepare(research={**self.choice,'case_ids':['case-a','case-a']})
        with self.assertRaises(LibraryError):self.f.service.context(self.f.f.other,self.release,['case-a'],remote=True)
        self.f.f.service.withdraw(self.p,self.f.key,{'request_id':fixtures.fixtures.uid(),'reason':'测试撤回来源','confirmed':True})
        with self.assertRaises(LibraryError):self.prepare()
