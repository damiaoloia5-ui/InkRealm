"""Text-only ChatGPT subscription adapter. No retries, tools, or billing fallback."""
import asyncio
from contextlib import aclosing
from dataclasses import dataclass
import hashlib
import json
import re

import httpx

from engine.subscription import AuthFailure, RESOURCE


def machine_string(value):
    return value if isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_.:/-]{1,256}', value) else None


def usage_fields(value):
    if not isinstance(value, dict):
        return None
    return {key: value[key] for key in ('input_tokens', 'output_tokens', 'total_tokens')
            if type(value.get(key)) is int and value[key] >= 0} or None


@dataclass(frozen=True)
class TextRequest:
    """Canonical immutable body; unsupported parameters are rejected before reservation."""
    encoded: str

    @classmethod
    def create(cls, body):
        if not isinstance(body, dict) or set(body) - {'model', 'input', 'instructions', 'store', 'stream'}:
            raise AuthFailure('订阅文本请求包含未支持字段；未派发。')
        if not machine_string(body.get('model')) or body.get('store') is not False or body.get('stream') is not True:
            raise AuthFailure('订阅请求必须指定模型、store=false 和 stream=true。')
        inputs = body.get('input')
        if not isinstance(inputs, list) or not 1 <= len(inputs) <= 256:
            raise AuthFailure('文本上下文必须为非空消息数组。')
        for item in inputs:
            if (not isinstance(item, dict) or set(item) != {'role', 'content'} or
                    item['role'] not in ('user', 'developer', 'assistant') or
                    not isinstance(item['content'], str) or not item['content'].strip()):
                raise AuthFailure('当前适配器只接受 user/developer/assistant 文本消息。')
        if 'instructions' in body and (not isinstance(body['instructions'], str) or not body['instructions'].strip()):
            raise AuthFailure('模型指令必须为非空文本。')
        encoded = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
        if len(encoded.encode('utf-8')) > 2_000_000:
            raise AuthFailure('上下文超过当前适配器输入上限；请重新打包，未截断内容。')
        return cls(encoded)

    @property
    def body(self):
        return json.loads(self.encoded)

    @property
    def fingerprint(self):
        return hashlib.sha256(self.encoded.encode('utf-8')).hexdigest()


class StreamProtocolError(ValueError):
    pass


async def sse_data(response, *, max_event_bytes=1_000_000, max_total_bytes=8_000_000):
    """Bound bytes before decoding, including a server that never sends a newline."""
    buffer, lines = bytearray(), []
    event_size = total = 0
    async for chunk in response.aiter_bytes():
        total += len(chunk)
        if total > max_total_bytes:
            raise StreamProtocolError('stream_limit')
        buffer.extend(chunk)
        while b'\n' in buffer:
            raw, _, tail = buffer.partition(b'\n')
            buffer = bytearray(tail)
            event_size += len(raw) + 1
            if event_size > max_event_bytes:
                raise StreamProtocolError('event_limit')
            line = raw.rstrip(b'\r').decode('utf-8', errors='strict')
            if not line:
                if lines:
                    yield '\n'.join(lines)
                lines, event_size = [], 0
            elif line.startswith('data:'):
                lines.append(line[5:].removeprefix(' '))
        if event_size + len(buffer) > max_event_bytes:
            raise StreamProtocolError('event_limit')
    # An unframed final event is not proof of completion.
    if buffer or lines:
        raise StreamProtocolError('truncated_event')


ERRORS = {
    'subscription_sharing_user_not_eligible': ('not_eligible', True, '此账户或工作区当前不具备套餐推理资格。'),
    'subscription_sharing_usage_limit_exceeded': ('usage_limit', True, '套餐连接达到用量限制，请检查官方用量。'),
    'subscription_sharing_usage_unavailable': ('temporarily_unavailable', True, '暂时无法检查用量，请稍后人工重试。'),
    'subscription_sharing_user_unavailable': ('temporarily_unavailable', True, '账户或工作区暂不可用，请稍后人工重试。'),
    'subscription_sharing_invalid_user': ('authorization', True, '订阅身份校验失败，请检查所选账户。'),
    'chatpass_v2_scope_not_authorized': ('authorization', True, '连接没有此操作所需的权限。'),
    'chatpass_v2_invalid_authorization_context': ('authorization', True, '连接授权上下文无效。'),
    'subscription_sharing_route_not_supported': ('unsupported_request', True, '服务不支持当前订阅请求路由。'),
    'subscription_sharing_unsupported_capability': ('unsupported_request', False, '当前请求包含服务不支持的能力。'),
}


def failure(error=None, status=None, shape=None):
    error = error if isinstance(error, dict) else {}
    code, param = machine_string(error.get('code')), machine_string(error.get('param'))
    category, pause, message = ERRORS.get(code, ('provider_error', status in (401, 403, 429, 503), '服务返回失败，未自动重试。'))
    if code not in ERRORS and status in (401, 403, 429, 503):
        category = {401: 'authorization', 403: 'permission', 429: 'usage_limit', 503: 'temporarily_unavailable'}[status]
    return {'type': 'failed', 'outcome': 'failed', 'category': category, 'pause': pause,
            'message': message, 'error_code': code, 'error_param': param, 'http_status': status,
            'body_shape': shape, 'usage': None, 'allocation': 'unknown'}


