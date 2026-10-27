import base64
import hashlib
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient
from engine.app import create_app
from engine.store import Store
from engine.subscription import Subscription, AuthFailure


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)
        self.app = create_app(self.directory, 'fixture-session', 12345)
        self.client = TestClient(self.app, base_url='http://127.0.0.1:12345',
                                 headers={'Authorization': 'Bearer fixture-session', 'Origin': 'http://tauri.localhost'})
        self.book = self.client.post('/books', json={'title': '雨巷里的信', 'premise': '离线测试'}).json()['id']

    def tearDown(self):
        self.client.close()
        self.temp.cleanup()

    def test_save_unicode_reopen_and_retry_lost_ack(self):
        text = '中文，标点——省略号……\n第二行 🖋️'
        saved = self.client.put(f'/books/{self.book}/draft', json={'base_revision': 0, 'content': text}).json()
        self.assertEqual(saved['content_hash'], hashlib.sha256(text.encode()).hexdigest())
        retried = self.client.put(f'/books/{self.book}/draft', json={'base_revision': 0, 'content': text}).json()
        self.assertEqual(retried['revision'], 1)
        self.assertEqual(Store(self.directory).get(self.book)['content'], text)

    def test_old_revision_does_not_overwrite(self):
        self.app.state.store.save(self.book, 0, '先到的修改')
        result = self.client.put(f'/books/{self.book}/draft', json={'base_revision': 0, 'content': '过期修改'})
        self.assertEqual(result.status_code, 409)
        self.assertEqual(self.app.state.store.get(self.book)['content'], '先到的修改')

    def test_revisions_keep_original(self):
        store = self.app.state.store
        store.save(self.book, 0, '第一版')
        store.save(self.book, 1, '第二版')
        with store.connection() as db:
            self.assertEqual([r[0] for r in db.execute('SELECT content FROM revisions ORDER BY revision')], ['', '第一版', '第二版'])

    def test_security_rejects_origin_host_and_missing_session(self):
        for headers, expected in [({'Origin': 'https://evil.invalid'}, 403),
                                  ({'Host': 'evil.invalid'}, 403),
                                  ({'Authorization': ''}, 401)]:
            with self.subTest(headers=headers):
                self.assertEqual(self.client.get('/books', headers=headers).status_code, expected)

    def test_callback_does_not_require_app_token_but_requires_state(self):
        result = self.client.get('/auth/callback?state=wrong&code=secret', headers={'Authorization': '', 'Origin': ''})
        self.assertIn('授权状态不匹配', result.text)
        self.assertNotIn('secret', result.text)
        self.assertEqual(result.headers['referrer-policy'], 'no-referrer')

    def test_no_api_fallback_or_probe_without_auth(self):
        result = self.client.post('/connection/probe', json={'model': 'fixture', 'acknowledge_usage': True})
        self.assertEqual(result.status_code, 409)
        self.assertFalse(self.client.get('/connection').json()['api_fallback'])

    def test_probe_requires_explicit_usage_ack(self):
        result = self.client.post('/connection/probe', json={'model': 'fixture'})
        self.assertEqual(result.status_code, 422)

    def test_demo_has_terminal_and_never_writes_author_draft(self):
        events = [json.loads(line) for line in self.client.post('/demo/stream').text.splitlines()]
        self.assertEqual(events[-1]['type'], 'completed')
        self.assertEqual(events[-1]['source'], 'local_fixture')
        self.assertEqual(self.app.state.store.get(self.book)['revision'], 0)

    def test_unknown_book_and_empty_title(self):
        self.assertEqual(self.client.get('/books/not-a-book/draft').status_code, 404)
        self.assertEqual(self.client.post('/books', json={'title': '  '}).status_code, 422)

    def test_host_identity_stable_on_restart(self):
        self.assertEqual(self.app.state.store.host_id(), Store(self.directory).host_id())


