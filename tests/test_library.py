import hashlib
import json
import subprocess
import sys
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from engine.library import Library, LibraryError, SchemaError, IntegrityError


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.library = Library(self.root)
        self.project = self.library.create_project('长夜来信')
        self.chapter = self.library.create_chapter(self.project, '第一章')

    def add(self, data=b'original', **kwargs):
        return self.library.add_version(self.project, self.chapter, data, **kwargs)

    def test_original_bytes_and_revision_survive_reopen(self):
        raw = b'\xef\xbb\xbf' + '第一行\r\n第二行。'.encode()
        original = self.add(raw, status='original')
        changed = self.add('修改'.encode(), parent_id=original['id'])
        reopened = Library(self.root)
        self.assertEqual(reopened.read_version(self.project, self.chapter, original['id']), raw)
        self.assertEqual(reopened.read_version(self.project, self.chapter, changed['id']), '修改'.encode())
        self.assertEqual(reopened.list_projects()[0]['active_revision'], 0)
        self.assertTrue(reopened.audit()['healthy'])

    def test_same_content_reuses_blob_not_version_identity(self):
        one, two = self.add(), self.add()
        self.assertNotEqual(one['id'], two['id'])
        self.assertEqual(one['content_hash'], two['content_hash'])
        self.assertEqual(len(list((self.library.blobs / self.project).iterdir())), 1)

    def test_cross_project_and_cross_chapter_references_rejected(self):
        version = self.add()
        other = self.library.create_project('其他作品')
        chapter = self.library.create_chapter(other, '第一章')
        with self.assertRaises(LibraryError):
            self.library.read_version(other, chapter, version['id'])
        with self.assertRaises(LibraryError):
            self.library.add_version(other, chapter, b'wrong', parent_id=version['id'])
        with self.assertRaises(LibraryError):
            self.library.add_version(other, self.chapter, b'wrong')
        self.assertFalse((self.library.blobs / other).exists())

    def test_versions_cannot_be_updated_or_deleted(self):
        self.add()
        for statement in ['UPDATE versions SET status=\'original\'', 'DELETE FROM versions']:
            with self.assertRaises(sqlite3.IntegrityError), self.library.connection() as db:
                db.execute(statement)

    def test_file_publication_failure_never_records_saved_version(self):
        with patch('engine.library.os.rename', side_effect=OSError('interrupted')):
            with self.assertRaises(OSError):
                self.add()
        report = Library(self.root).audit()
        self.assertEqual(len(report['pending']), 1)
        with self.library.connection() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM versions').fetchone()[0], 0)
        self.add()
        self.assertTrue(self.library.audit()['healthy'])
        self.assertEqual(len(self.library.audit()['pending']), 1)

    def test_database_failure_preserves_unreferenced_file_for_recovery(self):
        with self.library.connection() as db:
            db.execute("CREATE TRIGGER fail_insert BEFORE INSERT ON versions BEGIN SELECT RAISE(ABORT,'injected'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.add()
        report = Library(self.root).audit()
        self.assertEqual(report['unreferenced'], [self.project + '/' + hashlib.sha256(b'original').hexdigest()])
        self.assertTrue((self.library.blobs / report['unreferenced'][0]).exists())

    def test_corrupt_blob_is_not_read_or_overwritten(self):
        version = self.add()
        path = self.library.blob_path(self.project, version['content_hash'])
        path.write_bytes(b'corrupt')
        with self.assertRaises(IntegrityError):
            self.library.read_version(self.project, self.chapter, version['id'])
        with self.assertRaises(IntegrityError):
            self.add()
        self.assertEqual(path.read_bytes(), b'corrupt')
        self.assertFalse(self.library.audit()['healthy'])

    def test_missing_blob_reported(self):
        version = self.add()
        self.library.blob_path(self.project, version['content_hash']).unlink()
        self.assertFalse(self.library.audit()['healthy'])

    def test_newer_schema_rejected_without_rewriting_file(self):
        other = self.root / 'future'
        other.mkdir()
        path = other / 'library.sqlite3'
        with closing(sqlite3.connect(path)) as db:
            db.execute('PRAGMA user_version=99')
        before = path.read_bytes()
        with self.assertRaises(SchemaError):
            Library(other)
        self.assertEqual(path.read_bytes(), before)

    def test_unknown_database_and_prototype_not_adopted(self):
        other = self.root / 'unknown'
        other.mkdir()
        with closing(sqlite3.connect(other / 'library.sqlite3')) as db:
            db.execute('CREATE TABLE existing (id INTEGER)')
        with self.assertRaises(SchemaError):
            Library(other)
        prototype = self.root / 'prototype'
        prototype.mkdir()
        (prototype / 'prototype.sqlite3').write_bytes(b'preserve')
        with self.assertRaises(SchemaError):
            Library(prototype)
        self.assertFalse((prototype / 'library.sqlite3').exists())

    def test_path_and_acceptance_status_rejected(self):
        with self.assertRaises(LibraryError):
            self.library.blob_path('../escape', 'a' * 64)
        with self.assertRaises(LibraryError):
            self.add(status='accepted')

    def test_schema_creation_is_atomic(self):
        from engine.library import DDL
        other = self.root / 'migration-failure'
        with patch('engine.library.DDL', [DDL[0], 'INVALID SQL']):
            with self.assertRaises(sqlite3.OperationalError):
                Library(other)
        with closing(sqlite3.connect(other / 'library.sqlite3')) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0], 0)
        Library(other)

    def test_cli_import_export_and_refuse_overwrite(self):
        def run(*args):
            result = subprocess.run([sys.executable, '-m', 'engine.library_cli',
                                     '--directory', str(self.root), *args],
                                    capture_output=True)
            return result.returncode, json.loads(result.stdout)
        raw = b'\xef\xbb\xbf' + '原件\r\n保持换行'.encode()
        source = self.root / 'source.txt'
        source.write_bytes(raw)
        code, result = run('import', self.project, self.chapter, str(source))
        self.assertEqual(code, 0)
        destination = self.root / 'export.txt'
        self.assertEqual(run('export', self.project, self.chapter, result['id'], str(destination))[0], 0)
        self.assertEqual(destination.read_bytes(), raw)
        self.assertEqual(run('export', self.project, self.chapter, result['id'], str(source))[0], 1)
        self.assertEqual(source.read_bytes(), raw)
        self.assertEqual(run('versions', self.project, self.chapter)[1][0]['id'], result['id'])
        self.assertEqual(run('audit')[0], 0)
