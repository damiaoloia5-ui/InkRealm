import json
import uuid
from unittest.mock import patch

import httpx
from engine.library import Library
from engine.skill_registry import canonical, digest
from engine.model_adapter import SubscriptionTextAdapter
from engine.workspace_api import workspace_router
from tests.test_workspace_api import WorkspaceTests
from tests.test_scene_runner import select_plan, BUDGET
from tests.test_scene_draft import candidate
from tests.test_skill_execution import SubscriptionPolicyFixture, StreamFixture


def uid(): return uuid.uuid4().hex


class StudioTests(WorkspaceTests):
    def studio(self):
        _, self.project = self.initialize()
        self.base = '/workspace/studio/projects/' + self.project['id']
        return self.base

    def chapter(self):
        body = {'request_id': uid(), 'title': '信的背面'}
        result = self.client.post(self.base + '/chapters', json=body)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json(), self.client.post(self.base + '/chapters', json=body).json())
        return result.json()

    def command(self, path, args):
        response = self.client.post(self.base + path, json={'arguments': args})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_draft_ack_recovery_acceptance_and_dirty_memory(self):
        self.studio(); chapter = self.chapter(); path = '/chapters/' + chapter['id']
        state = self.command(path + '/drafts', {'draft_id': uid(), 'writer_session_id': uid(),
            'base_accepted_revision': 0, 'expected_current_version': None})
        text = '母亲把信翻到背面。\n甲没有伸手。'
        body = {'content': text, 'content_hash': digest(text), 'writer_session_id': state['writer_session_id'],
            'base_accepted_revision': 0, 'edit_seq': 1, 'composition_pending': False}
        draftpath = path + '/drafts/' + state['id']
        saved = self.client.put(self.base + draftpath, json=body)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json(), self.client.put(self.base + draftpath, json=body).json())
        self.assertEqual(self.client.get(self.base + draftpath + '?edit_seq=1').json()['content'], text)
        rejected = self.client.put(self.base + draftpath, json={**body, 'composition_pending': True})
        self.assertEqual(rejected.status_code, 422)
        result = self.command(draftpath + '/recover', {'edit_seq': 1, 'content_hash': digest(text), 'author_confirmed': True})
        version_id = result['version_id']
        self.assertIsNone(self.client.get(self.base + path).json()['acceptance']['current_version'])
        args = {'base_revision': 0, 'expected_current_version': None, 'candidate_hash': digest(text),
                'review': {'decision': 'approved', 'reviewer': 'author', 'reviewed_hash': digest(text)},
                'request_id': uid(), 'author_confirmed': True}
        receipt = self.command(path + '/versions/' + version_id + '/accept', args)
        self.assertEqual(receipt, self.command(path + '/versions/' + version_id + '/accept', args))
        self.assertEqual(self.client.get(self.base + '/state').json()['readiness']['status'], 'dirty')
        self.assertEqual(self.client.get(self.base + path + '/versions/' + version_id).json()['content'], text)

    def test_cross_project_wrong_fields_and_auth_rejected(self):
        self.studio(); chapter = self.chapter(); old = self.base
        self.studio()
        self.assertEqual(self.client.get(self.base + '/chapters/' + chapter['id']).status_code, 422)
        self.assertEqual(self.client.get(old + '/state', headers={'Authorization': ''}).status_code, 401)
        bad = self.client.post(old + '/chapters/' + chapter['id'] + '/drafts', json={'arguments': {'writer_kind': 'model'}})
        self.assertEqual(bad.status_code, 422)
        self.assertEqual(self.client.post(old + '/memory/__dict__', json={'arguments': {}}).status_code, 404)

    def test_article_import_preserves_original_and_job_requires_exact_source(self):
        self.studio()
        body = {'document_id': uid(), 'title': '旧文章', 'content': '如果成本不超过十元，计划可能有用。'}
        response = self.client.post(self.base + '/articles', json=body)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), self.client.post(self.base + '/articles', json=body).json())
        article = self.client.get(self.base + '/articles/' + body['document_id']).json()
        self.assertEqual(article['content'], body['content'])
        self.assertEqual(self.client.post(self.base + '/articles', json={**body, 'filename': '../escape.txt'}).status_code, 422)
        self.assertEqual(self.client.post(self.base + '/refinement-jobs', json={'arguments': {}}).status_code, 422)

    def test_explicit_experiment_and_prepare_are_not_network_dispatch(self):
        self.studio()
        lib = Library(self.root / 'formal-library')
        scene = select_plan(lib, self.project['id'], self.project['branch_id'])
        body = {'stage': 'draft', 'model': 'fixture-model', 'scene': scene, 'budget': BUDGET}
        prepared = self.client.post(self.base + '/runs/prepare', json=body)
        self.assertEqual(prepared.status_code, 200, prepared.text)
        self.assertFalse(prepared.json()['dispatched'])
        auth = {'task_types': ['scene_draft'], 'model': 'fixture-model', 'max_calls': 3, 'max_input_tokens': 200000}
        self.assertEqual(self.client.post(self.base + '/experiments', json=auth).status_code, 422)
        authorized = self.client.post(self.base + '/experiments', json={**auth, 'confirmed': True})
        self.assertEqual(authorized.status_code, 200, authorized.text)
        current = self.client.get(self.base + '/runtime').json()
        self.assertEqual(current['calls'], [])
        self.assertEqual(len(current['experiments']), 1)
        self.assertEqual(self.client.post(self.base + '/runs/execute', json={**body, **authorized.json(),
            'request_key': uid(), 'scope_hash': prepared.json()['scope_hash']}).status_code, 422)

    def test_stream_recovery_lost_ack_never_replays_network(self):
        # Inject the existing offline subscription policy through the router, not a public endpoint.
        self.studio()
        lib = Library(self.root / 'formal-library'); policy = SubscriptionPolicyFixture()
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        app = FastAPI(); app.include_router(workspace_router(self.root, policy))
        client = TestClient(app); self.addCleanup(client.close)
        scene = select_plan(lib, self.project['id'], self.project['branch_id'])
        body = {'stage': 'draft', 'model': 'fixture-model', 'scene': scene, 'budget': BUDGET}
        prepared = client.post(self.base + '/runs/prepare', json=body).json()
        profile = client.post(self.base + '/experiments', json={'task_types': ['scene_draft'],
            'model': 'fixture-model', 'max_calls': 3, 'max_input_tokens': 200000, 'confirmed': True}).json()
        output = canonical(candidate(prepared['scope']['skill_context']['inputs'])); calls = []
        def send(request):
            calls.append(request)
            return httpx.Response(200, headers={'content-type': 'text/event-stream'}, stream=StreamFixture(output))
        request = {**body, **profile, 'scope_hash': prepared['scope_hash'], 'request_key': uid(), 'confirmed': True}
        with patch('engine.studio_api.SubscriptionTextAdapter', return_value=SubscriptionTextAdapter(transport=httpx.MockTransport(send))):
            result = client.post(self.base + '/runs/execute', json=request)
            events = [json.loads(line) for line in result.text.splitlines()]
            self.assertEqual(events[-1]['type'], 'completed', events)
            again = client.post(self.base + '/runs/execute', json=request)
            self.assertIn('不会自动重放', again.text)
        self.assertEqual(len(calls), 1)
        call_id = events[-1]['skill_call_id']
        restored = client.get(self.base + '/runs/' + call_id).json()
        self.assertTrue(restored['workflow_current'])
        self.studio()
        self.assertEqual(self.client.get(self.base + '/runs/' + call_id).status_code, 422)
