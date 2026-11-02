import asyncio
import base64
import hashlib
from pathlib import Path
import tempfile
import unittest
import uuid

from fastapi import Request
from fastapi.testclient import TestClient
from starlette.requests import Request as StarletteRequest
from starlette.responses import JSONResponse

from engine.app import create_app
from engine.library import Library
from engine.secure_app import create_secure_app
from engine.request_limits import RequestBodyLimitMiddleware, body_limit


class LocalRequestLimitTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.app = create_app(self.root, 'test-local-session', 12345)
        self.client = TestClient(self.app, base_url='http://127.0.0.1:12345',
                                 headers={'Authorization': 'Bearer test-local-session'})
        self.addCleanup(self.client.close)

    def project(self):
        return Library(self.root / 'formal-library').create_project('文件边界测试')

    def payload(self, size):
        return {'request_id': uuid.uuid4().hex, 'filename': 'sample.txt', 'title': '合成文件',
                'content_base64': base64.b64encode(b'a' * size).decode(), 'analysis_allowed': True}

    def test_two_mib_preview_import_and_original_round_trip(self):
        base = f'/workspace/studio/projects/{self.project()}/research'
        payload = self.payload(2 * 1024 * 1024)
        preview = self.client.post(base + '/files/preview', json=payload)
        self.assertEqual(preview.status_code, 200, preview.text[:300])
        self.assertEqual(self.client.get(base + '/snapshots').json()['total'], 0)
        payload.update(confirmed=True, expected_snapshot=preview.json()['manifest']['snapshot_id'])
        saved = self.client.post(base + '/files', json=payload)
        self.assertEqual(saved.status_code, 200, saved.text[:300])
        exported = self.client.get(base + '/snapshots/' + saved.json()['id'] + '/export').json()
        self.assertEqual(exported['raw']['original']['base64'], payload['content_base64'])
        self.assertEqual(self.client.post(base + '/files', json=payload).json()['id'], saved.json()['id'])

    def test_sixteen_mib_preview_and_oversize_file_rejected_without_save(self):
        base = f'/workspace/studio/projects/{self.project()}/research'
        payload = self.payload(16 * 1024 * 1024)
        response = self.client.post(base + '/files/preview', json=payload)
        self.assertEqual(response.status_code, 200, response.text[:300])
        # One extra byte has the same Base64 length at this boundary; the parser
        # must still check decoded bytes rather than only the request envelope.
        payload['content_base64'] = base64.b64encode(b'a' * (16 * 1024 * 1024 + 1)).decode()
        response = self.client.post(base + '/files', json=payload | {'confirmed': True})
        self.assertEqual(response.status_code, 422, response.text[:300])
        self.assertEqual(self.client.get(base + '/snapshots').json()['total'], 0)

    def test_missing_or_understated_length_cannot_bypass_actual_byte_limit(self):
        reached = []
        @self.app.post('/body-check')
        async def check(request: Request):
            reached.append(True)
            raw = await request.body()
            return {'size': len(raw), 'hash': hashlib.sha256(raw).hexdigest()}
        for length in (None, '1'):
            request = self.client.build_request('POST', '/body-check', content=b'x' * 2_000_001)
            if length is None: del request.headers['content-length']
            else: request.headers['content-length'] = length
            self.assertEqual(self.client.send(request).status_code, 413)
        self.assertEqual(reached, [])
        raw = b'x' * 2_000_000
        result = self.client.post('/body-check', content=raw)
        self.assertEqual(result.json(), {'size': len(raw), 'hash': hashlib.sha256(raw).hexdigest()})

    def test_file_limit_is_not_granted_to_neighbouring_routes_or_other_methods(self):
        base = f'/workspace/studio/projects/{uuid.uuid4().hex}/research/files'
        for path, method in ((base + '/preview-extra', 'POST'), (base, 'PUT'), ('/books', 'POST')):
            response = self.client.request(method, path, content=b'x' * 2_000_001)
            self.assertEqual(response.status_code, 413)

    def test_bad_encoding_and_missing_confirmation_do_not_save(self):
        base = f'/workspace/studio/projects/{self.project()}/research'
        payload = self.payload(2 * 1024 * 1024)
        self.assertEqual(self.client.post(base + '/files', json=payload).status_code, 422)
        payload['content_base64'] = '!' + payload['content_base64'][1:]
        response = self.client.post(base + '/files/preview', json=payload)
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.client.get(base + '/snapshots').json()['total'], 0)

    def test_unauthenticated_upload_is_rejected_before_body_is_read(self):
        import httpx
        reads = []
        async def chunks():
            reads.append(True)
            yield b'x' * 2_000_001
        async def request():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),
                                         base_url='http://127.0.0.1:12345') as client:
                return await client.post('/books', content=chunks())
        self.assertEqual(asyncio.run(request()).status_code, 401)
        self.assertEqual(reads, [])

    def test_cancelled_upload_unwinds_full_http_boundary_without_internal_error(self):
        base = f'/workspace/studio/projects/{self.project()}/research'
        messages = iter([{'type': 'http.request', 'body': b'{"partial":', 'more_body': True},
                         {'type': 'http.disconnect'}])
        sent = []
        async def receive(): return next(messages, {'type': 'http.disconnect'})
        async def send(message): sent.append(message)
        scope = {'type': 'http', 'asgi': {'version': '3.0', 'spec_version': '2.4'},
                 'http_version': '1.1', 'scheme': 'http', 'method': 'POST',
                 'path': base + '/files', 'raw_path': (base + '/files').encode(), 'root_path': '',
                 'query_string': b'', 'server': ('127.0.0.1', 12345), 'client': ('127.0.0.1', 12346),
                 'headers': [(b'host', b'127.0.0.1:12345'), (b'authorization', b'Bearer test-local-session'),
                             (b'content-type', b'application/json'), (b'content-length', b'100000')]}
        asyncio.run(self.app(scope, receive, send))
        self.assertEqual(sent[0]['status'], 400)
        self.assertEqual(self.app.state.active_commands, 0)
        self.assertEqual(self.client.get(base + '/snapshots').json()['total'], 0)

    def test_secure_outer_and_inner_use_the_same_file_limits(self):
        directory = self.root / 'encrypted'
        directory.mkdir()
        app = create_secure_app(directory, 'test-secure-session', 12346)
        with TestClient(app, base_url='http://127.0.0.1:12346',
                        headers={'Authorization': 'Bearer test-secure-session'}) as client:
            self.assertEqual(client.post('/storage/unlock', json={
                'password': 'fixture-password-only', 'create': True}).status_code, 200)
            project = Library(directory / 'formal-library').create_project('加密边界测试')
            response = client.post(f'/workspace/studio/projects/{project}/research/files/preview',
                                   json=self.payload(2 * 1024 * 1024))
            self.assertEqual(response.status_code, 200, response.text[:300])
            response = client.post('/storage/exports', json={
                'name': 'fixture.txt', 'mime': 'text/plain',
                'content': base64.b64encode(b'z' * 2_000_000).decode()})
            self.assertEqual(response.status_code, 200, response.text[:300])
            original = client.get('/storage/exports/' + response.json()['id']).json()
            self.assertEqual(base64.b64decode(original['content']), b'z' * 2_000_000)


