import copy
import unittest
from unittest.mock import patch
from engine.workshop_planning import WorkshopPlanning
from engine.workshop_contract import validate_workshop
from engine.library import LibraryError
from engine.plans import PlanStore
from engine.atlas_store import AtlasStore
from tests import test_story_workshop as fixture
from tests.test_scene_runner import uid


class PlanningTests(unittest.TestCase):
    def setUp(self):
        f=fixture.WorkshopTests();f.setUp();self.addCleanup(f.doCleanups);self.f=f
        self.service=WorkshopPlanning(f.lib,f.registry,f.runtime)

    def test_merge_choices_locks_and_stale_basis(self):
        f=self.f;left=f.candidate();right=f.candidate(candidate=fixture.unit()|{'cost':'先还旧债','failure':'暂缓调查'})
        req={'left_id':left['id'],'right_id':right['id'],'unit_id':'quiet-visit','right_fields':['cost'],'review_note':'只改变代价，保留原失败路径，核对承诺不重复。'}
        merged=self.service.merge_preview(f.project,req)
        self.assertEqual(merged['output']['candidates'][0]['cost'],'先还旧债');self.assertEqual(merged['output']['candidates'][0]['failure'],fixture.unit()['failure'])
        saved=f.service.save(f.project,{'request_id':uid(),'task':merged['task'],'basis_hash':merged['basis']['basis_hash'],'output':merged['output'],'note':req['review_note']})
        self.assertFalse(saved['is_canon']);self.assertEqual(f.lib.list_chapters(f.project),[])
        locked=f.candidate(task=f.task|{'locked_fields':['cost']})
        with self.assertRaises(LibraryError):self.service.merge_preview(f.project,req|{'left_id':locked['id']})
        preview=f.service.adoption_preview(f.project,left['id'],'quiet-visit')
        f.service.adopt(f.project,left['id'],{'request_id':uid(),'unit_id':'quiet-visit','preview_hash':preview['preview_hash'],'review_note':'采用左方案','confirmed':True})
        with self.assertRaises(LibraryError):self.service.merge_preview(f.project,req)

    def adopt(self):
        f=self.f;value=f.candidate();preview=f.service.adoption_preview(f.project,value['id'],'quiet-visit')
        f.service.adopt(f.project,value['id'],{'request_id':uid(),'unit_id':'quiet-visit','preview_hash':preview['preview_hash'],'review_note':'采用','confirmed':True})
        return PlanStore(f.lib).state(f.project,f.branch)

    def test_mapping_impacts_withdraw_keep_prose_and_retry(self):
        f=self.f;plan=self.adopt();chapter=plan['selected']['content']['chapters'][0]['id']
        real=f.lib.create_chapter(f.project,'已写正文');v=f.lib.add_version(f.project,real,'他归还了借物。'.encode());state=f.lib.acceptance_state(f.project,real)
        f.lib.accept(f.project,real,v['id'],base_revision=state['base_revision'],expected_current_version=None,candidate_hash=v['content_hash'],request_id=uid(),author_confirmed=True,review={'reviewer':'author','decision':'approved','reviewed_hash':v['content_hash']})
        req={'operation':'withdraw','unit_id':'quiet-visit','chapter_ids':[chapter]};preview=self.service.mapping_preview(f.project,req)
        self.assertEqual(preview['accepted_at_positions'][0]['id'],real)
        self.assertEqual(preview['impact']['direct'][0]['kind'],'story_units');self.assertTrue(preview['impact']['dependent'])
        request=req|{'request_id':uid(),'preview_hash':preview['preview_hash'],'confirmed':True}
        result=self.service.apply_mapping(f.project,request);self.assertEqual(result,self.service.apply_mapping(f.project,request))
        current=PlanStore(f.lib).state(f.project,f.branch)['selected']['content']
        self.assertEqual(current['story_units'],[]);self.assertEqual(len(current['chapters']),1)
        self.assertEqual(f.lib.acceptance_state(f.project,real)['current_version'],v['id'])

    def test_mapping_atomic_rollback_and_bad_refs(self):
        f=self.f;plan=self.adopt();chapter=plan['selected']['content']['chapters'][0]['id']
        req={'operation':'remap','unit_id':'quiet-visit','chapter_ids':[chapter]};preview=self.service.mapping_preview(f.project,req)
        request=req|{'request_id':uid(),'preview_hash':preview['preview_hash'],'confirmed':True}
        before=PlanStore(f.lib).versions(f.project,f.branch)
        with patch.object(self.service.plans,'select',side_effect=LibraryError('模拟事务失败')):
            with self.assertRaises(LibraryError):self.service.apply_mapping(f.project,request)
        self.assertEqual(PlanStore(f.lib).versions(f.project,f.branch),before)
        with self.assertRaises(LibraryError):self.service.mapping_preview(f.project,req|{'chapter_ids':['foreign-chapter']})

    def test_bounded_simulation_and_atlas_changes_invalidate(self):
        f=self.f;value=f.candidate();task=f.task|{'operation':'simulate','parent_id':value['id'],'unit_id':'quiet-visit','candidate_count':1,'preview_depth':2}
        b=f.service.basis(f.project,task)
        output={'basis_hash':b['basis_hash'],'candidates':[fixture.unit()],'differences':[],'warnings':[],'impacts':[],'no_solution':'','possible_steps':['可能先道歉，仍可能被拒绝','若愿意见面，再询问旧事']}
        validate_workshop(output,b['inputs'])
        with self.assertRaises(ValueError):validate_workshop(output|{'possible_steps':output['possible_steps']+['越界第三步']},b['inputs'])
        wrong=copy.deepcopy(output);wrong['candidates'][0]['success']='改成必然成功'
        with self.assertRaises(ValueError):validate_workshop(wrong,b['inputs'])
        saved=f.service.save(f.project,{'request_id':uid(),'task':task,'basis_hash':b['basis_hash'],'output':output,'note':'只预演'})
        self.assertTrue(f.service.adoption_preview(f.project,saved['id'],'quiet-visit')['blockers'])
        atlas=AtlasStore(f.lib,f.runtime);doc={'maps':[],'calendars':[],'events':[]};p=atlas.preview(f.project,doc)
        atlas.save(f.project,{'request_id':uid(),'expected_revision':0,'preview_hash':p['preview_hash'],'document':doc,'note':'设定新的空间基准','confirmed':True})
        self.assertNotEqual(f.service.basis(f.project,task)['basis_hash'],b['basis_hash'])
