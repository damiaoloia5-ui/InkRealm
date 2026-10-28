import asyncio
import hashlib
import json
import secrets
import sqlite3
import webbrowser
import uuid
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from engine.store import Store, Conflict
from engine.subscription import AuthFailure, RESOURCE
from engine.connections import ConnectionManager
from engine.credential_vault import CredentialVault, VaultFailure
from engine.usage_policy import UsagePolicy

ORIGINS = ['http://127.0.0.1:1420', 'http://localhost:1420', 'http://tauri.localhost', 'tauri://localhost']


class BookInput(BaseModel):
    title: str = Field(min_length=1, max_length=80)
    premise: str = Field(default='', max_length=2000)


class DraftInput(BaseModel):
    base_revision: int = Field(ge=0)
    content: str = Field(max_length=200000)


class ProbeInput(BaseModel):
    model: str = Field(min_length=1, max_length=200)
    acknowledge_usage: bool = False


class LoginInput(BaseModel):
    new_account: bool = False


class SelectConnectionInput(BaseModel):
    profile_id: str = Field(min_length=1, max_length=128)


class BudgetInput(BaseModel):
    max_calls: int = Field(strict=True, ge=1, le=1000)
    max_input_tokens: int = Field(strict=True, ge=1, le=10000000)
    mode: str = 'subscription'
    acknowledge_credits: bool = False


class InterruptedInput(BaseModel):
    call_id: str = Field(min_length=1, max_length=128)
    approved: bool = False


def event(payload):
    return json.dumps(payload, ensure_ascii=False) + '\n'


