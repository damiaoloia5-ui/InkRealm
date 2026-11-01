import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest

from engine import database
from engine.secure_storage import create_vault, unlock_vault, unregister, read_file, MAGIC
from engine.credential_vault import VaultFailure
from engine.library import Library
from engine.store import Store
from engine.skill_runtime import SkillRuntime
from engine.workspace_backup import create_workspace_backup, verify_workspace_backup, restore_workspace_backup

PASSWORD='仅供测试-足够长的密码-2026'
SECRET='不可明文保存的小说内容与书名'


class SecureStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.vault=self.root/'vault'
        create_vault(self.vault,PASSWORD)

    def tearDown(self):
        unregister(self.root)
        self.temp.cleanup()

    def seed(self):
        store=Store(self.vault);book=store.create(SECRET,SECRET)
        store.save(book,0,SECRET)
        library=Library(self.vault/'formal-library')
        project=library.create_project(SECRET)
        chapter=library.create_chapter(project,SECRET)
        library.add_version(project,chapter,SECRET.encode(),status='original')
        SkillRuntime(self.vault/'formal-runtime')
        return library,project

    def assert_encrypted(self,root):
        for path in root.rglob('*'):
            if path.is_file():
                raw=path.read_bytes()
                self.assertNotIn(SECRET.encode(),raw,str(path))
                self.assertNotIn(PASSWORD.encode(),raw,str(path))
                if path.suffix=='.sqlite3':self.assertFalse(raw.startswith(b'SQLite format 3'),str(path))

    def test_database_and_blobs_never_plaintext_and_reopen_after_move(self):
        library,project=self.seed()
        self.assert_encrypted(self.vault)
        db=sqlite3.connect(self.vault/'prototype.sqlite3')
        try:
            with self.assertRaises(sqlite3.DatabaseError):db.execute('SELECT * FROM books').fetchall()
        finally:db.close()
        copied=self.root/'moved'
        shutil.copytree(self.vault,copied)
        unregister(self.vault)
        unlock_vault(copied,PASSWORD)
        restored=Library(copied/'formal-library')
        self.assertEqual(restored.list_projects()[0]['title'],SECRET)
        self.assertEqual(restored.read_blob(project,__import__('hashlib').sha256(SECRET.encode()).hexdigest()),SECRET.encode())

    def test_wrong_password_and_tampered_blob_do_not_rewrite_originals(self):
        library,project=self.seed()
        header=(self.vault/'vault.json').read_bytes()
        unregister(self.vault)
        with self.assertRaises(VaultFailure):unlock_vault(self.vault,'wrong-password-long')
        self.assertEqual(header,(self.vault/'vault.json').read_bytes())
        unlock_vault(self.vault,PASSWORD)
        blob=next((self.vault/'formal-library'/'blobs'/project).iterdir())
        data=blob.read_bytes()
        self.assertTrue(data.startswith(MAGIC))
        blob.write_bytes(data[:-1]+bytes([data[-1]^1]))
        with self.assertRaises(VaultFailure):read_file(blob)

    def test_backup_restore_are_encrypted_and_portable(self):
        self.seed()
        backup=self.root/'backup'
        create_workspace_backup(self.vault,backup)
        self.assert_encrypted(backup)
        self.assertTrue((backup/'vault.json').exists())
        unregister(self.root)
        unlock_vault(backup,PASSWORD)
        self.assertGreater(len(verify_workspace_backup(backup)['files']),1)
        restored=self.root/'restored'
        restore_workspace_backup(backup,restored)
        self.assert_encrypted(restored)
        unregister(self.root)
        unlock_vault(restored,PASSWORD)
        self.assertEqual(Library(restored/'formal-library').list_projects()[0]['title'],SECRET)

    def test_existing_folder_and_corrupt_header_fail_closed(self):
        with self.assertRaises(VaultFailure):create_vault(self.vault,PASSWORD)
        unregister(self.root)
        (self.vault/'vault.json').write_text(json.dumps({'version':100}),encoding='utf-8')
        with self.assertRaises(VaultFailure):unlock_vault(self.vault,PASSWORD)

    def test_sqlcipher_rolls_back_failed_transaction(self):
        store=Store(self.vault)
        with self.assertRaises(RuntimeError):
            with store.connection() as db:
                db.execute("INSERT INTO metadata VALUES ('rollback-test',?)",(SECRET,))
                raise RuntimeError('simulated interruption')
        with store.connection() as db:
            self.assertIsNone(db.execute("SELECT * FROM metadata WHERE key='rollback-test'").fetchone())
        self.assert_encrypted(self.vault)
