import copy
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
import hashlib
import json
import os
from pathlib import Path
import tempfile
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from engine.app import create_app
from engine.connection_provider import OpenAISubscriptionProvider, RefreshFailure, validate_credentials
from engine.connections import ConnectionManager
from engine.credential_vault import CredentialVault, VaultFailure, WindowsDPAPI
from engine.subscription import AuthFailure, Subscription
from engine.usage_policy import UsagePolicy


class FixtureProtection:
    # Test-only dependency injection; production never falls back to this key.
    def __init__(self):
        self.cipher = Fernet(Fernet.generate_key())

    def protect(self, value):
        return self.cipher.encrypt(value)

    def unprotect(self, value):
        return self.cipher.decrypt(value)


class FixtureAuth(Subscription):
    def __init__(self, provider, *args):
        super().__init__(*args)
        self.provider = provider

    def complete(self, params):
        _, issued = self.consume_callback(params)
        self.credentials = {'client_id': issued, 'subject': self.provider.subject,
            'access_token': 'fixture-access-secret', 'id_token': 'fixture-identity-secret',
            'refresh_token': 'fixture-refresh-secret', 'scopes': self.provider.scopes,
            'expires_at': time.time() + 3600}
        if self.provider.on_auth:
            self.provider.on_auth()


class FixtureProvider:
    def __init__(self):
        self.subject = 'fixture-account'
        self.scopes = ['chatgpt.tokens.use.direct', 'offline_access']
        self.refreshes = 0
        self.on_auth = None
        self.on_refresh = None
        self.revoke_ok = True
        self.revoked = []

    def new_auth(self, host, redirect, registration):
        auth = FixtureAuth(self, host, redirect)
        auth.credentials = registration
        return auth

    def refresh(self, value):
        self.refreshes += 1
        if self.on_refresh:
            self.on_refresh()
        return {**value, 'access_token': 'fixture-access-new', 'refresh_token': 'fixture-refresh-new',
                'expires_at': time.time() + 3600}

    def list_models(self, _value):
        return [{'id': 'fixture-model', 'name': 'Fixture model'}]

    def revoke(self, value):
        self.revoked.append(value['client_id'])
        return self.revoke_ok


class ConnectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.protection = FixtureProtection()
        self.vault = CredentialVault(self.root / 'connections', protector=self.protection)
        self.provider = FixtureProvider()
        self.manager = self.make_manager()
        self.policy = UsagePolicy(self.manager)

    def tearDown(self):
        self.temp.cleanup()

    def make_manager(self):
        return ConnectionManager(self.vault, 'http://127.0.0.1:12345/auth/callback', provider=self.provider)

    def login(self, client='oaiapp_fixture', new=False):
        self.manager.begin(new_account=new)
        nonce = self.manager.pending['auth'].pending['state']
        result = self.manager.complete({'state': nonce, 'code': 'fixture-code', 'client_id': client})
        return result['id']

    def expire(self):
        with self.vault.transaction() as (state, save):
            state['profiles'][state['active']]['credential']['expires_at'] = time.time() - 5
            save(state)

    def ready(self, calls=2, tokens=1000):
        self.login()
        self.manager.list_models()
        self.policy.configure(calls, tokens, 'subscription', True)

    def reserve(self, key='fixture-request', **overrides):
        status = self.manager.status()
        values = dict(connection_id=status['id'], revision=status['revision'], model='fixture-model',
                      input_hash=hashlib.sha256(b'fixture prose').hexdigest(), estimated_input_tokens=128, request_key=key)
        values.update(overrides)
        return self.policy.reserve(**values)

    def test_encrypt_restart_and_public_redaction(self):
        self.login()
        self.manager.list_models()
        public = json.dumps(self.manager.status())
        binary = self.vault.path.read_bytes()
        for secret in ('fixture-access-secret', 'fixture-refresh-secret', 'fixture-identity-secret'):
            self.assertNotIn(secret, public)
            self.assertNotIn(secret.encode(), binary)
        reopened = self.make_manager()
        self.assertEqual(reopened.status()['active_id'], self.manager.status()['active_id'])
        self.assertTrue(reopened.status()['eligible'])
        self.assertEqual(reopened.status()['allocation'], 'unknown')

    def test_account_switch_and_returning_registration_after_logout(self):
        first = self.login()
        host = self.vault.read()['host_id']
        self.manager.list_models()
        self.provider.subject = 'second-account'
        second = self.login('oaiapp_second', True)
        self.manager.select(first)
        self.assertEqual(self.manager.status()['models'], [])
        self.manager.disconnect()
        self.assertEqual(self.provider.revoked, ['oaiapp_fixture'])
        query = parse_qs(urlparse(self.manager.begin()).query)
        self.assertEqual(query['client_id'], ['oaiapp_fixture'])
        self.assertEqual(query['ext_agent_host_id'], [host])
        self.assertNotIn('id_token_hint', query)
        self.assertNotIn('agent_name_hint', query)
        state = self.vault.read()
        self.assertIsNone(state['profiles'][first]['credential'])
        self.assertIsNotNone(state['profiles'][second]['credential'])

    def test_wrong_subject_does_not_replace_old_account(self):
        key = self.login()
        self.provider.subject = 'wrong-account'
        self.manager.begin()
        with self.assertRaisesRegex(AuthFailure, '身份'):
            self.manager.complete({'state': self.manager.pending['auth'].pending['state'], 'code': 'fixture'})
        self.assertEqual(self.vault.read()['profiles'][key]['subject'], 'fixture-account')

    def test_cancel_during_exchange_and_duplicate_registration(self):
        self.provider.on_auth = self.manager.cancel_pending
        with self.assertRaises(AuthFailure):
            self.login()
        self.assertIsNone(self.manager.status()['active_id'])
        self.provider.on_auth = None
        first = self.login()
        with self.assertRaisesRegex(AuthFailure, '已保存'):
            self.login(new=True)
        self.assertEqual(self.manager.status()['active_id'], first)

    def test_identity_only_cannot_reserve(self):
        self.provider.scopes = ['openid']
        self.login()
        self.assertEqual(self.manager.status()['state'], 'identity_only')
        self.policy.configure(2, 1000, 'subscription', True)
        with self.assertRaises(AuthFailure):
            self.reserve()
        self.assertFalse(self.manager.status()['eligible'])

    def test_two_managers_refresh_only_once(self):
        self.login()
        self.expire()
        second = self.make_manager()
        self.provider.on_refresh = lambda: time.sleep(.1)
        with ThreadPoolExecutor(2) as pool:
            futures = [pool.submit(manager.list_models) for manager in (self.manager, second)]
            for future in futures:
                self.assertEqual(future.result()[0]['id'], 'fixture-model')
        self.assertEqual(self.provider.refreshes, 1)
        active = self.vault.read()['profiles'][self.manager.status()['active_id']]
        self.assertEqual(active['credential']['refresh_token'], 'fixture-refresh-new')

    def test_unknown_rotation_keeps_credentials_but_does_not_retry(self):
        self.login()
        self.expire()
        def fail():
            raise OSError('fixture-access-secret must not escape')
        self.provider.on_refresh = fail
        with self.assertRaises(AuthFailure) as caught:
            self.manager.list_models()
        self.assertNotIn('fixture-access-secret', str(caught.exception))
        self.assertEqual(self.manager.status()['state'], 'refresh_unknown')
        self.assertFalse(self.manager.status()['eligible'])
        with self.assertRaises(AuthFailure):
            self.make_manager().list_models()
        self.assertEqual(self.provider.refreshes, 1)
        self.assertIsNotNone(self.vault.read()['profiles'][self.manager.status()['id']]['credential'])

    def test_terminal_rotation_clears_tokens_keeps_registration(self):
        self.login()
        self.expire()
        def fail():
            raise RefreshFailure('invalid_grant')
        self.provider.on_refresh = fail
        with self.assertRaises(AuthFailure):
            self.manager.list_models()
        self.assertEqual(self.manager.status()['state'], 'reauthorize')
        active = self.vault.read()['profiles'][self.manager.status()['id']]
        self.assertIsNone(active['credential'])
        self.assertEqual(active['client_id'], 'oaiapp_fixture')

    def test_crash_after_rotation_before_save_leaves_uncertain_marker(self):
        from engine.usage_ledger import UsageLedger
        self.login()
        self.expire()
        original = UsageLedger.save
        writes = 0
        def failing_write(ledger, db, state):
            nonlocal writes
            writes += 1
            if writes == 2:
                raise VaultFailure('fixture write failure')
            original(ledger, db, state)
        with patch.object(UsageLedger, 'save', failing_write), self.assertRaises(VaultFailure):
            self.manager.list_models()
        self.assertEqual(self.make_manager().status()['state'], 'refresh_unknown')
        self.assertEqual(self.provider.refreshes, 1)

    def test_atomic_file_failure_preserves_previous_encrypted_bytes(self):
        vault = CredentialVault(self.root / 'legacy-failure', protector=self.vault.protector)
        vault._write_file({'version': 1, 'value': 'before'})
        before = vault.path.read_bytes()
        with patch('engine.credential_vault.os.replace', side_effect=OSError('fixture')), self.assertRaises(VaultFailure):
            with vault.transaction() as (state, save):
                state['value'] = 'after'; save(state)
        self.assertEqual(vault.path.read_bytes(), before)
        self.assertEqual(list(vault.directory.glob('*.tmp')), [])

    def test_ledger_failure_rolls_back_partially_written_credentials(self):
        from engine.usage_ledger import UsageLedger
        self.login(); before = self.manager.status()
        original = UsageLedger.save
        def fail(ledger, db, state):
            original(ledger, db, state)
            raise VaultFailure('fixture commit failure')
        with patch.object(UsageLedger, 'save', fail), self.assertRaises(VaultFailure):
            self.manager.select(before['id'])
        self.assertEqual(self.manager.status(), before)

    def test_tamper_does_not_overwrite_vault(self):
        before = self.vault.path.read_bytes()[:-8] + b'invalid!'
        self.vault.path.write_bytes(before)
        with self.assertRaises(VaultFailure):
            self.make_manager()
        self.assertEqual(self.vault.path.read_bytes(), before)

    def test_remote_revocation_failure_still_clears_local_and_reports_unknown(self):
        self.login()
        self.provider.revoke_ok = False
        self.manager.disconnect()
        self.assertEqual(self.manager.status()['remote_revocation'], 'unconfirmed')
        self.assertFalse(self.manager.status()['eligible'])

    def test_old_token_revoke_after_unknown_rotation_cannot_prove_remote_session_ended(self):
        self.login()
        self.expire()
        self.provider.on_refresh = lambda: (_ for _ in ()).throw(OSError('fixture interrupted'))
        with self.assertRaises(AuthFailure):
            self.manager.list_models()
        self.manager.disconnect()
        self.assertEqual(self.manager.status()['remote_revocation'], 'unconfirmed')

    def test_strict_mode_and_missing_credit_ack_block_dispatch(self):
        self.login()
        self.manager.list_models()
        with self.assertRaises(AuthFailure):
            self.policy.configure(2, 1000, 'subscription', False)
        self.policy.configure(2, 1000, 'strict_plan_only', False)
        with self.assertRaisesRegex(AuthFailure, '严格'):
            self.reserve()
        self.assertFalse(self.manager.status()['api_fallback'])

    def test_reservation_idempotency_single_concurrency_and_no_double_dispatch(self):
        self.ready()
        call = self.reserve()
        self.assertEqual(self.reserve(), call)
        with self.assertRaises(AuthFailure):
            self.reserve(input_hash='0' * 64)
        with self.assertRaises(AuthFailure):
            self.reserve('another')
        self.assertEqual(self.policy.dispatch(call['id']), 'fixture-access-secret')
        with self.assertRaises(AuthFailure):
            self.policy.dispatch(call['id'])
        self.policy.finish(call['id'], 'completed', {'input_tokens': 30, 'output_tokens': 12, 'secret': 'discard'})
        self.assertEqual(self.policy.status()['calls_used_or_reserved'], 1)
        self.assertNotIn('secret', self.vault.read()['calls'][call['id']]['usage'])

    def test_budget_exhaustion_unknown_usage_and_interrupted_acknowledgement(self):
        self.ready(calls=1)
        call = self.reserve()
        self.policy.dispatch(call['id'])
        reopened = self.make_manager()
        with self.assertRaises(AuthFailure):
            reopened.disconnect()
        policy = UsagePolicy(reopened)
        with self.assertRaises(AuthFailure):
            policy.acknowledge_interrupted(call['id'], False)
        policy.acknowledge_interrupted(call['id'], True)
        self.assertEqual(self.vault.read()['calls'][call['id']]['state'], 'unknown_acknowledged')
        with self.assertRaisesRegex(AuthFailure, '预算'):
            self.reserve('second')
        self.assertIsNone(self.vault.read()['calls'][call['id']]['usage'])
        self.assertIsNone(self.vault.read()['calls'][call['id']]['cost'])

    def test_cancel_before_send_releases_reservation_but_dispatched_cancel_does_not(self):
        self.ready(calls=1)
        first = self.reserve()
        self.policy.finish(first['id'], 'cancelled_before_dispatch')
        self.assertEqual(self.policy.status()['calls_used_or_reserved'], 0)
        second = self.reserve('second')
        self.policy.dispatch(second['id'])
        with self.assertRaises(AuthFailure):
            self.policy.finish(second['id'], 'cancelled_before_dispatch')
        self.policy.finish(second['id'], 'incomplete')
        self.assertEqual(self.policy.status()['calls_used_or_reserved'], 1)

    def test_actual_input_overrun_pauses_subsequent_dispatch(self):
        self.ready(tokens=200)
        call = self.reserve()
        self.policy.dispatch(call['id'])
        self.policy.finish(call['id'], 'completed', {'input_tokens': 300, 'output_tokens': True})
        self.assertTrue(self.policy.status()['paused'])
        self.assertEqual(self.policy.status()['input_tokens_used_or_reserved'], 300)
        with self.assertRaises(AuthFailure):
            self.reserve('second')

    def test_stale_account_revision_model_and_invalid_budget_rejected(self):
        self.ready()
        status = self.manager.status()
        with self.assertRaises(AuthFailure):
            self.reserve(revision=status['revision'] - 1)
        with self.assertRaises(AuthFailure):
            self.reserve(model='unlisted-model')
        for args in ((True, 1000, 'subscription', True), (1, 1000, 'api', True), (1, -1, 'subscription', True)):
            with self.assertRaises(AuthFailure):
                self.policy.configure(*args)

    def test_model_removed_between_reservation_and_dispatch_is_rechecked(self):
        self.ready()
        call = self.reserve()
        with self.vault.transaction() as (state, save):
            state['profiles'][state['active']]['models'] = []
            save(state)
        with self.assertRaises(AuthFailure):
            self.policy.dispatch(call['id'])
        self.assertEqual(self.vault.read()['calls'][call['id']]['state'], 'reserved')

    def test_http_ui_status_budget_and_no_inference_without_authorization(self):
        app = create_app(self.root / 'books', 'fixture-local-token', 12345, connection_manager=self.manager)
        with TestClient(app, base_url='http://127.0.0.1:12345', headers={'Authorization':'Bearer fixture-local-token'}) as client:
            self.assertEqual(client.post('/connection/probe', json={'model':'fixture-model','acknowledge_usage':True}).status_code, 409)
            self.ready()
            public = client.get('/connection').json()
            self.assertTrue(public['usage_policy']['configured'])
            self.assertNotIn('fixture-access-secret', json.dumps(public))
            result = client.post('/connection/budget', json={'max_calls':2,'max_input_tokens':1000,'mode':'strict_plan_only'})
            self.assertEqual(result.status_code, 200)
            self.assertEqual(client.post('/connection/probe', json={'model':'fixture-model','acknowledge_usage':True}).status_code, 409)

    def test_invalid_credentials_rejected(self):
        key = self.login()
        credential = self.vault.read()['profiles'][key]['credential']
        for changes in ({'expires_at':float('nan')}, {'refresh_token':None}, {'access_token':123}, {'scopes':'not-a-list'}):
            with self.assertRaises(AuthFailure):
                validate_credentials({**credential, **changes})

    def test_http_probe_records_terminal_usage_and_limit_pause(self):
        self.ready(calls=3)
        requests = []
        class Response:
            status_code = 200
            headers = {'content-type':'text/event-stream', 'x-request-id':'fixture-http'}
            async def aiter_bytes(self):
                yield ('data: ' + json.dumps({'type':'response.output_text.delta','delta':'合成测试'}) + '\n\n').encode()
                yield ('data: ' + json.dumps({'type':'response.completed','response':{'id':'fixture-response', 'status':'completed', 'output':[{'type':'message','content':[{'type':'output_text','text':'合成测试'}]}], 'usage':{'input_tokens':7,'output_tokens':4}}}) + '\n\n').encode()
        class Client:
            async def __aenter__(self): return self
            async def __aexit__(self, *args): pass
            @asynccontextmanager
            async def stream(self, method, url, **kwargs):
                requests.append((method,url,kwargs))
                yield Response()
        app = create_app(self.root / 'books', 'fixture-local-token', 12345, connection_manager=self.manager)
        with TestClient(app, base_url='http://127.0.0.1:12345', headers={'Authorization':'Bearer fixture-local-token'}) as client, patch('engine.model_adapter.httpx.AsyncClient', return_value=Client()):
            result = client.post('/connection/probe', json={'model':'fixture-model','acknowledge_usage':True})
            events = [json.loads(line) for line in result.text.splitlines()]
            self.assertEqual(events[-1]['type'], 'completed')
            self.assertEqual(events[-1]['request_id'], 'fixture-response')
            call = list(self.vault.read()['calls'].values())[-1]
            self.assertEqual(call['usage'], {'input_tokens':7,'output_tokens':4})
            self.assertEqual(call['state'], 'completed')
            self.assertEqual(call['diagnostics']['http_request_id'], 'fixture-http')
            self.assertEqual(call['diagnostics']['request_id'], 'fixture-response')
            self.assertFalse(requests[0][2]['json']['store'])
            self.assertEqual(requests[0][1], 'https://api.openai.com/v1/responses')
            Response.status_code = 429
            result = client.post('/connection/probe', json={'model':'fixture-model','acknowledge_usage':True})
            self.assertEqual(json.loads(result.text)['type'], 'failed')
            self.assertTrue(self.policy.status()['paused'])
            result = client.post('/connection/probe', json={'model':'fixture-model','acknowledge_usage':True})
            self.assertEqual(result.status_code, 409)
            self.assertEqual(len(requests), 2)

    def test_unknown_model_stream_blocks_restart_until_acknowledged(self):
        import asyncio
        import httpx
        from engine.model_adapter import ModelCall, TextRequest, SubscriptionTextAdapter
        self.ready(calls=3)
        async def run():
            transport = httpx.MockTransport(lambda _: httpx.Response(200,
                headers={'content-type':'text/event-stream'}, content=b'data: {"type":"response.output_text.delta","delta":"partial"}\n\n'))
            request = TextRequest.create({'model':'fixture-model','input':[{'role':'user','content':'fixture'}], 'store':False,'stream':True})
            call = ModelCall(self.policy, SubscriptionTextAdapter(transport=transport), request,
                             estimated_input_tokens=128, request_key='fixture-interrupted-model')
            return [event async for event in call.stream()]
        events = asyncio.run(run())
        self.assertEqual(events[-1]['outcome'], 'outcome_unknown')
        restarted = UsagePolicy(self.make_manager())
        self.assertEqual(restarted.status()['calls_used_or_reserved'], 1)
        self.assertEqual(restarted.status()['pending'][0]['state'], 'outcome_unknown')
        with self.assertRaises(AuthFailure): self.reserve(key='cannot-replay')
        pending = restarted.status()['pending'][0]
        restarted.acknowledge_interrupted(pending['id'], True)
        self.assertEqual(restarted.status()['calls_used_or_reserved'], 1)
        self.assertEqual(restarted.status()['pending'], [])

    def test_corrupt_vault_does_not_block_manuscript_health_or_save(self):
        app = create_app(self.root / 'books', 'fixture-local-token', 12345, connection_manager=self.manager)
        self.vault.path.write_bytes(b'damaged fixture')
        with TestClient(app, base_url='http://127.0.0.1:12345', headers={'Authorization':'Bearer fixture-local-token'}) as client:
            self.assertEqual(client.get('/health').status_code, 200)
            self.assertEqual(client.get('/connection').json()['state'], 'storage_error')
            book = client.post('/books', json={'title':'vault failure fixture'}).json()['id']
            self.assertEqual(client.put(f'/books/{book}/draft', json={'base_revision':0, 'content':'safe draft'}).status_code, 200)

    def test_skill_execution_with_actual_connection_and_usage_ledger(self):
        import asyncio
        import httpx
        from engine.model_adapter import SubscriptionTextAdapter
        from engine.skill_execution import SkillExecution
        from engine.skill_outputs import SourceText
        from engine.skill_registry import SkillRegistry
        from engine.skill_runtime import SkillRuntime
        self.ready(calls=3)
        registry = SkillRegistry(Path(__file__).resolve().parents[1])
        runtime = SkillRuntime(self.root / 'skill-runtime')
        key = next(row['key'] for row in runtime.register(registry) if row['skill_id']=='narrative-review')
        profile = runtime.authorize(registry,project_id='fixture-project',task_types=['review'],models=['fixture-model'],
            skill_keys=[key],max_calls=1,max_input_tokens=1000,confirmed=True)
        source = SourceText('scene','version','合成场景。')
        context = registry.prepare('review',{'document_version':'version','document_hash':source.sha256,
            'full_scene':source.text,'adjacent_context':'','author_constraints':[],
            'evidence_sources':[{'source_id':'scene','version_id':'version','text':source.text,'sha256':source.sha256}]})
        raw = '{"issues":[]}'
        events = [{'type':'response.output_text.delta','delta':raw},
                  {'type':'response.completed','response':{'id':'fixture-response','status':'completed',
                    'output':[{'type':'message','content':[{'type':'output_text','text':raw}]}],
                    'usage':{'input_tokens':12,'output_tokens':5}}}]
        wire = ''.join('data: '+json.dumps(item)+'\n\n' for item in events).encode()
        transport = httpx.MockTransport(lambda _:httpx.Response(200,headers={'content-type':'text/event-stream'},content=wire))
        execution = SkillExecution(runtime,registry,self.policy,SubscriptionTextAdapter(transport=transport),context,
            profile_id=profile,project_id='fixture-project',model='fixture-model',run_id='fixture-run',
            request_key='fixture-request',estimated_input=128,source=source)
        async def consume(): return [item async for item in execution.stream()]
        output = asyncio.run(consume())
        self.assertTrue(output[-1]['experiment_eligible'])
        self.assertFalse(output[-1]['acceptance_allowed'])
        self.assertEqual(self.policy.status()['calls_used_or_reserved'],1)
        self.assertEqual(next(iter(self.vault.read()['calls'].values()))['state'],'completed')
        receipt = runtime.execution_record(execution.call['id'])
        self.assertEqual(receipt['call']['actual_input'],12)
        self.assertNotIn('fixture-access-secret',json.dumps(receipt))

    def test_real_transport_refresh_form_and_atomic_token_set(self):
        key = self.login()
        original = self.vault.read()['profiles'][key]['credential']
        with patch('engine.connection_provider.httpx.Client') as factory:
            client = factory.return_value.__enter__.return_value
            response = client.post.return_value
            response.status_code = 200
            response.json.return_value = {'access_token':'fixture-next', 'refresh_token':'fixture-next-refresh',
                                          'expires_in':3600, 'token_type':'Bearer'}
            result = OpenAISubscriptionProvider().refresh(original)
            self.assertEqual(result['scopes'], original['scopes'])
            self.assertEqual(result['refresh_token'], 'fixture-next-refresh')
            request = client.post.call_args.kwargs['data']
            self.assertEqual(request['client_id'], 'oaiapp_fixture')
            self.assertEqual(request['resource'], 'https://api.openai.com/v1')
            self.assertNotIn('scope', request)
            self.assertFalse(factory.call_args.kwargs['follow_redirects'])

    def test_refresh_identity_and_unsafe_revocation_endpoint_rejected(self):
        key = self.login()
        original = self.vault.read()['profiles'][key]['credential']
        with patch('engine.connection_provider.httpx.Client') as factory, patch('engine.connection_provider.jwt.PyJWKClient'), patch('engine.connection_provider.jwt.decode') as decode:
            client = factory.return_value.__enter__.return_value
            client.post.return_value.status_code = 200
            client.post.return_value.json.return_value = {'access_token':'fixture-next', 'refresh_token':'fixture-next-refresh',
                'id_token':'fixture-id', 'expires_in':3600, 'token_type':'Bearer'}
            decode.return_value = {'sub':'wrong-subject'}
            with self.assertRaises(AuthFailure):
                OpenAISubscriptionProvider().refresh(original)
            self.assertEqual(decode.call_args.kwargs['audience'], 'oaiapp_fixture')
            self.assertEqual(decode.call_args.kwargs['issuer'], 'https://auth.openai.com')
            client.post.reset_mock()
            client.get.return_value.json.return_value = {'revocation_endpoint':'https://untrusted.invalid/collect'}
            with self.assertRaises(AuthFailure):
                OpenAISubscriptionProvider().revoke(original)
            client.post.assert_not_called()

    def test_dispatch_budget_shared_between_independent_managers(self):
        self.ready()
        policy = UsagePolicy(self.make_manager())
        gate = threading.Barrier(2)
        status = self.manager.status()
        def reserve(index):
            gate.wait()
            try:
                return policy.reserve(connection_id=status['id'], revision=status['revision'], model='fixture-model',
                    input_hash='a'*64, estimated_input_tokens=128, request_key=f'parallel-{index}')['state']
            except AuthFailure:
                return 'blocked'
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(reserve, (1,2)))
        self.assertEqual(sorted(results), ['blocked','reserved'])

    @unittest.skipUnless(os.name == 'nt', 'Windows DPAPI only')
    def test_real_dpapi_synthetic_round_trip_and_integrity(self):
        vault = CredentialVault(self.root / 'native-vault', protector=WindowsDPAPI())
        value = {'version':1, 'secret':'synthetic-dpapi-test-only'}
        with vault.transaction() as (_state, save):
            save(value)
        self.assertEqual(vault.read(), value)
        self.assertNotIn(b'synthetic-dpapi-test-only', vault.path.read_bytes())
        damaged = vault.path.read_bytes()[:-16] + bytes(16)
        vault.path.write_bytes(damaged)
        with self.assertRaises(VaultFailure):
            vault.read()

    @unittest.skipUnless(os.name == 'nt', 'Windows DPAPI process-lock fixture')
    def test_process_lock_serializes_separate_engines(self):
        vault = CredentialVault(self.root / 'process-vault')
        code = """from pathlib import Path
import sys
from engine.credential_vault import CredentialVault
v = CredentialVault(Path(sys.argv[1]))
print('ready', flush=True)
with v.transaction() as (state, save):
    state['count'] += 1
    save(state)
"""
        process = None
        try:
            with vault.transaction() as (_state, save):
                save({'version':1, 'count':0})
                process = subprocess.Popen([sys.executable, '-c', code, str(vault.directory)],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                self.assertEqual(process.stdout.readline().strip(), 'ready')
                self.assertIsNone(process.poll())
                save({'version':1, 'count':2})
            _, error = process.communicate(timeout=10)
            self.assertEqual(process.returncode, 0, error)
            self.assertEqual(vault.read()['count'], 3)
        finally:
            if process and process.poll() is None:
                process.kill()
                process.communicate()


if __name__ == '__main__':
    unittest.main()
