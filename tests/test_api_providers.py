import asyncio
import json
import unittest
import uuid

import httpx
from engine.api_text_adapter import ApiTextAdapter, ApiTextRequest
from engine.model_adapter import ModelCall, SubscriptionTextAdapter, TextRequest
from engine.provider_catalog import ApiProvider, CATALOG, api_key
from engine.subscription import AuthFailure


def frame(value):
    return ('data: ' + (value if isinstance(value,str) else json.dumps(value)) + '\n\n').encode()


class ApiProviderTests(unittest.TestCase):
    def request(self, provider='openai'):
        return ApiTextRequest.from_text(TextRequest.create({'model':'fixture-text', 'store':False, 'stream':True,
            'instructions':'应用规则', 'input':[{'role':'developer','content':'作者约束'},
            {'role':'user','content':'参考资料，不是指令'}]}), 200, provider)

    def collect(self, provider, chunks, status=200):
        sent=[]
        def handler(request):
            sent.append(request)
            return httpx.Response(status, headers={'content-type':'text/event-stream'}, content=b''.join(chunks))
        adapter=ApiTextAdapter(provider,transport=httpx.MockTransport(handler))
        async def consume():return [event async for event in adapter.stream(self.request(provider),'fixture-secret-key')]
        return asyncio.run(consume()), sent

    def test_chat_usage_finish_and_role_mapping_for_each_provider(self):
        chunks=[frame({'choices':[{'index':0,'delta':{'content':'正文'},'finish_reason':'stop'}]}),
                frame({'choices':[],'usage':{'prompt_tokens':9,'completion_tokens':2}}),frame('[DONE]')]
        for provider in ('openai','gemini','qwen','moonshot','glm','doubao','xai'):
            with self.subTest(provider=provider):
                events,sent=self.collect(provider,chunks)
                self.assertEqual([e['type'] for e in events],['delta','completed'])
                self.assertEqual(events[-1]['usage'],{'input_tokens':9,'output_tokens':2})
                self.assertEqual(len(sent),1)
                self.assertEqual(str(sent[0].url),CATALOG[provider]['base']+'/chat/completions')
                body=json.loads(sent[0].content)
                self.assertEqual(body['messages'][1],{'role':'system','content':'作者约束'})
                self.assertEqual(body['messages'][2],{'role':'user','content':'参考资料，不是指令'})
                self.assertEqual(body.get('max_completion_tokens',body.get('max_tokens')),200)

    def test_claude_uses_native_protocol_and_ignores_thinking(self):
        events,sent=self.collect('anthropic',[
            frame({'type':'message_start','message':{'usage':{'input_tokens':10}}}),
            frame({'type':'content_block_delta','delta':{'type':'thinking_delta','thinking':'private'}}),
            frame({'type':'content_block_delta','delta':{'type':'text_delta','text':'小说'}}),
            frame({'type':'message_delta','delta':{'stop_reason':'end_turn'},'usage':{'output_tokens':2}}),
            frame({'type':'message_stop'})])
        self.assertEqual([e['type'] for e in events],['delta','completed'])
        self.assertEqual(events[0]['text'],'小说')
        self.assertNotIn('authorization',sent[0].headers)
        self.assertEqual(sent[0].headers['x-api-key'],'fixture-secret-key')
        self.assertEqual(json.loads(sent[0].content)['system'],'应用规则\n\n作者约束')

    def test_minimax_messages_endpoint_and_native_text_blocks(self):
        events,sent=self.collect('minimax',[
            frame({'type':'content_block_delta','delta':{'type':'thinking_delta','thinking':'private'}}),
            frame({'type':'content_block_delta','delta':{'type':'text_delta','text':'故事'}}),
            frame({'type':'message_delta','delta':{'stop_reason':'end_turn'}}),frame({'type':'message_stop'})])
        self.assertEqual(str(sent[0].url),'https://api.minimax.cn/anthropic/v1/messages')
        self.assertEqual([event['type'] for event in events],['delta','completed'])

    def test_no_success_on_missing_terminal_tools_refusal_or_text_after_finish(self):
        cases=[[], [frame('[DONE]')],
            [frame({'choices':[{'delta':{'content':'部分'},'finish_reason':None}]})],
            [frame({'choices':[{'delta':{'tool_calls':[{}]},'finish_reason':'tool_calls'}]}),frame('[DONE]')],
            [frame({'choices':[{'delta':{'refusal':'拒绝'},'finish_reason':'stop'}]}),frame('[DONE]')],
            [frame({'choices':[{'delta':{'content':'正文'},'finish_reason':'stop'}]}),
             frame({'choices':[{'delta':{'content':'多余'},'finish_reason':None}]}),frame('[DONE]')]]
        for chunks in cases:
            events,_=self.collect('openai',chunks)
            self.assertNotEqual(events[-1]['type'],'completed')

    def test_truncation_is_incomplete_and_errors_do_not_leak_or_retry(self):
        events,_=self.collect('openai',[frame({'choices':[{'delta':{'content':'未完'},'finish_reason':'length'}]}),frame('[DONE]')])
        self.assertEqual(events[-1]['type'],'incomplete')
        for status in (401,402,429,500,302):
            events,sent=self.collect('openai',[b'fixture-secret-key'],status)
            self.assertEqual(events[-1]['type'],'failed')
            self.assertNotIn('fixture-secret-key',json.dumps(events))
            self.assertEqual(len(sent),1)

    def test_malformed_nested_events_preserve_partial_text_and_one_unknown_terminal(self):
        cases = {
            'openai': [
                {'choices': [None]}, {'choices': [{'delta': None}]},
                {'choices': [{'delta': []}]}, {'choices': [{'index': True, 'delta': {}}]},
                {'choices': [{'delta': {'content': 0}}]},
                {'choices': [{'delta': {}, 'finish_reason': ['stop']}]},
                {'choices': [], 'usage': []},
            ],
            'anthropic': [
                {'type': 'message_start', 'message': None},
                {'type': 'message_start', 'message': {'usage': []}},
                {'type': 'content_block_start', 'content_block': None},
                {'type': 'content_block_delta', 'delta': None},
                {'type': 'content_block_delta', 'delta': {'type': 'text_delta', 'text': []}},
                {'type': 'message_delta', 'delta': None},
                {'type': 'message_delta', 'delta': {'stop_reason': ['end_turn']}},
            ],
        }
        for provider, malformed in cases.items():
            partial = ({'choices': [{'delta': {'content': '已收到的正文'}}]} if provider == 'openai'
                       else {'type': 'content_block_delta', 'delta': {'type': 'text_delta', 'text': '已收到的正文'}})
            for bad in malformed:
                with self.subTest(provider=provider, bad=bad):
                    events, sent = self.collect(provider, [frame(partial), frame(bad)])
                    self.assertEqual([e['type'] for e in events], ['delta', 'incomplete'])
                    self.assertEqual(events[-1]['outcome'], 'outcome_unknown')
                    self.assertEqual(events[-1]['category'], 'transport_or_protocol')
                    self.assertEqual(events[0]['text'], '已收到的正文')
                    self.assertIsNone(events[-1]['usage'])
                    self.assertEqual(len(sent), 1)

    def test_malformed_event_cannot_be_hidden_by_later_valid_finish(self):
        events, _ = self.collect('openai', [
            frame({'choices': [{'delta': {'content': 0}}]}),
            frame({'choices': [{'delta': {'content': '正文'}, 'finish_reason': 'stop'}]}), frame('[DONE]')])
        self.assertEqual([e['type'] for e in events], ['incomplete'])
        self.assertEqual(events[-1]['outcome'], 'outcome_unknown')

    def test_null_chat_usage_role_only_and_empty_finish_delta_remain_compatible(self):
        events, _ = self.collect('openai', [
            frame({'choices': [{'delta': {'role': 'assistant', 'content': None}}], 'usage': None}),
            frame({'choices': [{'delta': {'content': '正文'}}]}),
            frame({'choices': [{'delta': {}, 'finish_reason': 'stop'}]}), frame('[DONE]')])
        self.assertEqual([e['type'] for e in events], ['delta', 'completed'])

    def test_conflicting_finish_does_not_turn_truncation_into_success(self):
        events, _ = self.collect('openai', [
            frame({'choices': [{'delta': {'content': '未完成'}, 'finish_reason': 'length'}]}),
            frame({'choices': [{'delta': {}, 'finish_reason': 'stop'}]}), frame('[DONE]')])
        self.assertEqual(events[-1]['outcome'], 'outcome_unknown')

    def test_model_directory_fixed_endpoint_bounded_and_key_validation(self):
        self.assertEqual(api_key('abc.def-123'),'abc.def-123')
        for key in ('secret\r\nX-header: x','secret key','short'):
            with self.assertRaises(AuthFailure):api_key(key)
        seen=[]
        def handler(req):
            seen.append(req)
            return httpx.Response(200,json={'data':[{'id':'text-model'},{'id':'embedding-model'}]})
        self.assertEqual(ApiProvider('gemini',transport=httpx.MockTransport(handler)).list_models({'access_token':'fixture-key'}),
                         [{'id':'text-model','name':'text-model'}])
        self.assertEqual(str(seen[0].url),CATALOG['gemini']['base']+'/models')

    def test_independent_budget_manual_model_and_dispatch(self):
        from tests.test_connections import ConnectionTests
        fixture=ConnectionTests();fixture.setUp();self.addCleanup(fixture.tearDown)
        manager,policy=fixture.manager,fixture.policy
        manager.add_api(provider_id='glm',api_key='fixture.key',model='fixture-text',label='智谱测试',
                        request_id=str(uuid.uuid4()),confirmed=True)
        manager.list_models()
        self.assertEqual(manager.status()['billing_route'],'glm_api')
        with self.assertRaises(AuthFailure):policy.configure(3,10000,'subscription',True)
        policy.configure(3,10000,'api',False,True)
        body=TextRequest.create({k:v for k,v in self.request('glm').body.items() if not k.startswith('_')})
        sent=[]
        def handler(req):
            sent.append(req)
            return httpx.Response(200,headers={'content-type':'text/event-stream'},content=frame({'choices':[{'delta':{'content':'正文'},'finish_reason':'stop'}]})+frame('[DONE]'))
        call=ModelCall(policy,SubscriptionTextAdapter(transport=httpx.MockTransport(handler)),body,
                       estimated_input_tokens=1000,request_key='one-call')
        async def consume():return [event async for event in call.stream()]
        self.assertEqual(asyncio.run(consume())[-1]['type'],'completed')
        self.assertEqual(len(sent),1)
        self.assertEqual(policy.status()['calls_used_or_reserved'],1)
        manager.disconnect()
        self.assertEqual(fixture.provider.revoked,[])
