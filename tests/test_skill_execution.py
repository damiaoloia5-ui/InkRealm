import asyncio
from contextlib import aclosing
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import httpx

from engine.model_adapter import SubscriptionTextAdapter
from engine.skill_execution import SkillExecution
from engine.skill_outputs import SourceText
from engine.skill_registry import SkillRegistry, SkillError
from engine.skill_runtime import SkillRuntime
from engine.subscription import AuthFailure

ROOT = Path(__file__).resolve().parents[1]


class SubscriptionPolicyFixture:
    def __init__(self, allowed=True):
        self.connections=self
        self.state=None
        self.allowed=allowed
        self.sends=0
    def status(self): return {'id':'fixture-account','revision':1}
    def reserve(self, **args):
        if not self.allowed: raise AuthFailure('fixture budget blocked')
        self.state='reserved'
        return {'id':'fixture-call','state':'reserved'}
    def dispatch(self, call_id):
        if self.state!='reserved': raise AuthFailure('already dispatched')
        self.state='dispatched'; self.sends+=1
        return 'synthetic-secret-never-store'
    def finish(self, call_id, outcome, usage=None, **args): self.state=outcome


def sse(data):
    return ('data: '+json.dumps(data,ensure_ascii=False)+'\n\n').encode()


class StreamFixture(httpx.AsyncByteStream):
    def __init__(self, raw, ending=True, delay=0): self.raw,self.ending,self.delay=raw,ending,delay
    async def __aiter__(self):
        yield sse({'type':'response.output_text.delta','delta':self.raw})
        if self.delay: await asyncio.sleep(self.delay)
        if self.ending:
            yield sse({'type':'response.completed','response':{'id':'fixture-response','status':'completed',
                'output':[{'type':'message','content':[{'type':'output_text','text':self.raw}]}],
                'usage':{'input_tokens':10,'output_tokens':5}}})


class SkillExecutionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        shutil.copytree(ROOT/'skills',self.root/'skills')
        shutil.copytree(ROOT/'research',self.root/'research')
        self.registry=SkillRegistry(self.root)
        self.runtime=SkillRuntime(self.root/'runtime')
        versions=self.runtime.register(self.registry)
        self.key=next(row['key'] for row in versions if row['skill_id']=='narrative-review')
        self.source=SourceText('scene-1','v1','他推门进来。')
        self.inputs={'document_version':'v1','document_hash':self.source.sha256,'full_scene':self.source.text,
            'adjacent_context':'','author_constraints':[], 'evidence_sources':[{'source_id':'scene-1','version_id':'v1',
                'text':self.source.text,'sha256':self.source.sha256}]}
        self.context=self.registry.prepare('review',self.inputs)
        self.profile=self.runtime.authorize(self.registry,project_id='project',task_types=['review'],models=['fixture-model'],
            skill_keys=[self.key],max_calls=5,max_input_tokens=10000,confirmed=True)
        self.policy=SubscriptionPolicyFixture()
        self.requests=[]

    def execution(self, raw='{"issues":[]}', *, ending=True, delay=0, **changes):
        def handle(req):
            self.requests.append(req)
            return httpx.Response(200,headers={'content-type':'text/event-stream'},stream=StreamFixture(raw,ending,delay))
        args={'profile_id':self.profile,'project_id':'project','model':'fixture-model','run_id':'run-1',
              'request_key':'request-1','estimated_input':128,'source':self.source,**changes}
        return SkillExecution(self.runtime,self.registry,self.policy,SubscriptionTextAdapter(transport=httpx.MockTransport(handle)),
                              self.context,**args)

    async def test_complete_role_uses_both_gates_and_persists_checked_result(self):
        execution=self.execution()
        events=[event async for event in execution.stream()]
        self.assertTrue(events[-1]['experiment_eligible'])
        self.assertFalse(events[-1]['acceptance_allowed'])
        self.assertEqual(events[-1]['proposal']['output'],{'issues':[]})
        self.assertEqual(self.policy.state,'completed')
        receipt=SkillRuntime(self.root/'runtime').execution_record(execution.call['id'])
        self.assertEqual(receipt['call']['state'],'completed')
        self.assertIn('output_checked',[e['kind'] for e in receipt['events']])
        self.assertNotIn('synthetic-secret-never-store',json.dumps(receipt))
        cli = subprocess.run([sys.executable,'-m','engine.skill_runtime_cli','--directory',str(self.root/'runtime'),
                              'execution',execution.call['id']],cwd=ROOT,capture_output=True)
        self.assertEqual(cli.returncode,0,cli.stderr.decode(errors='replace'))
        self.assertEqual(json.loads(cli.stdout)['call']['id'],execution.call['id'])
        self.assertEqual(len(self.requests),1)
        self.assertEqual(json.loads(self.requests[0].content)['model'],'fixture-model')

    async def test_invalid_model_json_retained_but_not_accepted(self):
        execution=self.execution('{"issues":[],"accepted":true}')
        events=[event async for event in execution.stream()]
        self.assertEqual(events[-1]['type'],'failed')
        self.assertIsNone(events[-1]['proposal'])
        receipt=self.runtime.execution_record(execution.call['id'])
        self.assertEqual(receipt['call']['state'],'failed')
        self.assertEqual(self.policy.state,'completed')  # Provider completed; application validation did not.
        self.assertIn('output_rejected',[e['kind'] for e in receipt['events']])

    async def test_connection_budget_failure_has_no_dispatch_and_releases_skill_reservation(self):
        self.policy.allowed=False
        execution=self.execution()
        with self.assertRaises(AuthFailure): await anext(execution.stream())
        self.assertEqual(self.requests,[])
        self.assertEqual(self.runtime.execution_record(execution.call['id'])['call']['state'],'cancelled_before_dispatch')

    async def test_disabled_before_send_has_no_network_and_releases_model_reservation(self):
        execution=self.execution()
        self.runtime.disable(self.key)
        with self.assertRaises(SkillError): await anext(execution.stream())
        self.assertEqual(self.requests,[])
        self.assertEqual(self.policy.state,'cancelled_before_dispatch')

    async def test_disabled_during_stream_preserves_result_but_makes_it_ineligible(self):
        execution=self.execution()
        async with aclosing(execution.stream()) as events:
            await anext(events)
            self.runtime.disable(self.key)
            terminal=await anext(events)
        self.assertFalse(terminal['experiment_eligible'])
        self.assertEqual(terminal['type'],'incomplete')
        self.assertIsNotNone(terminal['proposal'])

    async def test_cancel_after_chunk_records_both_unknown_and_preserves_prefix(self):
        execution=self.execution()
        async with aclosing(execution.stream()) as events:
            await anext(events)
        receipt=self.runtime.execution_record(execution.call['id'])
        self.assertEqual(receipt['call']['state'],'outcome_unknown')
        self.assertEqual(self.policy.state,'outcome_unknown')
        self.assertEqual(next(e['detail']['text'] for e in receipt['events'] if e['kind']=='output_chunk'),'{"issues":[]}')
        self.assertFalse(receipt['automatic_replay'])

    async def test_early_eof_is_unknown_in_both_ledgers(self):
        execution=self.execution(ending=False)
        events=[event async for event in execution.stream()]
        self.assertEqual(events[-1]['outcome'],'outcome_unknown')
        self.assertEqual(self.policy.state,'outcome_unknown')
        self.assertEqual(self.runtime.execution_record(execution.call['id'])['call']['state'],'outcome_unknown')

    async def test_malformed_api_stream_preserves_checkpoint_and_settles_both_ledgers_once(self):
        from tests.test_connections import ConnectionTests
        from unittest.mock import patch
        fixture = ConnectionTests(); fixture.setUp(); self.addCleanup(fixture.tearDown)
        manager, policy = fixture.manager, fixture.policy
        manager.add_api(provider_id='glm', api_key='fixture.key', model='fixture-model', label='协议测试',
                        request_id='00000000-0000-4000-8000-000000000001', confirmed=True)
        manager.list_models()
        policy.configure(3, 100000, 'api', False, True)
        self.policy = policy
        def handle(req):
            self.requests.append(req)
            return httpx.Response(200, headers={'content-type': 'text/event-stream'}, content=(
                sse({'choices': [{'delta': {'content': '{"issues":['}}]}) +
                sse({'choices': [{'delta': None}]})))
        execution = self.execution(estimated_input=10000)
        execution.adapter.transport = httpx.MockTransport(handle)
        with patch.object(policy, 'finish', wraps=policy.finish) as settled:
            events = [event async for event in execution.stream()]
        self.assertEqual(settled.call_count, 1)
        self.assertEqual(events[-1]['outcome'], 'outcome_unknown')
        self.assertIsNone(events[-1]['proposal'])
        receipt = self.runtime.execution_record(execution.call['id'])
        self.assertEqual(receipt['call']['state'], 'outcome_unknown')
        self.assertEqual([e['detail']['text'] for e in receipt['events'] if e['kind'] == 'output_chunk'], ['{"issues":['])
        self.assertFalse(receipt['automatic_replay'])
        self.assertEqual(policy.status()['calls_used_or_reserved'], 1)
        self.assertEqual(len(self.requests), 1)

    async def test_duplicate_execution_cannot_cancel_first_consumer(self):
        first=self.execution()
        second=self.execution()
        self.assertEqual(first.call['id'],second.call['id'])
        async with aclosing(first.stream()) as events:
            await anext(events)
            with self.assertRaises(SkillError): await anext(second.stream())
            terminal=await anext(events)
        self.assertTrue(terminal['experiment_eligible'])
        self.assertEqual(self.policy.sends,1)

    async def test_changed_source_or_protected_scope_rejected_before_reservation(self):
        with self.assertRaises(SkillError): self.execution(source=SourceText('scene-1','v1','另一个正文'))
        changed=self.context.record['inputs']
        changed['document_version']='different'
        self.context=self.registry.prepare('review',changed)
        with self.assertRaises(SkillError): self.execution()
        self.assertEqual(self.requests,[])

    async def test_foreign_execution_owner_cannot_dispatch_or_write_checkpoint(self):
        execution=self.execution()
        owner=self.runtime.claim_execution(self.registry,self.context,execution.call['id'],execution.request.fingerprint)
        with self.assertRaises(SkillError): self.runtime.dispatch(self.registry,self.context,execution.call['id'],owner='wrong')
        with self.assertRaises(SkillError): self.runtime.checkpoint(execution.call['id'],owner='wrong',kind='output_chunk',payload={'text':'fake'})
        self.assertIsInstance(owner,str)


if __name__=='__main__': unittest.main()
