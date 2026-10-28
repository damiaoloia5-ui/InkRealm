from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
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

from engine.library import Library, LibraryError, RevisionConflict, SchemaError, IntegrityError, DDL


class AcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.lib = Library(self.root)
        self.p = self.lib.create_project('作品')
        self.c = self.lib.create_chapter(self.p, '第一章')
        self.a = self.lib.add_version(self.p, self.c, b'original', status='original')
        self.b = self.lib.add_version(self.p, self.c, b'changed', parent_id=self.a['id'])

    def args(self, version=None, revision=0, current=None):
        version = version or self.a
        return dict(base_revision=revision, expected_current_version=current,
                    candidate_hash=version['content_hash'],
                    review={'decision': 'approved', 'reviewer': 'author', 'reviewed_hash': version['content_hash']},
                    request_id=uuid.uuid4().hex, author_confirmed=True)

    def accept(self, version=None, **kwargs):
        return self.lib.accept(self.p, self.c, (version or self.a)['id'], **(kwargs or self.args(version)))

    def test_accept_withdraw_and_reopen_preserve_history(self):
        first = self.accept()
        second = self.accept(self.b, **self.args(self.b, 1, self.a['id']))
        undone = self.lib.withdraw(self.p, self.c, second['id'], base_revision=2,
                                   expected_current_version=self.b['id'], reason='恢复原稿',
                                   request_id=uuid.uuid4().hex, author_confirmed=True)
        state = Library(self.root).acceptance_state(self.p, self.c)
        self.assertEqual(state['base_revision'], 3)
        self.assertEqual(state['current_version'], self.a['id'])
        self.assertEqual(undone['target_event'], second['id'])
        self.assertEqual(state['events'][0]['id'], first['id'])
        self.assertEqual(self.lib.read_version(self.p, self.c, self.b['id']), b'changed')

    def test_withdraw_first_returns_unaccepted_without_deletion(self):
        accepted = self.accept()
        self.lib.withdraw(self.p, self.c, accepted['id'], base_revision=1,
                          expected_current_version=self.a['id'], reason='尚未定稿',
                          request_id=uuid.uuid4().hex, author_confirmed=True)
        self.assertIsNone(self.lib.acceptance_state(self.p, self.c)['current_version'])
        self.assertEqual(len(self.lib.list_versions(self.p, self.c)), 2)

    def test_concurrent_same_base_only_one_wins(self):
        barrier = threading.Barrier(2)
        def worker(version):
            barrier.wait()
            try:
                return self.accept(version)['revision']
            except RevisionConflict:
                return 'conflict'
        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(worker, [self.a, self.b]))
        self.assertCountEqual(outcomes, [1, 'conflict'])
        self.assertEqual(len(self.lib.acceptance_state(self.p, self.c)['events']), 1)

    def test_retry_is_idempotent_but_payload_change_conflicts(self):
        args = self.args()
        receipt = self.accept(**args)
        self.accept(self.b, **self.args(self.b, 1, self.a['id']))
        self.assertEqual(self.accept(**args), receipt)
        args['review']['note'] = 'different payload'
        with self.assertRaises(RevisionConflict):
            self.accept(**args)
        self.assertEqual(self.lib.acceptance_state(self.p, self.c)['current_version'], self.b['id'])

    def test_missing_author_review_and_wrong_hash_rejected(self):
        for change in [{'author_confirmed': False}, {'review': {}}, {'candidate_hash': '0' * 64}]:
            args = self.args()
            args.update(change)
            with self.assertRaises(LibraryError):
                self.accept(**args)
        self.assertEqual(self.lib.acceptance_state(self.p, self.c)['base_revision'], 0)

    def test_stale_revision_or_pointer_cannot_overwrite(self):
        self.accept()
        for args in [self.args(self.b, 0, self.a['id']), self.args(self.b, 1, None)]:
            with self.assertRaises(RevisionConflict):
                self.accept(self.b, **args)
        self.assertEqual(self.lib.acceptance_state(self.p, self.c)['current_version'], self.a['id'])

    def test_cross_chapter_acceptance_rejected(self):
        other = self.lib.create_chapter(self.p, '第二章')
        with self.assertRaises(LibraryError):
            self.lib.accept(self.p, other, self.a['id'], **self.args())

    def test_failure_after_event_and_head_rolls_everything_back(self):
        with self.lib.connection() as db:
            db.execute("CREATE TRIGGER fail_revision BEFORE UPDATE ON projects BEGIN SELECT RAISE(ABORT,'injected'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.accept()
        state = self.lib.acceptance_state(self.p, self.c)
        self.assertEqual((state['base_revision'], state['current_version'], state['events']), (0, None, []))

    def test_history_is_immutable_and_old_acceptance_cannot_be_withdrawn(self):
        first = self.accept()
        self.accept(self.b, **self.args(self.b, 1, self.a['id']))
        with self.assertRaises(RevisionConflict):
            self.lib.withdraw(self.p, self.c, first['id'], base_revision=2,
                              expected_current_version=self.b['id'], reason='stale',
                              request_id=uuid.uuid4().hex, author_confirmed=True)
        for sql in ['DELETE FROM acceptance_events', "UPDATE acceptance_events SET review='{}'"]:
            with self.assertRaises(sqlite3.IntegrityError), self.lib.connection() as db:
                db.execute(sql)

    def test_damaged_candidate_not_accepted(self):
        self.lib.blob_path(self.p, self.a['content_hash']).write_bytes(b'bad')
        with self.assertRaises(IntegrityError):
            self.accept()
        self.assertEqual(self.lib.acceptance_state(self.p, self.c)['base_revision'], 0)

    def test_reviewed_hash_must_match_stored_blob_and_restore_is_checked(self):
        args = self.args()
        args['candidate_hash'] = args['review']['reviewed_hash'] = 'f' * 64
        with self.assertRaises(RevisionConflict):
            self.accept(**args)
        self.accept()
        second = self.accept(self.b, **self.args(self.b, 1, self.a['id']))
        self.lib.blob_path(self.p, self.a['content_hash']).write_bytes(b'bad')
        with self.assertRaises(IntegrityError):
            self.lib.withdraw(self.p, self.c, second['id'], base_revision=2,
                              expected_current_version=self.b['id'], reason='restore',
                              request_id=uuid.uuid4().hex, author_confirmed=True)
        self.assertEqual(self.lib.acceptance_state(self.p, self.c)['base_revision'], 2)

    def test_v1_explicit_upgrade_backup_and_failure_rollback(self):
        old = self.root / 'v1'
        old.mkdir()
        with closing(sqlite3.connect(old / 'library.sqlite3')) as db:
            for sql in DDL:
                db.execute(sql)
            db.execute('PRAGMA user_version=1')
            db.execute('INSERT INTO projects VALUES (?,?,?,0)', (self.p, 'preserved', uuid.uuid4().hex))
            db.commit()
        with self.assertRaises(SchemaError):
            Library(old)
        with patch('engine.library.ACCEPTANCE_DDL', ['CREATE TABLE partial(id)', 'INVALID SQL']):
            with self.assertRaises(sqlite3.OperationalError):
                Library(old, upgrade=True)
        with closing(sqlite3.connect(old / 'library.sqlite3')) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 1)
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='partial'").fetchone())
        upgraded = Library(old, upgrade=True)
        self.assertEqual(upgraded.list_projects()[0]['title'], 'preserved')
        backups = list((old / 'schema-backups').glob('v1-*'))
        self.assertEqual(len(backups), 2)
        from engine.library_backup import verify_backup
        for backup in backups:
            self.assertEqual(verify_backup(backup)['schema_version'], 1)
            with closing(sqlite3.connect(backup / 'library.sqlite3')) as db:
                self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 1)
                self.assertEqual(db.execute('SELECT title FROM projects').fetchone()[0], 'preserved')

    def test_cli_requires_author_confirmation_then_accepts(self):
        args = self.args()
        review = self.root / 'review.json'
        review.write_text(json.dumps(args['review']), encoding='utf-8')
        command = [sys.executable, '-m', 'engine.library_cli', '--directory', str(self.root),
                   'accept', self.p, self.c, self.a['id'], '--base-revision', '0',
                   '--expected-current', 'none', '--request-id', args['request_id'],
                   '--candidate-hash', self.a['content_hash'], '--review', str(review)]
        self.assertEqual(subprocess.run(command, capture_output=True).returncode, 1)
        result = subprocess.run(command + ['--confirm-author'], capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['revision'], 1)
