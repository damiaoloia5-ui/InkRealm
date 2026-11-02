"""Bounded Chat Completions / Claude Messages streams; no retry or tools."""
import asyncio
import json
import httpx

from engine.model_adapter import TextRequest, SubscriptionTextAdapter, sse_data, failure, interrupted, StreamProtocolError
from engine.provider_catalog import provider_spec, api_key
from engine.subscription import AuthFailure


def object_field(value):
    if not isinstance(value, dict):
        raise StreamProtocolError('object_field')
    return value


def stop_reason(value):
    if value is not None and (not isinstance(value, str) or not value):
        raise StreamProtocolError('stop_reason')
    return value


class ApiTextRequest(TextRequest):
    @classmethod
    def from_text(cls, request, output_limit, provider_id, *, schema=None, reasoning=None):
        body = TextRequest.create(request.body).body
        if type(output_limit) is not int or output_limit < 1:
            raise AuthFailure('输出字数上限无效。')
        # Include provider and output limit in the immutable request fingerprint.
        from engine.model_capabilities import adaptation, check_context
        profile = adaptation(provider_id, body['model'], schema, reasoning)
        limit = min(output_limit, 8192, profile['max_output_tokens'] or 8192)
        check_context(profile, len(request.encoded.encode('utf-8')), limit)
        return cls(json.dumps(dict(provider=provider_id, request=body, output_limit=limit, adaptation=profile),
                              ensure_ascii=False, sort_keys=True, separators=(',', ':')))

    @property
    def body(self):
        envelope = json.loads(self.encoded)
        return {**envelope['request'], '_provider': envelope['provider'], '_limit': envelope['output_limit'],
                '_adaptation': envelope.get('adaptation', {})}


class ApiTextAdapter(SubscriptionTextAdapter):
    def __init__(self, provider_id, **kwargs):
        super().__init__(**kwargs)
        self.provider_id = provider_id
        self.spec = provider_spec(provider_id)
        self.adapter_profile = provider_id + '-text-v1'

    async def stream(self, request, access_token):
        value = request.body
        if value['_provider'] != self.provider_id:
            raise AuthFailure('连接与文本请求不匹配。')
        original = TextRequest.create({k:v for k,v in value.items() if not k.startswith('_')}).body
        messages = [{'role': 'system' if item['role'] == 'developer' else item['role'], 'content':item['content']}
                    for item in original['input']]
        if original.get('instructions'):
            messages.insert(0, {'role':'system', 'content':original['instructions']})
        key = api_key(access_token)
        claude = self.spec['protocol'] == 'anthropic'
        body = {'model': original['model'], 'messages':messages, 'stream':True}
        headers = {'Authorization':'Bearer ' + key, 'Accept':'text/event-stream'}
        if claude:
            body['system'] = '\n\n'.join(item['content'] for item in messages if item['role']=='system')
            body['messages'] = [item for item in messages if item['role']!='system']
            body['max_tokens'] = value['_limit']
            headers = {'x-api-key':key, 'anthropic-version':'2023-06-01', 'Accept':'text/event-stream'}
        else:
            body['max_completion_tokens' if self.provider_id=='openai' else 'max_tokens'] = value['_limit']
            body['stream_options'] = {'include_usage':True}
        body.update(value.get('_adaptation', {}).get('parameters', {}))
        endpoint = self.spec['base'] + ('/messages' if claude else '/chat/completions')
        usage, finish, size, saw_text = {}, None, 0, False
        try:
            async with asyncio.timeout(self.timeout_seconds), httpx.AsyncClient(
                    timeout=30, follow_redirects=False, transport=self.transport) as client:
                async with client.stream('POST', endpoint, json=body, headers=headers) as response:
                    if response.status_code != 200:
                        result = failure(None, response.status_code, 'api_error')
                        result['message'] = '服务商未接受请求，请检查账户额度、密钥和所选模型。不会自动重试或改用其他账户。'
                        yield result
                        return
                    if response.headers.get('content-type','').split(';')[0].strip().lower()!='text/event-stream':
                        raise StreamProtocolError('content_type')
                    async for raw in sse_data(response):
                        previous_finish = finish
                        done = raw=='[DONE]'
                        data = {} if done else json.loads(raw)
                        if not isinstance(data, dict) or data.get('error'):
                            raise StreamProtocolError('provider_error')
                        text = ''
                        if claude:
                            kind = data.get('type')
                            if kind=='message_start':
                                message = object_field(data.get('message',{}))
                                usage.update(object_field(message.get('usage',{})))
                            elif kind=='content_block_start':
                                if object_field(data.get('content_block',{})).get('type') not in ('text','thinking','redacted_thinking'):
                                    raise StreamProtocolError('unsupported_block')
                            elif kind=='content_block_delta':
                                delta = object_field(data.get('delta',{}))
                                if delta.get('type')=='text_delta': text = delta['text']
                            elif kind=='message_delta':
                                finish = stop_reason(object_field(data.get('delta',{})).get('stop_reason')) or finish
                                usage.update(object_field(data.get('usage',{})))
                            elif kind=='message_stop': done=True
                        elif not done:
                            if data.get('usage') is not None:
                                object_field(data['usage'])
                                usage = {dst:data['usage'][src] for src,dst in (
                                    ('prompt_tokens','input_tokens'),('completion_tokens','output_tokens'),('total_tokens','total_tokens'))
                                    if src in data['usage']}
                            choices = data.get('choices',[])
                            if not isinstance(choices,list) or len(choices)>1:
                                raise StreamProtocolError('choices')
                            if choices:
                                choice = object_field(choices[0])
                                if type(choice.get('index',0)) is not int or choice.get('index',0)!=0:
                                    raise StreamProtocolError('choice_index')
                                delta = object_field(choice.get('delta',{}))
                                if delta.get('tool_calls') or delta.get('function_call') or delta.get('refusal'):
                                    raise StreamProtocolError('unsupported_output')
                                text = delta.get('content')
                                if text is None: text = ''
                                finish = stop_reason(choice.get('finish_reason')) or finish
                        if previous_finish and finish != previous_finish:
                            raise StreamProtocolError('conflicting_finish')
                        if not isinstance(text,str): raise StreamProtocolError('text')
                        size += len(text)
                        if size > self.max_output_chars: raise StreamProtocolError('output_limit')
                        if text:
                            if previous_finish: raise StreamProtocolError('text_after_finish')
                            saw_text = True
                            yield {'type':'delta','text':text}
                        if done:
                            if not finish or not saw_text: raise StreamProtocolError('missing_finish')
                            complete = finish in ('stop','end_turn')
                            valid_usage = {k:v for k,v in usage.items() if k in ('input_tokens','output_tokens','total_tokens') and type(v) is int and v>=0} or None
                            yield {'type':'completed' if complete else 'incomplete',
                                   'outcome':'completed' if complete else 'incomplete', 'pause':False,
                                   'usage':valid_usage,'allocation':'unknown',
                                   'message':'生成完成。' if complete else '服务商未完成全文，请检查已生成的内容。'}
                            return
            yield interrupted('early_eof')
        except (httpx.HTTPError, TimeoutError, ValueError, UnicodeError, TypeError, KeyError, RecursionError):
            yield interrupted('transport_or_protocol')
