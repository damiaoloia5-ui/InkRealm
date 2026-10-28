from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
import hashlib
import json
from pathlib import Path
import queue
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid

from engine.library import Library, LibraryError, RevisionConflict, IntegrityError, SchemaError, DDL, ACCEPTANCE_DDL, SCHEMA_VERSION
from engine.drafts import DraftStore
from engine.library_backup import create_backup, restore_backup, verify_backup


class DraftTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.lib = Library(self.root / '中文 library')
        self.store = DraftStore(self.lib)
        self.p = self.lib.create_project('长夜')
        self.c = self.lib.create_chapter(self.p, '第一章')
        self.d, self.writer = uuid.uuid4().hex, uuid.uuid4().hex
        self.create()

    def create(self, draft=None, writer=None, kind='author', **changes):
        args = dict(draft_id=draft or self.d, writer_session_id=writer or self.writer, writer_kind=kind,
                    base_accepted_revision=0, expected_current_version=None)
        args.update(changes)
        return self.store.create(self.p, self.c, **args)

    def save(self, data=b'first', seq=1, draft=None, **changes):
        args = dict(writer_session_id=self.writer, writer_kind='author', base_accepted_revision=0,
                    edit_seq=seq, content_hash=hashlib.sha256(data).hexdigest())
        args.update(changes)
        return self.store.save(self.p, self.c, draft or self.d, data, **args)

    def state(self):
        return self.store.state(self.p, self.c, self.d)

    def recover(self, data=b'first', seq=1, **changes):
        args = dict(edit_seq=seq, content_hash=hashlib.sha256(data).hexdigest(), author_confirmed=True)
        args.update(changes)
        return self.store.recover(self.p, self.c, self.d, **args)

    def test_unicode_bytes_empty_content_and_reopen_do_not_accept(self):
        raw = b'\xef\xbb\xbf' + '第一行\r\n第二行。'.encode()
        result = self.save(raw)
        reopened = DraftStore(Library(self.lib.directory))
        self.assertEqual(reopened.preview(self.p, self.c, self.d, edit_seq=1), raw)
        self.assertEqual(result['ack']['ack_seq'], 1)
        self.assertEqual(result['ack']['document_id'], self.lib.list_chapters(self.p)[0]['document_id'])
        self.assertEqual(result['ack']['writer_session_id'], self.writer)
        self.assertEqual(self.lib.list_versions(self.p, self.c), [])
        self.assertEqual(self.lib.acceptance_state(self.p, self.c)['base_revision'], 0)
        self.save(b'', 2)
        self.assertEqual(reopened.preview(self.p, self.c, self.d, edit_seq=2), b'')
        self.assertFalse(self.lib.audit()['recovery_required'])

    def test_retry_lost_or_old_ack_returns_receipt_without_reverting_newer_draft(self):
        ack = self.save()['ack']
        self.assertEqual(self.save()['ack'], ack)
        self.save(b'third', 3)
        retry = self.save()
        self.assertEqual(retry['ack'], ack)
        self.assertEqual(retry['state']['ack_seq'], 3)
        with self.assertRaises(RevisionConflict):
            self.save(b'changed at same seq', 1)
        with self.assertRaises(RevisionConflict):
            self.save(b'second arrived late', 2)
        self.assertEqual(self.state()['ack_seq'], 3)
        with self.lib.connection() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM draft_saves').fetchone()[0], 2)

    def test_invalid_sequence_hash_and_composition_never_ack(self):
        for seq in (0, -1, True, 1.5, 2**53):
            with self.assertRaises(LibraryError):
                self.save(seq=seq)
        for changes in ({'content_hash': 'f' * 64}, {'composition_pending': True}, {'composition_pending': None}):
            with self.assertRaises(LibraryError):
                self.save(**changes)
        self.assertEqual(self.state()['ack_seq'], 0)
        self.assertFalse(self.state()['recoverable'])

    def test_create_retry_and_writer_binding(self):
        self.assertEqual(self.create()['id'], self.d)
        for changes in ({'writer': uuid.uuid4().hex}, {'kind': 'model'}, {'base_accepted_revision': 1}):
            with self.assertRaises(RevisionConflict):
                self.create(**changes)
        for changes in ({'writer_session_id': uuid.uuid4().hex}, {'writer_kind': 'model'}, {'base_accepted_revision': 1}):
            with self.assertRaises(RevisionConflict):
                self.save(**changes)

    def test_model_and_author_drafts_have_independent_pointers(self):
        model_id, model_writer = uuid.uuid4().hex, uuid.uuid4().hex
        self.create(model_id, model_writer, 'model')
        self.save(b'author text')
        self.save(b'model text', draft=model_id, writer_session_id=model_writer, writer_kind='model')
        self.assertEqual(self.store.preview(self.p, self.c, self.d, edit_seq=1), b'author text')
        self.assertEqual(self.store.preview(self.p, self.c, model_id, edit_seq=1), b'model text')
        self.assertEqual(len(self.store.list(self.p, self.c)), 2)
        self.assertIsNone(self.lib.acceptance_state(self.p, self.c)['current_version'])

    def test_cross_chapter_access_and_id_reuse_rejected(self):
        other = self.lib.create_chapter(self.p, '第二章')
        with self.assertRaises(LibraryError):
            self.store.state(self.p, other, self.d)
        with self.assertRaises(RevisionConflict):
            self.store.create(self.p, other, draft_id=self.d, writer_session_id=self.writer,
                              writer_kind='author', base_accepted_revision=0, expected_current_version=None)
        self.save()
        with self.assertRaises(LibraryError):
            self.store.recover(self.p, other, self.d, edit_seq=1, content_hash=hashlib.sha256(b'first').hexdigest(),
                               author_confirmed=True)

    def test_concurrent_different_payload_same_seq_only_one_wins(self):
        barrier = threading.Barrier(2)
        def worker(data):
            barrier.wait()
            try:
                return self.save(data)['ack']['ack_seq']
            except RevisionConflict:
                return 'conflict'
        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(list(pool.map(worker, [b'one', b'two'])), [1, 'conflict'])
        self.assertIn(self.store.preview(self.p, self.c, self.d, edit_seq=1), (b'one', b'two'))

    def test_formal_change_preserves_stale_draft_and_recovery_is_only_candidate(self):
        self.save()
        version = self.lib.add_version(self.p, self.c, b'formal')
        self.lib.accept(self.p, self.c, version['id'], base_revision=0, expected_current_version=None,
                        candidate_hash=version['content_hash'], request_id=uuid.uuid4().hex, author_confirmed=True,
                        review={'decision': 'approved', 'reviewer': 'author', 'reviewed_hash': version['content_hash']})
        result = self.save(b'still my draft', 2)
        self.assertTrue(result['state']['base_conflict'])
        self.assertEqual(result['state']['base_accepted_revision'], 0)
        recovered = self.recover(b'still my draft', 2)
        self.assertEqual(recovered['status'], 'candidate')
        self.assertEqual(self.lib.acceptance_state(self.p, self.c)['current_version'], version['id'])
        self.assertEqual(self.lib.acceptance_state(self.p, self.c)['base_revision'], 1)
        with self.assertRaises(RevisionConflict):
            self.create(uuid.uuid4().hex)

    def test_recovery_requires_current_preview_and_is_idempotent(self):
        self.save()
        for changes in ({'author_confirmed': False}, {'content_hash': 'f' * 64}, {'edit_seq': 2}):
            with self.assertRaises(LibraryError):
                self.recover(**changes)
        recovered = self.recover()
        self.assertEqual(self.recover()['version_id'], recovered['version_id'])
        self.assertEqual(len(self.lib.list_versions(self.p, self.c)), 1)
        self.assertEqual(self.lib.read_version(self.p, self.c, recovered['version_id']), b'first')
        self.save(b'newer', 2)
        with self.assertRaises(RevisionConflict):
            self.recover()

    def test_commit_failure_cannot_return_ack_or_advance_pointer(self):
        self.save()
        original = self.lib.connection
        @contextmanager
        def failed_commit():
            with original() as db:
                yield db
                raise sqlite3.OperationalError('injected commit failure')
        with patch.object(self.lib, 'connection', failed_commit):
            with self.assertRaises(sqlite3.OperationalError):
                self.save(b'no ack', 2)
        self.assertEqual(self.state()['ack_seq'], 1)
        with self.assertRaises(LibraryError):
            self.store.preview(self.p, self.c, self.d, edit_seq=2)
        self.assertEqual(len(self.lib.audit()['unreferenced']), 1)

    def test_file_failure_rolls_back_and_damaged_draft_cannot_be_recovered(self):
        with patch('engine.library.os.rename', side_effect=OSError('injected disk failure')):
            with self.assertRaises(OSError):
                self.save()
        self.assertEqual(self.state()['ack_seq'], 0)
        self.save()
        self.lib.blob_path(self.p, self.state()['content_hash']).write_bytes(b'bad')
        self.assertFalse(self.state()['recoverable'])
        with self.assertRaises(IntegrityError):
            self.save()
        with self.assertRaises(IntegrityError):
            self.recover()
        self.assertFalse(self.lib.audit()['healthy'])

    def test_recovery_failure_rolls_back_version_and_receipt(self):
        self.save()
        with self.lib.connection() as db:
            db.execute("CREATE TRIGGER fail_recovery BEFORE INSERT ON draft_recoveries BEGIN SELECT RAISE(ABORT,'injected'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.recover()
        self.assertEqual(self.lib.list_versions(self.p, self.c), [])
        self.assertEqual(self.state()['ack_seq'], 1)

    def test_session_identity_and_receipts_immutable(self):
        self.save()
        self.recover()
        for sql in ["UPDATE draft_sessions SET writer_kind='model'", 'DELETE FROM draft_sessions',
                    'UPDATE draft_saves SET edit_seq=2', 'DELETE FROM draft_saves',
                    'UPDATE draft_recoveries SET edit_seq=2', 'DELETE FROM draft_recoveries']:
            with self.assertRaises(sqlite3.IntegrityError), self.lib.connection() as db:
                db.execute(sql)

    def test_backup_roundtrip_includes_all_draft_receipts_and_no_automatic_acceptance(self):
        first = self.save()['ack']
        self.save(b'newer', 2)
        backup, restored = self.root / 'backup', self.root / 'restore'
        create_backup(self.lib.directory, backup)
        manifest = verify_backup(backup)
        self.assertEqual((manifest['schema_version'], manifest['drafts'], manifest['draft_saves']), (SCHEMA_VERSION, 1, 2))
        self.assertFalse(restore_backup(backup, restored)['requires_migration'])
        lib = Library(restored)
        store = DraftStore(lib)
        self.assertEqual(store.preview(self.p, self.c, self.d, edit_seq=1), b'first')
        self.assertEqual(store.preview(self.p, self.c, self.d, edit_seq=2), b'newer')
        self.assertFalse(lib.audit()['recovery_required'])
        self.assertEqual(lib.list_versions(self.p, self.c), [])
        self.assertEqual(store.save(self.p, self.c, self.d, b'first', writer_session_id=self.writer,
                                    writer_kind='author', base_accepted_revision=0, edit_seq=1,
                                    content_hash=first['content_hash'])['ack'], first)

    def test_v2_explicit_upgrade_backup_failure_rollback_and_v2_restore(self):
        old = self.root / 'v2'
        old.mkdir()
        with closing(sqlite3.connect(old / 'library.sqlite3')) as db:
            for sql in DDL + ACCEPTANCE_DDL:
                db.execute(sql)
            db.execute('PRAGMA user_version=2')
            db.execute('INSERT INTO projects VALUES (?,?,?,0)', (self.p, 'preserved', uuid.uuid4().hex))
            db.commit()
        with self.assertRaises(SchemaError):
            Library(old)
        with patch('engine.library.DRAFT_DDL', ['CREATE TABLE partial(id)', 'INVALID SQL']):
            with self.assertRaises(sqlite3.OperationalError):
                Library(old, upgrade=True)
        with closing(sqlite3.connect(old / 'library.sqlite3')) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 2)
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='partial'").fetchone())
        backup = next((old / 'schema-backups').iterdir())
        self.assertEqual(verify_backup(backup)['schema_version'], 2)
        self.assertTrue(restore_backup(backup, self.root / 'restored-v2')['requires_migration'])
        upgraded = Library(old, upgrade=True)
        self.assertEqual(upgraded.list_projects()[0]['title'], 'preserved')
        with upgraded.connection() as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], SCHEMA_VERSION)
            self.assertEqual(db.execute('SELECT count(*) FROM draft_sessions').fetchone()[0], 0)

    def test_killed_process_after_ack_recovers_confirmed_save(self):
        script = '''import json,sys,hashlib
from pathlib import Path
from engine.library import Library
from engine.drafts import DraftStore
store=DraftStore(Library(Path(sys.argv[1])))
data=b'ack then kill'
result=store.save(*sys.argv[2:5],data,writer_session_id=sys.argv[5],writer_kind='author',
                 base_accepted_revision=0,edit_seq=1,content_hash=hashlib.sha256(data).hexdigest())
print(json.dumps(result),flush=True)
sys.stdin.read()
'''
        process = subprocess.Popen([sys.executable, '-u', '-c', script, str(self.lib.directory),
                                    self.p, self.c, self.d, self.writer], stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        messages = queue.Queue()
        threading.Thread(target=lambda: messages.put(process.stdout.readline()), daemon=True).start()
        try:
            result = json.loads(messages.get(timeout=15))
            self.assertEqual(result['ack']['ack_seq'], 1)
        finally:
            process.kill()
            process.communicate(timeout=10)
        reopened = DraftStore(Library(self.lib.directory))
        self.assertEqual(reopened.preview(self.p, self.c, self.d, edit_seq=1), b'ack then kill')

    def test_exit_before_commit_has_no_ack_and_preserves_previous_save(self):
        self.save()
        script = '''import os,sys,hashlib
from pathlib import Path
from engine.library import Library
from engine.drafts import DraftStore
lib=Library(Path(sys.argv[1]))
original=lib.write_blob
def interrupted(project,data):
    original(project,data)
    os._exit(23)
lib.write_blob=interrupted
DraftStore(lib).save(*sys.argv[2:5],b'uncommitted',writer_session_id=sys.argv[5],writer_kind='author',
                    base_accepted_revision=0,edit_seq=2,content_hash=hashlib.sha256(b'uncommitted').hexdigest())
print('unexpected ack',flush=True)
'''
        result = subprocess.run([sys.executable, '-u', '-c', script, str(self.lib.directory),
                                 self.p, self.c, self.d, self.writer], capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 23, result.stderr)
        self.assertEqual(result.stdout, b'')
        self.assertEqual(self.state()['ack_seq'], 1)
        self.assertEqual(self.store.preview(self.p, self.c, self.d, edit_seq=1), b'first')
        self.assertEqual(len(self.lib.audit()['unreferenced']), 1)

    def test_cli_save_retry_list_export_and_recover(self):
        raw, target = self.root / 'input.txt', self.root / 'export.txt'
        raw.write_bytes(b'cli draft')
        digest = hashlib.sha256(raw.read_bytes()).hexdigest()
        def run(*args):
            result = subprocess.run([sys.executable, '-m', 'engine.library_cli', '--directory', str(self.lib.directory),
                                     *args], capture_output=True, timeout=15)
            return result.returncode, json.loads(result.stdout)
        location = (self.p, self.c, self.d)
        start = ('draft-start', *location, '--writer-session', self.writer, '--kind', 'author',
                 '--base-revision', '0', '--expected-current', 'none')
        self.assertEqual(run(*start)[1]['id'], self.d)
        self.assertEqual(run('draft-state', *location)[1]['ack_seq'], 0)
        save = ('draft-save', *location, str(raw), '--writer-session', self.writer, '--kind', 'author',
                '--base-revision', '0', '--seq', '1', '--hash', digest)
        code, result = run(*save)
        self.assertEqual(code, 0)
        self.assertEqual(run(*save)[1]['ack'], result['ack'])
        self.assertEqual(len(run('drafts', self.p, self.c)[1]), 1)
        self.assertEqual(run('draft-export', *location, str(target), '--seq', '1')[0], 0)
        self.assertEqual(target.read_bytes(), raw.read_bytes())
        self.assertEqual(run('draft-export', *location, str(raw), '--seq', '1')[0], 1)
        recovery = ('draft-recover', *location, '--seq', '1', '--hash', digest)
        self.assertEqual(run(*recovery)[0], 1)
        self.assertEqual(run(*recovery, '--confirm-author')[1]['status'], 'candidate')
