import asyncio
import copy
import unittest

import httpx

from engine.library import LibraryError
from engine.model_adapter import SubscriptionTextAdapter
from engine.scene_revision import SceneRevision
from engine.skill_registry import SkillError, canonical, digest
from tests import test_scene_runner as runner_fixture
from tests.test_scene_runner import BUDGET, uid, select_plan
from tests.test_skill_execution import StreamFixture


class SceneRevisionTests(unittest.TestCase):
    def setUp(self):
        self.f=runner_fixture.SceneRunnerTests(); self.f.setUp(); self.addCleanup(self.f.doCleanups)
        self.service=SceneRevision(self.f.lib,self.f.registry)
        keys=[v['key'] for v in self.f.runtime.versions() if v['skill_id'] in ('narrative-review','local-revision')]
        self.profile=self.f.runtime.authorize(self.f.registry,project_id=self.f.p,
            task_types=['review','local_revision'],models=['fixture-model'],skill_keys=keys,
            max_calls=10,max_input_tokens=1000000,confirmed=True)
        root=self.f.execution(); self.consume(root); self.root=root.call['id']

    def consume(self,execution):
        async def run(): return [e async for e in execution.stream()]
        return asyncio.run(run())

    def prepare(self,parent=None,stage='review',**changes):
        return self.service.prepare(self.f.runtime,parent or self.root,stage=stage,model='fixture-model',budget=BUDGET,**changes)

    def execute(self,scope,output,handler=None):
        def send(req):
            if handler: handler()
            return httpx.Response(200,headers={'content-type':'text/event-stream'},stream=StreamFixture(canonical(output)))
        execution=self.service.execution(self.f.runtime,scope,self.f.policy,
            SubscriptionTextAdapter(transport=httpx.MockTransport(send)),profile_id=self.profile,request_key=uid())
        return execution,self.consume(execution)

    def issue(self,scope):
        source=scope.record['source']; text=source['text']; span={'start':0,'end':1}
        return {'code':'opening','document_hash':source['sha256'],'codepoint_span':span,'exact_quote':text[:1],
            'context_evidence':[{'source_id':source['source_id'],'source_hash':source['sha256'],'codepoint_span':span,'exact_quote':text[:1]}],
            'problem':'称呼需要结合叙述位置判断。','reader_effect':'承接可能显得生硬。','suggested_scope':span,
            'preserve':['保留藏信行动。'],'confidence':'medium'}

    def review(self,scope=None):
        scope=scope or self.prepare()
        execution,events=self.execute(scope,{'issues':[self.issue(scope)]})
        self.assertTrue(events[-1]['experiment_eligible'])
        return execution.call['id']

    def revision_output(self,scope):
        source=scope.record['source']
        return {'revision_candidate':{'base_hash':source['sha256'],'patches':[{'codepoint_span':{'start':0,'end':1},
            'exact_quote':source['text'][:1],'replacement':'那孩子','accepted_issue_codes':['opening']}],
            'change_reasons':['调整当前称呼。'],'protected_effects':['保留收尾。'],'fact_effects':[],
            'voice_effects':[],'unresolved_issues':['称呼需作者最终确认。']}}

    def test_draft_review_selected_issue_revision_has_bound_versions(self):
        review=self.review(); scope=self.prepare(review,'revision',selected_issue_codes=['opening'])
        execution,events=self.execute(scope,self.revision_output(scope))
        self.assertTrue(events[-1]['experiment_eligible']); result=self.service.result(self.f.runtime,execution.call['id'])
        self.assertTrue(result['workflow_current']); self.assertTrue(result['preview'].startswith('那孩子'))
        self.assertEqual(result['round'],1); self.assertFalse(result['acceptance_allowed'])
        self.assertEqual(len(result['unresolved']),2)
        self.assertTrue(self.f.runner.result(self.f.runtime,self.root)['proposal']['preview'].startswith('甲'))

    def test_revision_cannot_skip_review_or_invent_selected_issue(self):
        with self.assertRaises(LibraryError): self.prepare(self.root,'revision',selected_issue_codes=['opening'])
        review=self.review()
        for codes in ([],['missing'],['opening','opening'],'opening'):
            with self.assertRaises(LibraryError): self.prepare(review,'revision',selected_issue_codes=codes)
        with self.assertRaises(LibraryError): self.prepare(review,'review')

    def test_protected_span_is_inherited_and_moves_with_prior_patch(self):
        first=self.prepare(); source=first.record['source']; end=len(source['text'])
        protection={'source_id':source['source_id'],'source_hash':source['sha256'],
                    'codepoint_span':{'start':end-1,'end':end},'exact_quote':source['text'][-1:]}
        review=self.review(self.prepare(protected_spans=[protection]))
        scope=self.prepare(review,'revision',selected_issue_codes=['opening'])
        self.assertEqual(scope.record['protected_spans'],[protection])
        execution,_=self.execute(scope,self.revision_output(scope))
        result=self.service.result(self.f.runtime,execution.call['id']); mapped=result['protected_spans'][0]
        self.assertEqual(mapped['codepoint_span'],{'start':end+1,'end':end+2})
        self.assertEqual(mapped['source_hash'],digest(result['preview']))
        self.assertEqual(self.prepare(execution.call['id']).record['protected_spans'],[mapped])

    def test_protected_patch_rejected_and_raw_preserved(self):
        source=self.prepare().record['source']
        protection={'source_id':source['source_id'],'source_hash':source['sha256'],
                    'codepoint_span':{'start':0,'end':1},'exact_quote':source['text'][:1]}
        review=self.review(self.prepare(protected_spans=[protection]))
        scope=self.prepare(review,'revision',selected_issue_codes=['opening'])
        execution,events=self.execute(scope,self.revision_output(scope))
        self.assertEqual(events[-1]['type'],'failed'); self.assertIsNone(events[-1]['proposal'])
        result=self.service.result(self.f.runtime,execution.call['id']); self.assertFalse(result['workflow_current'])
        self.assertIn('output_chunk',[e['kind'] for e in result['events']])

    def test_changed_root_during_review_makes_chain_stale(self):
        scope=self.prepare()
        execution,events=self.execute(scope,{'issues':[]},handler=lambda:select_plan(self.f.lib,self.f.p,self.f.b))
        self.assertFalse(events[-1]['experiment_eligible'])
        self.assertFalse(self.service.result(self.f.runtime,execution.call['id'])['workflow_current'])
        with self.assertRaises(LibraryError): self.prepare(execution.call['id'],'revision',selected_issue_codes=['opening'])

    def test_empty_diagnosis_keeps_original_and_cannot_force_revision(self):
        scope=self.prepare(); execution,events=self.execute(scope,{'issues':[]})
        self.assertTrue(events[-1]['experiment_eligible'])
        self.assertEqual(self.service.result(self.f.runtime,execution.call['id'])['preview'],scope.record['source']['text'])
        with self.assertRaises(LibraryError): self.prepare(execution.call['id'],'revision',selected_issue_codes=['opening'])

    def test_same_root_cannot_reset_call_limit_by_new_request_key(self):
        scope=self.prepare()
        self.review(scope); self.review(scope)
        with self.assertRaises(SkillError): self.review(scope)

    def test_budget_and_foreign_protection_block_before_dispatch(self):
        with self.assertRaises(LibraryError):
            self.service.prepare(self.f.runtime,self.root,stage='review',model='fixture-model',budget={**BUDGET,'input_tokens':100})
        source=self.prepare().record['source']
        with self.assertRaises(SkillError):
            self.prepare(protected_spans=[{'source_id':source['source_id'],'source_hash':'f'*64,
                         'codepoint_span':{'start':0,'end':1},'exact_quote':'甲'}])


if __name__=='__main__': unittest.main()
