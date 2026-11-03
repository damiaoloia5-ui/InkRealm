import base64
import io
import json
import os
import threading
import unittest
import uuid
from unittest.mock import patch
import httpx
from PIL import Image
from engine.image_jobs import ImageJobs, ImageRequest
from engine.image_provider import generate_image, ImageFailure, IMAGE_URLS
from engine.market_sources import fetch_books, collect_sources
from engine.library import LibraryError
from engine.subscription import AuthFailure
from engine.secure_storage import DataProtector, register, unregister
from engine.author_tools import AuthorTools, WorksheetWrite


def png():
    out = io.BytesIO()
    Image.new('RGB', (16, 24), '#247363').save(out, format='PNG')
    return out.getvalue()


class ImageJobTests(unittest.TestCase):
    def setUp(self):
        from tests.test_connections import ConnectionTests
        self.fixture = ConnectionTests(); self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.root, self.manager, self.policy = self.fixture.root, self.fixture.manager, self.fixture.policy
        register(self.root, DataProtector(os.urandom(32))); self.addCleanup(unregister, self.root)
        self.connect()
        self.sent = []
        self.handler = lambda req: httpx.Response(200, json={'data':[{'b64_json':base64.b64encode(png()).decode()}], 'usage': {'input_tokens': 10, 'output_tokens': 20}})
        def send(req):
            self.sent.append(req)
            return self.handler(req)
        self.jobs = ImageJobs(self.root, self.policy, transport=httpx.MockTransport(send))
        self.project = uuid.uuid4().hex

    def connect(self, provider='openai'):
        self.manager.add_api(provider_id=provider, api_key='fixture-image-secret', label='绘图测试', request_id=str(uuid.uuid4()), confirmed=True)
        self.policy.configure(5, 100000, 'api', False, True)

    def request(self):
        current = self.manager.status()
        return ImageRequest(request_id=uuid.uuid4().hex, connection_id=current['id'], revision=current['revision'],
            model=self.jobs.available()['models'][0], prompt='海边灯塔，不写文字', confirmed=True)

    def test_single_dispatch_encrypted_asset_budget_and_lost_ack(self):
        req = self.request()
        first = self.jobs.generate(self.project, req)
        second = self.jobs.generate(self.project, req)
        self.assertEqual(first, second); self.assertEqual(first['state'], 'completed')
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.policy.status()['calls_used_or_reserved'], 1)
        self.assertEqual(base64.b64decode(self.jobs.shelf.read(first['asset_id'])['content']), png())
        self.assertNotIn(png(), self.jobs.shelf.path.read_bytes())
        self.assertEqual(self.jobs.history(uuid.uuid4().hex), [])
        self.assertNotIn('fixture-image-secret', json.dumps(first))
        body = json.loads(self.sent[0].content)
        self.assertEqual(str(self.sent[0].url), IMAGE_URLS['openai'])
        self.assertEqual(body['n'], 1); self.assertNotIn('response_format', body)
        with self.assertRaises(AuthFailure): self.jobs.generate(self.project, req.model_copy(update={'prompt':'changed'}))
        self.assertEqual(len(self.sent), 1)

    def test_subscription_cannot_use_image_api_or_fallback(self):
        self.fixture.ready()
        self.assertEqual(self.jobs.available()['models'], [])
        current = self.manager.status()
        with self.assertRaises(AuthFailure):
            self.jobs.generate(self.project, ImageRequest(request_id=uuid.uuid4().hex, connection_id=current['id'], revision=current['revision'], model='gpt-image-1.5', prompt='灯塔', confirmed=True))
        self.assertFalse(self.sent)

    def test_unknown_never_replays_even_after_acknowledgement(self):
        self.handler = lambda req: (_ for _ in ()).throw(httpx.ReadTimeout('fixture-image-secret'))
        req = self.request()
        first = self.jobs.generate(self.project, req)
        self.assertEqual(first['state'], 'outcome_unknown'); self.assertIsNone(first['asset_id'])
        self.assertNotIn('fixture-image-secret', json.dumps(first))
        self.policy.acknowledge_interrupted(first['call_id'], True)
        self.jobs.generate(self.project, req)
        self.assertEqual(len(self.sent), 1)

    def test_definite_error_and_bad_image_do_not_claim_success(self):
        for status, body, outcome in [(403, b'secret', 'failed'), (200, b'{}', 'outcome_unknown')]:
            self.handler = lambda req: httpx.Response(status, content=body)
            result = self.jobs.generate(self.project, self.request())
            self.assertEqual(result['state'], outcome); self.assertIsNone(result['asset_id'])
            if outcome == 'outcome_unknown': self.policy.acknowledge_interrupted(result['call_id'], True)

    def test_doubao_has_separate_protocol_and_does_not_change_text_models(self):
        self.connect('doubao')
        before = self.manager.status()['models']
        self.jobs.generate(self.project, self.request())
        body = json.loads(self.sent[0].content)
        self.assertEqual(str(self.sent[0].url), IMAGE_URLS['doubao'])
        self.assertEqual(body['response_format'], 'b64_json')
        self.assertTrue(body['watermark']); self.assertNotIn('n', body)
        self.assertEqual(self.manager.status()['models'], before)

    def test_missing_confirmation_bad_model_and_budget_do_not_dispatch(self):
        from pydantic import ValidationError
        req = self.request()
        with self.assertRaises(ValidationError): ImageRequest.model_validate({**req.model_dump(), 'confirmed':False})
        with self.assertRaises(AuthFailure): self.jobs.generate(self.project, req.model_copy(update={'model':'some-text-model'}))
        self.policy.configure(1, 1, 'api', False, True)
        with self.assertRaises(AuthFailure): self.jobs.generate(self.project, req)
        self.assertFalse(self.sent)

    def test_inflight_duplicate_does_not_send_and_saved_result_survives_finish_failure(self):
        entered, release = threading.Event(), threading.Event()
        def handler(req):
            entered.set(); release.wait(5)
            return httpx.Response(200, json={'data':[{'b64_json':base64.b64encode(png()).decode()}]})
        self.handler = handler
        req = self.request(); result = []
        worker = threading.Thread(target=lambda: result.append(self.jobs.generate(self.project, req)))
        worker.start()
        try:
            self.assertTrue(entered.wait(3))
            with self.assertRaises(LibraryError): self.jobs.generate(self.project, req)
        finally: release.set(); worker.join(5)
        self.assertEqual(len(self.sent), 1); self.assertTrue(result[0]['asset_id'])
        with patch.object(self.policy, 'finish', side_effect=OSError('disk')):
            with self.assertRaises(OSError): self.jobs.generate(self.project, self.request())
        history = self.jobs.history(self.project)
        self.assertTrue(all(job['asset_id'] for job in history))
        self.assertEqual(len(self.sent), 2)


