import asyncio
from contextlib import aclosing
import json
import unittest

import httpx

from engine.model_adapter import TextRequest, SubscriptionTextAdapter, ModelCall
from engine.subscription import AuthFailure


def frame(data):
    return ('data: ' + json.dumps(data, ensure_ascii=False) + '\r\n\r\n').encode()


def delta(text='合成正文'):
    return {'type': 'response.output_text.delta', 'delta': text}


def completed(text='合成正文', **fields):
    return {'type': 'response.completed', 'response': {'id': 'resp-fixture', 'status': 'completed',
        'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': text}]}], **fields}}


def request(**changes):
    return TextRequest.create({'model': 'fixture-model', 'input': [{'role': 'user', 'content': '测试'}],
                               'stream': True, 'store': False, **changes})


class Chunks(httpx.AsyncByteStream):
    def __init__(self, chunks, error=None, delay=0):
        self.chunks, self.error, self.delay = chunks, error, delay
        self.closed = False

    async def __aiter__(self):
        for chunk in self.chunks:
            if self.delay:
                await asyncio.sleep(self.delay)
            yield chunk
        if self.error:
            raise self.error

    async def aclose(self):
        self.closed = True


class RequestTests(unittest.TestCase):
    def test_unsupported_fields_rejected_not_silently_dropped(self):
        for key in ('temperature', 'max_output_tokens', 'previous_response_id', 'background', 'tools', 'top_p',
                    'conversation', 'metadata', 'service_tier', 'response_format'):
            with self.subTest(key=key), self.assertRaises(AuthFailure):
                request(**{key: 1})

    def test_role_shape_storage_and_bounds(self):
        for changes in ({'input':'text'}, {'input':[]}, {'input':[{'role':'system','content':'x'}]},
                        {'input':[{'role':'user','content':[{'type':'input_text','text':'x'}]}]},
                        {'stream':False}, {'store':True}, {'model':''}, {'instructions':3},
                        {'input':[{'role':'user','content':'x'*2_000_000}]}):
            with self.subTest(changes=list(changes)), self.assertRaises(AuthFailure):
                request(**changes)

    def test_snapshot_fingerprint_is_immutable_and_covers_instructions(self):
        messages = [{'role':'user','content':'原文'}]
        original = request(input=messages, instructions='应用规则')
        messages[0]['content'] = '改文'
        body = original.body
        body['input'][0]['content'] = '另改'
        self.assertEqual(original.body['input'][0]['content'], '原文')
        self.assertNotEqual(original.fingerprint, request(instructions='新规则').fingerprint)


