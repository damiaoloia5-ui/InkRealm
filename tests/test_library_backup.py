from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import errno
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

from engine.library import Library, LibraryError, IntegrityError, SchemaError, DDL, SCHEMA_VERSION
from engine.library_backup import create_backup, verify_backup, restore_backup
from engine import library_backup


class LibraryBackupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / '原稿 library'
        self.lib = Library(self.source)
        self.p = self.lib.create_project('长夜')
        self.c = self.lib.create_chapter(self.p, '第一章')
        self.raw = b'\xef\xbb\xbf' + '原稿。\r\n第二行。'.encode()
        self.a = self.lib.add_version(self.p, self.c, self.raw, status='original')
        self.b = self.lib.add_version(self.p, self.c, '新稿。'.encode(), parent_id=self.a['id'])
        self.lib.accept(self.p, self.c, self.b['id'], base_revision=0, expected_current_version=None,
                        candidate_hash=self.b['content_hash'],
                        review={'decision': 'approved', 'reviewer': 'author', 'reviewed_hash': self.b['content_hash']},
                        request_id=uuid.uuid4().hex, author_confirmed=True)
        self.backup = self.root / '快照 backup'
        self.restored = self.root / '恢复 new'

    def rewrite_manifest(self, change):
        path = self.backup / 'manifest.json'
        manifest = json.loads(path.read_bytes())
        change(manifest)
        raw = json.dumps(manifest).encode()
        path.write_bytes(raw)
        (self.backup / 'COMPLETE').write_text(hashlib.sha256(raw).hexdigest(), encoding='ascii')

    def test_roundtrip_preserves_all_projects_bytes_versions_and_heads(self):
        other = self.lib.create_project('第二部')
        chapter = self.lib.create_chapter(other, '同名章')
        version = self.lib.add_version(other, chapter, self.raw)
        create_backup(self.source, self.backup)
        report = restore_backup(self.backup, self.restored)
        self.assertEqual((report['projects'], report['chapters'], report['versions']), (2, 2, 3))
        restored = Library(self.restored)
        self.assertEqual(restored.list_projects(), self.lib.list_projects())
        self.assertEqual(restored.list_versions(self.p, self.c), self.lib.list_versions(self.p, self.c))
        self.assertEqual(restored.acceptance_state(self.p, self.c), self.lib.acceptance_state(self.p, self.c))
        self.assertEqual(restored.read_version(self.p, self.c, self.a['id']), self.raw)
        self.assertEqual(restored.read_version(other, chapter, version['id']), self.raw)
        self.assertFalse(restored.audit()['recovery_required'])
        self.assertEqual(verify_backup(self.backup)['versions'], 3)
        with self.assertRaises(IntegrityError):
            Library(self.backup)

    def test_concurrent_write_after_database_snapshot_is_not_mixed_in(self):
        snapshot = library_backup._snapshot_db
        def after_snapshot(source, target):
            snapshot(source, target)
            with ThreadPoolExecutor(1) as pool:
                pool.submit(self.lib.add_version, self.p, self.c, b'later committed').result(timeout=5)
        with patch('engine.library_backup._snapshot_db', side_effect=after_snapshot):
            create_backup(self.source, self.backup)
        self.assertEqual(len(self.lib.list_versions(self.p, self.c)), 3)
        self.assertEqual(verify_backup(self.backup)['versions'], 2)
        restore_backup(self.backup, self.restored)
        self.assertEqual(len(Library(self.restored).list_versions(self.p, self.c)), 2)

    def test_only_referenced_files_no_credentials_or_orphans(self):
        (self.source / 'credentials.json').write_text('synthetic secret', encoding='utf-8')
        (self.source / '.env').write_text('synthetic config', encoding='utf-8')
        orphan = self.lib.blobs / self.p / ('a' * 64)
        orphan.write_bytes(b'orphan')
        create_backup(self.source, self.backup)
        manifest = verify_backup(self.backup)
        self.assertEqual(len(manifest['files']), 3)
        self.assertFalse((self.backup / 'credentials.json').exists())
        self.assertFalse((self.backup / 'blobs' / self.p / orphan.name).exists())
        self.assertTrue(orphan.exists())

    def test_missing_or_corrupt_source_blob_leaves_incomplete_backup(self):
        blob = self.lib.blob_path(self.p, self.a['content_hash'])
        for missing in (False, True):
            target = self.root / str(missing)
            if missing:
                blob.unlink()
            else:
                blob.write_bytes(b'corrupt')
            with self.assertRaises(IntegrityError):
                create_backup(self.source, target)
            self.assertTrue((target / 'BACKUP_INCOMPLETE').exists())
            self.assertFalse((target / 'COMPLETE').exists())
            with self.assertRaises(IntegrityError):
                verify_backup(target)

    def test_disk_full_failure_preserves_source_and_blocks_partial_restore(self):
        create_backup(self.source, self.backup)
        copy = library_backup._copy_checked
        calls = 0
        def full(source, target, expected=None):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError(errno.ENOSPC, 'injected disk full')
            return copy(source, target, expected)
        with patch('engine.library_backup._copy_checked', side_effect=full):
            with self.assertRaises(OSError):
                restore_backup(self.backup, self.restored)
        self.assertTrue((self.restored / 'RESTORE_INCOMPLETE').exists())
        with self.assertRaises(IntegrityError):
            Library(self.restored)
        self.assertEqual(self.lib.read_version(self.p, self.c, self.a['id']), self.raw)
        verify_backup(self.backup)

    def test_readonly_backup_failure_never_reports_complete(self):
        with patch('engine.library_backup._snapshot_db', side_effect=PermissionError('injected readonly')):
            with self.assertRaises(PermissionError):
                create_backup(self.source, self.backup)
        self.assertTrue((self.backup / 'BACKUP_INCOMPLETE').exists())
        self.assertFalse((self.backup / 'COMPLETE').exists())

    def test_snapshot_lock_rejects_overlap_and_releases_after_error(self):
        with library_backup.snapshot_lock(self.source):
            with self.assertRaises(LibraryError):
                create_backup(self.source, self.backup)
        self.assertFalse(self.backup.exists())
        with patch('engine.library_backup._snapshot_db', side_effect=OSError('injected failure')):
            with self.assertRaises(OSError):
                create_backup(self.source, self.backup)
        target = self.root / 'after-failure'
        create_backup(self.source, target)
        verify_backup(target)

    def test_package_change_during_restore_cannot_bypass_copy_hash(self):
        create_backup(self.source, self.backup)
        copy = library_backup._copy_checked
        def altered(source, target, expected=None):
            if source.name == self.a['content_hash']:
                source.write_bytes(b'changed after verification')
            return copy(source, target, expected)
        with patch('engine.library_backup._copy_checked', side_effect=altered):
            with self.assertRaises(IntegrityError):
                restore_backup(self.backup, self.restored)
        with self.assertRaises(IntegrityError):
            Library(self.restored)

    def test_corrupt_backup_database_rejected_even_if_manifest_hash_is_updated(self):
        create_backup(self.source, self.backup)
        database = self.backup / 'library.sqlite3'
        database.write_bytes(b'not a sqlite database')
        self.rewrite_manifest(lambda m: m['files'].update({'library.sqlite3': library_backup._file_info(database)}))
        with self.assertRaises(sqlite3.DatabaseError):
            restore_backup(self.backup, self.restored)
        self.assertFalse(self.restored.exists())

    def test_existing_target_including_empty_directory_is_never_reused(self):
        create_backup(self.source, self.backup)
        self.restored.mkdir()
        with self.assertRaises(FileExistsError):
            restore_backup(self.backup, self.restored)
        with self.assertRaises(FileExistsError):
            create_backup(self.source, self.backup)
        self.assertEqual(list(self.restored.iterdir()), [])
        with self.assertRaises(LibraryError):
            restore_backup(self.backup, self.backup / 'nested')
        with self.assertRaises(LibraryError):
            create_backup(self.source, self.lib.blobs / 'nested')

    def test_broken_manifest_and_missing_completion_are_rejected_before_target_creation(self):
        create_backup(self.source, self.backup)
        complete = (self.backup / 'COMPLETE').read_bytes()
        (self.backup / 'COMPLETE').unlink()
        with self.assertRaises(IntegrityError):
            restore_backup(self.backup, self.restored)
        (self.backup / 'COMPLETE').write_bytes(complete)
        (self.backup / 'manifest.json').write_bytes(b'{}')
        with self.assertRaises(IntegrityError):
            restore_backup(self.backup, self.restored)
        self.assertFalse(self.restored.exists())

    def test_corrupt_or_missing_backup_blob_rejected(self):
        create_backup(self.source, self.backup)
        blob = self.backup / 'blobs' / self.p / self.a['content_hash']
        blob.write_bytes(b'damaged')
        with self.assertRaises(IntegrityError):
            restore_backup(self.backup, self.restored)
        blob.unlink()
        with self.assertRaises(IntegrityError):
            restore_backup(self.backup, self.restored)
        self.assertFalse(self.restored.exists())

    def test_path_traversal_extra_file_and_missing_reference_rejected(self):
        create_backup(self.source, self.backup)
        outside = self.root / 'outside'
        self.rewrite_manifest(lambda m: m['files'].update({'../outside': {'sha256': 'a' * 64, 'size': 1}}))
        with self.assertRaises(IntegrityError):
            restore_backup(self.backup, self.restored)
        self.assertFalse(outside.exists())
        self.rewrite_manifest(lambda m: m['files'].pop('../outside'))
        extra = self.backup / 'credentials.json'
        extra.write_bytes(b'synthetic')
        with self.assertRaises(IntegrityError):
            verify_backup(self.backup)
        extra.unlink()
        relative = f"blobs/{self.p}/{self.a['content_hash']}"
        self.rewrite_manifest(lambda m: m['files'].pop(relative))
        (self.backup / relative).unlink()
        with self.assertRaises(IntegrityError):
            verify_backup(self.backup)

    def test_newer_schema_and_unknown_table_are_rejected(self):
        with self.lib.connection() as db:
            db.execute('PRAGMA user_version=99')
        with self.assertRaises(SchemaError):
            create_backup(self.source, self.backup)
        with self.lib.connection() as db:
            db.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
            db.execute('CREATE TABLE credentials(secret TEXT)')
        with self.assertRaises(SchemaError):
            create_backup(self.source, self.root / 'unexpected')

    def test_migration_full_backup_and_failed_upgrade_preserve_v1(self):
        # Downgrade the fixture by copying only the v1 tables into a fresh DB.
        old = self.root / 'v1'
        old.mkdir()
        with closing(sqlite3.connect(old / 'library.sqlite3')) as db, self.lib.connection() as src:
            for sql in DDL:
                db.execute(sql)
            for table in ('projects', 'chapters', 'versions'):
                for row in src.execute(f'SELECT * FROM {table}'):
                    db.execute(f'INSERT INTO {table} VALUES ({",".join("?" for _ in row)})', tuple(row))
            db.execute('PRAGMA user_version=1')
            db.commit()
        for version in (self.a, self.b):
            target = old / 'blobs' / self.p / version['content_hash']
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(self.lib.read_version(self.p, self.c, version['id']))
        with patch('engine.library.ACCEPTANCE_DDL', ['INVALID SQL']):
            with self.assertRaises(sqlite3.Error):
                Library(old, upgrade=True)
        package = next((old / 'schema-backups').iterdir())
        self.assertEqual(verify_backup(package)['versions'], 2)
        self.assertTrue(restore_backup(package, self.restored)['requires_migration'])
        with self.assertRaises(SchemaError):
            Library(self.restored)
        upgraded = Library(self.restored, upgrade=True)
        self.assertEqual(upgraded.read_version(self.p, self.c, self.a['id']), self.raw)
        self.assertIsNone(upgraded.acceptance_state(self.p, self.c)['current_version'])

        (old / 'blobs' / self.p / self.a['content_hash']).write_bytes(b'broken original')
        with self.assertRaises(IntegrityError):
            Library(old, upgrade=True)
        with closing(sqlite3.connect(old / 'library.sqlite3')) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 1)

    def test_missing_library_is_not_silently_initialized_for_backup(self):
        absent = self.root / 'does-not-exist'
        with self.assertRaises(IntegrityError):
            create_backup(absent, self.backup)
        self.assertFalse(absent.exists())
        self.assertFalse(self.backup.exists())

    def test_cli_backup_verify_restore_does_not_initialize_package(self):
        def run(directory, *args):
            return subprocess.run([sys.executable, '-m', 'engine.library_cli', '--directory', str(directory), *args],
                                  capture_output=True)
        for directory, args in [(self.source, ('backup', str(self.backup))),
                                (self.backup, ('verify-backup',)),
                                (self.backup, ('restore', str(self.restored)))]:
            result = run(directory, *args)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(run(self.backup, 'restore', str(self.restored)).returncode, 1)
        self.assertEqual(verify_backup(self.backup)['versions'], 2)
        self.assertEqual(Library(self.restored).read_version(self.p, self.c, self.a['id']), self.raw)
