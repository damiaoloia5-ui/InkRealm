import asyncio
import unittest
import uuid
from unittest.mock import patch
from copy import deepcopy

from engine.library import LibraryError, RevisionConflict
from engine.preferences import PreferenceStore
from engine.preference_comparison import PreferenceComparison
from engine.scene_candidates import SceneCandidates
from engine.skill_registry import digest


def uid(): return uuid.uuid4().hex


class PreferenceComparisonTests(unittest.TestCase):
    def setUp(self):
        from tests.test_scene_runner import SceneRunnerTests
        self.f=SceneRunnerTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        f=self.f;self.chapter=f.lib.create_chapter(f.p,'第一章')
        version=f.lib.add_version(f.p,self.chapter,'甲把信藏进袖口。'.encode())
        self.preferences=PreferenceStore(f.lib)
        event=self.preferences.record_event(f.p,event_id=uid(),chapter_id=self.chapter,document_version=version['id'],
            actor='author',action='requested',reason='用具体动作承载心理',before={'version_id':version['id'],'start':0,'end':1,'hash':digest('甲')})
        self.preference=self.preferences.propose(f.p,preference_id=uid(),rule_text='用具体动作承载心理，不替读者解释情绪。',
            scope={'level':'project'},event_refs=[event['id']],proposed_by='author')
        self.preferences.change(f.p,preference_id=self.preference['id'],operation='activate',expected_revision=0,
            proposal_hash=self.preference['fingerprint'],confirmed_scope=self.preference['payload']['scope'],actor='author',
            reason='合成作者确认',request_id=uid(),author_confirmed=True)
        self.service=PreferenceComparison(f.lib,f.runtime,f.registry)
        self.request={'request_id':uid(),'title':'合成偏好对照','chapter_id':self.chapter,'profile_id':f.profile,
            'model':'fixture-model','scene':f.raw,'confirmed':True}

    def create(self):
        result=self.service.create(self.f.p,self.request)
        self.assertEqual(result,self.service.create(self.f.p,self.request))
        return result['id']

    def test_legacy_plan_missing_optional_scene_fields_retries_without_rewriting(self):
        event=self.f.runtime._event
        def legacy(db,kind,entity,detail):
            value=deepcopy(detail)
            if kind=='preference_compare_created':
                for key in ('research','hotspots'):
                    value['request']['scene'].pop(key,None)
            return event(db,kind,entity,value)
        with patch.object(self.f.runtime,'_event',side_effect=legacy):
            result=self.service.create(self.f.p,self.request)
        with self.f.runtime._transaction() as db:
            before=[tuple(r) for r in db.execute('SELECT * FROM lifecycle_events')]
        self.assertEqual(self.service.create(self.f.p,self.request),result)
        with self.assertRaises(RevisionConflict):
            self.service.create(self.f.p,{**self.request,'title':'真正不同的内容'})
        with self.f.runtime._transaction() as db:
            self.assertEqual(before,[tuple(r) for r in db.execute('SELECT * FROM lifecycle_events')])

    def run_arm(self, comparison, arm, *, record=True):
        f=self.f;report=self.service.report(f.p,comparison)
        scope=f.prepare(report['arms'][arm]['scene']);execution=f.execution(scope)
        self.service.bind(f.p,{'comparison_id':comparison,'arm':arm},execution.call['id'],scope.record)
        async def collect():return [e async for e in execution.stream()]
        self.assertEqual(asyncio.run(collect())[-1]['type'],'completed')
        saved=SceneCandidates(f.lib,f.registry,f.runtime).save(f.p,self.chapter,execution.call['id'],version_id=uid())
        payload={'request_id':uid(),'arm':arm,'status':'completed','version_id':saved['version_id'],'note':'合成条件','confirmed':True}
        if record: self.assertEqual(self.service.outcome(f.p,comparison,payload),self.service.outcome(f.p,comparison,payload))
        return execution,saved

    def test_only_preference_rules_differ_and_reading_does_not_change_author_rules(self):
        f=self.f;comparison=self.create();before=self.preferences.state(f.p)
        report=self.service.report(f.p,comparison)
        on=f.prepare(report['arms']['enabled']['scene']).record;off=f.prepare(report['arms']['disabled']['scene']).record
        self.assertEqual(on['preference_snapshot'],off['preference_snapshot'])
        self.assertEqual(on['skill_context']['inputs']['context_material'],off['skill_context']['inputs']['context_material'])
        self.assertIn('用具体动作承载心理，不替读者解释情绪。',on['skill_context']['inputs']['author_constraints'])
        self.assertNotIn('用具体动作承载心理，不替读者解释情绪。',off['skill_context']['inputs']['author_constraints'])
        self.assertIn('父亲的身份不能在第一章揭示。',off['skill_context']['inputs']['author_constraints'])
        self.run_arm(comparison,'enabled');self.run_arm(comparison,'disabled')
        pair=self.service.pair(f.p,comparison)
        self.assertEqual(set(pair),{'texts','pair_hash'})
        review={'request_id':uid(),'pair_hash':pair['pair_hash'],'choice':'neither','reviewer':'合成作者','reason':'只测流程',
            'preference_misapplied':True,'factual_regression':False,'author_edit_seconds':{'A':30,'B':40},'confirmed':True}
        self.service.review(f.p,comparison,review)
        self.assertEqual(self.service.review(f.p,comparison,review),{'id':review['request_id']})
        final=self.service.report(f.p,comparison)
        self.assertEqual(final['conclusion'],'neither');self.assertFalse(final['default_release_allowed'])
        self.assertEqual(self.preferences.state(f.p),before)
        self.assertEqual(final['planned_calls'],2)
        with self.assertRaises(RevisionConflict):self.service.review(f.p,comparison,{**review,'request_id':uid()})

    def test_wrong_condition_duplicate_call_and_foreign_candidate_rejected(self):
        f=self.f;comparison=self.create();scope=f.prepare()
        execution=f.execution(scope)
        with self.assertRaises(LibraryError):self.service.bind(f.p,{'comparison_id':comparison,'arm':'disabled'},execution.call['id'],scope.record)
        binding={'comparison_id':comparison,'arm':'enabled'}
        self.service.bind(f.p,binding,execution.call['id'],scope.record)
        self.assertEqual(self.service.bind(f.p,binding,execution.call['id'],scope.record)['call_id'],execution.call['id'])
        with self.assertRaises(RevisionConflict):self.service.bind(f.p,binding,uid(),scope.record)
        with self.assertRaises(LibraryError):self.service.report('foreign',comparison)
        payload={'request_id':uid(),'arm':'enabled','status':'completed','version_id':uid(),'note':'不能伪造','confirmed':True}
        with self.assertRaises(LibraryError):self.service.outcome(f.p,comparison,payload)

    def test_cancelled_and_failed_attempts_remain_and_pair_is_unavailable(self):
        f=self.f;comparison=self.create()
        first={'request_id':uid(),'arm':'enabled','status':'cancelled','note':'未派发就取消','confirmed':True}
        self.service.outcome(f.p,comparison,first)
        scope=f.prepare(self.service.report(f.p,comparison)['arms']['disabled']['scene']);execution=f.execution(scope)
        self.service.bind(f.p,{'comparison_id':comparison,'arm':'disabled'},execution.call['id'],scope.record)
        f.runtime.dispatch(f.registry,execution.context,execution.call['id']);f.runtime.finish(execution.call['id'],'failed')
        self.service.outcome(f.p,comparison,{'request_id':uid(),'arm':'disabled','status':'failed','note':'合成失败','confirmed':True})
        report=self.service.report(f.p,comparison)
        self.assertEqual(report['planned_calls'],2)
        self.assertEqual(report['arms']['enabled']['actual_input_tokens'],0)
        self.assertIsNone(report['arms']['disabled']['actual_input_tokens'])
        with self.assertRaises(LibraryError):self.service.pair(f.p,comparison)
        with self.assertRaises(RevisionConflict):self.service.outcome(f.p,comparison,{**first,'request_id':uid()})

    def test_preference_revocation_stales_frozen_generation_without_network(self):
        f=self.f;comparison=self.create();scope=f.prepare(self.service.report(f.p,comparison)['arms']['disabled']['scene'])
        execution=f.execution(scope)
        self.service.bind(f.p,{'comparison_id':comparison,'arm':'disabled'},execution.call['id'],scope.record)
        self.preferences.change(f.p,preference_id=self.preference['id'],operation='revoke',expected_revision=1,
            proposal_hash=self.preference['fingerprint'],confirmed_scope=self.preference['payload']['scope'],actor='author',
            reason='合成撤回',request_id=uid(),author_confirmed=True)
        async def collect():return [e async for e in execution.stream()]
        with self.assertRaises(LibraryError):asyncio.run(collect())
        self.assertEqual(f.sent,[])
        with self.assertRaises(LibraryError):self.service.create(f.p,{**self.request,'request_id':uid()})

    def test_confirmation_unknown_fields_changed_plan_and_voice_confound_rejected(self):
        f=self.f
        for changes in ({'confirmed':False},{'extra':'unsafe'},{'scene':{**f.raw,'voice_call_id':uid()}}):
            with self.assertRaises((LibraryError,ValueError)):self.service.create(f.p,{**self.request,**changes})
        comparison=self.create()
        with self.assertRaises(RevisionConflict):self.service.create(f.p,{**self.request,'title':'另一个计划'})
        original=f.prepare().record
        self.assertNotIn('preferences_enabled',original['request'])
        self.assertEqual(len(self.service.list(f.p)),1)

    def test_saved_candidates_cannot_be_swapped_between_conditions(self):
        f=self.f;comparison=self.create()
        _,enabled=self.run_arm(comparison,'enabled',record=False)
        _,disabled=self.run_arm(comparison,'disabled',record=False)
        request={'request_id':uid(),'arm':'enabled','status':'completed','version_id':disabled['version_id'],'note':'错配结果','confirmed':True}
        with self.assertRaises(LibraryError):self.service.outcome(f.p,comparison,request)
        self.service.outcome(f.p,comparison,{**request,'version_id':enabled['version_id']})
        self.assertEqual(self.service.report(f.p,comparison)['arms']['enabled']['outcome']['version_id'],enabled['version_id'])

    def test_authenticated_api_freezes_plan_and_keeps_cancelled_results(self):
        import shutil
        from fastapi.testclient import TestClient
        from engine.app import create_app
        f=self.f;root=f.root/'api'
        shutil.copytree(f.lib.directory,root/'formal-library');shutil.copytree(f.runtime.directory,root/'formal-runtime')
        with TestClient(create_app(root,'fixture-session',49123),base_url='http://127.0.0.1:49123',
                headers={'Authorization':'Bearer fixture-session','Origin':'http://tauri.localhost'}) as client:
            base='/workspace/studio/projects/'+f.p+'/preference-comparisons'
            created=client.post(base,json=self.request);self.assertEqual(created.status_code,200,created.text)
            comparison=created.json()['id']
            self.assertEqual(created.json(),client.post(base,json=self.request).json())
            self.assertEqual(client.get(base,headers={'Authorization':''}).status_code,401)
            self.assertEqual(len(client.get(base).json()),1)
            request={'request_id':uid(),'arm':'enabled','status':'cancelled','note':'合成取消','confirmed':True}
            self.assertEqual(client.post(base+'/'+comparison+'/outcomes',json=request).status_code,200)
            self.assertEqual(client.get(base+'/'+comparison).json()['arms']['enabled']['outcome']['status'],'cancelled')
            self.assertGreaterEqual(client.get(base+'/'+comparison+'/pair').status_code,400)
