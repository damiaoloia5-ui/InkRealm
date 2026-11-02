"""Optional cloud client. Credentials never enter the webview or plaintext files."""
import json
import os
import re
import threading
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictStr
from engine.secure_storage import protector_for, atomic_write


class CloudInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    email: StrictStr = Field(default='', max_length=254)
    password: StrictStr = Field(default='', max_length=200, repr=False)
    token: StrictStr = Field(default='', max_length=256, repr=False)
    new_password: StrictStr = Field(default='', max_length=200, repr=False)


class CloudBridge:
    def __init__(self, directory, *, origin=None, transport=None):
        self.directory = Path(directory)
        self.origin = (os.environ.get('INKREALM_ACCOUNT_ORIGIN', '') if origin is None else origin).rstrip('/')
        self.transport = transport
        self.lock = threading.RLock()
        if self.origin:
            url = urlsplit(self.origin)
            local = url.hostname in ('127.0.0.1', 'localhost') and os.environ.get('INKREALM_ACCOUNT_TEST') == '1'
            if (url.scheme != 'https' and not (local and url.scheme == 'http') or not url.netloc
                    or url.username or url.password or url.path or url.query or url.fragment):
                raise ValueError('账号服务地址无效。')

    def _path(self):
        path = self.directory / 'account.enc'
        protector = protector_for(path)
        if not protector: raise HTTPException(409, '请先启用并解锁加密资料库，再使用账号服务。')
        if path.is_symlink(): raise HTTPException(409, '账号资料路径异常。')
        return path, protector

    def _read(self):
        path, protector = self._path()
        if not path.exists(): return {}
        try:
            value = json.loads(protector.unprotect(path.read_bytes()))
            return value if value.get('origin') == self.origin else {}
        except (ValueError, OSError):
            raise HTTPException(409, '账号资料暂时不可读，请保留原文件。') from None

    def _save(self, value):
        path, protector = self._path()
        privacy = self.directory / 'privacy.enc'
        if privacy.exists() and self._read().get('token') != value.get('token'):
            if privacy.is_symlink(): raise HTTPException(409, '隐私资料路径异常。')
            atomic_write(privacy, protector.protect(b'{}'))
        atomic_write(path, protector.protect(json.dumps(value, ensure_ascii=False).encode()))

    def status(self):
        with self.lock:
            secure = protector_for(self.directory) is not None
            data = self._read() if secure else {}
            return {'configured': bool(self.origin), 'secure': secure, 'signed_in': bool(data.get('token')),
                    'email': data.get('email', ''), 'verified_online': False}

    def request(self, method, path, payload=None, *, token=None, etag=None):
        if not self.origin: raise HTTPException(503, '账号服务尚未开放，您可以继续在本地写作。')
        headers = {'Authorization': 'Bearer ' + token} if token else {}
        if etag: headers['If-None-Match'] = etag
        try:
            with httpx.Client(transport=self.transport, timeout=15, follow_redirects=False, trust_env=False) as client:
                with client.stream(method, self.origin + path, json=payload, headers=headers) as response:
                    if response.status_code == 304 and etag: return {'not_modified': True}
                    chunks = []; size = 0
                    for chunk in response.iter_bytes():
                        size += len(chunk)
                        if size > 2_000_000: raise HTTPException(413, '返回内容过大，请更新软件后重试。')
                        chunks.append(chunk)
                    value = json.loads(b''.join(chunks))
                    if not isinstance(value, dict): raise ValueError()
                    if response.status_code >= 300:
                        # Never display arbitrary remote HTML or reflect credentials.
                        messages = {401: '登录已失效，请重新登录。', 403: '当前账号没有此操作的权限。',
                            404: '账号服务尚未支持此功能，请更新服务后重试。',
                            409: '记录已变化或操作已过期，请刷新后重新开始。',
                            413: '记录过大，请更新客户端和账号服务后重试。',
                            429: '操作较频繁，请稍后重试。'}
                        raise HTTPException(response.status_code if response.status_code in messages else 502,
                            messages.get(response.status_code, '账号服务未完成操作，请稍后重试。'))
                    if response.headers.get('etag'): value['_etag'] = response.headers['etag']
                    return value
        except (httpx.HTTPError, ValueError):
            raise HTTPException(503, '暂时连接不上账号服务，本地写作不受影响。') from None

    def action(self, action, data):
        with self.lock:
            self._path()
            if action == 'login':
                value = self.request('POST', '/v1/accounts/login', {'email': data.email, 'password': data.password})
                token = value.get('token')
                if not isinstance(token, str) or not 20 <= len(token) <= 256: raise HTTPException(502, '登录响应无效。')
                profile = self.request('GET', '/v1/me', token=token)
                self._save({'origin': self.origin, 'token': token, 'email': profile['email']})
                return self.status()
            routes = {'register': ('/v1/accounts/register', {'email': data.email, 'password': data.password}),
                      'resend-verification': ('/v1/accounts/resend-verification', {'email': data.email}),
                      'verify': ('/v1/accounts/verify', {'token': data.token}),
                      'reset-request': ('/v1/accounts/password/reset-request', {'email': data.email}),
                      'reset': ('/v1/accounts/password/reset', {'token': data.token, 'password': data.password})}
            if action in routes:
                path, payload = routes[action]
                return self.request('POST', path, payload)
            token = self._read().get('token')
            if action == 'logout':
                revoked = not token
                try:
                    if token:
                        self.request('POST', '/v1/me/logout', {}, token=token)
                        revoked = True
                except HTTPException: pass
                self._save({})
                return {'signed_out': True, 'server_revoked': revoked}
            if not token: raise HTTPException(401, '请先登录墨境账号。')
            if action == 'sessions': return self.request('GET', '/v1/me/sessions', token=token)
            if action == 'change-password':
                result = self.request('POST', '/v1/accounts/password/change',
                                      {'old_password': data.password, 'new_password': data.new_password}, token=token)
                self._save({})
                return result
            if action == 'delete':
                result = self.request('POST', '/v1/me/deletion', {'password': data.password}, token=token)
                self._save({})
                return result
            raise HTTPException(404, '没有此账号操作。')

    def revoke(self, sid):
        if not re.fullmatch('[0-9a-f]{32}', sid): raise HTTPException(422, '登录记录无效。')
        with self.lock:
            token = self._read().get('token')
            if not token: raise HTTPException(401, '请先登录。')
            return self.request('DELETE', '/v1/me/sessions/' + sid, token=token)


def cloud_router(directory,update_gate=lambda:True,update_cancel=lambda:None):
    router = APIRouter(prefix='/cloud')
    try:
        bridge = CloudBridge(directory)
    except ValueError:
        # Invalid optional service configuration must never prevent opening local novels.
        bridge = CloudBridge(directory, origin='')

    @router.get('/status')
    def status(): return bridge.status()

    @router.post('/account/{action}')
    def action(action: str, payload: CloudInput): return bridge.action(action, payload)

    @router.delete('/sessions/{sid}')
    def revoke(sid: str): return bridge.revoke(sid)

    from engine.cloud_content import content_router
    router.include_router(content_router(bridge))
    from engine.update_service import update_router
    router.include_router(update_router(bridge,update_gate,update_cancel))
    from engine.cloud_privacy import PrivacyClient, privacy_router
    router.privacy_client = PrivacyClient(bridge)
    router.include_router(privacy_router(router.privacy_client))
    from engine.rule_updates import RuleClient, rule_router
    router.rule_client = RuleClient(bridge)
    router.include_router(rule_router(router.rule_client))
    return router