class AdapterTests(unittest.IsolatedAsyncioTestCase):
    async def consume(self, chunks, *, status=200, headers=None, error=None, delay=0, **limits):
        stream = Chunks(chunks, error, delay)
        requests = []
        async def handle(req):
            requests.append(req)
            return httpx.Response(status, headers=headers or {'content-type':'text/event-stream', 'x-request-id':'req-fixture'}, stream=stream)
        adapter = SubscriptionTextAdapter(transport=httpx.MockTransport(handle), **limits)
        result = [item async for item in adapter.stream(request(), 'fixture-not-a-real-token')]
        self.assertTrue(stream.closed)
        self.assertEqual(len(requests), 1)
        self.assertEqual(str(requests[0].url), 'https://api.openai.com/v1/responses')
        self.assertTrue(json.loads(requests[0].content)['stream'])
        self.assertNotIn('fixture-not-a-real-token', json.dumps(result))
        return result

    async def test_split_utf8_frames_and_multiline_sse(self):
        body = b': heartbeat\r\n\r\n' + frame(delta()) + frame(completed(usage={'input_tokens':4,'output_tokens':3,'total_tokens':7,'secret':'hidden'}))
        events = await self.consume([body[i:i+1] for i in range(len(body))])
        self.assertEqual(''.join(e.get('text','') for e in events), '合成正文')
        self.assertEqual(events[-1]['type'], 'completed')
        self.assertEqual(events[-1]['usage'], {'input_tokens':4,'output_tokens':3,'total_tokens':7})
        self.assertEqual(events[-1]['http_request_id'], 'req-fixture')
        multiline = b'data: {"type":\n' + b'data: "response.output_text.delta", "delta":"x"}\n\n'
        self.assertEqual((await self.consume([multiline, frame(completed('x'))]))[-1]['type'], 'completed')

    async def test_missing_and_malformed_usage_stays_unknown(self):
        for usage in (None, {}, {'input_tokens': True, 'output_tokens':-1, 'total_tokens':'20'}):
            result = await self.consume([frame(delta()), frame(completed(usage=usage))])
            self.assertIsNone(result[-1]['usage'])
            self.assertEqual(result[-1]['allocation'], 'unknown')

    async def test_eof_done_and_unframed_terminal_are_unknown(self):
        for ending in (b'', b'data: [DONE]\n\n', frame(completed()).rstrip()):
            result = await self.consume([frame(delta()), ending])
            self.assertEqual(result[-1]['outcome'], 'outcome_unknown')
            self.assertEqual(result[0]['text'], '合成正文')

    async def test_corrupt_and_huge_streams_are_bounded(self):
        for malformed in (b'data: []\n\n', b'data: \xff\n\n', b'data: {no}\n\n',
                          frame({'type':'response.output_text.delta','delta':12}), b'x'*1_000_001):
            result = await self.consume([malformed])
            self.assertEqual(result[-1]['outcome'], 'outcome_unknown')

    async def test_total_stream_limit_even_for_heartbeats(self):
        result = await self.consume([b':'+b'x'*900000+b'\n\n']*9)
        self.assertEqual(result[-1]['outcome'], 'outcome_unknown')

    async def test_terminal_status_text_and_shape_must_match(self):
        for terminal in (completed('遗漏正文'), completed(status='failed'), completed(output=None),
                         {'type':'response.completed','response':[]}, completed(id='')):
            result = await self.consume([frame(delta()), frame(terminal)])
            self.assertEqual(result[-1]['outcome'], 'outcome_unknown')

    async def test_output_limit_keeps_prefix_and_never_reports_success(self):
        result = await self.consume([frame(delta('一二三四五')), frame(completed('一二三四五'))], max_output_chars=3)
        self.assertEqual(result[0]['text'], '一二三')
        self.assertEqual(result[-1]['category'], 'local_output_limit')
        self.assertEqual(result[-1]['outcome'], 'outcome_unknown')

    async def test_incomplete_usage_is_recorded_separately_from_failure(self):
        result = await self.consume([frame(delta()), frame({'type':'response.incomplete', 'response':
            {'id':'resp-fixture', 'status':'incomplete', 'usage':{'input_tokens':5}, 'incomplete_details':{'reason':'max_output_tokens'}}})])
        self.assertEqual(result[-1]['outcome'], 'incomplete')
        self.assertEqual(result[-1]['usage'], {'input_tokens':5})

    async def test_quota_failure_after_partial_text_pauses(self):
        for code in ('subscription_sharing_usage_limit_exceeded', 'subscription_sharing_usage_unavailable', 'subscription_sharing_user_not_eligible'):
            result = await self.consume([frame(delta()), frame({'type':'response.failed','response':
                {'id':'resp-fixture','status':'failed','error':{'code':code,'message':'PRIVATE PROVIDER BODY'}}})])
            self.assertTrue(result[-1]['pause'])
            self.assertEqual(result[-1]['error_code'], code)
            self.assertNotIn('PRIVATE PROVIDER BODY', json.dumps(result))

    async def test_http_errors_and_redirects_no_retry_or_billing_switch(self):
        for status in (400,401,403,429,503,302):
            result = await self.consume([b'{"detail":"PRIVATE"}'], status=status,
                headers={'content-type':'application/json','location':'https://untrusted.invalid'})
            self.assertEqual(result[-1]['http_status'], status)
            self.assertEqual(result[-1]['body_shape'], 'detail')
            self.assertNotIn('PRIVATE', json.dumps(result))
        result = await self.consume([json.dumps({'error':{'code':'subscription_sharing_unsupported_capability','param':'temperature'}}).encode()], status=400)
        self.assertEqual(result[-1]['error_param'], 'temperature')

    async def test_http_oversize_error_body_and_wrong_content_type(self):
        self.assertEqual((await self.consume([b'x'*65537], status=503))[-1]['body_shape'], 'oversize')
        self.assertEqual((await self.consume([b'not SSE'], headers={'content-type':'text/html'}))[-1]['outcome'], 'outcome_unknown')

    async def test_network_and_deadline_do_not_retry(self):
        result = await self.consume([frame(delta())], error=httpx.ReadError('PRIVATE ERROR'))
        self.assertEqual(result[-1]['outcome'], 'outcome_unknown')
        self.assertNotIn('PRIVATE ERROR', json.dumps(result))
        result = await self.consume([frame(delta())], delay=.05, timeout_seconds=.01)
        self.assertEqual(result[-1]['outcome'], 'outcome_unknown')

    async def test_refusal_and_tool_output_not_manuscript(self):
        result = await self.consume([frame({'type':'response.refusal.delta','delta':'refused'})])
        self.assertEqual(result[-1]['category'], 'refusal')
        result = await self.consume([frame({'type':'response.output_item.added','item':{'type':'function_call'}})])
        self.assertEqual(result[-1]['outcome'], 'outcome_unknown')


