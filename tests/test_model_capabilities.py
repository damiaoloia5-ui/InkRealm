import asyncio
import json
import unittest
import httpx
from engine.model_capabilities import capabilities, adaptation, schema_subset, request_input_bound, check_context
from engine.api_text_adapter import ApiTextAdapter, ApiTextRequest
from engine.model_adapter import TextRequest
from engine.skill_outputs import OUTPUT_CONTRACTS
from engine.subscription import AuthFailure
from tests.test_api_providers import frame


class CapabilitiesTests(unittest.TestCase):
    schema = {'type':'object','properties':{'title':{'type':'string','minLength':1}},
              'required':['title'],'additionalProperties':False}

    def request(self, model):
        return TextRequest.create({'model':model,'store':False,'stream':True,
            'input':[{'role':'user','content':'合成测试资料'}],
            'instructions':'应用要求 JSON\n\n输出契约：\n'+json.dumps(self.schema)})

    def test_exact_identity_unknown_and_reasoning_never_guessed(self):
        self.assertTrue(adaptation('gemini','gemini-3.8-flash',self.schema)['native_schema'])
        self.assertEqual(adaptation('gemini','gemini-3.8-flash-unknown',self.schema)['parameters'],{})
        with self.assertRaises(AuthFailure): adaptation('gemini','gemini-3.8-flash',reasoning='minimal')
        self.assertEqual(adaptation('openai','gpt-5.1',reasoning='none')['parameters'],{'reasoning_effort':'none'})
        self.assertNotIn('reasoning_effort',adaptation('openai','gpt-5.1',self.schema)['parameters'])

    def test_common_subset_and_open_dictionary_fallback(self):
        converted = schema_subset(self.schema)
        self.assertEqual(converted['required'], ['title'])
        self.assertNotIn('minLength',converted['properties']['title'])
        self.assertIsNone(schema_subset({'type':'object','additionalProperties':{'type':'string'}}))
        successes = [name for name,model in OUTPUT_CONTRACTS.items() if schema_subset(model.model_json_schema())]
        self.assertIn('title-generate',successes)
        self.assertIn('synopsis-generate',successes)
        self.assertIn('story-planning',successes)

    def test_all_reviewed_protocols_send_native_schema_and_bind_fingerprint(self):
        for provider,model in [('openai','gpt-5.1'),('gemini','gemini-3.8-flash'),('anthropic','claude-sonnet-5-5')]:
            original=self.request(model)
            plain=ApiTextRequest.from_text(original,200,provider)
            structured=ApiTextRequest.from_text(original,200,provider,schema=self.schema)
            self.assertNotEqual(plain.fingerprint,structured.fingerprint)
            sent=[]
            def respond(req):
                sent.append(json.loads(req.content))
                if provider=='anthropic':
                    chunks=[{'type':'content_block_delta','delta':{'type':'text_delta','text':'{"title":"测试"}'}},
                            {'type':'message_delta','delta':{'stop_reason':'end_turn'}},{'type':'message_stop'}]
                else: chunks=[{'choices':[{'delta':{'content':'{"title":"测试"}'},'finish_reason':'stop'}]},'[DONE]']
                return httpx.Response(200,headers={'content-type':'text/event-stream'},content=b''.join(map(frame,chunks)))
            async def run():
                return [event async for event in ApiTextAdapter(provider,transport=httpx.MockTransport(respond)).stream(structured,'fixture-secret')]
            self.assertEqual(asyncio.run(run())[-1]['type'],'completed')
            self.assertEqual(len(sent),1)
            self.assertIn('output_config' if provider=='anthropic' else 'response_format',sent[0])
            extra=len(json.dumps(structured.body['_adaptation']['parameters'],ensure_ascii=False).encode())
            self.assertGreaterEqual(request_input_bound(original),len(original.encoded.encode())+extra)
            with self.assertRaises(AuthFailure):check_context(capabilities(provider,model),2000000,8192)

    def test_format_does_not_override_local_semantic_validation(self):
        from pydantic import ValidationError
        model=OUTPUT_CONTRACTS['title-generate']
        with self.assertRaises(ValidationError): model.model_validate({'candidates':[]})
