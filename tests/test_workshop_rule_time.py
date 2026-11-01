import unittest
from engine.world_store import WorldStore
from tests import test_story_workshop as fixture
from tests.test_world_store import card
from tests.test_scene_runner import uid


class RuleTimeTests(unittest.TestCase):
    def test_future_expired_unknown_and_active_rule_have_distinct_outcomes(self):
        f=fixture.WorkshopTests();f.setUp();self.addCleanup(f.doCleanups)
        store=WorldStore(f.lib)
        rule={'action':'进入封锁区','prerequisite':'通行证','limit':'封锁期间禁止通行','cost':'无','exception':'无',
            'scope':'封锁期间','forbidden_action_tags':['进入封锁区']}
        world=store.save(f.project,f.branch,{'request_id':uid(),'parent_id':None,'expected_revision':0,'base_revision':0,'memory_revision':0,
            'document':{'cards':[card(rule=rule,story={'axis':'main','start':10,'end':20,'label':'封锁期间'})]}})
        p=store.preview(f.project,f.branch,world['id'])
        store.select(f.project,f.branch,{'request_id':uid(),'version_id':world['id'],'expected_revision':0,'preview_hash':p['preview_hash'],'note':'已核对时间','confirmed':True})
        for when,blocked in [(5,False),(10,True),(19,True),(20,False),(None,True)]:
            with self.subTest(when=when):
                unit=fixture.unit();unit['action_sequence']=['进入封锁区']
                unit['story_time']={'axis':'main' if when is not None else None,'start':when,'end':None,'label':'待核对' if when is None else str(when)}
                saved=f.candidate(candidate=unit)
                p=f.service.adoption_preview(f.project,saved['id'],unit['id'])
                self.assertEqual(bool(p['blockers']),blocked,p)
