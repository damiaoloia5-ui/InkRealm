from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid

from engine.library import Library, LibraryError, RevisionConflict, IntegrityError, SchemaError, DDL, ACCEPTANCE_DDL, DRAFT_DDL, SCHEMA_VERSION
from engine.preferences import PreferenceStore
from engine.library_backup import create_backup, verify_backup, restore_backup


class PreferenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.lib = Library(self.root / '资料 library')
        self.store = PreferenceStore(self.lib)
        self.p = self.lib.create_project('作品甲')
        self.c = self.lib.create_chapter(self.p, '第一章')
        self.text = '甲推开门。\r\n他没有回头。'
        self.v = self.lib.add_version(self.p, self.c, self.text.encode())
        self.e = self.event()

    def anchor(self, **changes):
        value = {'version_id': self.v['id'], 'start': 0, 'end': 5,
                 'hash': hashlib.sha256(self.text[:5].encode()).hexdigest()}
        value.update(changes)
        return value

    def event(self, **changes):
        args = dict(event_id=uuid.uuid4().hex, chapter_id=self.c, document_version=self.v['id'], actor='author',
                    action='accepted', reason='本次修改只修正动作顺序', before=self.anchor())
        args.update(changes)
        return self.store.record_event(self.p, **args)

    def propose(self, **changes):
        args = dict(preference_id=uuid.uuid4().hex, rule_text='甲不以解释性独白收尾',
                    scope={'entities': ['甲']}, event_refs=[self.e['id']], proposed_by='model',
                    positive_examples=[{'event_id': self.e['id'], 'side': 'before'}])
        args.update(changes)
        return self.store.propose(self.p, **args)

    def change_args(self, preference, **changes):
        args = dict(preference_id=preference['id'], operation='activate',
                    expected_revision=self.store.state(self.p)['revision'], proposal_hash=preference['fingerprint'],
                    confirmed_scope=preference['payload']['scope'], actor='author', reason='作者确认这个范围',
                    request_id=uuid.uuid4().hex, author_confirmed=True)
        args.update(changes)
        return args

    def activate(self, preference):
        return self.store.change(self.p, **self.change_args(preference))

    def release(self, preferences, **changes):
        args = dict(release_id=uuid.uuid4().hex, preference_ids=[item['id'] for item in preferences],
                    context={'entities': ['甲']}, expected_revision=self.store.state(self.p)['revision'])
        args.update(changes)
        return self.store.release(self.p, **args)

    def test_event_alone_never_creates_or_activates_preference(self):
        self.assertEqual(self.store.state(self.p), {'revision': 0, 'preferences': []})
        self.assertEqual(self.lib.acceptance_state(self.p, self.c)['base_revision'], 0)
        preference = self.propose()
        self.assertEqual(preference['status'], 'proposed')
        self.assertIsNone(preference['confirmed_by'])
        release = self.release([preference])
        self.assertEqual(release['payload']['included'], [])
        self.assertEqual(release['payload']['excluded'][0]['reason'], 'inactive')

    def test_span_hash_bounds_version_and_edited_pair_checked(self):
        for anchor in [self.anchor(hash='f' * 64), self.anchor(start=-1), self.anchor(end=999), self.anchor(start=True)]:
            with self.assertRaises(LibraryError):
                self.event(before=anchor)
        with self.assertRaises(LibraryError):
            self.event(action='edited')
        other = self.lib.create_chapter(self.p, '第二章')
        version = self.lib.add_version(self.p, other, self.text.encode())
        with self.assertRaises(LibraryError):
            self.event(after=self.anchor(version_id=version['id']))
        result = self.event(action='edited', after=self.anchor())
        self.assertEqual(result['payload']['after']['hash'], self.anchor()['hash'])

    def test_model_reader_provenance_is_not_changed_to_author(self):
        for actor in ('model', 'reader'):
            event = self.event(actor=actor, action='requested')
            preference = self.propose(event_refs=[event['id']], proposed_by=actor, positive_examples=[])
            with self.assertRaises(LibraryError):
                self.store.change(self.p, **self.change_args(preference, actor=actor))
            self.activate(preference)
            self.assertEqual(self.store.events(self.p)[-1]['actor'], actor)
            self.assertEqual(self.store.state(self.p)['preferences'][-1]['payload']['proposed_by'], actor)

    def test_explicit_confirmation_exact_scope_and_hash_required(self):
        preference = self.propose()
        for changes in ({'author_confirmed': False}, {'proposal_hash': 'f' * 64},
                        {'confirmed_scope': {'entities': ['乙']}}, {'actor': 'model'}):
            with self.assertRaises(LibraryError):
                self.store.change(self.p, **self.change_args(preference, **changes))
        self.assertEqual(self.store.state(self.p)['revision'], 0)
        self.assertEqual(self.store.state(self.p)['preferences'][0]['status'], 'proposed')

    def test_scope_does_not_default_to_global_or_personal(self):
        for scope in ({}, {'level': 'personal'}, {'level': 'project', 'entities': ['甲']}):
            with self.assertRaises(LibraryError):
                self.propose(scope=scope)
        local = self.propose(scope={'entities': ['甲'], 'scenes': ['争执'], 'genres': ['悬疑']})
        broad = self.propose(scope={'level': 'project'})
        self.activate(local)
        self.activate(broad)
        wrong = self.release([local, broad], context={'entities': ['乙'], 'scenes': ['争执'], 'genres': ['悬疑']})
        self.assertEqual([item['id'] for item in wrong['payload']['included']], [broad['id']])
        matching = self.release([local], context={'entities': ['甲'], 'scenes': ['争执'], 'genres': ['悬疑']})
        self.assertEqual(len(matching['payload']['included']), 1)
        self.assertEqual(self.release([local], context={'entities': ['甲']})['payload']['included'], [])

    def test_cross_project_event_preference_release_and_conflict_refs_rejected(self):
        preference = self.propose()
        self.activate(preference)
        release = self.release([preference])
        other = self.lib.create_project('作品乙同名人物甲')
        with self.assertRaises(LibraryError):
            self.store.propose(other, preference_id=uuid.uuid4().hex, rule_text='rule', scope={'entities': ['甲']},
                               event_refs=[self.e['id']], proposed_by='author')
        with self.assertRaises(LibraryError):
            self.store.release(other, release_id=uuid.uuid4().hex, preference_ids=[preference['id']],
                               context={'entities': ['甲']}, expected_revision=0)
        with self.assertRaises(LibraryError):
            self.store.release_state(other, release['id'])
        with self.assertRaises(LibraryError):
            self.propose(conflicts_with=[uuid.uuid4().hex])

    def test_event_and_proposal_retries_are_idempotent_but_changes_rejected(self):
        result = self.event(event_id=self.e['id'])
        self.assertEqual(result, self.e)
        with self.assertRaises(RevisionConflict):
            self.event(event_id=self.e['id'], reason='different')
        preference = self.propose()
        self.assertEqual(self.propose(preference_id=preference['id']), preference)
        with self.assertRaises(RevisionConflict):
            self.propose(preference_id=preference['id'], rule_text='changed rule')

    def test_change_retry_after_revocation_returns_historical_receipt(self):
        preference = self.propose()
        args = self.change_args(preference)
        receipt = self.store.change(self.p, **args)
        self.store.change(self.p, **self.change_args(preference, operation='revoke'))
        self.assertEqual(self.store.change(self.p, **args), receipt)
        self.assertEqual(self.store.state(self.p)['preferences'][0]['status'], 'revoked')
        args['reason'] = 'different reason'
        with self.assertRaises(RevisionConflict):
            self.store.change(self.p, **args)
        with self.assertRaises(RevisionConflict):
            self.activate(preference)

    def test_concurrent_confirmations_same_epoch_only_one_wins(self):
        preferences = [self.propose(), self.propose(rule_text='甲用动作结束对话')]
        inputs = [self.change_args(item) for item in preferences]
        barrier = threading.Barrier(2)
        def worker(args):
            barrier.wait()
            try:
                return self.store.change(self.p, **args)['revision']
            except RevisionConflict:
                return 'conflict'
        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(list(pool.map(worker, inputs)), [1, 'conflict'])

    def test_revocation_stales_old_release_excludes_new_and_preserves_text(self):
        preference = self.propose()
        self.activate(preference)
        release = self.release([preference])
        self.assertFalse(release['stale'])
        old_payload = release['payload']
        self.store.change(self.p, **self.change_args(preference, operation='revoke'))
        previous = self.store.release_state(self.p, release['id'])
        self.assertTrue(previous['stale'])
        self.assertEqual(previous['payload'], old_payload)
        self.assertEqual(self.release([preference])['payload']['included'], [])
        self.assertEqual(self.lib.read_version(self.p, self.c, self.v['id']).decode(), self.text)
        self.assertEqual(self.lib.acceptance_state(self.p, self.c)['base_revision'], 0)

    def test_release_retry_stale_revision_and_registered_conflict(self):
        first = self.propose()
        second = self.propose(rule_text='相反规则', conflicts_with=[first['id']])
        self.activate(first)
        self.activate(second)
        with self.assertRaises(RevisionConflict):
            self.release([first, second])
        release = self.release([first])
        retry = self.release([first], release_id=release['id'])
        self.assertEqual(retry, release)
        self.store.change(self.p, **self.change_args(first, operation='revoke'))
        self.assertTrue(self.release([first], release_id=release['id'], expected_revision=2)['stale'])
        with self.assertRaises(RevisionConflict):
            self.release([first], expected_revision=2)

    def test_transaction_failure_rolls_back_status_epoch_and_history(self):
        preference = self.propose()
        with self.lib.connection() as db:
            db.execute("CREATE TRIGGER fail_epoch BEFORE INSERT ON preference_heads BEGIN SELECT RAISE(ABORT,'injected'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.activate(preference)
        self.assertEqual(self.store.state(self.p)['revision'], 0)
        self.assertEqual(self.store.state(self.p)['preferences'][0]['status'], 'proposed')
        with self.lib.connection() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM preference_changes').fetchone()[0], 0)

    def test_immutable_sources_proposals_history_and_releases(self):
        preference = self.propose()
        self.activate(preference)
        self.release([preference])
        statements = ["UPDATE style_preferences SET payload='{}'", 'DELETE FROM style_preferences']
        for table in ('preference_events', 'preference_changes', 'preference_releases'):
            statements += [f"UPDATE {table} SET payload='{{}}'", f'DELETE FROM {table}']
        for sql in statements:
            with self.assertRaises(sqlite3.IntegrityError), self.lib.connection() as db:
                db.execute(sql)

    def test_damaged_source_blocks_activation_and_release_but_not_revocation(self):
        first, second = self.propose(), self.propose(rule_text='另一个规则')
        self.activate(first)
        self.lib.blob_path(self.p, self.v['content_hash']).write_bytes(b'bad')
        with self.assertRaises(IntegrityError):
            self.activate(second)
        with self.assertRaises(IntegrityError):
            self.release([first])
        self.store.change(self.p, **self.change_args(first, operation='revoke'))

    def test_invalid_example_reference_is_rejected(self):
        for example in ({'event_id': self.e['id'], 'side': 'after'},
                        {'event_id': uuid.uuid4().hex, 'side': 'before'}):
            with self.assertRaises(LibraryError):
                self.propose(positive_examples=[example])

    def test_backup_roundtrip_preserves_preference_history_and_staleness(self):
        preference = self.propose()
        self.activate(preference)
        release = self.release([preference])
        self.store.change(self.p, **self.change_args(preference, operation='revoke'))
        backup, target = self.root / 'backup', self.root / 'restore'
        create_backup(self.lib.directory, backup)
        manifest = verify_backup(backup)
        self.assertEqual((manifest['schema_version'], manifest['preference_events'], manifest['preferences']), (SCHEMA_VERSION, 1, 1))
        restore_backup(backup, target)
        restored = PreferenceStore(Library(target))
        self.assertEqual(restored.state(self.p), self.store.state(self.p))
        self.assertTrue(restored.release_state(self.p, release['id'])['stale'])
        self.assertEqual(restored.events(self.p), self.store.events(self.p))

    def test_v3_migration_backup_and_failure_rollback(self):
        old = self.root / 'v3'
        old.mkdir()
        with closing(sqlite3.connect(old / 'library.sqlite3')) as db:
            for sql in DDL + ACCEPTANCE_DDL + DRAFT_DDL:
                db.execute(sql)
            db.execute('PRAGMA user_version=3')
            db.execute('INSERT INTO projects VALUES (?,?,?,0)', (self.p, 'old', uuid.uuid4().hex))
            db.commit()
        with self.assertRaises(SchemaError):
            Library(old)
        with patch('engine.library.PREFERENCE_DDL', ['CREATE TABLE partial(id)', 'INVALID SQL']):
            with self.assertRaises(sqlite3.Error):
                Library(old, upgrade=True)
        with closing(sqlite3.connect(old / 'library.sqlite3')) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 3)
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='partial'").fetchone())
        package = next((old / 'schema-backups').iterdir())
        self.assertEqual(verify_backup(package)['schema_version'], 3)
        self.assertTrue(restore_backup(package, self.root / 'restored-v3')['requires_migration'])
        upgraded = Library(old, upgrade=True)
        self.assertEqual(PreferenceStore(upgraded).state(self.p), {'revision': 0, 'preferences': []})

    def test_cli_requires_flag_and_rejects_unknown_request_fields(self):
        preference = self.propose()
        request = self.root / 'confirm.json'
        args = self.change_args(preference)
        args.pop('author_confirmed')
        request.write_text(json.dumps(args, ensure_ascii=False), encoding='utf-8')
        command = [sys.executable, '-m', 'engine.library_cli', '--directory', str(self.lib.directory),
                   'preference-change', self.p, str(request)]
        denied = subprocess.run(command, capture_output=True, timeout=15)
        self.assertEqual(denied.returncode, 1)
        self.assertIn('error', json.loads(denied.stdout))
        accepted = subprocess.run(command + ['--confirm-author'], capture_output=True, timeout=15)
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        args['author_confirmed'] = True
        request.write_text(json.dumps(args), encoding='utf-8')
        self.assertEqual(subprocess.run(command, capture_output=True, timeout=15).returncode, 1)
        args.pop('author_confirmed')
        args['unknown_field'] = 1
        request.write_text(json.dumps(args), encoding='utf-8')
        result = subprocess.run(command + ['--confirm-author'], capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 1)
        self.assertIn('error', json.loads(result.stdout))

    def test_cli_event_proposal_release_and_queries_roundtrip(self):
        request = self.root / 'request.json'
        def run(command, payload=None, *args):
            params = [sys.executable, '-m', 'engine.library_cli', '--directory', str(self.lib.directory), command, self.p]
            if payload is not None:
                request.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8-sig')
                params.append(str(request))
            result = subprocess.run(params + list(args), capture_output=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return json.loads(result.stdout)
        event = run('preference-event', dict(event_id=uuid.uuid4().hex, chapter_id=self.c,
                    document_version=self.v['id'], actor='author', action='requested', reason='作者直接要求'))
        preference = run('preference-propose', dict(preference_id=uuid.uuid4().hex, rule_text='甲用行动表达',
                         scope={'entities': ['甲']}, event_refs=[event['id']], proposed_by='author'))
        args = self.change_args(preference)
        args.pop('author_confirmed')
        run('preference-change', args, '--confirm-author')
        release = run('preference-release', dict(release_id=uuid.uuid4().hex, preference_ids=[preference['id']],
                      context={'entities': ['甲']}, expected_revision=1))
        self.assertEqual(len(release['payload']['included']), 1)
        self.assertFalse(run('preference-release-state', None, release['id'])['stale'])
        self.assertEqual(run('preferences')['preferences'][0]['status'], 'active')
        self.assertEqual(run('preference-events')[-1]['actor'], 'author')
