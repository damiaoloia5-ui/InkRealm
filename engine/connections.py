"""Persistent subscription profiles; account mutations and token rotation are serialized."""
import copy
import threading
import time
import uuid

from engine.connection_provider import OpenAISubscriptionProvider, RefreshFailure, TERMINAL_REFRESH, validate_credentials
from engine.credential_vault import VaultFailure
from engine.subscription import AuthFailure


class ConnectionManager:
    def __init__(self, vault, redirect_uri, *, provider=None, host_id=None):
        self.vault = vault
        self.redirect_uri = redirect_uri
        self.provider = provider or OpenAISubscriptionProvider()
        self.pending = None
        self.last_error = None
        self.pending_lock = threading.Lock()
        with vault.transaction() as (state, save):
            if state is None:
                save({'version': 1, 'host_id': host_id or 'urn:uuid:' + str(uuid.uuid4()), 'active': None,
                      'epoch': 0, 'profiles': {}, 'budgets': {}, 'calls': {}})

    def _profile(self, state, profile_id=None):
        key = profile_id or state['active']
        if not key or key not in state['profiles']:
            raise AuthFailure('请选择已授权的账户连接。')
        return state['profiles'][key]

    def _public(self, profile):
        credential = profile.get('credential')
        permission = bool(credential and 'chatgpt.tokens.use.direct' in credential['scopes'])
        state = profile['state']
        if state == 'authorized' and credential['expires_at'] <= time.time():
            state = 'expired'
        return {'id': profile['id'], 'label': profile['label'], 'revision': profile['revision'],
            'state': state, 'eligible': permission and state in ('authorized', 'expired'),
            'eligibility_status': 'unverified', 'models': copy.deepcopy(profile['models']) if permission else [],
            'message': profile['message'], 'billing_route': 'chatgpt_plan', 'auth_mode': 'oauth_subscription',
            'allocation': 'unknown', 'api_fallback': False, 'remote_revocation': profile.get('remote_revocation', 'not_requested')}

    def status(self):
        state = self.vault.read()
        if state is None:
            raise VaultFailure('凭据运行文件已丢失；连接暂停，正文仍可保存。')
        active = state['profiles'].get(state['active'])
        result = self._public(active) if active else {'state': 'disconnected', 'message': '尚未选择套餐连接。',
            'eligible': False, 'models': [], 'billing_route': 'chatgpt_plan', 'allocation': 'unknown', 'api_fallback': False}
        result['profiles'] = [self._public(p) for p in state['profiles'].values()]
        result['active_id'] = state['active']
        result['credential_storage'] = 'windows_user_encrypted'
        if self.pending and not active:
            result['state'] = 'pending'
            result['message'] = '请在系统浏览器完成官方授权；新连接尚未启用。'
        if self.last_error:
            result['message'] = self.last_error
        return result

    def begin(self, profile_id=None, *, new_account=False, label='ChatGPT 账户'):
        if not isinstance(label, str) or not 1 <= len(label.strip()) <= 80:
            raise AuthFailure('账户名称需要 1–80 个字符。')
        with self.pending_lock, self.vault.transaction() as (state, save):
            profile = None if new_account or not state['active'] and not profile_id else self._profile(state, profile_id)
            if profile and self._busy(state, profile['id']):
                raise AuthFailure('该连接仍有未结束请求，请先停止或确认中断。')
            registration = None
            if profile:
                registration = profile.get('credential') or {'client_id': profile['client_id'], 'subject': profile['subject']}
            auth = self.provider.new_auth(state['host_id'], self.redirect_uri, copy.deepcopy(registration))
            url = auth.begin()
            state['epoch'] += 1
            save(state)
            self.pending = {'auth': auth, 'epoch': state['epoch'], 'profile_id': profile['id'] if profile else None,
                            'revision': profile['revision'] if profile else None, 'label': label.strip()}
            self.last_error = None
            return url

    def complete(self, params):
        with self.pending_lock:
            pending = self.pending
        if not pending:
            raise AuthFailure('授权状态不匹配。')
        # The existing OAuth implementation verifies state/nonce/JWKS/issuer/audience/subject.
        pending['auth'].complete(params)
        credential = validate_credentials(pending['auth'].credentials)
        with self.vault.transaction() as (state, save):
            if state['epoch'] != pending['epoch']:
                raise AuthFailure('授权已取消或被新操作替代。')
            if state['active'] and self._busy(state, state['active']):
                raise AuthFailure('当前连接仍有未结束请求，新授权未切换为活动账户。')
            previous = state['profiles'].get(pending['profile_id'])
            if previous and previous['revision'] != pending['revision']:
                raise AuthFailure('连接已变化，请重新授权。')
            key = pending['profile_id'] or str(uuid.uuid4())
            if any(p['client_id'] == credential['client_id'] and p['id'] != key for p in state['profiles'].values()):
                raise AuthFailure('该注册已保存，请选择已有账户重新授权。')
            if previous and (previous['subject'] != credential['subject'] or previous['client_id'] != credential['client_id']):
                raise AuthFailure('身份与所选账户不符。')
            permission = 'chatgpt.tokens.use.direct' in credential['scopes']
            state['profiles'][key] = {'id': key, 'label': previous['label'] if previous else pending['label'],
                'client_id': credential['client_id'], 'subject': credential['subject'], 'credential': credential,
                'revision': previous['revision'] + 1 if previous else 1, 'models': [],
                'state': 'authorized' if permission else 'identity_only',
                'message': '授权已保存；请查询模型，实际套餐资格仍待请求验证。' if permission else '身份已验证，但未授予套餐推理权限。'}
            state['active'] = key
            state['epoch'] += 1
            save(state)
            self.last_error = None
        with self.pending_lock:
            if self.pending is pending:
                self.pending = None
        return self.status()

    def cancel_pending(self):
        with self.pending_lock, self.vault.transaction() as (state, save):
            state['epoch'] += 1
            save(state)
            self.pending = None

    def _busy(self, state, key):
        return any(c['connection_id'] == key and c['state'] in ('reserved', 'dispatched', 'outcome_unknown')
                   for c in state['calls'].values())

    def select(self, profile_id):
        with self.pending_lock, self.vault.transaction() as (state, save):
            selected = self._profile(state, profile_id)
            if state['active'] and self._busy(state, state['active']):
                raise AuthFailure('当前连接仍有未结束请求，请先停止或确认中断。')
            state['active'] = selected['id']
            selected['models'] = []
            selected['revision'] += 1
            state['epoch'] += 1
            save(state)
            self.pending = None
            self.last_error = None
        return self.status()

    def _fresh(self, state, profile, save):
        credential = profile.get('credential')
        if (not credential or 'chatgpt.tokens.use.direct' not in credential['scopes'] or
                profile['state'] not in ('authorized', 'expired')):
            raise AuthFailure('需要可用的套餐授权；不会切换 API。')
        if credential['expires_at'] > time.time() + 45:
            return credential
        if not credential.get('refresh_token'):
            raise AuthFailure('会话需要重新授权。')
        # Persist before the remote rotation. A crash leaves an explicit uncertain marker.
        profile['state'] = 'refresh_unknown'
        profile['models'] = []
        profile['message'] = '续期正在处理或上次中断；未确认结果时禁止复用旧续期令牌。'
        save(state)
        try:
            updated = validate_credentials(self.provider.refresh(copy.deepcopy(credential)))
            if updated['subject'] != profile['subject'] or updated['client_id'] != profile['client_id']:
                raise AuthFailure('续期返回的注册不符。')
        except RefreshFailure as exc:
            if exc.code in TERMINAL_REFRESH:
                profile['credential'] = None
                profile['state'] = 'reauthorize'
                profile['message'] = '续期凭据失效，请为此注册重新授权。'
            elif exc.code == 'invalid_client':
                profile['state'] = 'configuration_error'
                profile['message'] = '客户端注册配置错误，请检查连接。'
            save(state)
            raise AuthFailure(profile['message']) from None
        except Exception:
            raise AuthFailure('续期结果未知；凭据保留但暂停使用，请重新授权。') from None
        profile['credential'] = updated
        profile['models'] = []
        profile['revision'] += 1
        profile['state'] = 'authorized' if 'chatgpt.tokens.use.direct' in updated['scopes'] else 'identity_only'
        profile['message'] = '凭据已安全续期；模型目录需要重新查询。'
        save(state)
        if profile['state'] != 'authorized':
            raise AuthFailure('续期后未保留套餐推理权限。')
        return updated

    def list_models(self):
        with self.vault.transaction() as (state, save):
            profile = self._profile(state)
            credential = self._fresh(state, profile, save)
            try:
                models = self.provider.list_models(copy.deepcopy(credential))
                if not isinstance(models, list) or len(models) > 500:
                    raise ValueError()
                result = []
                for model in models:
                    if not isinstance(model, dict) or not isinstance(model.get('id'), str) or not 1 <= len(model['id']) <= 200:
                        raise ValueError()
                    if not isinstance(model.get('name'), str) or len(model['name']) > 500:
                        raise ValueError()
                    if model['id'] not in [m['id'] for m in result]:
                        result.append({'id': model['id'], 'name': model['name']})
            except Exception:
                raise AuthFailure('模型目录查询失败；不会切换 API。') from None
            profile['models'] = result
            save(state)
            self.last_error = None
            return result

    def disconnect(self):
        with self.pending_lock, self.vault.transaction() as (state, save):
            if not state['active']:
                state['epoch'] += 1
                save(state)
                self.pending = None
                return
            profile = self._profile(state)
            if self._busy(state, profile['id']):
                raise AuthFailure('连接仍有未结束请求，请先停止或确认中断。')
            credential = profile.get('credential')
            uncertain_rotation = profile['state'] == 'refresh_unknown'
            profile['state'] = 'signing_out'
            profile['models'] = []
            state['epoch'] += 1
            self.pending = None
            self.last_error = None
            save(state)
            confirmed = False
            if credential:
                try:
                    confirmed = self.provider.revoke(copy.deepcopy(credential)) is True and not uncertain_rotation
                except Exception:
                    pass
            profile['credential'] = None
            profile['revision'] += 1
            profile['state'] = 'disconnected'
            profile['remote_revocation'] = 'confirmed' if confirmed else 'unconfirmed'
            profile['message'] = '本地凭据已清除，远端会话已撤销。' if confirmed else '本地凭据已清除；远端撤销未确认，可在 ChatGPT 设置中断开应用。'
            save(state)
