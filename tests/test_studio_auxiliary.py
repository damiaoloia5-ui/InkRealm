import asyncio
import unittest
from unittest.mock import patch

import httpx
from engine.studio_auxiliary import StudioAuxiliary
from engine.skill_runtime import SkillRuntime
from engine.skill_registry import SkillRegistry, canonical
from engine.model_adapter import SubscriptionTextAdapter
from engine.library import LibraryError
from tests import test_memory_extraction as fixture
from tests.test_scene_runner import uid, BUDGET
from tests.test_skill_execution import SubscriptionPolicyFixture, StreamFixture
from tests.test_plans import fixture_plan


class AuxiliaryTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.ExtractionTests(); self.f.setUp(); self.addCleanup(self.f.doCleanups)
        self.registry = SkillRegistry(fixture.ROOT); self.runtime = SkillRuntime(self.f.lib.directory.parent / 'runtime')
        rows = self.runtime.register(self.registry)
        self.profile = self.runtime.authorize(self.registry, project_id=self.f.project, task_types=['memory_extract', 'story_planning'],
            models=['fixture-model'], skill_keys=[r['key'] for r in rows if r['skill_id'] in ('canon-propose', 'story-planning')],
            max_calls=5, max_input_tokens=500000, confirmed=True)
        self.service = StudioAuxiliary(self.f.lib, self.registry, self.runtime); self.policy = SubscriptionPolicyFixture()

    def prepare(self, stage='memory', **kwargs):
        if stage == 'memory': kwargs = {'chapter_id': self.f.chapter, 'version_id': self.f.version['id'], 'existing_ids': [self.f.hero['id']], **kwargs}
        return self.service.prepare(self.f.project, self.f.branch, stage=stage, model='fixture-model', budget=BUDGET, **kwargs)

    def execute(self, scope, raw):
        adapter = SubscriptionTextAdapter(transport=httpx.MockTransport(lambda request: httpx.Response(200,
            headers={'content-type': 'text/event-stream'}, stream=StreamFixture(canonical(raw)))))
        execution = self.service.execution(scope, self.runtime, self.policy, adapter, profile_id=self.profile, request_key=uid())
        async def run(): return [e async for e in execution.stream()]
        events = asyncio.run(run()); self.assertEqual(events[-1]['type'], 'completed', events)
        return execution.call['id']

    def test_memory_preparation_stable_and_acceptance_retry_after_revision(self):
        scope = self.prepare(); self.assertEqual(scope.encoded, self.prepare().encoded)
        call = self.execute(scope, self.f.candidate())
        args = {'selected_ids': ['2' * 32], 'author_confirmed': True}
        result = self.service.accept_memory(self.f.project, call, **args)
        self.assertEqual(result, self.service.accept_memory(self.f.project, call, **args))
        with self.assertRaises(LibraryError): self.service.result(self.f.project, call)

    def test_plan_keeps_direction_unselected_and_saves_source_call(self):
        scope = self.prepare('planning', seed='一封来自失踪父亲的信', audience='悬疑读者')
        plan = fixture_plan(); plan.update(chosen_direction_id=None, arcs=[], chapters=[], audience='悬疑读者')
        call = self.execute(scope, {'plan_candidate': plan}); version_id = uid()
        version = self.service.save_plan(self.f.project, call, version_id=version_id)
        self.assertEqual(version['source_run_id'], call)
        self.assertIsNone(version['content']['chosen_direction_id'])
        self.assertEqual(version, self.service.save_plan(self.f.project, call, version_id=version_id))

    def test_old_source_and_wrong_project_cannot_accept(self):
        scope = self.prepare(); call = self.execute(scope, self.f.candidate())
        other = self.f.lib.create_project('另一本')
        with self.assertRaises(LibraryError): self.service.accept_memory(other, call, selected_ids=['2' * 32], author_confirmed=True)
        self.runtime.stop_experiment(self.profile)
        with self.assertRaises(LibraryError): self.service.accept_memory(self.f.project, call, selected_ids=['2' * 32], author_confirmed=True)