def interrupted(category):
    return {'type': 'incomplete', 'outcome': 'outcome_unknown', 'category': category, 'pause': False,
            'message': '未收到完整成功终态；保留已得内容，用量未知，不自动重发。',
            'usage': None, 'allocation': 'unknown'}


class SubscriptionTextAdapter:
    endpoint = RESOURCE + '/responses'
    adapter_profile = 'chatgpt-subscription-text-v1'
    request_type = TextRequest
    failure = staticmethod(failure)
    def __init__(self, *, transport=None, timeout_seconds=120, max_output_chars=30000):
        if not 0 < timeout_seconds <= 600 or not 1 <= max_output_chars <= 200000:
            raise ValueError('Invalid local stream limits')
        self.transport = transport
        self.timeout_seconds = timeout_seconds
        self.max_output_chars = max_output_chars

    async def stream(self, request, access_token):
        # Revalidate even when a caller constructed the dataclass directly.
        request = self.request_type.create(request.body)
        request_id = None
        size = 0
        fragments = []
        try:
            async with asyncio.timeout(self.timeout_seconds), httpx.AsyncClient(
                    timeout=30, follow_redirects=False, transport=self.transport) as client:
                async with client.stream('POST', self.endpoint, json=request.body,
                        headers={'Authorization': 'Bearer ' + access_token, 'Accept': 'text/event-stream'}) as response:
                    request_id = machine_string(response.headers.get('x-request-id'))
                    if response.status_code != 200:
                        raw = bytearray()
                        async for chunk in response.aiter_bytes():
                            raw.extend(chunk)
                            if len(raw) > 65536:
                                raw = None
                                break
                        try:
                            data = json.loads(raw) if raw is not None else None
                        except (ValueError, UnicodeError):
                            data = None
                        shape = ('oversize' if raw is None else 'error_object' if isinstance(data, dict) and isinstance(data.get('error'), dict)
                                 else 'detail' if isinstance(data, dict) and 'detail' in data else 'other')
                        yield {**self.failure(data.get('error') if isinstance(data, dict) else None, response.status_code, shape),
                               'http_request_id': request_id}
                        return
                    if response.headers.get('content-type', '').split(';')[0].strip().lower() != 'text/event-stream':
                        raise StreamProtocolError('content_type')
                    async for raw in sse_data(response):
                        if raw == '[DONE]':
                            break
                        data = json.loads(raw)
                        if not isinstance(data, dict) or not isinstance(data.get('type'), str):
                            raise StreamProtocolError('event_shape')
                        kind = data['type']
                        if kind == 'response.output_text.delta':
                            delta = data.get('delta')
                            if not isinstance(delta, str):
                                raise StreamProtocolError('delta_shape')
                            remaining = self.max_output_chars - size
                            if delta[:remaining]:
                                fragments.append(delta[:remaining])
                                yield {'type': 'delta', 'text': delta[:remaining]}
                            size += len(delta)
                            if size > self.max_output_chars:
                                yield {**interrupted('local_output_limit'), 'http_request_id': request_id}
                                return
                        elif kind.startswith('response.refusal.'):
                            yield {**self.failure({'code': 'refusal'}), 'category': 'refusal', 'http_request_id': request_id}
                            return
                        elif kind == 'response.output_item.added':
                            item = data.get('item')
                            if not isinstance(item, dict) or item.get('type') not in ('message', 'reasoning'):
                                raise StreamProtocolError('unsupported_output')
                        elif kind in ('response.completed', 'response.failed', 'response.incomplete'):
                            result = data.get('response')
                            if not isinstance(result, dict) or result.get('status') != kind.split('.')[1]:
                                raise StreamProtocolError('terminal_shape')
                            details = {'usage': usage_fields(result.get('usage')), 'request_id': machine_string(result.get('id')),
                                       'http_request_id': request_id, 'allocation': 'unknown'}
                            if kind == 'response.completed':
                                # This adapter requests text only; never silently treat tools/refusals as a manuscript.
                                final_text = []
                                if not details['request_id'] or not isinstance(result.get('output'), list):
                                    raise StreamProtocolError('terminal_output')
                                for item in result['output']:
                                    if not isinstance(item, dict) or item.get('type') not in ('message', 'reasoning'):
                                        raise StreamProtocolError('unsupported_output')
                                    if any(part.get('type') == 'refusal' for part in item.get('content', []) if isinstance(part, dict)):
                                        yield {**self.failure({'code': 'refusal'}), **details, 'category': 'refusal'}
                                        return
                                    if item['type'] == 'message':
                                        for part in item.get('content', []):
                                            if not isinstance(part, dict) or part.get('type') != 'output_text' or not isinstance(part.get('text'), str):
                                                raise StreamProtocolError('terminal_content')
                                            final_text.append(part['text'])
                                if not final_text or ''.join(final_text) != ''.join(fragments):
                                    raise StreamProtocolError('text_mismatch')
                                yield {'type': 'completed', 'outcome': 'completed', 'pause': False, **details}
                            elif kind == 'response.failed':
                                yield {**self.failure(result.get('error')), **details}
                            else:
                                yield {'type': 'incomplete', 'outcome': 'incomplete', 'pause': False, **details,
                                       'category': 'provider_incomplete', 'message': '服务确认生成未完成，候选不可作为完整结果接受。'}
                            return
                        elif kind == 'error':
                            yield {**self.failure(data.get('error') or data), 'http_request_id': request_id}
                            return
            yield {**interrupted('early_eof'), 'http_request_id': request_id}
        except (httpx.HTTPError, TimeoutError, ValueError, UnicodeError, TypeError, RecursionError):
            yield {**interrupted('transport_or_protocol'), 'http_request_id': request_id}


