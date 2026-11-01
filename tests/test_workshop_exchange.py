import base64
import copy
import unittest
from engine.workshop_exchange import WorkshopExchange
from engine.library import LibraryError
from engine.skill_registry import canonical
from engine.plans import PlanStore
from tests import test_story_workshop as fixture
from tests.test_scene_runner import uid


class UnitExchangeTests(unittest.TestCase):
    def setUp(self):
        f=fixture.WorkshopTests();f.setUp();self.addCleanup(f.doCleanups);self.f=f
        self.service=WorkshopExchange(f.lib,f.registry,f.runtime)

    def source(self,package):
        return {'filename':'unit.json','source_namespace':'作者单元包','content_base64':base64.b64encode(canonical(package).encode()).decode()}

    def test_roundtrip_independent_candidate_no_authority(self):
        f=self.f;old=f.candidate();package=self.service.export(f.project,old['id'])
        self.assertNotIn('context',package['payload']);self.assertNotIn('call_id',package['payload'])
        other=f.lib.create_project('另一本');source=self.source(package);preview=self.service.preview(other,source)
        self.assertNotEqual(preview['output']['candidates'][0]['id'],'quiet-visit')
        request=source|{'request_id':uid(),'preview_hash':preview['preview_hash'],'confirmed':True,'note':'核对自有方案引用'}
        saved=self.service.save(other,request);self.assertEqual(saved,self.service.save(other,request));self.assertEqual(saved['origin'],'author')
        self.assertEqual(f.lib.list_chapters(other),[])
        with f.lib.connection() as db:branch=f.lib.project(db,other)['branch_id']
        self.assertIsNone(PlanStore(f.lib).state(other,branch)['selected'])

    def test_corrupt_unknown_and_unmapped_ref_stay_blocked(self):
        from engine.world_store import WorldStore
        from tests.test_world_store import card
        f=self.f;entity=uid();store=WorldStore(f.lib)
        world=store.save(f.project,f.branch,{'request_id':uid(),'parent_id':None,'expected_revision':0,'base_revision':0,'memory_revision':0,'document':{'cards':[card(entity)]}})
        p=store.preview(f.project,f.branch,world['id']);store.select(f.project,f.branch,{'request_id':uid(),'version_id':world['id'],'expected_revision':0,'preview_hash':p['preview_hash'],'note':'确认人物','confirmed':True})
        candidate=fixture.unit();candidate['expected_changes'][0]['entity_ids']=[entity]
        old=f.candidate(candidate=candidate);package=self.service.export(f.project,old['id']);other=f.lib.create_project('新作')
        source=self.source(package);p=self.service.preview(other,source)
        self.assertEqual(p['unmapped_entities'],[entity]);self.assertTrue(p['output']['candidates'][0]['unresolved'])
        saved=self.service.save(other,source|{'request_id':uid(),'preview_hash':p['preview_hash'],'confirmed':True,'note':'保留缺口'})
        self.assertTrue(f.service.adoption_preview(other,saved['id'],saved['output']['candidates'][0]['id'])['blockers'])
        damaged=copy.deepcopy(package);damaged['payload']['goal']='换掉'
        with self.assertRaises(LibraryError):self.service.preview(other,self.source(damaged))
        with self.assertRaises(LibraryError):self.service.preview(other,self.source(package)|{'entity_mapping':{entity:uid()}})
        with self.assertRaises(LibraryError):self.service.preview(other,self.source({'protocol':'future'}))

    def test_retired_target_cannot_be_reintroduced_by_import_or_candidate(self):
        from tests import test_memory_retirement as retirement
        from engine.story_workshop import StoryWorkshop
        f=retirement.RetirementTests();f.setUp();self.addCleanup(f.doCleanups)
        package=self.service.export(self.f.project,self.f.candidate()['id'])
        f.withdraw(f.request([f.hero['id']]))
        exchange=WorkshopExchange(f.lib,self.f.registry,self.f.runtime)
        with self.assertRaises(LibraryError):exchange.preview(f.p,self.source(package)|{'entity_mapping':{uid():f.hero['id']}})
        workshop=StoryWorkshop(f.lib,self.f.registry,self.f.runtime);task=self.f.task
        basis=workshop.basis(f.p,task);candidate=fixture.unit();candidate['expected_changes'][0]['entity_ids']=[f.hero['id']]
        with self.assertRaises(LibraryError):workshop.save(f.p,{'request_id':uid(),'task':task,'basis_hash':basis['basis_hash'],
            'output':{'basis_hash':basis['basis_hash'],'candidates':[candidate],'differences':[],'impacts':[],'warnings':[],'no_solution':''},'note':'不能恢复已撤回引用'})
