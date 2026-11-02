"""Locked startup: no manuscript stores or scheduled work until password unlock."""
import asyncio
import base64
from contextlib import asynccontextmanager
import json
from pathlib import Path
import re
import secrets
import time
import uuid

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from engine.app import ORIGINS, create_app
from engine import database
from engine.library import LibraryError
from engine.credential_vault import VaultFailure
from engine.secure_storage import HEADER, atomic_write, create_vault, unlock_vault, unregister, protect_file, read_file


class Unlock(BaseModel):
    password: str = Field(min_length=10,max_length=200,repr=False)
    create: bool = False
    source: str = Field(default='',max_length=1024)


class Export(BaseModel):
    name: str = Field(min_length=1,max_length=240)
    mime: str = Field(max_length=100)
    content: str = Field(max_length=24_000_000,repr=False)


def create_secure_app(directory, token, port):
    directory=Path(directory).resolve()
    inner=None
    inner_lifespan=None
    opening=asyncio.Lock()
    failed_at=0

    @asynccontextmanager
    async def lifespan(_app):
        try:yield
        finally:
            if inner_lifespan:await inner_lifespan.__aexit__(None,None,None)
            unregister(directory)

    app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None,lifespan=lifespan)

    @app.middleware('http')
    async def boundary(request,call_next):
        if request.headers.get('host')!=f'127.0.0.1:{port}':return JSONResponse({'detail':'不允许的本地地址。'},403)
        if request.url.path!='/auth/callback':
            if request.headers.get('origin') and request.headers['origin'] not in ORIGINS:
                return JSONResponse({'detail':'不允许的窗口来源。'},403)
            if request.method!='OPTIONS' and not secrets.compare_digest(request.headers.get('authorization',''),'Bearer '+token):
                return JSONResponse({'detail':'本地会话无效，请重新打开软件。'},401)
        length=request.headers.get('content-length','0')
        if not length.isdigit() or int(length)>25_000_000:
            return JSONResponse({'detail':'文件过大，请分开保存。'},413)
        result=await call_next(request)
        result.headers['Cache-Control']='no-store'
        result.headers['X-Content-Type-Options']='nosniff'
        result.headers['Referrer-Policy']='no-referrer'
        return result

    app.add_middleware(CORSMiddleware,allow_origins=ORIGINS,allow_methods=['GET','POST','PUT','DELETE'],allow_headers=['Authorization','Content-Type'])

    @app.exception_handler(VaultFailure)
    async def vault_error(_request,exc):return JSONResponse({'detail':str(exc)},409)

    @app.exception_handler(LibraryError)
    async def library_error(_request,exc):return JSONResponse({'detail':str(exc)},409)

    @app.exception_handler(OSError)
    @app.exception_handler(database.Error)
    @app.exception_handler(database.CipherError)
    async def storage_error(_request,_exc):
        return JSONResponse({'detail':'资料未能完成保存或打开。请保留当前内容，检查磁盘空间和文件夹写入权限。'},503)

    @app.exception_handler(RequestValidationError)
    async def invalid(_request,_exc):return JSONResponse({'detail':'请检查填写内容。密码至少需要 10 个字符。'},422)

    def status():
        from engine.version import APP_VERSION
        from engine.update_trust import ENGINE_PROTOCOL
        exists=(directory/HEADER).is_file()
        return {'status':'ready' if inner else 'locked', 'encrypted':True,
                'app_version':APP_VERSION,'engine_protocol':ENGINE_PROTOCOL,
                'data_directory':str(directory),'vault_exists':exists,
                'legacy_present':not exists and any(p.name!='engine.lock' for p in directory.iterdir())}

    @app.get('/health')
    @app.get('/storage/status')
    def health():return status()

    @app.post('/storage/unlock')
    async def unlock(payload:Unlock):
        nonlocal inner,inner_lifespan,failed_at
        async with opening:
            if inner:return status()
            if time.monotonic()-failed_at<1:raise HTTPException(429,'请稍等片刻再输入密码。')
            try:
                if payload.create:
                    await asyncio.to_thread(create_vault,directory,payload.password)
                    if payload.source:
                        from engine.vault_migration import migrate_legacy
                        await asyncio.to_thread(migrate_legacy,Path(payload.source),directory)
                else:
                    await asyncio.to_thread(unlock_vault,directory,payload.password)
                if (directory/'MIGRATION_INCOMPLETE').exists():
                    raise VaultFailure('旧资料迁移未完成，请保留旧目录，使用另一个新软件文件夹重试。')
                child=await asyncio.to_thread(create_app,directory,token,port)
                context=child.router.lifespan_context(child)
                await context.__aenter__()
                inner_lifespan=context
                inner=child
            except Exception:
                failed_at=time.monotonic()
                unregister(directory)
                raise
            return status()

    def require_unlocked():
        if not inner:raise HTTPException(423,'请先解锁资料库。')

    @app.get('/storage/preferences')
    def preferences():
        require_unlocked()
        path=directory/'preferences.irdata'
        return json.loads(read_file(path)) if path.exists() else {}

    @app.put('/storage/preferences')
    def save_preferences(value:dict):
        require_unlocked()
        if (set(value)!={'motion','quality','reading','fontSize'} or value['motion'] not in ('system','reduced','full')
                or value['quality'] not in ('balanced','immersive','flat') or value['reading'] not in ('paper','dark')
                or type(value['fontSize']) is not int or not 16<=value['fontSize']<=28):
            raise HTTPException(422,'显示设置无效。')
        path=directory/'preferences.irdata'
        atomic_write(path,protect_file(path,json.dumps(value).encode()))
        return {'saved':True}

    @app.post('/storage/exports')
    def save_export(payload:Export):
        require_unlocked()
        try:raw=base64.b64decode(payload.content,validate=True)
        except ValueError:raise HTTPException(422,'保存文件格式无效。') from None
        if len(raw)>18_000_000:raise HTTPException(413,'单份文件超过保存上限。')
        identifier=uuid.uuid4().hex
        value={**payload.model_dump(),'created_at':time.time(),'id':identifier,'size':len(raw)}
        path=directory/'exports'/(identifier+'.irdata')
        atomic_write(path,protect_file(path,json.dumps(value,ensure_ascii=False).encode('utf-8')))
        return {'id':identifier,'name':payload.name,'saved':True}

    @app.get('/storage/exports')
    def exports():
        require_unlocked()
        records=[]
        for path in sorted((directory/'exports').glob('*.irdata')):
            value=json.loads(read_file(path))
            records.append({k:v for k,v in value.items() if k!='content'})
        return sorted(records,key=lambda item:item['created_at'],reverse=True)

    @app.get('/storage/exports/{identifier}')
    def export(identifier:str):
        require_unlocked()
        if not re.fullmatch('[0-9a-f]{32}',identifier):raise HTTPException(404,'没有找到这份文件。')
        path=directory/'exports'/(identifier+'.irdata')
        if not path.is_file():raise HTTPException(404,'没有找到这份文件。')
        return json.loads(read_file(path))

    class UnlockedRouter:
        async def __call__(self,scope,receive,send):
            if inner:await inner(scope,receive,send)
            else:await JSONResponse({'detail':'请先解锁资料库。'},423)(scope,receive,send)
    app.mount('/',UnlockedRouter())
    return app
