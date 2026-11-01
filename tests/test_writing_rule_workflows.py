import asyncio
import unittest
from engine.writing_rules import WritingRules
from engine.scene_runner import SceneRunner, SceneRunRequest
from engine.scene_revision import SceneRevision
from engine.studio_auxiliary import StudioAuxiliary
from engine.library import LibraryError
from tests import test_scene_runner as fixtures


class WritingRuleWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.SceneRunnerTests(); self.f.setUp(); self.addCleanup(self.f.doCleanups)
        self.rules = WritingRules(self.f.lib, self.f.runtime)
        self.profile = {'genre': '都市高武', 'urban_opening': True, 'rules': [
            {'key': 'review_only', 'instruction': '检查旅行中的关系变化是否有行为依据', 'stages': ['review']},
            {'key': 'keep_silence', 'instruction': '保留人物沉默的原意', 'stages': ['revision']}]}
        self.saved = self.rules.save(self.f.p, {'request_id': fixtures.uid(), 'expected_revision': 0, 'profile': self.profile})
        self.runner = SceneRunner(self.f.lib, self.f.registry, self.f.runtime)

    def scope(self):
        return self.runner.prepare(self.f.p, self.f.b, {**self.f.raw, 'writing_rules_id': self.saved['id']}, model='fixture-model')

    def test_rule_free_request_keeps_legacy_shape_and_does_not_load_current(self):
        request = SceneRunRequest.model_validate(self.f.raw)
        self.assertNotIn('writing_rules_id', request.serialized_request())
        scope = self.runner.prepare(self.f.p, self.f.b, self.f.raw, model='fixture-model')
        self.assertNotIn('writing_rules_snapshot', scope.record)

    def test_draft_scope_contains_only_applicable_rules_and_pins_version(self):
        scope = self.scope(); r = scope.record
        constraints = r['skill_context']['inputs']['author_constraints']
        self.assertTrue(any('五百' in c for c in constraints))
        self.assertFalse(any('旅行中的关系变化' in c for c in constraints))
        self.assertEqual(r['writing_rules_snapshot']['version_id'], self.saved['id'])
        self.rules.save(self.f.p, {'request_id': fixtures.uid(), 'expected_revision': 1, 'profile': {'genre': '日常'}})
        self.assertTrue(self.runner.recheck(scope))
        self.assertEqual(self.scope().encoded, scope.encoded)

    def test_new_profile_during_generation_keeps_existing_result_valid(self):
        scope = self.scope()
        def change():
            self.rules.save(self.f.p, {'request_id': fixtures.uid(), 'expected_revision': 1, 'profile': {'genre': '悬疑'}})
        execution = self.f.execution(scope, change)
        async def run(): return [e async for e in execution.stream()]
        result = asyncio.run(run())
        self.assertTrue(result[-1]['experiment_eligible'], result[-1])
        review = SceneRevision(self.f.lib, self.f.registry).prepare(self.f.runtime, execution.call['id'], stage='review', model='fixture-model', budget=fixtures.BUDGET)
        inputs = review.record['skill_context']['inputs']
        self.assertEqual(inputs['writing_rules_snapshot']['version_id'], self.saved['id'])
        self.assertTrue(any('旅行中的关系变化' in c for c in inputs['author_constraints']))
        self.assertFalse(any('保留人物沉默' in c for c in inputs['author_constraints']))
        self.assertEqual(inputs['opening_check_range']['algorithm'], 'visible_codepoints_v1')
        self.assertIn('父亲的身份不能在第一章揭示。', inputs['author_constraints'])

    def test_planning_constraints_are_pinned_without_extending_output_contract(self):
        service = StudioAuxiliary(self.f.lib, self.f.registry, self.f.runtime)
        scope = service.prepare(self.f.p, self.f.b, stage='planning', seed='保留书信矛盾', audience='喜欢关系故事的读者',
            model='fixture-model', budget=fixtures.BUDGET, writing_rules_id=self.saved['id'])
        self.assertEqual(scope.record['writing_rules_snapshot']['version_id'], self.saved['id'])
        self.assertTrue(any('五百' in c for c in scope.record['inputs']['author_constraints']))
        self.rules.save(self.f.p, {'request_id': fixtures.uid(), 'expected_revision': 1, 'profile': {'genre': '日常'}})
        service.recheck(scope)

    def test_explicit_rule_conflict_stops_preparation_before_model_reservation(self):
        rules = [{'key': 'a', 'instruction': '保留沉默', 'mode': 'require', 'stages': ['draft']},
                 {'key': 'b', 'instruction': '保留沉默', 'mode': 'avoid', 'stages': ['draft']}]
        saved = self.rules.save(self.f.p, {'request_id': fixtures.uid(), 'expected_revision': 1, 'profile': {'genre': '日常', 'rules': rules}})
        with self.assertRaises(LibraryError):
            self.runner.prepare(self.f.p, self.f.b, {**self.f.raw, 'writing_rules_id': saved['id']}, model='fixture-model')
        with self.f.runtime._transaction() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM skill_calls').fetchone()[0], 0)