class FakePolicy:
    def __init__(self):
        self.connections = self
        self.state = None
        self.records = []
        self.dispatched = 0

    def status(self): return {'id':'connection', 'revision':1}
    def reserve(self, **fields):
        self.binding = fields
        self.state = 'reserved'
        return {'id':'call', 'state':self.state}
    def dispatch(self, call_id):
        if self.state != 'reserved': raise AuthFailure('already dispatched')
        self.dispatched += 1
        self.state = 'dispatched'
        return 'fixture-not-real'
    def finish(self, call_id, outcome, usage=None, **fields):
        self.records.append((outcome, usage, fields))
        self.state = outcome


class ModelCallTests(unittest.IsolatedAsyncioTestCase):
    def call(self, frames):
        self.policy = FakePolicy()
        self.source = Chunks(frames)
        transport = httpx.MockTransport(lambda _: httpx.Response(200, headers={'content-type':'text/event-stream'}, stream=self.source))
        return ModelCall(self.policy, SubscriptionTextAdapter(transport=transport), request(), estimated_input_tokens=128, request_key='fixture-call')

    async def test_terminal_is_durable_before_published(self):
        call = self.call([frame(delta()), frame(completed())])
        events = call.stream()
        self.assertEqual((await anext(events))['type'], 'delta')
        self.assertEqual((await anext(events))['type'], 'completed')
        self.assertEqual(self.policy.state, 'completed')
        await events.aclose()
        self.assertEqual(len(self.policy.records), 1)
        self.assertEqual(self.policy.binding['input_hash'], request().fingerprint)

    async def test_consumer_close_preserves_unknown_no_replay(self):
        call = self.call([frame(delta()), frame(completed())])
        async with aclosing(call.stream()) as events:
            await anext(events)
        self.assertEqual(self.policy.state, 'outcome_unknown')
        self.assertEqual(self.policy.dispatched, 1)
        self.assertTrue(self.source.closed)
        with self.assertRaises(AuthFailure):
            await anext(call.stream())

    async def test_cancel_task_settles_unknown(self):
        call = self.call([frame(delta())])
        self.source.delay = .1
        task = asyncio.create_task(anext(call.stream()))
        await asyncio.sleep(.01)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(self.policy.state, 'outcome_unknown')
        self.assertEqual(self.policy.dispatched, 1)

    async def test_duplicate_dispatch_does_not_close_another_call(self):
        call = self.call([frame(delta())])
        self.policy.state = 'dispatched'
        with self.assertRaises(AuthFailure):
            await anext(call.stream())
        self.assertEqual(self.policy.state, 'dispatched')
        self.assertEqual(self.policy.records, [])


if __name__ == '__main__':
    unittest.main()
