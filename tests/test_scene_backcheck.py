import copy
import unittest

from engine.context_builder import ContextBlocked
from engine.library import LibraryError
from engine.scene_backcheck import SceneBackcheck
from engine.skill_outputs import SourceText
from tests import test_scene_runner as fixtures
from tests.test_scene_runner import uid


class SceneBackcheckTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.PublishedSceneRunnerTests(); self.f.setUp(); self.addCleanup(self.f.doCleanups)
        self.memory_fixture=self.f.f.f
        self.obj={'id':uid(),'kind':'entity','entity_type':'object','name':'铜符'}
        self.fact={**copy.deepcopy(self.memory_fixture.fact),'id':uid(),'subject_id':self.obj['id'],
            'predicate':'持有人','value':'甲','object_id':self.memory_fixture.hero['id']}
        self.memory_fixture.apply([self.obj,self.fact]); self.ready()
        self.service=SceneBackcheck(self.f.lib)

    def ready(self):
        self.f.f.reviewed(); self.f.f.publish()
        state=self.memory_fixture.memory.state(self.f.p,self.f.b)
        self.f.raw['context_request']['query']['memory_revision']=state['memory_revision']

    def scan(self,text='甲把铜符交给乙。'):
        root=self.f.prepare().record
        return self.service.scan(root,SourceText('candidate','version',text))

    def test_unplanned_object_is_recalled_without_reading_whole_book(self):
        root=self.f.prepare().record
        self.assertNotIn(self.fact['id'],str(root['skill_context']['inputs']['context_material']))
        report=self.scan()
        self.assertEqual(report['author_only']['unplanned_entity_ids'],[self.obj['id']])
        self.assertIn(self.fact['id'],{r['id'] for r in report['model_context']['facts']})
        self.assertEqual(report['semantic_status'],'not_verified')
        self.assertFalse(report['model_hints']['unknown_names_detected'])

    def test_character_policy_does_not_expand_author_facts_or_identity_mapping(self):
        self.f.raw['context_request']['query'].update(policy='character',character_id=self.memory_fixture.hero['id'],entity_ids=[])
        report=self.scan()
        self.assertIsNone(report['model_context'])
        self.assertNotIn(self.obj['id'],str(report['model_hints']))
        self.assertNotIn(self.fact['id'],str(report['model_hints']))

    def test_same_name_is_not_automatically_one_identity(self):
        other={**self.obj,'id':uid()}; self.memory_fixture.apply([other]); self.ready()
        report=self.scan()
        self.assertTrue(report['author_only']['unresolved'])
        self.assertEqual(report['author_only']['unplanned_entity_ids'],[])
        self.assertIsNone(report['model_context'])

    def test_unregistered_name_is_not_claimed_as_fully_checked(self):
        report=self.scan('乙听见一个陌生人叫小陈。')
        self.assertEqual(report['model_hints']['mentions'],[])
        self.assertFalse(report['model_hints']['unknown_names_detected'])
        self.assertEqual(report['semantic_status'],'not_verified')

    def test_changed_memory_rejects_old_scan_basis(self):
        root=self.f.prepare().record; self.memory_fixture.withdraw()
        with self.assertRaises(LibraryError): self.service.scan(root,SourceText('candidate','version','甲取铜符。'))

    def test_mentions_and_document_size_are_bounded(self):
        with self.assertRaises(ContextBlocked): self.scan('铜符。'*257)
        with self.assertRaises(LibraryError): self.scan('字'*200001)


if __name__=='__main__': unittest.main()
