import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import httpx
from fastapi import HTTPException
from fastapi.testclient import TestClient
from cloud.app import create_app
from cloud.settings import Settings
from cloud.store import CloudStore
from cloud.mail import MailSettings, send_pending
from engine.cloud_bridge import CloudBridge, CloudInput
from engine.secure_storage import DataProtector, register, unregister

PASSWORD = 'synthetic-account-password-2026'


class AccountWorkflows(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.settings = Settings(self.root/'cloud', os.urandom(32), 'test')
        self.app = create_app(self.settings, clock=lambda: 1793577600)
        self.client = TestClient(self.app)
        self.identity = self.app.state.identity

    def tearDown(self):
        self.client.close(); unregister(self.root); self.temp.cleanup()

    def signup(self):
        self.identity.register('writer@example.invalid', PASSWORD)
        with self.app.state.store.transaction() as db:
            token = db.execute('SELECT token FROM outbox').fetchone()[0]
        self.identity.consume_action(token, 'verify')
        return self.identity.login('writer@example.invalid', PASSWORD)['token']

    def test_deletion_survives_old_backup_restore_and_restart(self):
        token = self.signup(); headers = {'Authorization': 'Bearer '+token}
        store = self.app.state.store; backup = store.backup()
        response = self.client.post('/v1/me/deletion', headers=headers, json={'password': 'wrong-password-value'})
        self.assertEqual(response.status_code, 400)
        response = self.client.post('/v1/me/deletion', headers=headers, json={'password': PASSWORD})
        self.assertEqual(response.status_code, 200)
        self.assertNotEqual(self.client.get('/v1/me', headers=headers).status_code, 200)
        target = store.restore_copy(backup, self.root/'restored')
        restored = CloudStore(Settings(target, self.settings.encryption_key, 'test'))
        with restored.transaction() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM accounts').fetchone()[0], 0)
        for path in target.rglob('*'):
            if path.is_file(): self.assertNotIn(b'writer@example.invalid', path.read_bytes())

    def test_crash_after_deletion_record_replays_before_start(self):
        from cloud.erasure import write_record
        self.signup(); store = self.app.state.store
        with store.transaction() as db: uid = db.execute('SELECT id FROM accounts').fetchone()[0]
        write_record(store, uid)
        restarted = CloudStore(self.settings)
        with restarted.transaction() as db: self.assertEqual(db.execute('SELECT COUNT(*) FROM accounts').fetchone()[0], 0)

    def test_mail_fragment_and_no_duplicate_send_after_uncertainty(self):
        self.identity.register('writer@example.invalid', PASSWORD)
        messages = []
        class SMTP:
            def __init__(self, *args, **kwargs): pass
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def login(self, *args): pass
            def send_message(self, value): messages.append(value); return {}
        config = MailSettings('mail.example.invalid', 'test', 'synthetic', 'sender@example.invalid')
        result = send_pending(self.app.state.store, config, connect=SMTP, clock=lambda:1793577600)
        self.assertEqual(result['sent'], 1)
        self.assertIn('/account/#verify=', messages[0].get_content())
        self.assertNotIn('?token=', messages[0].get_content())
        self.identity.resend_verification('writer@example.invalid')
        class Failing(SMTP):
            def send_message(self, value): raise OSError('synthetic')
        self.assertEqual(send_pending(self.app.state.store, config, connect=Failing, clock=lambda:1793577600)['uncertain'], 1)
        self.assertEqual(send_pending(self.app.state.store, config, connect=SMTP, clock=lambda:1793577600)['sent'], 0)
        with self.app.state.store.transaction() as db:
            self.assertEqual(db.execute("SELECT token FROM outbox WHERE state='uncertain'").fetchone()[0], '')

    def test_local_bridge_encrypts_and_does_not_fetch_on_status(self):
        directory = self.root/'local'; directory.mkdir()
        register(directory, DataProtector(os.urandom(32)))
        calls = []
        def server(request):
            calls.append(request.url.path)
            if request.url.path.endswith('/login'): return httpx.Response(200, json={'token': 'synthetic-session-secret-12345'})
            if request.url.path == '/v1/me': return httpx.Response(200, json={'email': 'writer@example.invalid'})
            raise httpx.ConnectError('offline')
        bridge = CloudBridge(directory, origin='https://example.invalid', transport=httpx.MockTransport(server))
        self.assertFalse(bridge.status()['signed_in']); self.assertEqual(calls, [])
        result = bridge.action('login', CloudInput(email='writer@example.invalid', password=PASSWORD))
        self.assertNotIn('token', result)
        raw = (directory/'account.enc').read_bytes()
        for private in (b'writer@example.invalid', b'synthetic-session-secret', PASSWORD.encode()): self.assertNotIn(private, raw)
        restarted = CloudBridge(directory, origin='https://example.invalid', transport=httpx.MockTransport(server))
        self.assertTrue(restarted.status()['signed_in'])
        self.assertEqual(len(calls), 2)
        self.assertFalse(restarted.action('logout', CloudInput())['server_revoked'])
        self.assertFalse(restarted.status()['signed_in'])

    def test_no_plaintext_fallback_no_redirects_and_origin_binding(self):
        directory = self.root/'local'; directory.mkdir()
        with self.assertRaises(HTTPException): CloudBridge(directory, origin='https://example.invalid').action('login', CloudInput())
        for origin in ('http://example.invalid', 'https://user:secret@example.invalid', 'https://example.invalid/path'):
            with self.assertRaises(ValueError): CloudBridge(directory, origin=origin)
        register(directory, DataProtector(os.urandom(32)))
        bridge = CloudBridge(directory, origin='https://example.invalid', transport=httpx.MockTransport(lambda r: httpx.Response(302, json={}, headers={'location':'https://evil.invalid'})))
        with self.assertRaises(HTTPException): bridge.action('login', CloudInput())
        bridge._save({'origin':'https://old.invalid','token':'old-secret'})
        self.assertFalse(bridge.status()['signed_in'])

    def test_resend_invalidates_original_and_logout_revokes(self):
        self.identity.register('writer@example.invalid', PASSWORD)
        with self.app.state.store.transaction() as db: old = db.execute('SELECT token FROM outbox').fetchone()[0]
        self.identity.resend_verification('writer@example.invalid')
        with self.assertRaises(Exception): self.identity.consume_action(old, 'verify')
        with self.app.state.store.transaction() as db: token = db.execute("SELECT token FROM outbox WHERE state='pending'").fetchone()[0]
        self.identity.consume_action(token, 'verify')
        headers = {'Authorization':'Bearer '+self.identity.login('writer@example.invalid',PASSWORD)['token']}
        self.assertEqual(self.client.post('/v1/me/logout',headers=headers).status_code,200)
        self.assertNotEqual(self.client.get('/v1/me',headers=headers).status_code,200)
