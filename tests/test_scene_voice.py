import asyncio
from pathlib import Path
import unittest

import httpx

from engine.library import LibraryError
from engine.scene_runner import SceneRunner
from engine.scene_voice import SceneVoice
from engine.skill_registry import SkillRegistry, canonical
from engine.skill_runtime import SkillRuntime
from engine.skill_outputs import SourceText, validate_output, OutputError
from engine.model_adapter import SubscriptionTextAdapter
from tests import test_scene_runner as fixtures
from tests.test_scene_runner import BUDGET, uid
from tests.test_scene_draft import candidate
from tests.test_skill_execution import SubscriptionPolicyFixture, StreamFixture

ROOT=Path(__file__).resolve().parents[1]


class SceneVoiceTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.PublishedSceneRunnerTests(); self.f.setUp(); self.addCleanup(self.f.doCleanups)
        self.f.f.reviewed(); self.f.f.publish()
        self.registry=SkillRegistry(ROOT); self.runtime=SkillRuntime(self.f.f.f.root/'voice-runtime')
        versions=self.runtime.register(self.registry)
        self.voice_key=next(v['key'] for v in versions if v['skill_id']=='character-voice')
        draft_key=next(v['key'] for v in versions if v['skill_id']=='scene-draft')
        self.profile=self.runtime.authorize(self.registry,project_id=self.f.p,task_types=['scene_design','scene_draft'],
            models=['fixture-model'],skill_keys=[self.voice_key,draft_key],max_calls=4,max_input_tokens=200000,confirmed=True)
        self.runner=SceneRunner(self.f.lib,self.registry,self.runtime)
        self.base=self.runner.prepare(self.f.p,self.f.b,self.f.raw,model='fixture-model')
        self.service=SceneVoice(self.f.lib,self.registry); self.scope=self.service.prepare(self.base,model='fixture-model',budget=BUDGET)
        self.policy=SubscriptionPolicyFixture()

    def output(self):
        inputs=self.scope.record['skill_context']['inputs']; source=inputs['evidence_sources'][0]
        return {'voice_constraints':[{'character_id':inputs['character_ids'][0],
            'evidence_refs':[{'source_id':source['source_id'],'source_hash':source['sha256'],
                'codepoint_span':{'start':0,'end':len(source['text'])},'exact_quote':source['text']}],
            'attention':['确认铜符是否仍在手中。'],'expression_choices':['先确认物件，再回应追问。'],
            'avoid_here':['替对方解释动机。'],'exceptions':[],'uncertainty':'缺少长期声音样本，仅为当前场景建议。'}]}

    def execute(self,output=None):
        adapter=SubscriptionTextAdapter(transport=httpx.MockTransport(lambda req:httpx.Response(200,
            headers={'content-type':'text/event-stream'},stream=StreamFixture(canonical(output or self.output())))))
        execution=self.service.execution(self.scope,self.runtime,self.policy,adapter,profile_id=self.profile,request_key=uid())
        async def run(): return [e async for e in execution.stream()]
        return execution,asyncio.run(run())

    def test_voice_material_removes_raw_author_evidence_and_enters_bound_draft(self):
        material=canonical(self.scope.record['skill_context']['inputs']['character_knowledge'])
        self.assertNotIn('exact_quote',material); self.assertNotIn('text_hash',material)
        execution,events=self.execute(); self.assertTrue(events[-1]['experiment_eligible'])
        scope=self.runner.prepare(self.f.p,self.f.b,{**self.f.raw,'voice_call_id':execution.call['id']},model='fixture-model')
        self.assertEqual(scope.record['skill_context']['inputs']['voice_constraints'],self.output()['voice_constraints'])
        self.assertTrue(self.runner.recheck(scope))
        adapter=SubscriptionTextAdapter(transport=httpx.MockTransport(lambda req:httpx.Response(200,
            headers={'content-type':'text/event-stream'},stream=StreamFixture(canonical(candidate(scope.record['skill_context']['inputs']))))))
        draft=self.runner.execution(scope,self.runtime,self.policy,adapter,profile_id=self.profile,run_id=uid(),request_key=uid())
        async def run(): return [e async for e in draft.stream()]
        self.assertTrue(asyncio.run(run())[-1]['experiment_eligible'])
        self.assertTrue(SceneRunner(self.f.lib,self.registry).result(self.runtime,draft.call['id'])['workflow_current'])

    def test_voice_evidence_cannot_borrow_another_characters_source(self):
        inputs=self.scope.record['skill_context']['inputs']; raw=self.output(); source=inputs['evidence_sources'][0]
        with self.assertRaises(OutputError):
            validate_output('character-voice',canonical(raw),known_characters=inputs['character_ids'],
                evidence_sources=[SourceText(source['source_id'],source['version_id'],source['text'])],
                voice_owners={source['source_id']:'other-character'})

    def test_research_bound_voice_and_revision_preserve_source_revocation(self):
        from tests.test_research_cases import ResearchCaseTests
        from engine.research_intake import ResearchIntake
        from engine.research_cases import ResearchCases
        from engine.scene_revision import SceneRevision
        research=ResearchCaseTests();research.setUp();self.addCleanup(research.doCleanups)
        research.p=research.f.p=self.f.p
        research.f.lib=self.f.lib;research.f.runtime=self.runtime
        research.f.service=ResearchIntake(self.f.lib,self.runtime)
        research.key=research.f.capture(remote_processing_allowed=True)
        research.task['snapshot_id']=research.key
        research.service=ResearchCases(self.f.lib,self.registry,self.runtime)
        versions=self.runtime.register(self.registry)
        research.profile=self.runtime.authorize(self.registry,project_id=self.f.p,task_types=['corpus_research'],
            models=['fixture-model'],skill_keys=[r['key'] for r in versions if r['skill_id']=='corpus-research'],
            max_calls=1,max_input_tokens=200000,confirmed=True)
        call,_=research.execute();release=research.service.accept(self.f.p,research.accept(call))['id']
        raw={**self.f.raw,'research':{'release_id':release,'case_ids':['case-a'],'selection_reason':'参考动作承担信息的方式'}}
        self.base=self.runner.prepare(self.f.p,self.f.b,raw,model='fixture-model')
        self.service=SceneVoice(self.f.lib,self.registry,self.runtime)
        self.scope=self.service.prepare(self.base,model='fixture-model',budget=BUDGET)
        self.assertNotIn('external_research',canonical(self.scope.record['skill_context']['inputs']))
        voice,events=self.execute();self.assertTrue(events[-1]['experiment_eligible'])
        scope=self.runner.prepare(self.f.p,self.f.b,{**raw,'voice_call_id':voice.call['id']},model='fixture-model')
        adapter=SubscriptionTextAdapter(transport=httpx.MockTransport(lambda req:httpx.Response(200,
            headers={'content-type':'text/event-stream'},stream=StreamFixture(canonical(candidate(scope.record['skill_context']['inputs']))))))
        draft=self.runner.execution(scope,self.runtime,self.policy,adapter,profile_id=self.profile,run_id=uid(),request_key=uid())
        async def run():return [e async for e in draft.stream()]
        self.assertTrue(asyncio.run(run())[-1]['experiment_eligible'])
        edits=SceneRevision(self.f.lib,self.registry)
        review=edits.prepare(self.runtime,draft.call['id'],stage='review',model='fixture-model',budget=BUDGET)
        self.assertTrue(edits.recheck(self.runtime,review))
        research.service.withdraw(self.f.p,release,{'request_id':uid(),'reason':'撤回测试','confirmed':True})
        with self.assertRaises(LibraryError):self.service.recheck(self.scope)
        with self.assertRaises(LibraryError):edits.recheck(self.runtime,review)

    def test_different_scene_and_changed_memory_reject_old_voice(self):
        execution,_=self.execute()
        with self.assertRaises(LibraryError):
            self.runner.prepare(self.f.p,self.f.b,{**self.f.raw,'scene_intent':'换一场冲突','voice_call_id':execution.call['id']},model='fixture-model')
        self.f.f.f.withdraw()
        with self.assertRaises(LibraryError): self.service.resolve(self.runtime,execution.call['id'],self.base)

    def test_disabled_voice_revokes_draft_source(self):
        execution,_=self.execute()
        scope=self.runner.prepare(self.f.p,self.f.b,{**self.f.raw,'voice_call_id':execution.call['id']},model='fixture-model')
        self.runtime.disable(self.voice_key)
        with self.assertRaises(LibraryError): self.runner.recheck(scope)

    def test_no_characters_does_not_invent_voice(self):
        empty=fixtures.SceneRunnerTests(); empty.setUp(); self.addCleanup(empty.doCleanups)
        with self.assertRaises(LibraryError): SceneVoice(empty.lib,empty.registry).prepare(empty.prepare(),model='fixture-model',budget=BUDGET)


if __name__=='__main__': unittest.main()