class ModelCall:
    """One reservation, one dispatch; persist a terminal before publishing it to the UI."""
    def __init__(self, policy, adapter, request, *, estimated_input_tokens, request_key, output_limit=8192, expected_connection=None,
                 output_schema=None):
        self.policy, self.adapter = policy, adapter
        self.request = TextRequest.create(request.body)
        current = policy.connections.status()
        if expected_connection is not None and (current.get('id'),current.get('revision')) != expected_connection:
            raise AuthFailure('准备后账户或连接版本已变化，未预留或派发。')
        if current.get('billing_route')=='deepseek_api':
            from engine.deepseek_adapter import DeepSeekTextAdapter, DeepSeekRequest
            if not isinstance(adapter,SubscriptionTextAdapter):raise AuthFailure('API 连接缺少匹配的文本适配器。')
            if type(estimated_input_tokens) is not int or estimated_input_tokens<len(self.request.encoded.encode('utf-8')):
                raise AuthFailure('API 输入估算未覆盖完整请求，未预留或派发。')
            self.adapter=DeepSeekTextAdapter(transport=adapter.transport,timeout_seconds=adapter.timeout_seconds,max_output_chars=adapter.max_output_chars)
            self.request=DeepSeekRequest.from_text(self.request,output_limit)
        elif current.get('auth_mode')=='api_key':
            from engine.api_text_adapter import ApiTextAdapter, ApiTextRequest
            if not isinstance(adapter, SubscriptionTextAdapter):raise AuthFailure('连接缺少匹配的文本适配器。')
            if type(estimated_input_tokens) is not int or estimated_input_tokens<len(self.request.encoded.encode('utf-8')):
                raise AuthFailure('输入估算未覆盖完整请求，未发送。')
            self.adapter=ApiTextAdapter(current['provider_id'],transport=adapter.transport,timeout_seconds=adapter.timeout_seconds,max_output_chars=adapter.max_output_chars)
            self.request=ApiTextRequest.from_text(self.request,output_limit,current['provider_id'],schema=output_schema)
            # Native schema parameters are prompt input too. Reserve their full
            # UTF-8 upper bound instead of spending outside the approved budget.
            parameters = self.request.body['_adaptation'].get('parameters', {})
            if parameters:
                from engine.model_capabilities import check_context
                bound = len(request.encoded.encode('utf-8')) + len(json.dumps(parameters, ensure_ascii=False).encode('utf-8'))
                if estimated_input_tokens < bound:
                    raise AuthFailure('预览额度未包含输出格式要求，请重新准备任务。未发送。')
                check_context(self.request.body['_adaptation'], bound, output_limit)
        elif getattr(adapter,'adapter_profile','chatgpt-subscription-text-v1')!='chatgpt-subscription-text-v1':
            raise AuthFailure('连接与请求适配器不匹配，未派发。')
        self.adapter_profile=getattr(self.adapter,'adapter_profile','chatgpt-subscription-text-v1')
        self.reservation = policy.reserve(connection_id=current.get('id'), revision=current.get('revision'),
            model=self.request.body['model'], input_hash=self.request.fingerprint,
            estimated_input_tokens=estimated_input_tokens, request_key=request_key)
        self.started = False
        self.coalesce_deltas = False

    async def stream(self):
        if self.started:
            raise AuthFailure('同一模型调用不能重复消费。')
        self.started = True
        # A failed dispatch leaves its reservation for explicit recovery; it must not
        # close another consumer's request when an idempotency key was reused.
        access = self.policy.dispatch(self.reservation['id'])
        settled = False
        try:
            from engine.stream_buffer import coalesce
            source = self.adapter.stream(self.request, access)
            async with aclosing(coalesce(source) if self.coalesce_deltas else source) as events:
                async for item in events:
                    if item['type'] != 'delta':
                        self.policy.finish(self.reservation['id'], item['outcome'], item.get('usage'),
                                           pause=item.get('pause', False), diagnostics=item)
                        settled = True
                    yield item
                    if settled:
                        return
        finally:
            if not settled:
                # Cancellation, close, unexpected exceptions: no success and no replay.
                self.policy.finish(self.reservation['id'], 'outcome_unknown',
                                   diagnostics={'category': 'consumer_interrupted'})
