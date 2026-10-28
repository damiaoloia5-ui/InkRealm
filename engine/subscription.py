"""Official direct subscription probe. M0 tokens stay in engine memory only."""
import base64
import hashlib
import secrets
import threading
import time
from urllib.parse import urlencode

import httpx
import jwt

ISSUER = 'https://auth.openai.com'
RESOURCE = 'https://api.openai.com/v1'
SCOPE = 'openid profile email offline_access resource.invoke chatgpt.tokens.use.direct'


class AuthFailure(Exception):
    pass


class Subscription:
    def __init__(self, host_id, redirect_uri):
        self.host_id = host_id
        self.redirect_uri = redirect_uri
        self.pending = None
        self.credentials = None
        self.message = '尚未登录；原型会话仅保存在内存，退出后需重新授权。'
        self.models = []
        self.generation = 0
        self.lock = threading.Lock()

    def status(self):
        with self.lock:
            credential = self.credentials
            expired = bool(credential and credential['expires_at'] <= time.time())
            eligible = bool(credential and not expired and
                            'chatgpt.tokens.use.direct' in credential['scopes'])
            return {'state': 'expired' if expired else 'connected' if eligible else
                    'identity_only' if credential else 'pending' if self.pending else 'disconnected',
                    'message': self.message, 'eligible': eligible,
                    'models': self.models if eligible else [], 'billing_route': 'chatgpt_plan',
                    'allocation': 'unknown', 'api_fallback': False}

    def begin(self):
        with self.lock:
            self.generation += 1
            verifier = secrets.token_urlsafe(48)
            state, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            previous = self.credentials
            client_id = previous['client_id'] if previous else 'dynamic_agent_client'
            self.pending = {'state': state, 'nonce': nonce, 'verifier': verifier,
                            'expires_at': time.time() + 300, 'client_id': client_id,
                            'subject': previous['subject'] if previous else None,
                            'generation': self.generation}
            params = {'client_id': client_id, 'ext_agent_host_id': self.host_id,
                      'response_type': 'code', 'redirect_uri': self.redirect_uri,
                      'scope': SCOPE, 'resource': RESOURCE, 'state': state, 'nonce': nonce,
                      'code_challenge_method': 'S256', 'code_challenge': base64.urlsafe_b64encode(
                          hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')}
            if previous:
                if previous.get('id_token'):
                    params['id_token_hint'] = previous['id_token']
            else:
                params['agent_name_hint'] = 'InkRealm'
            self.message = '请在系统浏览器完成官方授权。'
            return ISSUER + '/api/accounts/authorize?' + urlencode(params)

    def consume_callback(self, params):
        with self.lock:
            pending = self.pending
            if not pending or not secrets.compare_digest(params.get('state', ''), pending['state']):
                raise AuthFailure('授权状态不匹配。')
            self.pending = None
            if pending['expires_at'] < time.time():
                raise AuthFailure('授权已过期，请重新发起。')
            if params.get('error'):
                raise AuthFailure('官方授权未完成，请返回连接设置。')
            issued = params.get('client_id', pending['client_id'])
            if not issued or issued == 'dynamic_agent_client' or len(issued) > 512:
                raise AuthFailure('缺少正式签发的 client ID。')
            if pending['client_id'] != 'dynamic_agent_client' and issued != pending['client_id']:
                raise AuthFailure('返回的 client ID 与当前注册不符。')
            if not params.get('code'):
                raise AuthFailure('缺少授权码。')
            return pending, issued

    def complete(self, params):
        pending, issued = self.consume_callback(params)
        try:
            with httpx.Client(timeout=20, follow_redirects=False) as client:
                response = client.post(ISSUER + '/api/accounts/oauth/token', data={
                    'grant_type': 'authorization_code', 'client_id': issued,
                    'code': params['code'], 'code_verifier': pending['verifier'],
                    'redirect_uri': self.redirect_uri, 'resource': RESOURCE})
                response.raise_for_status()
                tokens = response.json()
            key = jwt.PyJWKClient(ISSUER + '/.well-known/jwks.json', timeout=15).get_signing_key_from_jwt(tokens['id_token'])
            identity = jwt.decode(tokens['id_token'], key.key, algorithms=['RS256'],
                                  audience=issued, issuer=ISSUER, leeway=5,
                                  options={'require': ['exp', 'iat', 'sub', 'nonce']})
            if not secrets.compare_digest(identity['nonce'], pending['nonce']):
                raise AuthFailure('ID token nonce 不匹配。')
            if not identity['sub'] or (pending['subject'] and pending['subject'] != identity['sub']):
                raise AuthFailure('身份与所选账户不符。')
            scopes = tokens.get('scope', '').split()
            if tokens.get('token_type', '').lower() != 'bearer' or not tokens.get('access_token'):
                raise AuthFailure('授权响应缺少可用的 Bearer 会话。')
            credential = {'client_id': issued, 'subject': identity['sub'], 'scopes': scopes,
                          'id_token': tokens['id_token'], 'access_token': tokens['access_token'],
                          'expires_at': time.time() + min(max(int(tokens.get('expires_in', 0)), 0), 86400),
                          'refresh_token': tokens.get('refresh_token'),
                          'earliest_refresh_at': tokens.get('earliest_refresh_at')}
            with self.lock:
                if pending['generation'] != self.generation:
                    raise AuthFailure('该授权已取消或被新请求替代。')
                self.credentials = credential
                self.models = []
                self.message = '身份已验证；请查询模型后执行短请求验证。' if 'chatgpt.tokens.use.direct' in scopes else '已登录，但未授予套餐推理权限。'
        except AuthFailure:
            raise
        except Exception as exc:
            # Never surface provider payloads, authorization codes or JWTs to logs/UI.
            raise AuthFailure('令牌交换或身份验证失败，原连接保持不变。') from exc

    def access_token(self):
        with self.lock:
            c = self.credentials
            if not c or c['expires_at'] <= time.time() or 'chatgpt.tokens.use.direct' not in c['scopes']:
                raise AuthFailure('需要有效的套餐用量授权；不会切换 API。')
            return c['access_token']

    def list_models(self):
        token = self.access_token()
        with httpx.Client(timeout=20) as client:
            response = client.get(RESOURCE + '/models', headers={'Authorization': 'Bearer ' + token})
            response.raise_for_status()
            result = [{'id': m['slug'], 'name': m.get('display_name', m['slug'])}
                      for m in response.json()['models'] if m.get('visibility') == 'list']
        with self.lock:
            self.models = result
        return result

    def disconnect(self):
        with self.lock:
            self.generation += 1
            self.pending = None
            self.credentials = None
            self.models = []
            self.message = '本地原型会话已清除；远端授权请在 ChatGPT 管理，原型未执行远端撤销。'

    def probe_request(self, model):
        token = self.access_token()
        with self.lock:
            if model not in [m['id'] for m in self.models]:
                raise AuthFailure('请选择本次账户实际返回的模型。')
        return token, {'model': model, 'input': [{'role': 'user', 'content': '只回复：墨境连接测试完成。'}],
                       'store': False, 'stream': True}