class SourceCollectionTests(unittest.TestCase):
    def test_rank_comes_from_card_and_unreadable_or_unranked_books_stay_out(self):
        html = '<a href="/page/8">推荐作品</a>'
        for rank, title, ident in [('09', '完整书名', '1'), ('10', '书\ue123名', '2'), ('', '无名次', '3')]:
            html += f'<div class="rank-book-item"><div class="book-item-index"><h1>{rank}</h1></div><div><a href="/page/{ident}">{title}</a></div></div>'
        result = fetch_books('fanqie', transport=httpx.MockTransport(lambda _: httpx.Response(200, headers={'content-type':'text/html'}, text=html)))
        self.assertEqual(result['ranked_entries'], [{'rank':9, 'title':'完整书名', 'url':'https://fanqienovel.com/page/1', 'genre':'未标注'}])
        self.assertEqual(result['rank_cards_seen'], 3)

    def test_duplicate_ranks_not_reported_as_one_board_and_partial_failure_preserved(self):
        html = ''.join(f'<div class="rank-book-item"><div class="book-item-index"><h1>1</h1></div><a href="/page/{i}">书名{i}</a></div>' for i in (1, 2))
        result = fetch_books('fanqie', transport=httpx.MockTransport(lambda _: httpx.Response(200, headers={'content-type':'text/html'}, text=html)))
        self.assertEqual(result['ranked_entries'], [])
        def reader(key):
            if key == 'qidian': raise LibraryError('公开来源不可读')
            return result
        collected = collect_sources(reader=reader)
        self.assertEqual([item['ok'] for item in collected['sources']], [False, True])
        self.assertEqual(collected['sources'][0]['message'], '公开来源不可读')


if __name__ == '__main__': unittest.main()