class AuthTests(unittest.TestCase):
    def setUp(self):
        self.auth = Subscription('urn:uuid:fixture', 'http://127.0.0.1:12345/auth/callback')

    def test_pkce_redirect_and_scope(self):
        query = parse_qs(urlparse(self.auth.begin()).query)
        self.assertEqual(query['client_id'], ['dynamic_agent_client'])
        self.assertEqual(query['redirect_uri'], [self.auth.redirect_uri])
        expected = base64.urlsafe_b64encode(hashlib.sha256(self.auth.pending['verifier'].encode()).digest()).decode().rstrip('=')
        self.assertEqual(query['code_challenge'], [expected])
        self.assertIn('chatgpt.tokens.use.direct', query['scope'][0])

    def test_state_expiry_replay_and_issued_client(self):
        self.auth.begin()
        state = self.auth.pending['state']
        with self.assertRaises(AuthFailure):
            self.auth.consume_callback({'state': 'wrong'})
        self.assertIsNotNone(self.auth.pending)
        params = {'state': state, 'code': 'code', 'client_id': 'oaiapp_fixture'}
        self.assertEqual(self.auth.consume_callback(params)[1], 'oaiapp_fixture')
        with self.assertRaises(AuthFailure):
            self.auth.consume_callback(params)
        self.auth.begin(); self.auth.pending['expires_at'] = 0
        with self.assertRaises(AuthFailure):
            self.auth.consume_callback({'state': self.auth.pending['state']})

    def test_dynamic_entrypoint_is_not_issued_client(self):
        self.auth.begin()
        with self.assertRaises(AuthFailure):
            self.auth.consume_callback({'state': self.auth.pending['state'], 'code': 'code'})

    def test_denied_authorization_is_not_success(self):
        self.auth.begin()
        with self.assertRaises(AuthFailure):
            self.auth.consume_callback({'state': self.auth.pending['state'], 'error': 'access_denied'})
        self.assertFalse(self.auth.status()['eligible'])

    def test_identity_only_expiry_and_unlisted_model(self):
        self.auth.credentials = {'scopes': [], 'expires_at': time.time() + 60, 'access_token': 'fixture'}
        self.assertEqual(self.auth.status()['state'], 'identity_only')
        with self.assertRaises(AuthFailure): self.auth.access_token()
        self.auth.credentials['scopes'] = ['chatgpt.tokens.use.direct']
        with self.assertRaises(AuthFailure): self.auth.probe_request('not-returned')
        self.auth.models = [{'id': 'returned-model'}]
        _, body = self.auth.probe_request('returned-model')
        self.assertEqual(set(body), {'model', 'input', 'stream', 'store'})
        self.assertFalse(body['store']); self.assertTrue(body['stream'])
        self.auth.credentials['expires_at'] = 0
        self.assertEqual(self.auth.status()['state'], 'expired')
        with self.assertRaises(AuthFailure): self.auth.access_token()

    def test_returning_client_cannot_be_replaced(self):
        self.auth.credentials = {'client_id': 'oaiapp_old', 'subject': 'same', 'id_token': 'fixture'}
        self.auth.begin()
        with self.assertRaises(AuthFailure):
            self.auth.consume_callback({'state': self.auth.pending['state'], 'client_id': 'oaiapp_other', 'code': 'code'})
        self.assertEqual(self.auth.credentials['client_id'], 'oaiapp_old')

    def test_nonce_failure_does_not_install_credentials(self):
        self.auth.begin()
        params = {'state': self.auth.pending['state'], 'client_id': 'oaiapp_fixture', 'code': 'code'}
        with patch('engine.subscription.httpx.Client') as client, patch('engine.subscription.jwt.PyJWKClient'), patch('engine.subscription.jwt.decode') as decode:
            client.return_value.__enter__.return_value.post.return_value.json.return_value = {'id_token': 'fixture'}
            decode.return_value = {'sub': 'account', 'nonce': 'wrong'}
            with self.assertRaises(AuthFailure): self.auth.complete(params)
            self.assertIsNone(self.auth.credentials)
            self.assertEqual(decode.call_args.kwargs['issuer'], 'https://auth.openai.com')
            self.assertEqual(decode.call_args.kwargs['audience'], 'oaiapp_fixture')

    def test_cancel_during_exchange_cannot_restore_session(self):
        self.auth.begin()
        nonce = self.auth.pending['nonce']
        params = {'state': self.auth.pending['state'], 'client_id': 'oaiapp_fixture', 'code': 'code'}
        with patch('engine.subscription.httpx.Client') as client, patch('engine.subscription.jwt.PyJWKClient'), patch('engine.subscription.jwt.decode') as decode:
            client.return_value.__enter__.return_value.post.return_value.json.return_value = {
                'id_token': 'fixture', 'token_type': 'Bearer', 'access_token': 'fixture',
                'scope': 'chatgpt.tokens.use.direct', 'expires_in': 3600}
            def cancel(*_args, **_kwargs):
                self.auth.disconnect()
                return {'sub': 'account', 'nonce': nonce}
            decode.side_effect = cancel
            with self.assertRaises(AuthFailure): self.auth.complete(params)
            self.assertIsNone(self.auth.credentials)


if __name__ == '__main__':
    unittest.main()
