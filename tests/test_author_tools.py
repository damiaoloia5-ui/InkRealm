import json
import os
from pathlib import Path
import tempfile
import unittest
import uuid

import httpx
from pydantic import ValidationError
from engine.author_tools import AuthorTools, WorksheetWrite
from engine.library import LibraryError, RevisionConflict
from engine.market_sources import fetch_books
from engine.secure_storage import DataProtector, register, unregister


class AuthorToolTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(unregister, self.root)
        register(self.root, DataProtector(os.urandom(32)))
        self.store = AuthorTools(self.root)

    def request(self, revision=0, **content):
        return WorksheetWrite(request_id=uuid.uuid4().hex, revision=revision, content=content)

    def test_project_isolation_encryption_and_reopen(self):
        req = self.request(idea='独一无二的测试故事，不应明文落盘')
        self.store.write('book-a', 'market', req)
        self.assertEqual(AuthorTools(self.root).read('book-a', 'market')['content'], req.content)
        self.assertEqual(self.store.read('book-b', 'market')['revision'], 0)
        self.assertNotIn(req.content['idea'].encode(), self.store.path.read_bytes())
        self.assertFalse(self.store.path.read_bytes().startswith(b'SQLite format'))

    def test_submission_retry_never_duplicates_or_overwrites_saved_file(self):
        from engine.export_store import ExportStore
        shelf = ExportStore(self.root)
        key = uuid.uuid4().hex
        first = shelf.save('正文.txt', 'text/plain', '原稿'.encode(), key)
        self.assertEqual(shelf.save('正文.txt', 'text/plain', '原稿'.encode(), key), first)
        self.assertEqual(shelf.list()['total'], 1)
        with self.assertRaises(RevisionConflict): shelf.save('正文.txt', 'text/plain', b'changed', key)
        with self.assertRaises(LibraryError): shelf.save('正文.txt', 'text/plain', b'x', '../outside')
        self.assertEqual(shelf.list()['total'], 1)

    def test_lost_ack_retry_conflict_and_rollback(self):
        req = self.request(idea='旧版')
        original = self.store.write('a', 'market', req)
        self.store.write('a', 'market', self.request(1, idea='新版'))
        self.assertEqual(self.store.write('a', 'market', req), original)
        self.assertEqual(self.store.read('a', 'market')['content']['idea'], '新版')
        with self.assertRaises(RevisionConflict): self.store.write('a', 'market', self.request(idea='过时修改'))
        with self.assertRaises(RevisionConflict): self.store.write('a', 'market', req.model_copy(update={'content': {'idea': '偷换'}}))
        self.assertEqual(self.store.read('a', 'market')['revision'], 2)

    def test_no_plaintext_fallback_and_limits(self):
        unregister(self.root)
        with self.assertRaises(LibraryError): self.store.write('a', 'reading', self.request(note='不可保存'))
        self.assertFalse(self.store.path.exists())
        with self.assertRaises(ValidationError): self.request(note='字' * 100000)
        with self.assertRaises(ValidationError): self.request(revision=True)
        with self.assertRaises(ValidationError): self.request(value=float('nan'))

    def test_encrypted_complete_backup_restores_worksheets(self):
        from engine.secure_storage import create_vault
        from engine.library import Library
        from engine.workspace_backup import create_workspace_backup, restore_workspace_backup, verify_workspace_backup
        unregister(self.root)
        source = self.root / 'source'
        create_vault(source, 'fixture-only-author-tools-password')
        library = Library(source / 'formal-library')
        project = library.create_project('备份测试')
        expected = AuthorTools(source).write(project, 'market', self.request(idea='恢复后仍在'))
        backup, restored = self.root / 'backup', self.root / 'restored'
        create_workspace_backup(source, backup)
        self.assertIn('author-tools.sqlite3', verify_workspace_backup(backup)['files'])
        restore_workspace_backup(backup, restored)
        self.assertEqual(AuthorTools(restored).read(project, 'market'), expected)

    def test_authenticated_routes_validate_project_and_kind(self):
        from fastapi.testclient import TestClient
        from engine.app import create_app
        with TestClient(create_app(self.root, 'fixture-only-token', 53631), base_url='http://127.0.0.1:53631', headers={'Authorization':'Bearer fixture-only-token'}) as client:
            client.post('/workspace/initialize', json={'migrate': False})
            book = client.post('/workspace/projects', json={'request_id': uuid.uuid4().hex, 'title': '工具测试'}).json()
            base = '/workspace/studio/projects/' + book['id']
            result = client.put(base + '/author-tools/market', json=self.request(idea='想法').model_dump())
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(client.get(base + '/author-tools/market').json()['content'], {'idea':'想法'})
            self.assertEqual(client.get(base + '/author-tools/market', headers={'Authorization':''}).status_code, 401)
            self.assertEqual(client.get(base + '/author-tools/unknown').status_code, 422)
            self.assertEqual(client.get('/workspace/studio/projects/' + uuid.uuid4().hex + '/author-tools/market').status_code, 422)

    def test_market_fixed_origin_and_no_invented_ranks(self):
        calls = []
        def handle(req):
            calls.append(req)
            return httpx.Response(200, headers={'content-type': 'text/html'}, text='<script>evil</script><a href="/book/123/">星海<b>归途</b></a><a href="https://evil.test/book/1">伪书</a><a href="javascript:alert(1)">伪书</a><a href="/book/123/">重复</a>')
        result = fetch_books('qidian', transport=httpx.MockTransport(handle))
        self.assertEqual(result['entries'], [{'title': '星海归途', 'url': 'https://www.qidian.com/book/123/'}])
        self.assertEqual(result['coverage'], 'page_links_unranked')
        self.assertNotIn('rank', result['entries'][0])
        self.assertEqual(str(calls[0].url), 'https://www.qidian.com/rank/yuepiao/')
        self.assertNotIn('authorization', calls[0].headers)

    def test_market_redirect_captcha_empty_and_large_fail_honestly(self):
        for response in [httpx.Response(302, headers={'location':'http://127.0.0.1/private'}),
                         httpx.Response(200, headers={'content-type':'text/html'}, text='登录或验证码'),
                         httpx.Response(200, headers={'content-type':'text/html'}, text='<a href="/book/123/">书\ue123名</a>'),
                         httpx.Response(200, headers={'content-type':'application/json'}, text='{}'),
                         httpx.Response(200, headers={'content-type':'text/html'}, content=b'a' * (2*1024*1024+1))]:
            with self.subTest(status=response.status_code):
                with self.assertRaises(LibraryError): fetch_books('qidian', transport=httpx.MockTransport(lambda _: response))
        with self.assertRaises(LibraryError): fetch_books('https://evil.test')


if __name__ == '__main__': unittest.main()
