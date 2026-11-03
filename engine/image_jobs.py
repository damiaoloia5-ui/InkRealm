"""Images share the encrypted connection ledger and shelf, with at-most-once dispatch."""
import hashlib
import json
import threading
from typing import Annotated, Literal
from fastapi import APIRouter
from pydantic import Field
from engine.memory_contract import Contract, Id
from engine.library import LibraryError
from engine.export_store import ExportStore
from engine.image_provider import IMAGE_MODELS, ImageFailure, generate_image, image_model_allowed
from engine.usage_ledger import calls


class ImageRequest(Contract):
    request_id: Id
    connection_id: Annotated[str, Field(min_length=1, max_length=64)]
    revision: Annotated[int, Field(ge=1)]
    model: Annotated[str, Field(min_length=1, max_length=100)]
    prompt: Annotated[str, Field(min_length=1, max_length=2000, pattern=r'\S')]
    confirmed: Literal[True]


class ImageJobs:
    def __init__(self, directory, policy, *, transport=None):
        self.policy = policy
        self.shelf = ExportStore(directory)
        self.transport = transport
        self.lock = threading.Lock()

    def available(self):
        if self.policy is None: return {'models': [], 'message': '请先在 AI 连接中配置绘图服务的 API 账户。'}
        current = self.policy.connections.status()
        provider = current.get('provider_id')
        models = IMAGE_MODELS.get(provider, []) if current.get('eligible') and current.get('auth_mode') == 'api_key' else []
        return {'models': models, 'connection_id': current.get('id'), 'revision': current.get('revision'),
                'provider': provider, 'name': current.get('label', ''), 'budget': self.policy.status(),
                'message': '使用当前 API 账户；每次一张，图片输出另计费，本地调用预算不是金额上限。' if models else '请在 AI 连接中选择 OpenAI 或火山方舟 API 账户；套餐登录不会自动改走 API。'}

    def history(self, project):
        if self.policy is None: return []
        snapshot = self.policy.vault.read()
        records = [call for call in calls(snapshot, connection_id=snapshot['active']) if call.get('image_project') == project]
        return [self.public(call) for call in sorted(records, key=lambda c: c['created_at'], reverse=True)[:20]]

    def public(self, call):
        asset_id = call.get('image_asset')
        with self.shelf.transaction() as db:
            exists = bool(asset_id and db.execute('SELECT 1 FROM files WHERE id=? AND job IS NULL', (asset_id,)).fetchone())
        return {'request_id': call.get('image_request'), 'call_id': call['id'], 'state': call['state'],
                'model': call['model'], 'created_at': call['created_at'], 'asset_id': asset_id if exists else None,
                'message': '图片已加密保存。' if exists else call.get('image_message', '尚未收到已保存图片，请刷新查看结果；不要重复生成。')}

    def generate(self, project, request):
        req = ImageRequest.model_validate(request)
        if self.policy is None: raise LibraryError('请先配置 AI 连接。')
        if not self.lock.acquire(blocking=False): raise LibraryError('正在处理绘图请求，请稍后刷新结果。')
        try:
            body = json.dumps({'project': project, 'model': req.model, 'prompt': req.prompt}, ensure_ascii=False, sort_keys=True)
            call = self.policy.reserve(connection_id=req.connection_id, revision=req.revision, model=req.model,
                input_hash=hashlib.sha256(body.encode()).hexdigest(), estimated_input_tokens=len(body.encode()),
                request_key='image:' + project + ':' + req.request_id, purpose='image')
            with self.policy.vault.transaction() as (state, save):
                record = state['calls'][call['id']]
                if record.get('image_request'):
                    return self.public(record)
                record.update(image_project=project, image_request=req.request_id,
                              image_asset=hashlib.sha256((req.connection_id + ':' + project + ':' + req.request_id).encode()).hexdigest()[:32])
                save(state)
                provider = state['profiles'][req.connection_id].get('provider_id')
                if not image_model_allowed(state['profiles'][req.connection_id], req.model): raise LibraryError('绘图连接已变化。')
                asset = record['image_asset']
            key = self.policy.dispatch(call['id'])
            outcome, message, usage = 'outcome_unknown', '请求已发送，结果尚未确认；请核对账单。', None
            try:
                picture, mime, usage = generate_image(provider, req.model, req.prompt, key, transport=self.transport)
                self.shelf.save('AI封面背景-' + req.request_id[:8] + ('.png' if mime == 'image/png' else '.jpg'), mime, picture, asset)
                outcome, message = 'completed', '图片已加密保存。'
            except ImageFailure as exc:
                outcome, message = ('outcome_unknown' if exc.unknown else 'failed'), str(exc)
            except Exception:
                message = '绘图可能完成，但本地保存未确认。请核对资料柜与账单，不会自动重发。'
            finally:
                self.policy.finish(call['id'], outcome, usage)
                with self.policy.vault.transaction() as (state, save):
                    state['calls'][call['id']]['image_message'] = message
                    save(state)
            return self.public(self.policy.vault.read()['calls'][call['id']])
        finally:
            self.lock.release()


def image_router(directory, policy, check_project):
    router = APIRouter()
    jobs = ImageJobs(directory, policy)
    @router.get('/image-generation')
    def read(project_id: str):
        check_project(project_id)
        return {'connection': jobs.available(), 'history': jobs.history(project_id)}
    @router.post('/image-generation')
    def create(project_id: str, request: ImageRequest):
        check_project(project_id)
        return jobs.generate(project_id, request)
    return router