def create_app(directory: Path, token: str, port: int, *, connection_manager=None):
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    store = Store(directory)
    connection_error = None
    try:
        subscription = connection_manager or ConnectionManager(CredentialVault(directory / 'connection-runtime'),
                                                               f'http://127.0.0.1:{port}/auth/callback', host_id=store.host_id())
    except VaultFailure as exc:
        subscription = None
        connection_error = str(exc)
    usage_policy = UsagePolicy(subscription) if subscription else None
    app.state.store, app.state.subscription = store, subscription
    app.state.probe_running = False

    def require_connections():
        if subscription is None:
            raise VaultFailure(connection_error)

    def connection_status():
        try:
            require_connections()
            return {**subscription.status(), 'usage_policy': usage_policy.status()}
        except VaultFailure as exc:
            return {'state': 'storage_error', 'eligible': False, 'models': [], 'profiles': [],
                    'message': str(exc), 'allocation': 'unknown', 'api_fallback': False}

    @app.middleware('http')
    async def boundary(request: Request, call_next):
        if request.headers.get('host') != f'127.0.0.1:{port}':
            return JSONResponse({'detail': '不允许的本地地址。'}, status_code=403)
        if request.url.path != '/auth/callback':
            origin = request.headers.get('origin')
            if origin and origin not in ORIGINS:
                return JSONResponse({'detail': '不允许的窗口来源。'}, status_code=403)
            if request.method != 'OPTIONS' and not secrets.compare_digest(
                    request.headers.get('authorization', ''), 'Bearer ' + token):
                return JSONResponse({'detail': '本地会话无效，请重启桌面。'}, status_code=401)
        length = request.headers.get('content-length', '0')
        if not length.isdigit() or int(length) > 2_000_000:
            return JSONResponse({'detail': '请求过大。'}, status_code=413)
        response = await call_next(request)
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer'
        return response

    app.add_middleware(CORSMiddleware, allow_origins=ORIGINS,
                       allow_methods=['GET', 'POST', 'PUT'], allow_headers=['Authorization', 'Content-Type'])

    @app.exception_handler(Conflict)
    async def conflict(_request, exc):
        return JSONResponse({'detail': str(exc)}, status_code=409)

    @app.exception_handler(AuthFailure)
    @app.exception_handler(VaultFailure)
    async def connection_failure(_request, exc):
        return JSONResponse({'detail': str(exc)}, status_code=409)

    @app.exception_handler(KeyError)
    async def missing(_request, _exc):
        return JSONResponse({'detail': '作品不存在。'}, status_code=404)

    @app.exception_handler(sqlite3.Error)
    async def storage_error(_request, _exc):
        return JSONResponse({'detail': '本地写入失败，当前输入未确认保存，请保留窗口或导出。'}, status_code=503)

    @app.get('/health')
    def health():
        return {'status': 'ready', 'stage': 'M0', 'data_directory': str(directory),
                'persistence': 'prototype_sqlite', 'model_connected': connection_status()['eligible']}

    @app.get('/books')
    def books():
        return store.books()

    @app.post('/books')
    def create_book(payload: BookInput):
        title = payload.title.strip()
        if not title:
            raise HTTPException(422, '书名不能为空。')
        return {'id': store.create(title, payload.premise.strip())}

    @app.get('/books/{book_id}/draft')
    def draft(book_id: str):
        return store.get(book_id)

    @app.put('/books/{book_id}/draft')
    def save_draft(book_id: str, payload: DraftInput):
        return store.save(book_id, payload.base_revision, payload.content)

    @app.post('/demo/stream')
    async def demo_stream():
        async def generate():
            yield event({'type': 'started', 'source': 'local_fixture'})
            for chunk in ['雨停的时候，', '旧书店的钟还差一刻才到六点。', '\n\n',
                          '林照把那封信翻过来。', '信封背面没有地址，', '只有母亲的字：', '别替我答应。']:
                await asyncio.sleep(0.25)
                yield event({'type': 'delta', 'text': chunk})
            yield event({'type': 'completed', 'source': 'local_fixture', 'usage': None})
        return StreamingResponse(generate(), media_type='application/x-ndjson')

    @app.get('/connection')
    def connection():
        return connection_status()

    @app.post('/connection/login')
    def login(payload: LoginInput = LoginInput()):
        require_connections()
        if app.state.probe_running:
            raise HTTPException(409, '请先停止当前连接测试。')
        url = subscription.begin(new_account=payload.new_account)
        if not webbrowser.open(url, new=1):
            subscription.cancel_pending()
            raise HTTPException(503, '系统浏览器未能打开，请检查默认浏览器后重试。')
        return {'state': 'pending'}

    @app.get('/auth/callback', response_class=HTMLResponse)
    def callback(request: Request):
        try:
            require_connections()
            if any(len(request.query_params.getlist(key)) > 1 for key in request.query_params):
                raise AuthFailure('重复的回调字段。')
            subscription.complete(dict(request.query_params))
            message = '授权处理完成。请返回墨境查询模型。'
        except (AuthFailure, VaultFailure) as exc:
            message = str(exc)
            if subscription:
                subscription.last_error = message
        # Messages are fixed local strings, never provider query or token content.
        return HTMLResponse('<!doctype html><meta charset="utf-8"><meta name="referrer" content="no-referrer">'
                            '<title>墨境授权</title><h1>墨境</h1><p>' + message + '</p>',
                            headers={'Content-Security-Policy': "default-src 'none'; frame-ancestors 'none'"})

    @app.post('/connection/disconnect')
    def disconnect():
        require_connections()
        if app.state.probe_running:
            raise HTTPException(409, '请先停止当前连接测试。')
        subscription.disconnect()
        return connection_status()

    @app.post('/connection/select')
    def select_connection(payload: SelectConnectionInput):
        require_connections()
        subscription.select(payload.profile_id)
        return connection_status()

    @app.post('/connection/budget')
    def configure_budget(payload: BudgetInput):
        require_connections()
        return usage_policy.configure(**payload.model_dump())

    @app.post('/connection/resolve-interrupted')
    def resolve_interrupted(payload: InterruptedInput):
        require_connections()
        if app.state.probe_running:
            raise HTTPException(409, '请求仍在运行，请先停止读取。')
        usage_policy.acknowledge_interrupted(payload.call_id, payload.approved)
        return connection_status()

    @app.post('/connection/models')
    def models():
        require_connections()
        try:
            return subscription.list_models()
        except (AuthFailure, httpx.HTTPError, KeyError, ValueError):
            raise HTTPException(502, '模型查询未成功。请核对授权或网络；不会切换 API。') from None

    @app.post('/connection/probe')
    async def probe(payload: ProbeInput):
        require_connections()
        if not payload.acknowledge_usage:
            raise HTTPException(422, '请确认测试可能使用套餐或 credits。')
        if app.state.probe_running:
            raise HTTPException(409, '已有连接测试正在进行。')
        current = subscription.status()
        if not current['eligible']:
            raise HTTPException(409, '需要有效的套餐授权，不会切换 API。')
        text = '只回复：墨境连接测试完成。'
        reservation = usage_policy.reserve(connection_id=current['id'], revision=current['revision'], model=payload.model,
            input_hash=hashlib.sha256(text.encode()).hexdigest(), estimated_input_tokens=128, request_key=str(uuid.uuid4()))
        try:
            access = usage_policy.dispatch(reservation['id'])
        except (AuthFailure, VaultFailure):
            usage_policy.finish(reservation['id'], 'cancelled_before_dispatch')
            raise
        body = {'model': payload.model, 'input': [{'role': 'user', 'content': text}], 'store': False, 'stream': True}
        app.state.probe_running = True

        async def generate():
            completed = False
            outcome, actual_usage, pause = 'incomplete', None, False
            size = 0
            try:
                async with asyncio.timeout(45), httpx.AsyncClient(timeout=30) as client:
                    async with client.stream('POST', RESOURCE + '/responses', json=body,
                                             headers={'Authorization': 'Bearer ' + access}) as response:
                        if response.status_code != 200:
                            outcome = 'failed'
                            pause = response.status_code in (401, 403, 429)
                            yield event({'type': 'failed', 'message': f'服务返回 HTTP {response.status_code}；未完成，费用归属未知。'})
                            return
                        async for line in response.aiter_lines():
                            if not line.startswith('data:') or line[5:].strip() == '[DONE]':
                                continue
                            data = json.loads(line[5:])
                            kind = data.get('type')
                            if kind == 'response.output_text.delta':
                                delta = data.get('delta', '')
                                size += len(delta)
                                if size > 2000:
                                    yield event({'type': 'incomplete', 'message': '超过原型输出上限，已停止读取；实际用量未知。'})
                                    return
                                yield event({'type': 'delta', 'text': delta})
                            elif kind == 'response.completed':
                                completed = True
                                outcome = 'completed'
                                result = data.get('response', {})
                                actual_usage = result.get('usage')
                                yield event({'type': 'completed', 'request_id': result.get('id'),
                                             'usage': result.get('usage'), 'allocation': 'unknown'})
                                return
                            elif kind in ['response.failed', 'response.incomplete', 'error']:
                                outcome = 'failed'
                                error = data.get('error') or data.get('response', {}).get('error') or {}
                                pause = isinstance(error, dict) and error.get('code') in ('subscription_sharing_usage_limit_exceeded', 'subscription_sharing_user_not_eligible')
                                yield event({'type': 'failed', 'message': '服务返回未成功终态；不自动重试，实际用量未知。'})
                                return
                if not completed:
                    yield event({'type': 'incomplete', 'message': '流提前结束，未收到完成确认。'})
            except (httpx.HTTPError, ValueError, TimeoutError):
                yield event({'type': 'incomplete', 'message': '网络、时限或响应错误；候选未完成，实际用量未知。'})
            finally:
                try:
                    usage_policy.finish(reservation['id'], outcome, actual_usage, pause=pause)
                finally:
                    app.state.probe_running = False
        return StreamingResponse(generate(), media_type='application/x-ndjson')

    return app
