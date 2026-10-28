import asyncio
import copy
import json
from pathlib import Path
import tempfile
import subprocess
import sys
import unittest
from unittest.mock import patch
import uuid

import httpx

from engine.library import Library, LibraryError
from engine.context_builder import ContextBlocked
from engine.plans import PlanStore
from engine.scene_runner import SceneRunner, SceneRunScope
from engine.skill_registry import SkillRegistry, canonical
from engine.skill_runtime import SkillRuntime
from engine.model_adapter import SubscriptionTextAdapter
from tests.test_plans import fixture_plan
from tests.test_scene_draft import candidate
from tests.test_skill_execution import SubscriptionPolicyFixture, StreamFixture
from tests import test_memory_release as release_fixture

ROOT=Path(__file__).resolve().parents[1]
def uid(): return uuid.uuid4().hex
BUDGET={'window_tokens':64000,'input_tokens':50000,'output_tokens':10000,'overhead_tokens':2000,'safety_tokens':2000}


def select_plan(lib,p,b):
    store=PlanStore(lib); state=store.state(p,b)
    version=store.save(p,b,version_id=uid(),parent_id=None,expected_plan_revision=state['revision'],
        expected_manuscript_revision=state['manuscript_revision'],content=fixture_plan())
    store.select(p,b,version_id=version['id'],expected_plan_revision=state['revision'],
        expected_current_version=state['version_id'],expected_manuscript_revision=state['manuscript_revision'],
        request_id=uid(),author_confirmed=True)
    return {'version_id':version['id'],'expected_plan_revision':state['revision']+1,'chapter_node_id':'chapter-a',
            'scene_intent':'甲试探母亲为何烧信。','target_characters':1000,'bootstrap_budget':dict(BUDGET)}


class SceneRunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup); self.root=Path(self.temp.name)
        self.lib=Library(self.root/'library'); self.p=self.lib.create_project('空作品')
        self.b=self.lib.list_projects()[0]['branch_id']; self.registry=SkillRegistry(ROOT)
        self.runner=SceneRunner(self.lib,self.registry); self.raw=select_plan(self.lib,self.p,self.b)
        self.runtime=SkillRuntime(self.root/'runtime'); versions=self.runtime.register(self.registry)
        key=next(v['key'] for v in versions if v['skill_id']=='scene-draft')
        self.profile=self.runtime.authorize(self.registry,project_id=self.p,task_types=['scene_draft'],
            models=['fixture-model'],skill_keys=[key],max_calls=4,max_input_tokens=200000,confirmed=True)
        self.policy=SubscriptionPolicyFixture(); self.sent=[]

    def prepare(self,raw=None): return self.runner.prepare(self.p,self.b,raw or self.raw,model='fixture-model')

    def execution(self,scope=None,handler=None):
        scope=scope or self.prepare()
        output=canonical(candidate(scope.record['skill_context']['inputs']))
        def send(req):
            self.sent.append(req)
            if handler: handler()
            return httpx.Response(200,headers={'content-type':'text/event-stream'},stream=StreamFixture(output))
        return self.runner.execution(scope,self.runtime,self.policy,
            SubscriptionTextAdapter(transport=httpx.MockTransport(send)),profile_id=self.profile,run_id=uid(),request_key=uid())

    def test_empty_first_chapter_has_no_invented_memory_or_auto_acceptance(self):
        scope=self.prepare(); r=scope.record
        self.assertEqual(r['mode'],'empty_story_first_chapter'); self.assertFalse(r['readiness_snapshot']['memory_ready'])
        self.assertEqual(r['skill_context']['inputs']['context_material']['facts'],[])
        self.assertIn('父亲的身份不能在第一章揭示。',r['skill_context']['inputs']['author_constraints'])
        execution=self.execution(scope)
        async def run(): return [e async for e in execution.stream()]
        events=asyncio.run(run()); self.assertTrue(events[-1]['experiment_eligible'])
        receipt=self.runner.result(self.runtime,execution.call['id'])
        self.assertTrue(receipt['workflow_current']); self.assertFalse(receipt['acceptance_allowed'])
        self.assertFalse(receipt['automatic_replay'])
        request=json.loads(self.sent[0].content)
        self.assertNotIn('source_manifest',canonical(request)); self.assertNotIn('readiness_snapshot',canonical(request))
        self.assertEqual(len(canonical(request).encode('utf-8')),r['budget']['estimated_input_tokens'])

    def test_full_request_including_instructions_must_fit_before_reservation(self):
        raw=copy.deepcopy(self.raw); raw['bootstrap_budget']['input_tokens']=1000
        with self.assertRaises(ContextBlocked) as caught: self.prepare(raw)
        self.assertEqual(caught.exception.reason,'full_request_budget_exceeded'); self.assertEqual(self.sent,[])

    def test_forged_scope_and_two_modes_rejected(self):
        record=self.prepare().record; record['budget']['estimated_input_tokens']=1
        with self.assertRaises(LibraryError): self.execution(SceneRunScope(canonical(record)))
        with self.assertRaises(LibraryError): self.prepare({**self.raw,'bootstrap_budget':None})
        with self.assertRaises(LibraryError): self.prepare({**self.raw,'expected_plan_revision':True})

    def test_changed_plan_before_stream_cancels_without_sending(self):
        execution=self.execution(); select_plan(self.lib,self.p,self.b)
        async def run(): return [e async for e in execution.stream()]
        with self.assertRaises(LibraryError): asyncio.run(run())
        self.assertEqual(self.sent,[])
        self.assertEqual(self.runtime.execution_record(execution.call['id'])['call']['state'],'cancelled_before_dispatch')

    def test_changed_plan_during_response_preserves_but_permanently_marks_stale(self):
        execution=self.execution(handler=lambda:select_plan(self.lib,self.p,self.b))
        async def run(): return [e async for e in execution.stream()]
        events=asyncio.run(run()); final=events[-1]
        self.assertEqual(final['type'],'incomplete'); self.assertFalse(final['experiment_eligible'])
        self.assertIsNotNone(final['proposal'])
        receipt=self.runner.result(self.runtime,execution.call['id'])
        self.assertFalse(receipt['workflow_current']); self.assertIn('workflow_stale',[e['kind'] for e in receipt['events']])
        self.assertFalse(self.runtime.result_eligible(self.registry,execution.context,execution.call['id']))

    def test_completed_output_is_rechecked_on_recovery(self):
        execution=self.execution()
        async def run(): return [e async for e in execution.stream()]
        asyncio.run(run()); select_plan(self.lib,self.p,self.b)
        result=self.runner.result(self.runtime,execution.call['id'])
        self.assertFalse(result['workflow_current']); self.assertIsNotNone(result['proposal']); self.assertEqual(len(self.sent),1)

    def test_cancellation_retains_scope_and_raw_without_replay(self):
        execution=self.execution()
        async def run():
            stream=execution.stream(); await anext(stream); await stream.aclose()
        asyncio.run(run())
        result=self.runner.result(self.runtime,execution.call['id'])
        self.assertEqual(result['call']['state'],'outcome_unknown'); self.assertFalse(result['workflow_current'])
        self.assertIn('workflow_scope',[e['kind'] for e in result['events']]); self.assertEqual(len(self.sent),1)

    def test_bootstrap_rejects_existing_memory_even_without_manuscript(self):
        # A branch containing unaccepted entity records is still not an empty story.
        with patch('engine.scene_runner.MemoryStore.state',return_value={'base_revision':0,'memory_revision':1,'counts':{'entity':1}}):
            with self.assertRaises(LibraryError): self.prepare()

    def test_cli_prepares_only_and_rejects_duplicate_keys(self):
        path=self.root/'request.json'; path.write_text(canonical(self.raw),encoding='utf-8')
        command=[sys.executable,'-m','engine.library_cli','--directory',str(self.lib.directory),
                 'scene-prepare',self.p,self.b,str(path),'--model','fixture-model']
        result=subprocess.run(command,capture_output=True,encoding='utf-8',timeout=30)
        self.assertEqual(result.returncode,0,result.stdout)
        self.assertEqual(json.loads(result.stdout)['kind'],'scene_draft_run_v1')
        path.write_text('{"version_id":"a","version_id":"b"}',encoding='utf-8')
        self.assertNotEqual(subprocess.run(command,capture_output=True,timeout=30).returncode,0)

    def test_edit_during_model_reservation_is_checked_before_network(self):
        scope=self.prepare(); original=self.policy.reserve
        def reserve(**args):
            result=original(**args); select_plan(self.lib,self.p,self.b); return result
        self.policy.reserve=reserve
        execution=self.execution(scope)
        async def run(): return [e async for e in execution.stream()]
        with self.assertRaises(LibraryError): asyncio.run(run())
        self.assertEqual(self.sent,[]); self.assertEqual(self.policy.state,'cancelled_before_dispatch')


