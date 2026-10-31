import time
import json
from pathlib import Path
import unittest

import httpx
from engine.library import LibraryError
from engine.longform_phase_calls import LongformPhaseCalls
from engine.longform_trials import LongformTrials
from engine.longform_workspaces import LongformWorkspaces
from engine.skill_registry import SkillRegistry, canonical, digest
from engine.studio_auxiliary import StudioAuxiliary
from engine.model_adapter import SubscriptionTextAdapter
from tests import test_longform_execution as fixture
from tests.test_skill_execution import StreamFixture
from tests.test_memory_retirement import uid


class PhaseCallsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.f=fixture.LongformExecutionTests();self.f._setupAsyncioRunner();self.f.setUp()
        self.addCleanup(self.f._tearDownAsyncioRunner);self.addCleanup(self.f.doCleanups)
        self.f.plan['configuration'].update(max_calls=10,max_input_tokens=500000,max_seconds=120)
        self.lib,self.rt,self.policy=self.f.lib,self.f.runtime,self.f.policy
        self.registry=SkillRegistry(Path(__file__).resolve().parents[1])
        self.service=LongformPhaseCalls(self.lib,self.rt,self.registry,self.policy)
        self.raw=canonical({'memory_candidate':{'records':[],'entity_sources':[],'unresolved':['合成空提议，仅检验执行归属']}})
        self.ending=True;self.sent=[];self.delay=0
        def send(request):
            self.sent.append(request)
            return httpx.Response(200,headers={'content-type':'text/event-stream'},stream=StreamFixture(self.raw,ending=self.ending,delay=self.delay))
        self.adapter=SubscriptionTextAdapter(transport=httpx.MockTransport(send))

    def prepare(self,freeze=True):
        self.f.freeze();self.key=self.f.key
        self.workspaces=LongformWorkspaces(self.lib,self.rt)
        self.copy=self.workspaces.create(self.f.p,self.key,{'request_id':uid(),'snapshot_id':self.f.snapshot,'confirmed':True})
        self.workspaces.step(self.f.p,self.key,self.copy['id'],{'confirmed':True,'max_chapters':10})
        self.project=self.copy['copy_project_id'];self.branch=self.copy['copy_branch_id'];self.chapter=self.copy['chapters'][0]
        rows=self.rt.register(self.registry)
        self.profile=self.rt.authorize(self.registry,project_id=self.project,task_types=['memory_extract'],models=['fixture-model'],
            skill_keys=[r['key'] for r in rows if r['skill_id']=='canon-propose'],max_calls=20,max_input_tokens=1000000,confirmed=True)
        self.aux=StudioAuxiliary(self.lib,self.registry,self.rt)
        if freeze:self.service.freeze(self.f.p,self.key,True)
        self.binding={'project_id':self.f.p,'study_id':self.key,'phase':'initial_build','case_id':self.f.snapshot}

    def execution(self,alternate=False):
        profile=self.profile
        if alternate:
            profile=self.rt.authorize(self.registry,project_id=self.project,task_types=['memory_extract'],models=['fixture-model'],
                skill_keys=[r['key'] for r in self.rt.versions() if r['skill_id']=='canon-propose'],max_calls=20,max_input_tokens=1000000,confirmed=True)
        scope=self.aux.prepare(self.project,self.branch,stage='memory',model='fixture-model',budget=self.f.context['budget'],
            chapter_id=self.chapter['chapter_id'],version_id=self.lib.acceptance_state(self.project,self.chapter['chapter_id'])['current_version'],
            ranges=[{'start':0,'end':4}] if alternate else None,existing_ids=[])
        execution=self.aux.execution(scope,self.rt,self.policy,self.adapter,profile_id=profile,request_key=uid())
        return scope,execution

    async def run_call(self,scope,execution):
        bound=self.service.bind(self.binding,execution,scope.record)
        return [e async for e in self.service.stream(bound,execution,scope.record)]

    def outcome(self,phase=None):
        phase=phase or self.binding['phase'];slot=phase+':'+self.binding['case_id']
        actual=self.service.report(self.f.p,self.key)['phases'][slot]
        return {'request_id':uid(),'phase':phase,'case_id':self.binding['case_id'],'status':'completed',
            **{k:actual[k] for k in ('input_hash','artifact','calls','input_tokens','elapsed_seconds','actual_cost_minor')},
            'reviewer':'独立核对者','note':'只验证调用原件，不证明记忆覆盖','confirmed':True}

    async def test_bound_before_dispatch_actual_output_and_shared_budget_not_double_counted(self):
        self.prepare();scope,execution=self.execution();bound=self.service.bind(self.binding,execution,scope.record)
        self.assertEqual(bound,self.service.bind(self.binding,execution,scope.record));self.assertEqual(self.sent,[])
        result=await self.run_call(scope,execution);self.assertEqual(result[-1]['type'],'completed',result)
        report=self.service.report(self.f.p,self.key);self.assertEqual(report['calls'][0]['output'],self.raw)
        self.assertEqual(report['calls'][0]['input_tokens'],10);self.assertEqual(len(report['calls'][0]['model_links']),1)
        self.assertNotIn('PRIVATE-',self.sent[0].content.decode())
        outcome=self.outcome()
        for change in ({'artifact':'换成好结果'},{'calls':0},{'input_tokens':0},{'actual_cost_minor':0}):
            with self.assertRaises(LibraryError):LongformTrials(self.lib,self.rt).record(self.f.p,self.key,{**outcome,**change})
        LongformTrials(self.lib,self.rt).record(self.f.p,self.key,outcome)
        usage=self.f.service.report(self.f.p,self.key)['budget_accounting'];self.assertEqual(usage['calls'],1)
        self.assertFalse(report['release_ready'])
        fresh_scope,fresh=self.execution(alternate=True)
        with self.assertRaises(LibraryError):self.service.bind(self.binding,fresh,fresh_scope.record)

    async def test_pending_and_unknown_block_other_phase_and_query_until_acknowledged(self):
        self.prepare();scope,execution=self.execution();self.service.bind(self.binding,execution,scope.record)
        with self.assertRaises(LibraryError):await self.f.service.execute(self.f.p,self.key,self.f.prepared())
        other_scope,other=self.execution(alternate=True)
        with self.assertRaises(LibraryError):self.service.bind(self.binding,other,other_scope.record)
        self.rt.finish(other.call['id'],'cancelled_before_dispatch')
        self.ending=False;await self.run_call(scope,execution)
        self.assertEqual(self.rt.execution_record(execution.call['id'])['call']['state'],'outcome_unknown')
        with self.assertRaises(LibraryError):await self.f.service.execute(self.f.p,self.key,self.f.prepared())
        self.rt.acknowledge_interrupted(execution.call['id'],confirmed=True)
        self.assertEqual(self.service.report(self.f.p,self.key)['calls'][0]['state'],'unknown_acknowledged')
        with self.assertRaises(LibraryError):LongformTrials(self.lib,self.rt).record(self.f.p,self.key,self.outcome())

    async def test_frozen_configuration_and_isolated_source_required(self):
        self.prepare(freeze=False);scope,execution=self.execution()
        with self.assertRaises(LibraryError):self.service.bind(self.binding,execution,scope.record)
        self.service.freeze(self.f.p,self.key,True)
        with self.assertRaises(LibraryError):self.service.bind(self.binding,execution,{**scope.record,'project_id':self.f.p})
        self.assertEqual(self.sent,[])
        self.service.bind(self.binding,execution,scope.record)
        self.f.intake.withdraw(self.f.p,self.f.snapshot,{'request_id':uid(),'reason':'撤回测试授权','confirmed':True})
        with self.assertRaises(LibraryError):await self.run_call(scope,execution)
        self.assertEqual(self.policy.sends,0)
        self.assertEqual(self.rt.execution_record(execution.call['id'])['call']['state'],'cancelled_before_dispatch')

    async def test_calls_budget_includes_preexisting_query(self):
        self.f.plan['configuration']['max_calls']=1;self.prepare()
        await self.f.service.execute(self.f.p,self.key,self.f.prepared())
        scope,execution=self.execution()
        with self.assertRaises(LibraryError):self.service.bind(self.binding,execution,scope.record)
        self.assertEqual(self.sent,[])

    async def test_output_bound_and_timeout_keep_unknown_without_retry(self):
        self.prepare();scope,execution=self.execution();self.raw='甲'*3000
        with self.assertRaises(LibraryError):await self.run_call(scope,execution)
        row=self.service.report(self.f.p,self.key)['calls'][0]
        self.assertEqual(row['state'],'outcome_unknown');self.assertEqual(len(row['output'].encode()),6000)
        self.assertEqual(len(self.sent),1)

    async def test_timeout_closes_real_skill_stream(self):
        self.prepare();scope,execution=self.execution();self.delay=.1
        bound=self.service.bind(self.binding,execution,scope.record)
        bound={**bound,'timeout':.03,'created_at':time.time()}
        with self.assertRaises(TimeoutError):
            async for _ in self.service.stream(bound,execution,scope.record):pass
        self.assertIn(self.rt.execution_record(execution.call['id'])['call']['state'],('outcome_unknown','cancelled_before_dispatch'))

    async def test_rebuild_accepts_only_frozen_change_in_copy(self):
        case={'id':uid(),'snapshot_id':self.f.snapshot,'category':'transfer',
            'source':{'chapter_id':'a','start':0,'end':1,'exact_quote':'甲'},'replacement':'乙',
            'affected_ids':[uid()],'unaffected_ids':[uid()],'annotator':'甲方','reviewer':'乙方'}
        self.f.plan['changes']=[case];self.prepare();self.binding.update(phase='rebuild',case_id=case['id'])
        scope,execution=self.execution()
        with self.assertRaises(LibraryError):self.service.bind(self.binding,execution,scope.record)
        self.rt.finish(execution.call['id'],'cancelled_before_dispatch')
        version=self.lib.add_version(self.project,self.chapter['chapter_id'],'乙有铜符。'.encode())
        state=self.lib.acceptance_state(self.project,self.chapter['chapter_id'])
        self.lib.accept(self.project,self.chapter['chapter_id'],version['id'],base_revision=state['base_revision'],
            expected_current_version=state['current_version'],candidate_hash=version['content_hash'],
            review={'reviewer':'author','decision':'approved','reviewed_hash':version['content_hash']},request_id=uid(),author_confirmed=True)
        scope,execution=self.execution();result=await self.run_call(scope,execution)
        self.assertEqual(result[-1]['type'],'completed');self.assertEqual(self.lib.read_version(self.f.p,self.f.f.f.c,self.f.f.f.v['id']),'甲有铜符。'.encode())

    async def test_options_are_answer_free_and_unrelated_projects_get_no_bindings(self):
        self.prepare();options=self.service.options(self.project,'memory')
        self.assertEqual(len(options),1);self.assertTrue(options[0]['configuration_frozen'])
        self.assertNotIn('PRIVATE-',canonical(options));self.assertEqual(self.service.options(self.f.p,'memory'),[])

    async def test_generation_source_and_fixed_position_guards(self):
        from engine.longform_phase_calls import PhaseBinding
        self.f.plan['generation_query_ids']=[self.f.query['id']]
        self.f.plan['continuous_chapter_ids']=['a'];self.prepare()
        request=PhaseBinding(project_id=self.f.p,study_id=self.key,phase='generation',case_id=self.f.query['id'])
        scope={'project_id':self.project,'kind':'scene_draft_run_v1','plan_reference':{'chapter':{'position':1}}}
        with self.rt._transaction() as db:
            self.service._source(db,request,scope)
            with self.assertRaises(LibraryError):self.service._source(db,request,{**scope,'plan_reference':{'chapter':{'position':2}}})
            self.service._source(db,request.model_copy(update={'phase':'continuous','case_id':'a'}),scope)

    async def test_http_retry_cannot_strip_phase_binding(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from engine.studio_api import studio_router
        self.prepare();scope,execution=self.execution();self.service.bind(self.binding,execution,scope.record)
        app=FastAPI();app.include_router(studio_router(self.rt.directory.parent,lambda:self.lib,self.policy))
        # Route owns formal-runtime; point its lazy runtime at the same isolated ledger.
        import shutil
        shutil.copytree(self.rt.directory,self.rt.directory.parent/'formal-runtime')
        body={'stage':'memory','model':'fixture-model','budget':self.f.context['budget'],
            'chapter_id':self.chapter['chapter_id'],'version_id':self.chapter['version_id'],
            'profile_id':self.profile,'request_key':execution.call['request_key'],'scope_hash':digest(scope.encoded),'confirmed':True}
        with TestClient(app) as client:
            with self.assertRaisesRegex(LibraryError,'不能移除'):
                client.post(f'/studio/projects/{self.project}/runs/execute',json=body)
        self.assertEqual(self.sent,[])
