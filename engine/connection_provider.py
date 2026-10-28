"""Official OAuth transport. Provider bodies and credentials never become UI errors."""
import math
import time
from urllib.parse import urlparse

import httpx
import jwt

from engine.subscription import AuthFailure, ISSUER, RESOURCE, Subscription


TERMINAL_REFRESH = frozenset({'invalid_grant', 'invalid_refresh_token', 'token_expired',
                             'refresh_token_expired', 'refresh_token_invalidated', 'refresh_token_reused'})


class RefreshFailure(AuthFailure):
    def __init__(self, code):
        self.code = code if code in TERMINAL_REFRESH | {'invalid_client', 'temporary'} else 'unknown'
        super().__init__('令牌续期未完成；请检查连接状态。')


def validate_credentials(value):
    for key in ('client_id', 'subject', 'access_token', 'id_token'):
        if not isinstance(value.get(key), str) or not value[key] or len(value[key]) > 65536:
            raise AuthFailure('授权响应字段无效。')
    if value['client_id'] == 'dynamic_agent_client':
        raise AuthFailure('缺少已签发的客户端注册。')
    scopes = value.get('scopes')
    if not isinstance(scopes, list) or any(not isinstance(s, str) or not s for s in scopes):
        raise AuthFailure('授权范围字段无效。')
    expiry = value.get('expires_at')
    if type(expiry) not in (int, float) or not math.isfinite(expiry) or expiry <= time.time():
        raise AuthFailure('授权响应已过期。')
    refresh = value.get('refresh_token')
    if refresh is not None and (not isinstance(refresh, str) or not refresh or len(refresh) > 65536):
        raise AuthFailure('续期凭据字段无效。')
    if 'offline_access' in scopes and not refresh:
        raise AuthFailure('已授予离线权限但未返回续期凭据。')
    return value


class OpenAISubscriptionProvider:
    def new_auth(self, host_id, redirect_uri, registration):
        auth = Subscription(host_id, redirect_uri)
        auth.credentials = registration
        return auth

    def refresh(self, credential):
        with httpx.Client(timeout=20, follow_redirects=False) as client:
            response = client.post(ISSUER + '/api/accounts/oauth/token', data={
                'grant_type': 'refresh_token', 'client_id': credential['client_id'],
                'refresh_token': credential['refresh_token'], 'resource': RESOURCE})
            if response.status_code != 200:
                try:
                    error = response.json().get('error')
                    code = error.get('code') if isinstance(error, dict) else error
                except (ValueError, AttributeError):
                    code = 'unknown'
                raise RefreshFailure(code if isinstance(code, str) else 'unknown')
            tokens = response.json()
        if tokens.get('token_type', '').lower() != 'bearer':
            raise AuthFailure('续期响应类型无效。')
        seconds = tokens.get('expires_in')
        if type(seconds) is not int or not 0 < seconds <= 86400:
            raise AuthFailure('续期响应有效期无效。')
        scope = tokens.get('scope')
        if scope is not None and not isinstance(scope, str):
            raise AuthFailure('续期响应范围无效。')
        identity_token = tokens.get('id_token') or credential['id_token']
        if tokens.get('id_token'):
            key = jwt.PyJWKClient(ISSUER + '/.well-known/jwks.json', timeout=15).get_signing_key_from_jwt(identity_token)
            identity = jwt.decode(identity_token, key.key, algorithms=['RS256'], audience=credential['client_id'],
                                  issuer=ISSUER, leeway=5, options={'require': ['exp', 'iat', 'sub']})
            if identity['sub'] != credential['subject']:
                raise AuthFailure('续期身份与原连接不符。')
        return validate_credentials({**credential, 'access_token': tokens.get('access_token'),
            'refresh_token': tokens.get('refresh_token'), 'id_token': identity_token,
            'scopes': scope.split() if scope is not None else credential['scopes'],
            'expires_at': time.time() + seconds, 'earliest_refresh_at': tokens.get('earliest_refresh_at')})

    def revoke(self, credential):
        if not credential.get('refresh_token'):
            return False
        with httpx.Client(timeout=10, follow_redirects=False) as client:
            discovery = client.get(ISSUER + '/.well-known/openid-configuration')
            discovery.raise_for_status()
            endpoint = discovery.json().get('revocation_endpoint', '')
            parsed = urlparse(endpoint)
            if (parsed.scheme != 'https' or parsed.hostname != 'auth.openai.com' or
                    parsed.port not in (None, 443) or parsed.username or parsed.password or parsed.query or parsed.fragment):
                raise AuthFailure('撤销端点未通过官方域名校验。')
            response = client.post(endpoint, data={'token': credential['refresh_token'],
                'token_type_hint': 'refresh_token', 'client_id': credential['client_id']})
            return response.status_code == 200

    def list_models(self, credential):
        probe = Subscription('unused', 'http://127.0.0.1:1/auth/callback')
        probe.credentials = credential
        return probe.list_models()
