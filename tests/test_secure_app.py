import base64
from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient
from engine.secure_app import create_secure_app
from engine.secure_storage import unregister
from engine.store import Store
from engine.library import Library
from tests.test_secure_storage import PASSWORD, SECRET


class SecureAppTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name);self.directory=self.root/'vault';self.directory.mkdir()
        self.app=create_secure_app(self.directory,'local-session-fixture',1234)
        self.client=TestClient(self.app,base_url='http://127.0.0.1:1234',headers={'Authorization':'Bearer local-session-fixture'})
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None,None,None)
        unregister(self.root);self.temp.cleanup()

    def unlock(self,**extra):
        response=self.client.post('/storage/unlock',json={'password':PASSWORD,'create':True,**extra})
        self.assertEqual(response.status_code,200,response.text)

    def test_locked_routes_no_files_and_request_boundaries(self):
        self.assertEqual(self.client.get('/health').json()['status'],'locked')
        self.assertEqual(self.client.get('/books').status_code,423)
        self.assertEqual(self.client.get('/storage/exports').status_code,423)
        self.assertEqual(self.client.get('/health',headers={'Origin':'https://evil.invalid'}).status_code,403)
        self.assertEqual(self.client.get('/health',headers={'Authorization':''}).status_code,401)
        self.assertFalse(list(self.directory.rglob('*.sqlite3')))
        response=self.client.post('/storage/unlock',json={'password':'secret'})
        self.assertNotIn('secret',response.text)

    def test_unlock_books_preferences_and_viewable_encrypted_exports(self):
        self.unlock()
        self.assertEqual(self.client.get('/health').json()['status'],'ready')
        self.assertEqual(self.client.post('/books',json={'title':SECRET}).status_code,200)
        value={'motion':'system','quality':'balanced','reading':'paper','fontSize':19}
        self.assertEqual(self.client.put('/storage/preferences',json=value).status_code,200)
        self.assertEqual(self.client.get('/storage/preferences').json(),value)
        export={'name':SECRET+'.txt','mime':'text/plain','content':base64.b64encode(SECRET.encode()).decode()}
        saved=self.client.post('/storage/exports',json=export)
        self.assertEqual(saved.status_code,200,saved.text)
        identifier=saved.json()['id']
        self.assertEqual(self.client.get('/storage/exports/'+identifier).json()['content'],export['content'])
        self.assertNotIn('content',self.client.get('/storage/exports').json()[0])
        for file in self.directory.rglob('*'):
            if file.is_file():self.assertNotIn(SECRET.encode(),file.read_bytes())

    def test_legacy_copy_migration_preserves_source(self):
        legacy=self.root/'legacy';legacy.mkdir()
        store=Store(legacy);store.create(SECRET,SECRET)
        library=Library(legacy/'formal-library')
        project=library.create_project(SECRET);chapter=library.create_chapter(project,SECRET)
        library.add_version(project,chapter,SECRET.encode(),status='original')
        before={str(path.relative_to(legacy)):path.read_bytes() for path in legacy.rglob('*') if path.is_file() and not path.name.endswith(('-wal','-shm'))}
        self.unlock(source=str(legacy))
        self.assertEqual(self.client.get('/books').json()[0]['title'],SECRET)
        self.assertEqual(self.client.get('/workspace/projects').json()[0]['title'],SECRET)
        for name,raw in before.items():self.assertEqual((legacy/name).read_bytes(),raw)
        for path in self.directory.rglob('*'):
            if path.is_file():self.assertNotIn(SECRET.encode(),path.read_bytes())

    def test_restored_workspace_suggests_original_portable_root(self):
        nested=self.root/'UserData'/'Restored'/'copy'
        nested.mkdir(parents=True)
        app=create_secure_app(nested,'nested-fixture',1235)
        with TestClient(app,base_url='http://127.0.0.1:1235',headers={'Authorization':'Bearer nested-fixture'}) as client:
            self.assertEqual(client.post('/storage/unlock',json={'password':PASSWORD,'create':True}).status_code,200)
            status=client.get('/workspace/backup-status').json()
            self.assertEqual(Path(status['suggested_restore']).parent,self.root/'UserData'/'Restored')
            self.assertEqual(Path(status['suggested_backup']).parent,self.root/'UserData'/'Backups')
            rejected=client.post('/workspace/backup',json={'target':str(self.root/'outside'),'confirmed':True})
            self.assertEqual(rejected.status_code,422)
            self.assertIn('UserData',rejected.json()['detail'])
