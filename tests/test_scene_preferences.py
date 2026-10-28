import asyncio
import unittest

from engine.library import LibraryError
from engine.preferences import PreferenceStore
from tests import test_scene_runner as fixture
from tests.test_scene_runner import uid


class ScenePreferenceTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.SceneRunnerTests(); self.f.setUp(); self.addCleanup(self.f.doCleanups)
        self.store=PreferenceStore(self.f.lib)
        self.c=self.f.lib.create_chapter(self.f.p,'偏好来源')
        self.v=self.f.lib.add_version(self.f.p,self.c,'保留原句'.encode())
        self.event=self.store.record_event(self.f.p,event_id=uid(),chapter_id=self.c,document_version=self.v['id'],
            actor='author',action='requested',reason='保留含混的回应，不代替人物解释。')

    def rule(self,scope,**changes):
        return self.store.propose(self.f.p,preference_id=uid(),rule_text='保留有意义的犹豫。',scope=scope,
            event_refs=[self.event['id']],proposed_by='author',**changes)

    def change(self,rule,operation='activate'):
        self.store.change(self.f.p,preference_id=rule['id'],operation=operation,
            expected_revision=self.store.state(self.f.p)['revision'],proposal_hash=rule['fingerprint'],
            confirmed_scope=rule['payload']['scope'],actor='author',reason='确认作用范围。',request_id=uid(),author_confirmed=True)

    def test_only_confirmed_matching_rules_are_recalled_and_sorted(self):
        global_rule=self.rule({'level':'project'}); local=self.rule({'scenes':['chapter-a']})
        foreign=self.rule({'entities':['other-person']}); proposed=self.rule({'level':'project'})
        for rule in (global_rule,local,foreign): self.change(rule)
        scope=self.f.prepare().record
        self.assertEqual([r['id'] for r in scope['preference_snapshot']['included']],[local['id'],global_rule['id']])
        self.assertNotIn(proposed['id'],str(scope['preference_snapshot']))
        self.assertIn('写作偏好',str(scope['skill_context']['inputs']['author_constraints']))
        other=self.f.lib.create_project('另一部')
        self.assertEqual(self.store.recall(other,{'scenes':['chapter-a']})['included'],[])

    def test_revoke_invalidates_prepared_scope_and_completed_candidate(self):
        rule=self.rule({'level':'project'}); self.change(rule); scope=self.f.prepare(); execution=self.f.execution(scope)
        async def run(): return [e async for e in execution.stream()]
        asyncio.run(run()); self.change(rule,'revoke')
        with self.assertRaises(LibraryError): self.f.runner.recheck(scope)
        self.assertFalse(self.f.runner.result(self.f.runtime,execution.call['id'])['workflow_current'])
        self.assertEqual(self.f.prepare().record['preference_snapshot']['included'],[])

    def test_registered_conflict_blocks_instead_of_silently_overriding(self):
        a=self.rule({'level':'project'}); b=self.rule({'level':'project'},conflicts_with=[a['id']])
        self.change(a); self.change(b)
        with self.assertRaises(LibraryError): self.f.prepare()

    def test_one_time_event_is_not_a_persistent_rule(self):
        self.assertEqual(self.f.prepare().record['preference_snapshot']['included'],[])
        self.assertEqual(self.store.state(self.f.p)['preferences'],[])


if __name__=='__main__': unittest.main()
