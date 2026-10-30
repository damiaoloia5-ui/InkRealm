import asyncio
import copy
import unittest
from engine.library import LibraryError
from engine.research_comparison import ResearchComparison
from engine.preference_comparison import PreferenceComparison
from engine.scene_candidates import SceneCandidates
from tests.test_preference_comparison import uid
from tests import test_scene_research as fixtures


class ResearchComparisonTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.SceneResearchTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        f=self.f;self.chapter=f.lib.create_chapter(f.p,'合成第一章')
        self.service=ResearchComparison(f.lib,f.runtime,f.registry)
        self.request={'request_id':uid(),'title':'案例有无对照','chapter_id':self.chapter,'profile_id':f.profile,
            'model':'fixture-model','scene':{**f.raw,'research':f.choice},'confirmed':True}

    def create(self):
        result=self.service.create(self.f.p,self.request)
        self.assertEqual(result,self.service.create(self.f.p,self.request));return result['id']

    def prepare(self,scene):
        return self.f.runner.prepare(self.f.p,self.f.branch,scene,model='fixture-model')

    def run_arm(self,key,arm):
        f=self.f;report=self.service.report(f.p,key)
        scope=self.prepare(report['arms'][arm]['scene']);execution=f.execution(scope)
        self.service.bind(f.p,{'comparison_id':key,'arm':arm},execution.call['id'],scope.record)
        async def run():return [e async for e in execution.stream()]
        self.assertEqual(asyncio.run(run())[-1]['type'],'completed')
        saved=SceneCandidates(f.lib,f.registry,f.runtime).save(f.p,self.chapter,execution.call['id'],version_id=uid())
        self.service.outcome(f.p,key,{'request_id':uid(),'arm':arm,'status':'completed','version_id':saved['version_id'],
            'note':'合成完整结果','confirmed':True})
        return execution

    def test_only_research_differs_and_blind_review_does_not_enable_knowledge(self):
        f=self.f;key=self.create();report=self.service.report(f.p,key)
        on=self.prepare(report['arms']['enabled']['scene']).record
        off=self.prepare(report['arms']['disabled']['scene']).record
        self.assertEqual(on['preference_snapshot'],off['preference_snapshot'])
        a=copy.deepcopy(on['skill_context']['inputs']);b=copy.deepcopy(off['skill_context']['inputs'])
        self.assertIn('external_research',a['context_material']);a['context_material'].pop('external_research')
        a.pop('context_hash');b.pop('context_hash');self.assertEqual(a,b)
        self.run_arm(key,'enabled');self.run_arm(key,'disabled');pair=self.service.pair(f.p,key)
        self.assertEqual(set(pair),{'texts','pair_hash'})
        req={'request_id':uid(),'pair_hash':pair['pair_hash'],'choice':'tie','reviewer':'合成评审',
            'reason':'流程测试不证明效果','research_misapplied':True,'factual_regression':False,
            'author_edit_seconds':{'A':10,'B':20},'confirmed':True}
        self.assertEqual(self.service.review(f.p,key,req),self.service.review(f.p,key,req))
        report=self.service.report(f.p,key);self.assertEqual(report['conclusion'],'tie')
        self.assertFalse(report['automatic_knowledge_change']);self.assertFalse(report['default_release_allowed'])
        self.assertTrue(report['review']['research_misapplied'])
        self.assertEqual(PreferenceComparison(f.lib,f.runtime,f.registry).list(f.p),[])

    def test_missing_case_and_foreign_or_reused_condition_rejected(self):
        f=self.f
        with self.assertRaises(LibraryError):self.service.create(f.p,{**self.request,'scene':f.raw})
        key=self.create();report=self.service.report(f.p,key);scope=self.prepare(report['arms']['disabled']['scene'])
        execution=f.execution(scope)
        with self.assertRaises(LibraryError):self.service.bind(f.p,{'comparison_id':key,'arm':'enabled'},execution.call['id'],scope.record)
        with self.assertRaises(LibraryError):self.service.report('foreign',key)
        self.service.bind(f.p,{'comparison_id':key,'arm':'disabled'},execution.call['id'],scope.record)
        with self.assertRaises(LibraryError):self.service.bind(f.p,{'comparison_id':key,'arm':'disabled'},uid(),scope.record)

    def test_withdrawal_blocks_dispatch_and_cancelled_pair_cannot_be_read(self):
        f=self.f;key=self.create();scope=f.prepare();f.withdraw()
        with self.assertRaises(LibraryError):f.execution(scope)
        for arm in ('enabled','disabled'):
            self.service.outcome(f.p,key,{'request_id':uid(),'arm':arm,'status':'cancelled','note':'取消合成实验','confirmed':True})
        with self.assertRaises(LibraryError):self.service.pair(f.p,key)
        self.assertEqual(self.service.report(f.p,key)['arms']['enabled']['actual_input_tokens'],0)