class RequestBodyStreamingTests(unittest.IsolatedAsyncioTestCase):
    async def exercise(self, chunks, *, path='/ordinary', headers=(), nested=False):
        received, responses, handled = [], [], []
        messages = iter(chunks)
        async def receive():
            value = next(messages, {'type': 'http.disconnect'})
            received.append(value)
            return value
        async def send(message): responses.append(message)
        async def endpoint(scope, receive, send):
            raw = await StarletteRequest(scope, receive).body()
            handled.append(raw)
            await JSONResponse({'size': len(raw)})(scope, receive, send)
        app = RequestBodyLimitMiddleware(endpoint)
        if nested: app = RequestBodyLimitMiddleware(app)
        scope = {'type': 'http', 'method': 'POST', 'path': path, 'headers': list(headers)}
        await app(scope, receive, send)
        return received, responses, handled

    async def test_chunked_limit_stops_reading_at_first_oversize_chunk(self):
        chunks = [{'type': 'http.request', 'body': b'x' * 1_000_000, 'more_body': True},
                  {'type': 'http.request', 'body': b'y' * 1_000_001, 'more_body': True},
                  {'type': 'http.request', 'body': b'never-read'}]
        for headers in ((), ((b'content-length', b'1'),)):
            reads, sent, handled = await self.exercise(chunks, headers=headers)
            self.assertEqual(len(reads), 2)
            self.assertEqual(sent[0]['status'], 413)
            self.assertEqual(handled, [])

    async def test_disconnect_never_runs_handler_or_saves_partial_upload(self):
        reads, sent, handled = await self.exercise([
            {'type': 'http.request', 'body': b'partial', 'more_body': True}, {'type': 'http.disconnect'}])
        self.assertEqual(len(reads), 2)
        self.assertEqual(sent[0]['status'], 400)
        self.assertEqual(handled, [])

    async def test_multi_chunk_nested_middleware_preserves_exact_body(self):
        raw = '中文\r\n🙂\x00'.encode()
        chunks = [{'type': 'http.request', 'body': raw[:4], 'more_body': True},
                  {'type': 'http.request', 'body': raw[4:], 'more_body': False}]
        reads, sent, handled = await self.exercise(chunks, nested=True)
        self.assertEqual(len(reads), 2)
        self.assertEqual(sent[0]['status'], 200)
        self.assertEqual(handled, [raw])

    async def test_invalid_ambiguous_and_huge_length_headers_rejected_before_read(self):
        for headers in (((b'content-length', b'-1'),), ((b'content-length', b'9' * 5000),),
                        ((b'content-length', b'1'), (b'content-length', b'2'))):
            reads, sent, handled = await self.exercise([], headers=headers)
            self.assertEqual(reads, [])
            self.assertEqual(handled, [])
            self.assertEqual(sent[0]['status'], 413)

    async def test_file_route_boundaries_and_normal_route_isolation(self):
        base = '/workspace/studio/projects/' + uuid.uuid4().hex
        paths = [base + suffix for suffix in ('/research/files', '/research/files/preview',
                 '/workshop/unit-import/preview', '/workshop/unit-import/save',
                 '/workshop/exchange/preview', '/workshop/exchange/import',
                 '/workshop/atlas/image', '/workshop/atlas/preview', '/workshop/atlas/save')]
        paths.append('/storage/exports')
        for path in paths:
            limit = body_limit({'method': 'POST', 'path': path})
            self.assertGreater(limit, 2_000_000)
            reads, sent, handled = await self.exercise([
                {'type': 'http.request', 'body': b'x' * 2_000_001}], path=path)
            self.assertEqual(sent[0]['status'], 200)
            self.assertEqual(len(handled[0]), 2_000_001)
            reads, sent, handled = await self.exercise([], path=path,
                headers=((b'content-length', str(limit + 1).encode()),))
            self.assertEqual(sent[0]['status'], 413)
            self.assertEqual(reads, [])
            self.assertEqual(body_limit({'method': 'POST', 'path': path + '/extra'}), 2_000_000)
