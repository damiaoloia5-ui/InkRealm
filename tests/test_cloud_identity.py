import os
from pathlib import Path
import tempfile
import unittest
from dataclasses import replace

from cryptography.hazmat.primitives.twofactor.totp import TOTP
from cryptography.hazmat.primitives.hashes import SHA1
from cloud.access import AccessDenied
from cloud.settings import Settings
from cloud.store import CloudStore, StoreError
from cloud.identity import Identity, IdentityError


PASSWORD='synthetic-password-2026'


class CloudIdentityTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.config=Settings(self.root/'service',os.urandom(32),'test')
        self.store=CloudStore(self.config)
        self.now=1793577600.0
        self.identity=Identity(self.store,lambda:self.now)

    def tearDown(self):self.temp.cleanup()

    def action(self,purpose):
        with self.store.transaction() as db:
            return db.execute('SELECT token FROM outbox WHERE purpose=? AND state=?',(purpose,'pending')).fetchone()[0]

    def signup(self,email='writer@example.invalid'):
        self.identity.register(email,PASSWORD)
        self.identity.consume_action(self.action('verify'),'verify')
        return self.identity.login(email,PASSWORD)['token']

    def test_storage_encrypted_wrong_key_and_environment_rejected(self):
        self.signup()
        raw=self.store.path.read_bytes()
        for forbidden in (b'SQLite format 3',b'writer@example.invalid',PASSWORD.encode()):
            self.assertNotIn(forbidden,raw)
        with self.assertRaises(Exception):CloudStore(replace(self.config,encryption_key=os.urandom(32)))
        with self.assertRaises(StoreError):CloudStore(replace(self.config,environment='development'))
        with self.store.transaction() as db:self.assertEqual(db.execute('SELECT count(*) FROM accounts').fetchone()[0],1)

    def test_unverified_duplicate_and_single_use_verification(self):
        self.identity.register('writer@example.invalid',PASSWORD)
        token=self.action('verify')
        self.identity.register('writer@example.invalid','different-password-2026')
        with self.assertRaises(IdentityError):self.identity.login('writer@example.invalid',PASSWORD)
        self.identity.consume_action(token,'verify')
        with self.assertRaises(IdentityError):self.identity.consume_action(token,'verify')
        self.identity.login('writer@example.invalid',PASSWORD)
        with self.assertRaises(IdentityError):self.identity.login('writer@example.invalid','different-password-2026')

    def test_reset_revokes_existing_sessions_and_expires(self):
        token=self.signup()
        self.identity.request_reset('writer@example.invalid')
        action=self.action('reset')
        self.identity.consume_action(action,'reset','new-password-2026')
        with self.store.transaction() as db:
            with self.assertRaises(IdentityError):self.identity.current(db,token)
        with self.assertRaises(IdentityError):self.identity.consume_action(action,'reset',PASSWORD)
        self.identity.login('writer@example.invalid','new-password-2026')
        self.identity.request_reset('writer@example.invalid')
        expired=self.action('reset');self.now+=1801
        with self.assertRaises(IdentityError):self.identity.consume_action(expired,'reset',PASSWORD)

    def test_admin_mfa_replay_roles_and_revision(self):
        uri=self.identity.bootstrap_admin('operator@example.invalid',PASSWORD,['operations'])
        self.assertTrue(uri.startswith('otpauth://'))
        token=self.identity.login('operator@example.invalid',PASSWORD)['token']
        with self.store.transaction() as db:
            with self.assertRaises(AccessDenied):self.identity.authorize(db,token,'community.edit')
            secret=db.execute('SELECT totp_secret FROM accounts').fetchone()[0]
        code=TOTP(secret,6,SHA1(),30).generate(self.now).decode()
        self.identity.verify_mfa(token,code)
        with self.assertRaises(IdentityError):self.identity.verify_mfa(token,code)
        with self.store.transaction() as db:
            self.identity.authorize(db,token,'community.edit')
            with self.assertRaises(AccessDenied):self.identity.authorize(db,token,'release.publish')
            db.execute('UPDATE accounts SET revision=revision+1')
        with self.store.transaction() as db:
            with self.assertRaises(IdentityError):self.identity.current(db,token)

    def test_rate_limits_survive_failed_transactions(self):
        self.signup()
        for _ in range(7):
            with self.assertRaises(IdentityError):self.identity.login('writer@example.invalid','wrong-password-2026')
        with self.assertRaisesRegex(IdentityError,'尝试次数'):
            self.identity.login('writer@example.invalid',PASSWORD)
        self.now+=901
        self.identity.login('writer@example.invalid',PASSWORD)

    def test_backup_restores_to_new_directory_and_revokes_access(self):
        token=self.signup()
        backup=self.store.backup()
        self.assertNotIn(b'writer@example.invalid',backup.read_bytes())
        destination=self.root/'restored'
        self.store.restore_copy(backup,destination)
        restored=CloudStore(replace(self.config,directory=destination))
        with restored.transaction() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM accounts').fetchone()[0],1)
            with self.assertRaises(IdentityError):Identity(restored).current(db,token)
        with self.assertRaises(StoreError):self.store.restore_copy(backup,destination)

    def test_rollback_and_configuration_guards(self):
        with self.assertRaises(RuntimeError):
            with self.store.transaction() as db:
                db.execute('INSERT INTO metadata VALUES (?,?)',('temporary','value'))
                raise RuntimeError('abort')
        with self.store.transaction() as db:
            self.assertIsNone(db.execute('SELECT 1 FROM metadata WHERE key=?',('temporary',)).fetchone())
        with self.assertRaises(ValueError):replace(self.config,environment='production')
        with self.assertRaises(ValueError):replace(self.config,encryption_key=b'bad')
        with self.assertRaises(ValueError):replace(self.config,public_origin='http://example.invalid')
