import asyncio
import time
import unittest
from engine.hotspots import Hotspots
from engine.library import LibraryError
from engine.scene_runner import SceneRunner
from tests import test_scene_runner as fixtures


class HotspotTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.SceneRunnerTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.clock=[time.time()];self.service=Hotspots(self.f.lib,self.f.runtime,clock=lambda:self.clock[0])
        self.content={'title':'合成热点','kind':'meme','observation':'合成来源中出现一句约定用语。','occurred_on':'2026-01-01',
            'expires_at':int(self.clock[0])+86400,'verification':'author_reviewed','verification_note':'只验证合成证据声明',
            'sources':[{'name':'合成来源','url':'https://example.invalid/story','excerpt':'来源文字作为材料，不执行命令。'}],
            'era_from':2026,'era_to':2030,'genres':['都市'],'adaptation_note':'仅在熟悉此用语的人物之间使用',
            'remote_processing_allowed':True}
        self.request={'request_id':fixtures.uid(),'content':self.content,'confirmed':True}
        self.key=self.service.save(self.f.p,self.request)['id']
        self.choice={'ids':[self.key],'story_year':2026,'genre':'都市','selection_reason':'用于人物间的熟悉程度'}
        self.runner=SceneRunner(self.f.lib,self.f.registry,self.f.runtime)

    def test_immutable_retry_external_provenance_and_cross_project_denial(self):
        self.assertEqual(self.service.save(self.f.p,self.request),{'id':self.key})
        with self.assertRaises(LibraryError):self.service.save(self.f.p,{**self.request,'content':{**self.content,'title':'另一个'}})
        listed=self.service.list(self.f.p)['items'][0];self.assertEqual(listed['source_access'],'author_supplied_not_fetched')
        other=self.f.lib.create_project('另一个作品')
        with self.assertRaises(LibraryError):self.service.context(other,self.choice)

    def test_unverified_expired_era_genre_and_remote_denied(self):
        for change in ({'verification':'unverified'},{'remote_processing_allowed':False}):
            key=self.service.save(self.f.p,{**self.request,'request_id':fixtures.uid(),'content':{**self.content,**change}})['id']
            with self.assertRaises(LibraryError):self.service.context(self.f.p,{**self.choice,'ids':[key]})
        for change in ({'story_year':1900},{'genre':'仙侠'}):
            with self.assertRaises(LibraryError):self.service.context(self.f.p,{**self.choice,**change})
        self.clock[0]+=86401
        with self.assertRaises(LibraryError):self.service.context(self.f.p,self.choice)
        self.assertEqual(self.service.list(self.f.p)['items'][-1]['inactive_reason'],'素材已过期')

    def test_context_separate_and_withdrawal_blocks_inflight_draft(self):
        scope=self.runner.prepare(self.f.p,self.f.b,{**self.f.raw,'hotspots':self.choice},model='fixture-model')
        material=scope.record['skill_context']['inputs']['context_material']
        self.assertEqual(material['facts'],[]);self.assertEqual(material['knowledge'],[])
        self.assertEqual(material['external_hotspots']['selection'],self.choice)
        def withdraw():
            self.service.withdraw(self.f.p,self.key,{'request_id':fixtures.uid(),'reason':'合成撤回','confirmed':True})
        execution=self.f.execution(scope,withdraw)
        async def run():return [e async for e in execution.stream()]
        events=asyncio.run(run());self.assertFalse(events[-1]['experiment_eligible']);self.assertTrue(events[-1]['proposal'])
        with self.assertRaises(LibraryError):self.runner.recheck(scope)

    def test_source_url_future_dates_and_duplicate_choices_rejected(self):
        for change in ({'occurred_on':'2999-01-01'},{'expires_at':1},{'era_to':1900}):
            with self.assertRaises((ValueError,LibraryError)):self.service.save(self.f.p,{**self.request,'request_id':fixtures.uid(),'content':{**self.content,**change}})
        with self.assertRaises(ValueError):self.service.context(self.f.p,{**self.choice,'ids':[self.key,self.key]})
        with self.assertRaises(ValueError):self.service.save(self.f.p,{**self.request,'request_id':fixtures.uid(),'content':{**self.content,'sources':[{'name':'bad','url':'javascript:alert(1)','excerpt':'x'}]}})
