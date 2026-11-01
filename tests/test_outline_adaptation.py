import asyncio
import json
import unittest
import httpx
from engine.library import LibraryError, RevisionConflict
from engine.source_outlines import SourceOutlines
from engine.research_cases import ResearchCases
from engine.studio_auxiliary import StudioAuxiliary
from engine.skill_outputs import validate_output, OutputError
from engine.skill_registry import canonical
from engine.model_adapter import SubscriptionTextAdapter
from tests import test_source_outlines as fixtures
from tests.test_skill_execution import SubscriptionPolicyFixture, StreamFixture
from tests.test_plans import fixture_plan

uid=fixtures.uid
BUDGET=fixtures.BUDGET


class OutlineAdaptationTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.SourceOutlineTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.service=self.f.service;self.project=self.f.p;self.runtime=self.f.rt;self.registry=self.f.registry

    def test_incremental_reuse_preserves_unchanged_leaf_and_recomputes_aggregates(self):
        for unit in self.f.job['tasks']:self.f.save(unit['id'])
        original=self.f.f.service.export(self.project,self.f.snapshot)
        first=json.loads(original['raw']['chapters'][0]['paragraphs'])[0]
        data=('第一章 回信\n'+first+'第二章 离开\n她改变了决定。\n第三章 到站\n他来接她。').encode()
        snapshot=self.f.f.service.import_file(self.project,self.f.f.request(data,source_key='outline-fixture',remote_processing_allowed=True))['id']
        new=self.service.create(self.project,self.f.request|{'request_id':uid(),'snapshot_id':snapshot,'chapter_ids':['txt-1','txt-2','txt-3']})
        plan=self.service.reuse_plan(self.project,new['id'],self.f.job['id'])
        self.assertEqual(plan['changed_chapters'],['txt-2']);self.assertEqual(plan['added_chapters'],['txt-3'])
        self.assertEqual(len(plan['reusable_units']),1)
        request={'request_id':uid(),'source_job_id':self.f.job['id'],'plan_hash':plan['plan_hash'],'confirmed':True}
        result=self.service.reuse(self.project,new['id'],request)
        self.assertEqual(self.service.reuse(self.project,new['id'],request),result)
        state=self.service.state(self.project,new['id'])
        self.assertEqual(state['completed_units'],1);self.assertFalse(state['processing_complete'])
        self.assertEqual(next(iter(state['checkpoints'].values()))['origin'],'reused_checkpoint')
        old_state=self.service.state(self.project,self.f.job['id'])
        self.assertFalse(old_state['processing_complete']);self.assertEqual(old_state['changed_source_chapters'],['txt-2'])
        self.assertEqual(len(old_state['checkpoints']),len(self.f.job['tasks']))
        with self.assertRaises(RevisionConflict):self.service.reuse(self.project,new['id'],request|{'request_id':uid(),'plan_hash':'0'*64})
        reused_unit=plan['reusable_units'][0]
        original_point=self.service.state(self.project,self.f.job['id'])['checkpoints'][reused_unit]
        self.f.save(reused_unit,expected_previous=original_point['id'])
        self.assertFalse(next(t for t in self.service.state(self.project,new['id'])['tasks'] if t['id']==reused_unit)['current'])

    def release_from_outline(self):
        leaf=self.f.job['tasks'][0]['id'];point=self.f.save(leaf);e=point['output']['nodes'][0]['evidence'][0]
        task={'snapshot_id':self.f.snapshot,'question':'提炼选择与代价机制，保留反例',
            'ranges':[{'chapter_id':e['chapter_id'],'start':e['start'],'end':e['end']}],
            'outline_reference':{'job_id':self.f.job['id'],'checkpoint_id':point['id'],'node_ids':['observed-choice']}}
        cases=ResearchCases(self.f.lib,self.registry,self.runtime)
        scope=cases.prepare(self.project,task=task,model='fixture-model',budget=BUDGET)
        self.assertIn(point['id'],scope.record['inputs']['outline_context'])
        output={'snapshot_id':self.f.snapshot,'coverage':'selected_excerpts_only','cases':[{'id':'choice-cost',
            'observation':'角色留下了信。','interpretation':'动机可能与关系有关，仍待后文。','mechanism':'通过保留物品延迟信息揭晓。',
            'applicable_context':['物品承载未明信息的场景'],'genre_scope':['关系故事'],'counterexample':'读者已经知道全部内容时不必强行延迟。',
            'unknowns':['实际读者效果未知'],'evidence':[e]}]}
        versions=self.runtime.register(self.registry)
        profile=self.runtime.authorize(self.registry,project_id=self.project,task_types=['corpus_research'],models=['fixture-model'],
            skill_keys=[v['key'] for v in versions if v['skill_id']=='corpus-research'],max_calls=2,max_input_tokens=100000,confirmed=True)
        adapter=SubscriptionTextAdapter(transport=httpx.MockTransport(lambda r:httpx.Response(200,headers={'content-type':'text/event-stream'},stream=StreamFixture(canonical(output)))))
        call=cases.execution(scope,self.runtime,SubscriptionPolicyFixture(),adapter,profile_id=profile,request_key=uid())
        async def run():return [e async for e in call.stream()]
        events=asyncio.run(run());self.assertTrue(events[-1]['experiment_eligible'],events[-1])
        release=cases.accept(self.project,{'request_id':uid(),'call_id':call.call['id'],'selected_ids':['choice-cost'],'review_note':'合成测试回读依据与反例','confirmed':True})['id']
        return cases,release,point

    def test_outline_to_case_to_original_planning_is_bound_and_separate(self):
        cases,release,point=self.release_from_outline()
        service=StudioAuxiliary(self.f.lib,self.registry,self.runtime)
        branch=self.f.lib.list_projects()[0]['branch_id']
        choice={'release_id':release,'case_ids':['choice-cost'],'selection_reason':'借鉴信息延迟机制，改用自己的道具和人物目的。'}
        scope=service.prepare(self.project,branch,stage='planning',model='fixture-model',budget=BUDGET,
            seed='自己的相处故事',audience='关系故事读者',research_choice=choice)
        inputs=scope.record['inputs'];self.assertEqual(inputs['research']['kind'],'external_observations_not_story_facts')
        validation_inputs={k:v for k,v in inputs.items() if k!='author_constraints'}
        plan=fixture_plan();plan['audience']='关系故事读者';plan['chosen_direction_id']=None;plan['arcs']=[];plan['chapters']=[]
        with self.assertRaises(OutputError):validate_output('story-planning',canonical({'plan_candidate':plan}),planning_input=validation_inputs)
        plan['adaptation_notes']=[{'release_id':release,'case_id':'choice-cost','mechanism_used':'暂缓揭示物品信息',
            'original_change':'改为作者自己人物的一次归还选择，动机与后果重新设计','limitation':'不适用读者已知信息的情况'}]
        validate_output('story-planning',canonical({'plan_candidate':plan}),planning_input=validation_inputs)
        self.assertEqual(self.f.lib.list_chapters(self.project),[])
        self.f.save(point['unit_id'],expected_previous=point['id'])
        self.assertFalse(cases.read(self.project,release)['active'])
        with self.assertRaises(LibraryError):service.recheck(scope)

    def test_changed_source_invalidates_affected_cases_but_preserves_history(self):
        cases,release,_=self.release_from_outline()
        self.f.f.service.import_file(self.project,self.f.f.request('第一章 回信\n她烧掉了信。\n第二章 离开\n他没有回头。'.encode(),source_key='outline-fixture',remote_processing_allowed=True))
        old=cases.read(self.project,release)
        self.assertFalse(old['active']);self.assertIn('来源',old['inactive_reason']);self.assertEqual(len(old['cases']),1)
        with self.assertRaises(LibraryError):cases.context(self.project,release,['choice-cost'])

    def test_cross_identity_and_changed_model_cannot_reuse(self):
        leaf=self.f.job['tasks'][0]['id'];self.f.save(leaf)
        new=self.service.create(self.project,self.f.request|{'request_id':uid(),'model':'another-model'})
        self.assertEqual(self.service.reuse_plan(self.project,new['id'],self.f.job['id'])['reusable_units'],[])
        snapshot=self.f.f.service.import_file(self.project,self.f.f.request(source_key='another-book'))['id']
        other=self.service.create(self.project,self.f.request|{'request_id':uid(),'snapshot_id':snapshot})
        with self.assertRaises(LibraryError):self.service.reuse_plan(self.project,other['id'],self.f.job['id'])
