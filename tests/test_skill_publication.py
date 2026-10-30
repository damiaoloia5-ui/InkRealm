import copy
import unittest
import uuid
from unittest.mock import patch

from engine.evaluation import EvaluationStore
from engine.library import LibraryError
from engine.skill_registry import SkillError
from engine.skill_publication import SkillPublication


def uid(): return uuid.uuid4().hex


class PublicationTests(unittest.TestCase):
    def setUp(self):
        from tests.test_refinement_workflow import RefinementTests
        self.f = RefinementTests(); self.f.setUp(); self.addCleanup(self.f.doCleanups)
        self.store = EvaluationStore(self.f.lib, self.f.runtime)
        self.publication = SkillPublication(self.f.lib, self.f.runtime, self.f.registry)

    def ready(self, *, partial=False, bind=True, regression=False, mixed_genres=False):
        f = self.f
        other = f.docs.import_article(f.project, document_id=uid(), title='开发文章', data='丙说这个方案可能有效。丁没有立即同意。'.encode(), filename='dev.txt')
        originals = [other, f.article]; texts = ['丙说这个方案可能有效。丁没有立即同意。', f.text]
        samples = [{'id': uid(), 'document_id': a['id'], 'version_id': a['version_id'], 'scene_key': str(i),
            'split': 'development' if i == 0 else 'holdout'} for i, a in enumerate(originals)]
        study = self.store.create(f.project, {'request_id': uid(), 'title': '合成完整发布流程', 'experiment_id': f.profile,
            'model': 'fixture-model', 'task_type': 'article_local_revision', 'samples': samples,
            'minimum_holdout_reviews': 1, 'minimum_win_rate': 0.5, 'confirmed': True})['id']
        execute = f.service.execution
        for i, a in enumerate(originals):
            f.article = a; f.text = texts[i]; f.job = uid()
            task = copy.deepcopy(f.request)
            task.update(job_id=f.job, document_id=a['id'], source_version=a['version_id'], source_hash=a['text_hash'],
                scope=[{'start': 0, 'end': len(f.text), 'exact_quote': f.text}])
            if mixed_genres and i == 0: task['text_type'] = 'commentary'
            f.docs.create_job(f.project, task)
            def bound(scope, *args, **kwargs):
                execution = execute(scope, *args, **kwargs)
                if bind and scope.record['stage'] == 'revision':
                    self.store.bind_generation(f.project, {'study_id': study, 'sample_id': samples[i]['id'], 'attempt': 0}, execution.call['id'], scope.record)
                return execution
            with patch.object(f.service, 'execution', side_effect=bound): call = f.revision()
            saved = f.service.save(f.project, call, candidate_id=uid(), selected_patches=[0] if partial else [0, 1])
            outcome = self.store.record_outcome(f.project, study, {'request_id': uid(), 'sample_id': samples[i]['id'], 'attempt': 0,
                'status': 'completed', 'candidate_version_id': saved['id'], 'note': '合成运行', 'confirmed': True})['id']
            pair = self.store.pair(f.project, study, outcome)
            side = next(k for k, text in pair['texts'].items() if text.startswith('那个人'))
            self.store.review(f.project, study, {'request_id': uid(), 'outcome_id': outcome, 'pair_hash': pair['pair_hash'],
                'choice': side, 'reviewer': '合成测试读者', 'reason': '只验证控制流程', 'factual_regression': regression,
                'voice_regression': False, 'author_edit_seconds': 1, 'confirmed': True})
        self.scope = f.service.node(call)[0]
        return study

    def publish(self, study, **changes):
        request = {'request_id': uid(), 'decision': 'publish_default', 'reviewer': '合成发布者', 'note': '仅测试', 'confirmed': True, **changes}
        result = self.publication.decide(self.f.project, study, request)
        self.assertEqual(result, self.publication.decide(self.f.project, study, request))
        return result

    def authorize(self, release_id, **changes):
        f = self.f; scope = self.publication.list(f.project)[0]['scope']
        return f.runtime.authorize(f.registry, project_id=f.project, models=['fixture-model'],
            task_types=['article_local_revision'], skill_keys=[scope['skill_key']], max_calls=5, max_input_tokens=500000,
            confirmed=True, release_id=release_id, **changes)

    def test_publish_scope_authorization_and_revocation_before_dispatch(self):
        f = self.f; study = self.ready()
        status = self.publication.status(f.project, study)
        self.assertTrue(status['eligible'], status['reasons'])
        result = self.publish(study); release = result['release_id']
        self.assertEqual(status['scope']['text_types'], ['essay'])
        self.assertEqual(len(status['parent_call_ids']), 2)
        profile = self.authorize(release)
        context = f.registry.prepare(self.scope['task_type'], self.scope['inputs'])
        call = f.runtime.reserve(f.registry, context, profile_id=profile, project_id=f.project,
            model='fixture-model', run_id=uid(), request_key=uid(), estimated_input=100)
        request = {'request_id': uid(), 'reviewer': '合成作者', 'note': '撤回默认，但保留旧稿', 'confirmed': True}
        self.assertEqual(self.publication.withdraw(f.project, release, request), self.publication.withdraw(f.project, release, request))
        with self.assertRaises(SkillError): f.runtime.dispatch(f.registry, context, call['id'])
        with self.assertRaises(SkillError): self.authorize(release)
        self.assertFalse(self.publication.list(f.project)[0]['active'])
        self.assertEqual(f.runtime.execution_record(call['id'])['call']['state'], 'reserved')
        # An explicit experimental profile remains experimental; withdrawal never destroys manuscripts.
        self.assertTrue(f.lib.audit()['healthy'])

    def test_unbound_or_partial_outputs_cannot_publish(self):
        study = self.ready(partial=True)
        status = self.publication.status(self.f.project, study)
        self.assertFalse(status['eligible'])
        self.assertTrue(any('全部修订输出' in reason for reason in status['reasons']))
        with self.assertRaises(LibraryError): self.publish(study)

    def test_mixed_genre_aggregate_does_not_publish_unvalidated_genre(self):
        study = self.ready(mixed_genres=True)
        status = self.publication.status(self.f.project, study)
        self.assertTrue(any('混合体裁' in reason for reason in status['reasons']))
        with self.assertRaises(LibraryError): self.publish(study)

    def test_manual_historical_attribution_not_predispatch_proof(self):
        study = self.ready(bind=False)
        self.assertEqual(self.store.report(self.f.project, study)['evaluation_status'], 'passed')
        with self.assertRaises(LibraryError): self.publish(study)
        kept = self.publish(study, decision='keep_experimental')
        self.assertIsNone(kept['release_id'])

    def test_regression_and_missing_author_confirmation_fail_closed(self):
        study = self.ready(regression=True)
        with self.assertRaises(LibraryError): self.publish(study)
        with self.assertRaises(LibraryError): self.publish(study, decision='keep_experimental', confirmed=False)

    def test_wrong_project_task_model_text_type_or_disabled_epoch_cannot_use_release(self):
        f = self.f; study = self.ready(); result = self.publish(study); release = result['release_id']
        scope = result['check']['scope']
        for changed in ({'project_id': f.lib.create_project('另一本')}, {'models': ['other-model']}, {'task_types': ['article_review']}):
            args = {'project_id': f.project, 'models': ['fixture-model'], 'task_types': ['article_local_revision'],
                'skill_keys': [scope['skill_key']], 'max_calls': 5, 'max_input_tokens': 500000, 'confirmed': True, 'release_id': release, **changed}
            with self.assertRaises(SkillError): f.runtime.authorize(f.registry, **args)
        profile = self.authorize(release)
        inputs = {**self.scope['inputs'], 'text_type': 'commentary'}
        context = f.registry.prepare(self.scope['task_type'], inputs)
        with self.assertRaises(SkillError):
            f.runtime.reserve(f.registry, context, profile_id=profile, project_id=f.project,
                model='fixture-model', run_id=uid(), request_key=uid(), estimated_input=100)
        f.runtime.disable(scope['skill_key'])
        with self.assertRaises(SkillError): self.authorize(release)
        self.assertFalse(self.publication.list(f.project)[0]['active'])
        with self.assertRaises(LibraryError): self.publication.status('wrong-project', study)

    def test_default_execution_retains_author_review_and_scoped_label(self):
        import asyncio
        import httpx
        from engine.model_adapter import SubscriptionTextAdapter
        from engine.skill_registry import canonical
        from tests.test_skill_execution import StreamFixture
        f = self.f; study = self.ready(); release = self.publish(study)['release_id']
        profile = self.authorize(release)
        scope = f.prepare('revision', parent_call_id=self.scope['parent_call_id'], selected_issue_codes=self.scope['selected_issue_codes'])
        proposal = {'revision_candidate': {'base_hash': scope.record['inputs']['base_hash'], 'patches': [
            {'codepoint_span': {'start': i, 'end': i + 1}, 'exact_quote': f.text[i:i+1], 'replacement': '那个人',
             'accepted_issue_codes': ['issue-' + str(i)]} for i in (0,12)],
            'change_reasons': ['合成'], 'protected_effects': [], 'fact_effects': [], 'voice_effects': [], 'unresolved_issues': []}}
        adapter = SubscriptionTextAdapter(transport=httpx.MockTransport(lambda request: httpx.Response(200,
            headers={'content-type':'text/event-stream'}, stream=StreamFixture(canonical(proposal)))))
        execution = f.service.execution(scope, f.runtime, f.policy, adapter, profile_id=profile, request_key=uid())
        async def collect(): return [e async for e in execution.stream()]
        events = asyncio.run(collect())
        self.assertEqual(events[-1]['type'], 'completed', events)
        self.assertFalse(events[-1]['experimental'])
        self.assertFalse(events[-1]['acceptance_allowed'])
        self.assertEqual(len(f.service.selection(execution.call['id'], [0,1])['selected_patches']), 2)
        self.publication.withdraw(f.project, release, {'request_id':uid(),'reviewer':'作者','note':'合成撤回','confirmed':True})
        with self.assertRaises(LibraryError): f.service.selection(execution.call['id'], [0,1])

    def test_authenticated_api_publication_authorization_and_withdrawal(self):
        import shutil
        from fastapi.testclient import TestClient
        from engine.app import create_app
        f = self.f; study = self.ready(); root = f.root / 'api'
        shutil.copytree(f.lib.directory, root/'formal-library')
        shutil.copytree(f.runtime.directory, root/'formal-runtime')
        with TestClient(create_app(root, 'fixture-session', 49123), base_url='http://127.0.0.1:49123', headers={
                'Authorization':'Bearer fixture-session','Origin':'http://tauri.localhost'}) as client:
            base='/workspace/studio/projects/'+f.project
            url=base+'/evaluations/'+study+'/publication'
            status=client.get(url)
            self.assertEqual(status.status_code,200,status.text)
            self.assertTrue(status.json()['eligible'])
            self.assertEqual(client.get(url,headers={'Authorization':''}).status_code,401)
            request={'request_id':uid(),'decision':'publish_default','reviewer':'作者','note':'合成接口测试','confirmed':True}
            response=client.post(url,json=request)
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(response.json(),client.post(url,json=request).json())
            release=response.json()['release_id']
            self.assertEqual(len(client.get(base+'/default-releases').json()),1)
            authorized=client.post(base+'/experiments',json={'model':'fixture-model','task_types':['article_local_revision'],
                'release_id':release,'max_calls':2,'max_input_tokens':100000,'confirmed':True})
            self.assertEqual(authorized.status_code,200,authorized.text)
            withdrawal=client.post(base+'/default-releases/'+release+'/withdraw',json={'request_id':uid(),'reviewer':'作者','note':'合成撤回','confirmed':True})
            self.assertEqual(withdrawal.status_code,200,withdrawal.text)
            self.assertFalse(client.get(base+'/default-releases').json()[0]['active'])
