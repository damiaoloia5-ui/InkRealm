import asyncio
import copy
import json
from pathlib import Path
import tempfile
import unittest
import uuid

import httpx
from pydantic import ValidationError
from engine.scene_draft import SceneDraftInput
from engine.skill_registry import SkillRegistry, SkillError, canonical, digest
from engine.skill_prompt import build_skill_request
from engine.skill_outputs import validate_output, OutputError
from engine.skill_runtime import SkillRuntime
from engine.skill_execution import SkillExecution
from engine.model_adapter import SubscriptionTextAdapter
from tests.test_plans import fixture_plan
from tests.test_skill_execution import SubscriptionPolicyFixture, StreamFixture

ROOT=Path(__file__).resolve().parents[1]


def fixture_input():
    plan=fixture_plan()
    material={'scene':{'goal':'甲决定是否隐瞒来信','entity_ids':[],'actions':[]},'author_constraints':[],
              'visibility':'author_audit','facts':[],'claims':[],'knowledge':[],
              'triggered_rules':[],'optional_excerpts':[],'absence_means':'unknown_not_false'}
    return {'plan_version_id':uuid.uuid4().hex,'chapter':plan['chapters'][0],'direction':plan['directions'][0],
            'context_hash':digest(canonical(material)),'context_material':material,
            'scene_intent':'写甲藏起来信后与母亲试探的过程。','target_characters':1000}


def candidate(basis):
    return {'draft_candidate':{'plan_version_id':basis['plan_version_id'],'chapter_node_id':basis['chapter']['id'],
            'context_hash':basis['context_hash'],'content':'甲把信压在碗底，母亲收桌时，他却先伸手拿走了那只碗。',
            'unresolved':['母亲此前是否见过寄信人，仍待作者确认。']}}


class SceneDraftTests(unittest.TestCase):
    def test_registry_prompt_and_output_are_bound_candidates(self):
        basis=fixture_input(); registry=SkillRegistry(ROOT)
        context=registry.prepare('scene_draft',{**basis,'author_constraints':['保留母亲的疑虑。']})
        request=build_skill_request(registry,context,'fixture-model')
        self.assertIsNotNone(request)
        result=validate_output('scene-draft',canonical(candidate(basis)),drafting_input=basis)
        self.assertFalse(result.record['acceptance_allowed'])
        self.assertEqual(result.record['preview'],candidate(basis)['draft_candidate']['content'])
        self.assertEqual(result.record['semantic_status'],'not_verified')

    def test_wrong_plan_chapter_or_context_is_rejected(self):
        basis=fixture_input()
        for key,value in (('plan_version_id','f'*32),('chapter_node_id','other-chapter'),('context_hash','0'*64)):
            raw=candidate(basis); raw['draft_candidate'][key]=value
            with self.assertRaises(OutputError): validate_output('scene-draft',canonical(raw),drafting_input=basis)
        with self.assertRaises(OutputError): validate_output('scene-draft',canonical(candidate(basis)))

    def test_no_prose_or_injected_acceptance_fields_rejected(self):
        basis=fixture_input()
        for change in ({'content':'  '},{'content':'字'*30001},{'accepted':True},{'unresolved':'无'}):
            raw=candidate(basis); raw['draft_candidate'].update(change)
            with self.assertRaises(OutputError): validate_output('scene-draft',canonical(raw),drafting_input=basis)

    def test_context_hash_and_author_manifest_are_not_interchangeable(self):
        basis=fixture_input(); basis['context_material']['facts']=[{'made_up':True}]
        with self.assertRaises(ValidationError): SceneDraftInput.model_validate(basis)
        basis=fixture_input(); basis['context_material']['source_manifest']=[{'secret':'不可外发'}]
        basis['context_hash']=digest(canonical(basis['context_material']))
        with self.assertRaises(ValidationError): SceneDraftInput.model_validate(basis)

    def test_character_material_refuses_author_sources(self):
        for field,value in (('optional_excerpts',[{'text':'秘密'}]),('knowledge',[{'evidence':{'exact_quote':'秘密'}}])):
            basis=fixture_input(); basis['context_material']['visibility']='character'; basis['context_material'][field]=value
            basis['context_hash']=digest(canonical(basis['context_material']))
            with self.assertRaises(ValidationError): SceneDraftInput.model_validate(basis)

    def test_new_skill_does_not_inherit_experimental_authorization(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime=SkillRuntime(Path(temp)); registry=SkillRegistry(ROOT); versions=runtime.register(registry)
            key=next(item['key'] for item in versions if item['skill_id']=='story-planning')
            profile=runtime.authorize(registry,project_id='project',task_types=['story_planning'],models=['fixture-model'],
                skill_keys=[key],max_calls=1,max_input_tokens=20000,confirmed=True)
            context=registry.prepare('scene_draft',{**fixture_input(),'author_constraints':[]})
            with self.assertRaises(SkillError):
                runtime.reserve(registry,context,profile_id=profile,project_id='project',model='fixture-model',
                                run_id='run',request_key='request',estimated_input=2048)

    def test_experimental_execution_preserves_unresolved_without_acceptance(self):
        with tempfile.TemporaryDirectory() as temp:
            registry=SkillRegistry(ROOT); runtime=SkillRuntime(Path(temp)); versions=runtime.register(registry)
            key=next(item['key'] for item in versions if item['skill_id']=='scene-draft')
            profile=runtime.authorize(registry,project_id='project',task_types=['scene_draft'],models=['fixture-model'],
                skill_keys=[key],max_calls=1,max_input_tokens=20000,confirmed=True)
            basis=fixture_input(); context=registry.prepare('scene_draft',{**basis,'author_constraints':[]})
            adapter=SubscriptionTextAdapter(transport=httpx.MockTransport(lambda req:httpx.Response(200,
                headers={'content-type':'text/event-stream'},stream=StreamFixture(json.dumps(candidate(basis),ensure_ascii=False)))))
            execution=SkillExecution(runtime,registry,SubscriptionPolicyFixture(),adapter,context,profile_id=profile,
                project_id='project',model='fixture-model',run_id='run',request_key='request',estimated_input=2048)
            async def run(): return [event async for event in execution.stream()]
            events=asyncio.run(run())
            self.assertTrue(events[-1]['experiment_eligible']); self.assertFalse(events[-1]['acceptance_allowed'])
            self.assertTrue(events[-1]['proposal']['output']['draft_candidate']['unresolved'])


if __name__=='__main__': unittest.main()