class PublishedSceneRunnerTests(unittest.TestCase):
    def setUp(self):
        self.f=release_fixture.ReleaseTests(); self.f.setUp(); self.addCleanup(self.f.doCleanups)
        self.lib,self.p,self.b=self.f.lib,self.f.p,self.f.b
        self.runner=SceneRunner(self.lib,SkillRegistry(ROOT)); self.raw=select_plan(self.lib,self.p,self.b)
        self.raw['bootstrap_budget']=None
        state=self.f.f.memory.state(self.p,self.b)
        self.raw['context_request']={'query':{'base_revision':state['base_revision'],'memory_revision':state['memory_revision'],
            'story_axis':'main','story_at':2,'narrative':{'chapter':1,'scene':1},'policy':'author_audit',
            'character_id':None,'entity_ids':[self.f.f.hero['id']]},
            'scene':{'goal':'使用铜符','entity_ids':[self.f.f.hero['id']],'actions':[]},'author_constraints':[],
            'required_record_ids':[],'rules':[],'optional_excerpts':[],'budget':dict(BUDGET)}

    def prepare(self): return self.runner.prepare(self.p,self.b,self.raw,model='fixture-model')

    def test_nonempty_story_requires_release_and_rechecks_changed_memory(self):
        with self.assertRaises(LibraryError): self.prepare()
        self.f.reviewed(); self.f.publish(); scope=self.prepare()
        self.assertEqual(scope.record['mode'],'published_memory'); self.assertTrue(self.runner.recheck(scope))
        self.assertTrue(scope.record['context_pack']['source_manifest'])
        self.f.f.withdraw()
        with self.assertRaises(LibraryError): self.runner.recheck(scope)

    def test_nonempty_story_cannot_use_bootstrap_or_wrong_narrative(self):
        with self.assertRaises(LibraryError):
            self.runner.prepare(self.p,self.b,{**self.raw,'context_request':None,'bootstrap_budget':dict(BUDGET)},model='fixture-model')
        self.f.reviewed(); self.f.publish(); self.raw['context_request']['query']['narrative']['chapter']=2
        with self.assertRaises(LibraryError): self.prepare()


if __name__=='__main__': unittest.main()
