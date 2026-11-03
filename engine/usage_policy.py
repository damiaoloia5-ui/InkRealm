"""Local dispatch accounting; never a claim about a provider's remaining allowance."""
import hashlib
import json
import re
import time
import uuid

from engine.subscription import AuthFailure
from engine.provider_catalog import is_api_profile
from engine.usage_ledger import calls


class UsagePolicy:
    def __init__(self, connections):
        self.connections = connections
        self.vault = connections.vault

    def configure(self, max_calls, max_input_tokens, mode, acknowledge_credits, acknowledge_api=False):
        if type(max_calls) is not int or not 1 <= max_calls <= 1000:
            raise AuthFailure('调用预算需要 1–1000 次。')
        if type(max_input_tokens) is not int or not 1 <= max_input_tokens <= 10_000_000:
            raise AuthFailure('输入预算需要 1–10000000 个估算 token。')
        if mode not in ('subscription', 'strict_plan_only', 'api'):
            raise AuthFailure('不支持的用量策略。')
        if mode == 'subscription' and acknowledge_credits is not True:
            raise AuthFailure('请明确确认套餐请求可能使用 credits。')
        with self.vault.transaction() as (state, save):
            profile = self.connections._profile(state)
            is_api=is_api_profile(profile)
            if is_api!=(mode=='api'):raise AuthFailure('用量策略与当前连接的计费方式不一致。')
            if is_api and acknowledge_api is not True:raise AuthFailure('请明确确认 API 请求会使用独立付费额度。')
            if self.connections._busy(state, profile['id']):
                raise AuthFailure('连接仍有未结束请求，不能重置预算。')
            key = str(uuid.uuid4())
            state['budgets'][key] = {'id': key, 'connection_id': profile['id'], 'mode': mode,
                'max_calls': max_calls, 'max_input_tokens': max_input_tokens, 'created_at': time.time(),
                'acknowledge_credits': acknowledge_credits is True, 'acknowledge_api':acknowledge_api is True, 'paused': False}
            profile['budget_id'] = key
            save(state)
        return self.status()

    def _count(self, state, budget):
        rows = [c for c in calls(state, budget_id=budget['id']) if c['state'] != 'cancelled_before_dispatch']
        return len(rows), sum(max(c['estimated_input_tokens'], (c.get('usage') or {}).get('input_tokens', 0)) for c in rows)

    def status(self):
        state = self.vault.read()
        profile = state['profiles'].get(state['active'])
        budget = state['budgets'].get(profile.get('budget_id')) if profile else None
        if not budget:
            return {'configured': False, 'remaining_plan': 'unknown', 'strict_plan_supported': False, 'pending': []}
        count, tokens = self._count(state, budget)
        return {'configured': True, **budget, 'calls_used_or_reserved': count, 'input_tokens_used_or_reserved': tokens,
            'remaining_plan': 'unknown', 'strict_plan_supported': False,
            'pending': [{k: c[k] for k in ('id', 'state', 'model', 'created_at')} for status in ('reserved','dispatched','outcome_unknown')
                         for c in calls(state, connection_id=profile['id'], state=status)]}

    def reserve(self, *, connection_id, revision, model, input_hash, estimated_input_tokens, request_key, purpose='text'):
        if purpose not in ('text', 'image'): raise AuthFailure('不支持此调用类型。')
        if not isinstance(input_hash, str) or not re.fullmatch('[a-f0-9]{64}', input_hash):
            raise AuthFailure('输入版本摘要无效。')
        if type(estimated_input_tokens) is not int or not 1 <= estimated_input_tokens <= 10_000_000:
            raise AuthFailure('输入估算无效。')
        if not isinstance(request_key, str) or not 1 <= len(request_key) <= 128:
            raise AuthFailure('请求标识无效。')
        binding = hashlib.sha256(json.dumps([connection_id, revision, model, input_hash, estimated_input_tokens] + (['image'] if purpose == 'image' else []),
                                           ensure_ascii=False).encode()).hexdigest()
        with self.vault.transaction() as (state, save):
            profile = self.connections._profile(state, connection_id)
            if state['active'] != connection_id or profile['revision'] != revision:
                raise AuthFailure('所选账户或连接版本已变化。')
            budget = state['budgets'].get(profile.get('budget_id'))
            if not budget:
                raise AuthFailure('请先配置本连接的本地调用预算。')
            for call in calls(state, connection_id=connection_id, request_key=request_key):
                if call['connection_id'] == connection_id and call['request_key'] == request_key:
                    if call['binding'] != binding:
                        raise AuthFailure('重复请求标识的输入不同。')
                    return {k: call[k] for k in ('id', 'state')}
            if budget['mode'] == 'strict_plan_only':
                raise AuthFailure('尚无可验证的 credits 禁用保障，严格仅套餐模式暂停派发。')
            is_api=is_api_profile(profile)
            if budget['paused'] or not budget.get('acknowledge_api' if is_api else 'acknowledge_credits'):
                raise AuthFailure('此连接预算已暂停。')
            credential = profile.get('credential')
            if (profile['state'] != 'authorized' or not credential or
                    (not is_api and 'chatgpt.tokens.use.direct' not in credential['scopes'])):
                raise AuthFailure('此连接未获得可用的推理授权。')
            if is_api and budget['mode']!='api':raise AuthFailure('当前连接缺少 API 计费确认。')
            if not is_api and credential['expires_at'] <= time.time() + 45:
                raise AuthFailure('请先查询模型以更新临近过期的连接。')
            from engine.image_provider import image_model_allowed
            if not (image_model_allowed(profile, model) if purpose == 'image' else model in [m['id'] for m in profile['models']]):
                raise AuthFailure('请选择当前账户查询到的模型。')
            if self.connections._busy(state, connection_id):
                raise AuthFailure('该连接已有请求或结果未知记录，请先处理。')
            count, tokens = self._count(state, budget)
            if count >= budget['max_calls'] or tokens + estimated_input_tokens > budget['max_input_tokens']:
                raise AuthFailure('本地调用预算已达到上限。')
            key = str(uuid.uuid4())
            state['calls'][key] = {'id': key, 'connection_id': connection_id, 'connection_revision': revision,
                'budget_id': budget['id'], 'model': model, 'input_hash': input_hash, 'binding': binding,
                'estimated_input_tokens': estimated_input_tokens, 'request_key': request_key,
                'purpose': purpose,
                'billing_route':profile.get('billing_route','chatgpt_plan'),
                'state': 'reserved', 'created_at': time.time(), 'usage': None, 'allocation': 'unknown', 'cost': None}
            save(state)
            return {'id': key, 'state': 'reserved'}

    def dispatch(self, call_id):
        with self.vault.transaction() as (state, save):
            call = state['calls'].get(call_id)
            if not call or call['state'] != 'reserved':
                raise AuthFailure('请求不是可派发预留，不能重复发送。')
            profile = self.connections._profile(state, call['connection_id'])
            budget = state['budgets'][call['budget_id']]
            credential = profile.get('credential')
            is_api=is_api_profile(profile)
            from engine.image_provider import image_model_allowed
            if (state['active'] != profile['id'] or profile['revision'] != call['connection_revision'] or
                    profile['state'] != 'authorized' or not credential or
                    (not is_api and (credential['expires_at']<=time.time() or 'chatgpt.tokens.use.direct' not in credential['scopes'])) or
                    budget['paused'] or budget['mode']!=('api' if is_api else 'subscription') or
                    not budget.get('acknowledge_api' if is_api else 'acknowledge_credits') or
                    call.get('billing_route','chatgpt_plan')!=profile.get('billing_route','chatgpt_plan') or
                    not (image_model_allowed(profile, call['model']) if call.get('purpose') == 'image' else call['model'] in [model['id'] for model in profile['models']])):
                raise AuthFailure('连接或预算已变化，预留不可派发。')
            call['state'] = 'dispatched'
            save(state)  # Persist first. If the process exits next, never replay this request automatically.
            return credential['access_token']

    def finish(self, call_id, outcome, usage=None, *, pause=False, diagnostics=None):
        if outcome not in ('completed', 'incomplete', 'failed', 'outcome_unknown', 'cancelled_before_dispatch'):
            raise AuthFailure('未知调用终态。')
        normalized = None
        if isinstance(usage, dict):
            normalized = {key: value for key, value in usage.items() if key in ('input_tokens', 'output_tokens', 'total_tokens')
                          and type(value) is int and value >= 0}
            normalized = normalized or None
        with self.vault.transaction() as (state, save):
            call = state['calls'].get(call_id)
            if not call or call['state'] not in ('reserved', 'dispatched'):
                raise AuthFailure('调用已结束或不存在。')
            if (call['state'] == 'reserved') != (outcome == 'cancelled_before_dispatch'):
                raise AuthFailure('调用终态与派发状态不一致。')
            call['state'] = outcome
            call['usage'] = normalized
            if isinstance(diagnostics, dict):
                call['diagnostics'] = {key: value for key, value in diagnostics.items()
                    if key in ('category', 'error_code', 'error_param', 'request_id', 'http_request_id', 'body_shape')
                    and isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_.:/-]{1,256}', value)}
                if type(diagnostics.get('http_status')) is int:
                    call['diagnostics']['http_status'] = diagnostics['http_status']
            call['finished_at'] = time.time()
            budget = state['budgets'][call['budget_id']]
            _, tokens = self._count(state, budget)
            budget['paused'] = bool(pause or tokens > budget['max_input_tokens'] or budget['paused'])
            save(state)

    def acknowledge_interrupted(self, call_id, approved):
        if approved is not True:
            raise AuthFailure('请确认中断调用可能已消耗用量，不会自动重发。')
        with self.vault.transaction() as (state, save):
            call = state['calls'].get(call_id)
            if not call or call['connection_id'] != state['active'] or call['state'] not in ('reserved', 'dispatched', 'outcome_unknown'):
                raise AuthFailure('没有可确认的中断记录。')
            call['state'] = 'cancelled_before_dispatch' if call['state'] == 'reserved' else 'unknown_acknowledged'
            call['acknowledged_at'] = time.time()
            save(state)
