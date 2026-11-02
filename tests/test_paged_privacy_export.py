import base64
import json
import os
from pathlib import Path
import tempfile
import unittest
import uuid
from unittest.mock import patch

import httpx
from fastapi import HTTPException
from cloud.privacy import put
from engine.privacy_export import PrivacyExport
from engine.export_store import ExportStore
from engine.secure_storage import create_vault, unregister, protect_file
from tests.test_cloud_privacy import PrivacyTests


class PagedExportTests(unittest.TestCase):
    def setUp(self):
        self.f = PrivacyTests(); self.f.setUp(); self.addCleanup(self.f.tearDown)
        self.local = self.f.local()
        def transport(request):
            response = self.f.client.request(request.method, request.url.raw_path.decode(), content=request.content,
                headers=dict(request.headers) | {'host': 'testserver'})
            return httpx.Response(response.status_code, json=response.json())
        self.local.bridge.transport = httpx.MockTransport(transport)
        self.service = PrivacyExport(self.local.bridge)

    def fill(self, count=80):
        with self.f.store.transaction() as db:
            for i in range(count):
                put(db, 'sample', f'{i:032x}', self.f.uid, {'text': '中' * 12000}, self.f.now)

    def test_large_export_is_paged_encrypted_hidden_until_verified_and_retry_safe(self):
        self.fill()
        self.assertEqual(self.f.client.get('/v1/me/data-export', headers=self.f.headers).status_code, 413)
        job = self.service.start()
        first = self.service.advance(job['id'], job['page'])
        self.assertEqual(self.service.advance(job['id'], 0), first)
        self.assertEqual(self.service.shelf.list()['total'], 0)
        self.assertEqual(self.service.start(), first)
        while first['state'] == 'pending': first = self.service.advance(first['id'], first['page'])
        self.assertEqual(first['count'], 80)
        pages = self.service.shelf.list()['items']; ids = []
        for page in pages:
            value = json.loads(base64.b64decode(self.service.shelf.read(page['id'])['content']))
            ids.extend(item['id'] for item in value['items'])
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(ids), 80)
        self.assertNotIn(('中' * 10).encode(), self.service.shelf.path.read_bytes())

    def test_deletion_between_pages_prevents_publication_and_cancel_removes_staging(self):
        self.fill(30); job = self.service.start(); job = self.service.advance(job['id'], 0)
        self.f.client.delete('/v1/me/data/' + f'{0:032x}', headers=self.f.headers)
        with self.assertRaises(HTTPException) as error: self.service.advance(job['id'], job['page'])
        self.assertEqual(error.exception.status_code, 409)
        self.assertEqual(self.service.shelf.list()['total'], 0)
        self.service.cancel(job['id'])
        self.assertNotEqual(self.service.start()['id'], job['id'])

    def test_cursor_tampering_and_account_switch_rejected(self):
        self.fill(30)
        page = self.f.client.get('/v1/me/data-export-page', headers=self.f.headers).json()
        response = self.f.client.get('/v1/me/data-export-page', headers=self.f.headers, params={'cursor': page['next'] + 'bad'})
        self.assertEqual(response.status_code, 422)
        job = self.service.start()
        self.local.bridge._save({'origin': self.local.bridge.origin, 'token': 'another-token'})
        with self.assertRaises(HTTPException) as error: self.service.advance(job['id'], 0)
        self.assertEqual(error.exception.status_code, 403)


class ShelfTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name); create_vault(self.root, 'fixture-shelf-password')
        self.addCleanup(unregister, self.root); self.shelf = ExportStore(self.root)

    def test_legacy_index_preserves_original_and_list_does_not_decrypt_again(self):
        folder = self.root / 'exports'; folder.mkdir(); path = folder / (uuid.uuid4().hex + '.irdata')
        old = {'id': path.stem, 'name': '旧资料', 'mime': 'text/plain', 'created_at': 1,
               'content': base64.b64encode(b'old-original').decode()}
        path.write_bytes(protect_file(path, json.dumps(old).encode())); original = path.read_bytes()
        self.assertEqual(self.shelf.list()['total'], 1)
        with patch('engine.export_store.read_file', side_effect=AssertionError('reread')):
            self.assertEqual(self.shelf.list()['total'], 1)
            self.assertEqual(self.shelf.read(path.stem)['content'], old['content'])
        self.assertEqual(path.read_bytes(), original)

    def test_shelf_backup_restore_and_paging(self):
        from engine.library import Library
        from engine.workspace_backup import create_workspace_backup, restore_workspace_backup
        Library(self.root / 'formal-library').create_project('测试')
        for i in range(3): self.shelf.save(str(i), 'text/plain', str(i).encode())
        self.assertEqual(len(self.shelf.list(0, 2)['items']), 2)
        self.assertEqual(len(self.shelf.list(2, 2)['items']), 1)
        with tempfile.TemporaryDirectory() as target:
            backup = Path(target) / 'backup'; restored = Path(target) / 'restored'
            create_workspace_backup(self.root, backup)
            restore_workspace_backup(backup, restored)
            self.addCleanup(unregister, restored); self.addCleanup(unregister, backup)
            self.assertEqual(ExportStore(restored).list()['total'], 3)
