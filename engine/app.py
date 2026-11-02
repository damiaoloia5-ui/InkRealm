import asyncio
from contextlib import asynccontextmanager
import json
import logging
import secrets
from engine import database as sqlite3
import webbrowser
import uuid
import re
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, ValidationError

from engine.store import Store, Conflict
from engine.subscription import AuthFailure
from engine.connections import ConnectionManager
from engine.credential_vault import CredentialVault, VaultFailure
from engine.usage_policy import UsagePolicy
from engine.model_adapter import TextRequest, SubscriptionTextAdapter, ModelCall
from engine.workspace_api import workspace_router
from engine.library import LibraryError, RevisionConflict, IntegrityError, SchemaError
from engine.skill_registry import SkillError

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
    acknowledge_api: bool = False


class ApiConnectionInput(BaseModel):
    # Never reflect the supplied secret in validation errors or public state.
    api_key: str = Field(min_length=8,max_length=512,repr=False)
    label: str = Field(min_length=1,max_length=80)
    request_id: str = Field(min_length=36,max_length=36)
    confirmed: bool = False
    provider_id: str = Field(default='deepseek', max_length=40)
    model: str = Field(default='', max_length=200)


class InterruptedInput(BaseModel):
    call_id: str = Field(min_length=1, max_length=128)
    approved: bool = False


def event(payload):
    return json.dumps(payload, ensure_ascii=False) + '\n'


def create_app(directory: Path, token: str, port: int, *, connection_manager=None):
    from engine.workspace_backup import guard_workspace
    guard_workspace(directory)
    background_ticks=[]

    @asynccontextmanager
    async def lifespan(_app):
        stopped=asyncio.Event()
        async def collect():
            while not stopped.is_set():
                for tick in background_ticks:
                    if stopped.is_set():break
                    if getattr(_app.state,'update_preparing',False):break
                    try:await asyncio.to_thread(tick)
                    except Exception:
                        logging.getLogger(__name__).exception('Local research collection tick failed; persisted progress retained')
                try:await asyncio.wait_for(stopped.wait(),timeout=30)
                except TimeoutError:pass
        worker=asyncio.create_task(collect())
        try:yield
        finally:
            stopped.set()
            await worker

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None,lifespan=lifespan)
    store = Store(directory)
    connection_error = None
    try:
        from engine.secure_storage import protector_for
        subscription = connection_manager or ConnectionManager(CredentialVault(directory / 'connection-runtime', protector=protector_for(directory)),
                                                               f'http://127.0.0.1:{port}/auth/callback', host_id=store.host_id())
    except VaultFailure as exc:
        subscription = None
        connection_error = str(exc)
    usage_policy = UsagePolicy(subscription) if subscription else None
    app.state.store, app.state.subscription = store, subscription
    app.state.probe_running = False
    app.state.update_preparing = False
    app.state.active_commands = 0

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
        command = request.method not in ('GET','HEAD','OPTIONS') and not request.url.path.startswith('/cloud/updates/')
        if command and app.state.update_preparing:
            return JSONResponse({'detail':'正在准备更新，请稍候；若更新取消，请在更新窗口重试或关闭后重新打开软件。'},409)
        if command:app.state.active_commands += 1
        # Fixed route allowlist only. Never read request contents or store URL/project identifiers.
        observation = None; observed_outcome = 'completed'
        if request.method == 'POST':
            matches = [
                (r'/workspace/studio/projects/[^/]+/chapters/[^/]+/versions/[^/]+/accept', 'prose', 'prose_accepted'),
                (r'/workspace/studio/projects/[^/]+/chapters/[^/]+/candidates/[^/]+', 'prose', 'completed'),
                (r'/workspace/studio/projects/[^/]+/workshop/[^/]+/adopt', 'world_workshop', 'candidate_adopted'),
            ]
            for pattern, feature, outcome in matches:
                if re.fullmatch(pattern, request.url.path):
                    observation = app.state.privacy.begin(feature); observed_outcome = outcome; break
        try:response = await call_next(request)
        finally:
            if command:app.state.active_commands -= 1
        if observation:
            if 200 <= response.status_code < 300: app.state.privacy.finish(observation, observed_outcome)
            elif response.status_code >= 500: app.state.privacy.finish(observation, 'failed', 'storage_failed')
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer'
        return response

    app.add_middleware(CORSMiddleware, allow_origins=ORIGINS,
                       allow_methods=['GET', 'POST', 'PUT', 'DELETE'], allow_headers=['Authorization', 'Content-Type'])
    app.include_router(workspace_router(directory, usage_policy, background_ticks))
    from engine.cloud_bridge import cloud_router
    def reserve_update():
        if (app.state.probe_running or app.state.active_commands or
                usage_policy is not None and usage_policy.status().get('pending')):return False
        app.state.update_preparing=True
        return True

    def cancel_update():app.state.update_preparing=False

    cloud = cloud_router(directory,reserve_update,cancel_update)
    app.state.privacy = cloud.privacy_client
    app.state.rule_client = cloud.rule_client
    background_ticks.append(cloud.privacy_client.tick)
    background_ticks.append(cloud.rule_client.tick)
    app.include_router(cloud)
    from engine.update_protocol import UpdateError

    @app.exception_handler(UpdateError)
    async def update_error(_request,exc):return JSONResponse({'detail':str(exc)},409)

    @app.exception_handler(SkillError)
    async def skill_error(_request, exc):
        return JSONResponse({'detail':str(exc)},status_code=422)

    from fastapi.exceptions import RequestValidationError
    @app.exception_handler(RequestValidationError)
    @app.exception_handler(ValidationError)
    async def contract_error(_request, _exc):
        return JSONResponse({'detail':'操作字段未通过契约校验，请核对范围和预算。'}, status_code=422)

    @app.exception_handler(LibraryError)
    async def formal_error(_request, exc):
        status = 409 if isinstance(exc,(RevisionConflict,SchemaError)) else 503 if isinstance(exc,IntegrityError) else 422
        return JSONResponse({'detail':str(exc)},status_code=status)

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
    @app.exception_handler(sqlite3.CipherError)
    async def storage_error(_request, _exc):
        return JSONResponse({'detail': '本地写入失败，当前输入未确认保存，请保留窗口或导出。'}, status_code=503)

    @app.get('/connection/providers')
    def providers():
        from engine.provider_catalog import catalog
        return catalog()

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

    @app.post('/connection/api')
    def add_api_connection(payload: ApiConnectionInput):
        require_connections()
        subscription.add_api(**payload.model_dump())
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
            raise HTTPException(502, '当前连接的模型查询未成功。请核对账户授权或网络。') from None

    @app.post('/connection/probe')
    async def probe(payload: ProbeInput):
        require_connections()
        if not payload.acknowledge_usage:
            raise HTTPException(422, '请确认测试会使用当前连接的用量或付费额度。')
        if app.state.probe_running:
            raise HTTPException(409, '已有连接测试正在进行。')
        current = subscription.status()
        if not current['eligible']:
            raise HTTPException(409, '需要当前连接的有效授权。')
        request = TextRequest.create({'model': payload.model,
            'input': [{'role': 'user', 'content': '只回复：墨境连接测试完成。'}], 'store': False, 'stream': True})
        call = ModelCall(usage_policy, SubscriptionTextAdapter(timeout_seconds=45, max_output_chars=2000),
                         request, estimated_input_tokens=len(request.encoded.encode('utf-8')),request_key=str(uuid.uuid4()),output_limit=256)
        app.state.probe_running = True

        async def generate():
            from contextlib import aclosing
            try:
                async with aclosing(call.stream()) as events:
                    async for item in events:
                        yield event(item)
            finally:
                app.state.probe_running = False
        return StreamingResponse(generate(), media_type='application/x-ndjson')

    return app
