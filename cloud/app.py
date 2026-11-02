"""Separate cloud HTTP boundary; never mounted into the desktop loopback API."""
import json
from urllib.parse import urlsplit

from fastapi import FastAPI, Header, HTTPException, Request, Path as PathParam
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from pydantic import BaseModel, ConfigDict, Field, StrictStr
from starlette.middleware.trustedhost import TrustedHostMiddleware
from cloud.settings import Settings
from cloud.store import CloudStore, StoreError
from cloud.identity import Identity, IdentityError, password_hash, password_matches
from cloud.access import AccessDenied, ROLE_CAPABILITIES
from cryptography.hazmat.primitives.twofactor.totp import TOTP
from cryptography.hazmat.primitives.hashes import SHA1
import os


class Payload(BaseModel):
    model_config=ConfigDict(extra='forbid')


class Login(Payload):
    email: StrictStr=Field(max_length=254)
    password: StrictStr=Field(min_length=12,max_length=200,repr=False)


class Email(Payload):
    email: StrictStr=Field(max_length=254)


class Action(Payload):
    token: StrictStr=Field(min_length=20,max_length=256,repr=False)


class Reset(Action):
    password: StrictStr=Field(min_length=12,max_length=200,repr=False)


class ChangePassword(Payload):
    old_password: StrictStr=Field(min_length=12,max_length=200,repr=False)
    new_password: StrictStr=Field(min_length=12,max_length=200,repr=False)


class MFA(Payload):
    code: StrictStr=Field(pattern=r'^[0-9]{6}$',repr=False)


class ConfirmPassword(Payload):
    password: StrictStr=Field(min_length=12,max_length=200,repr=False)


class Roles(Payload):
    roles: list[StrictStr]=Field(max_length=5)


class BodyLimit:
    def __init__(self,app,limit=65536):self.app,self.limit=app,limit

    async def __call__(self,scope,receive,send):
        if scope['type']!='http':return await self.app(scope,receive,send)
        chunks=[];size=0
        while True:
            message=await receive()
            if message['type']=='http.disconnect':return
            size+=len(message.get('body',b''))
            limit=450000 if scope.get('path','').startswith('/v1/admin/community/') else self.limit
            if size>limit:
                return await JSONResponse({'detail':'提交内容过大。'},413)(scope,receive,send)
            chunks.append(message)
            if not message.get('more_body',False):break
        async def replay():
            return chunks.pop(0) if chunks else await receive()
        await self.app(scope,replay,send)


def bearer(authorization: str | None):
    if not authorization or not authorization.startswith('Bearer ') or len(authorization)>300:
        raise HTTPException(401,'请先登录。')
    return authorization[7:]


def create_app(settings: Settings, *, clock=None):
    store=CloudStore(settings)
    identity=Identity(store,**({'clock':clock} if clock else {}))
    from contextlib import asynccontextmanager
    import asyncio
    from cloud.privacy import maintenance
    maintenance(store, identity.clock())
    @asynccontextmanager
    async def lifespan(_app):
        stopped = asyncio.Event()
        async def clean():
            while not stopped.is_set():
                try: await asyncio.wait_for(stopped.wait(), timeout=3600)
                except TimeoutError:
                    try:
                        await asyncio.to_thread(maintenance, store, identity.clock())
                        _app.state.maintenance_failed = False
                    except (StoreError, OSError): _app.state.maintenance_failed = True
        task = asyncio.create_task(clean())
        try: yield
        finally: stopped.set(); await task
    app=FastAPI(title='InkRealm Cloud',docs_url=None,redoc_url=None,openapi_url=None,lifespan=lifespan)
    app.state.store=store;app.state.identity=identity
    app.state.maintenance_failed=False
    app.add_middleware(BodyLimit)
    hosts=[urlsplit(settings.public_origin).hostname]
    if settings.environment=='test':hosts+=['testserver']
    app.add_middleware(TrustedHostMiddleware,allowed_hosts=hosts)

    @app.middleware('http')
    async def boundary(request:Request,call_next):
        if settings.environment=='production' and request.url.scheme!='https':
            return JSONResponse({'detail':'请使用安全连接。'},400)
        origin=request.headers.get('origin')
        if origin and origin.rstrip('/')!=settings.public_origin.rstrip('/'):
            return JSONResponse({'detail':'不允许此页面访问。'},403)
        try:
            if request.method not in ('GET','HEAD','OPTIONS'):
                identity.limit('network:'+str(request.client.host if request.client else 'unknown'),60,60)
            response=await call_next(request)
        except IdentityError as exc:
            response=JSONResponse({'detail':str(exc)},429)
        response.headers['Cache-Control']='no-store'
        response.headers['X-Content-Type-Options']='nosniff'
        response.headers['Referrer-Policy']='no-referrer'
        response.headers['Content-Security-Policy']="default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid(_request,_exc):return JSONResponse({'detail':'请检查填写内容。'},422)

    @app.exception_handler(IdentityError)
    async def account_error(_request,exc):return JSONResponse({'detail':str(exc)},400)

    @app.exception_handler(AccessDenied)
    async def denied(_request,exc):return JSONResponse({'detail':str(exc)},403)

    @app.exception_handler(StoreError)
    async def storage_error(_request,_exc):return JSONResponse({'detail':'服务资料暂时不可用，请稍后再试。'},503)

    from sqlcipher3 import dbapi2 as sql
    app.add_exception_handler(sql.Error, storage_error)
    app.add_exception_handler(OSError, storage_error)

    @app.get('/health')
    def health():
        with store.transaction():pass
        if app.state.maintenance_failed: raise HTTPException(503, '数据保留清理需要处理。')
        return {'status':'ready','service':'inkrealm-cloud','schema':1}

    @app.post('/v1/accounts/register',status_code=202)
    def register(payload:Login):
        identity.register(payload.email,payload.password)
        return {'message':'若地址可用，将发送验证邮件。'}

    @app.post('/v1/accounts/verify')
    def verify(payload:Action):
        identity.consume_action(payload.token,'verify');return {'verified':True}

    @app.post('/v1/accounts/resend-verification',status_code=202)
    def resend(payload:Email):
        identity.resend_verification(payload.email)
        return {'message':'若账号符合条件，将发送新的验证邮件。'}

    @app.post('/v1/accounts/login')
    def login(payload:Login):return identity.login(payload.email,payload.password)

    @app.post('/v1/accounts/password/reset-request',status_code=202)
    def reset_request(payload:Email):
        identity.request_reset(payload.email);return {'message':'若账号符合条件，将发送重置邮件。'}

    @app.post('/v1/accounts/password/reset')
    def reset(payload:Reset):
        identity.consume_action(payload.token,'reset',payload.password);return {'changed':True}

    @app.post('/v1/me/mfa')
    def mfa(payload:MFA,authorization:str|None=Header(default=None)):
        identity.verify_mfa(bearer(authorization),payload.code);return {'verified':True}

    @app.get('/v1/me')
    def profile(authorization:str|None=Header(default=None)):
        with store.transaction() as db:
            user,_session=identity.current(db,bearer(authorization))
            return {'id':user['id'],'email':user['email'],'roles':json.loads(user['roles'])}

    @app.get('/v1/me/sessions')
    def sessions(authorization:str|None=Header(default=None)):
        with store.transaction() as db:
            user,current=identity.current(db,bearer(authorization))
            rows=db.execute('SELECT id,expires,revoked FROM sessions WHERE user_id=? ORDER BY expires DESC LIMIT 100',
                            (user['id'],)).fetchall()
            return {'items':[dict(row)|{'current':row['id']==current['id']} for row in rows]}

    @app.post('/v1/me/logout')
    def logout(authorization:str|None=Header(default=None)):
        with store.transaction() as db:
            user,session=identity.current(db,bearer(authorization))
            db.execute('UPDATE sessions SET revoked=1 WHERE id=?',(session['id'],))
            store.audit(db,user['id'],'session.revoked',session['id'])
        return {'revoked':True}

    @app.post('/v1/me/deletion')
    def delete_account(payload:ConfirmPassword,authorization:str|None=Header(default=None)):
        from cloud.erasure import write_record, purge
        token=bearer(authorization);identity.limit('delete:'+token,5,300)
        with store.transaction() as db:
            user,_session=identity.current(db,token)
            if not password_matches(payload.password,user['password_hash']):raise IdentityError('密码不正确。')
            if json.loads(user['roles']):raise HTTPException(409,'管理账号请先完成职责交接并移除管理角色。')
            # The durable tombstone is written before deleting rows. Restart replays it after a crash.
            receipt=write_record(store,user['id'])
            purge(db,user['id'])
        return {'deleted':True,'receipt':receipt,'local_books_untouched':True}

    @app.delete('/v1/me/sessions/{session_id}')
    def revoke(session_id:str=PathParam(pattern=r'^[0-9a-f]{32}$'),authorization:str|None=Header(default=None)):
        with store.transaction() as db:
            user,_session=identity.current(db,bearer(authorization))
            changed=db.execute('UPDATE sessions SET revoked=1 WHERE id=? AND user_id=?',(session_id,user['id'])).rowcount
            if changed:store.audit(db,user['id'],'session.revoked',session_id)
        return {'revoked':True}

    @app.post('/v1/accounts/password/change')
    def change(payload:ChangePassword,authorization:str|None=Header(default=None)):
        token=bearer(authorization)
        identity.limit('change:'+token,5,300)
        encoded=password_hash(payload.new_password)
        with store.transaction() as db:
            user,_session=identity.current(db,token)
            if not password_matches(payload.old_password,user['password_hash']):raise IdentityError('密码不正确。')
            db.execute('UPDATE accounts SET password_hash=?,revision=revision+1 WHERE id=?',(encoded,user['id']))
            db.execute('UPDATE sessions SET revoked=1 WHERE user_id=?',(user['id'],))
            db.execute('UPDATE actions SET used=1 WHERE user_id=?',(user['id'],))
            store.audit(db,user['id'],'account.password_changed',user['id'])
        return {'changed':True,'login_required':True}

    @app.get('/v1/admin/audit')
    def audit(authorization:str|None=Header(default=None)):
        with store.transaction() as db:
            identity.authorize(db,bearer(authorization),'audit.read')
            return {'items':[dict(row) for row in db.execute('SELECT * FROM audit ORDER BY sequence DESC LIMIT 100')]}

    @app.get('/v1/admin/accounts')
    def accounts(authorization:str|None=Header(default=None)):
        with store.transaction() as db:
            identity.authorize(db,bearer(authorization),'account.manage')
            return {'items':[dict(row) for row in db.execute(
                'SELECT id,email,verified,disabled,roles,revision FROM accounts ORDER BY created DESC LIMIT 100')]}

    @app.put('/v1/admin/accounts/{user_id}/roles')
    def set_roles(payload:Roles,user_id:str=PathParam(pattern=r'^[0-9a-f]{32}$'),authorization:str|None=Header(default=None)):
        roles=set(payload.roles)
        if not roles.issubset(ROLE_CAPABILITIES):raise HTTPException(422,'管理角色无效。')
        with store.transaction() as db:
            actor=identity.authorize(db,bearer(authorization),'role.manage')
            target=db.execute('SELECT * FROM accounts WHERE id=? AND verified=1 AND disabled=0',(user_id,)).fetchone()
            if not target:raise HTTPException(404,'未找到已验证账号。')
            if 'administrator' in json.loads(target['roles']) and 'administrator' not in roles:
                others=db.execute('SELECT roles FROM accounts WHERE id!=? AND verified=1 AND disabled=0',(user_id,)).fetchall()
                if not any('administrator' in json.loads(row['roles']) for row in others):
                    raise HTTPException(409,'不能移除最后一个系统管理员。')
            db.execute('UPDATE accounts SET roles=?,revision=revision+1 WHERE id=?',(json.dumps(sorted(roles)),user_id))
            db.execute('UPDATE sessions SET revoked=1 WHERE user_id=?',(user_id,))
            store.audit(db,actor['id'],'account.roles_changed',user_id)
        return {'changed':True,'login_required':True}

    @app.post('/v1/me/mfa/enroll')
    def enroll(payload:ConfirmPassword,authorization:str|None=Header(default=None)):
        token=bearer(authorization);identity.limit('enroll:'+token,5,300)
        with store.transaction() as db:
            user,_session=identity.current(db,token)
            if not password_matches(payload.password,user['password_hash']):raise IdentityError('密码不正确。')
            if not json.loads(user['roles']) or user['totp_counter']>=0:
                raise HTTPException(409,'此账号不需要绑定，或已绑定验证器。')
            secret=user['totp_secret'] or os.urandom(20)
            db.execute('UPDATE accounts SET totp_secret=? WHERE id=?',(secret,user['id']))
            store.audit(db,user['id'],'account.mfa_enrollment_started',user['id'])
            return {'provisioning_uri':TOTP(secret,6,SHA1(),30).get_provisioning_uri(user['email'],'InkRealm')}

    @app.post('/v1/admin/backups',status_code=201)
    def backup(authorization:str|None=Header(default=None)):
        with store.transaction() as db:
            actor=identity.authorize(db,bearer(authorization),'backup.manage')
            actor_id=actor['id']
        path=store.backup()
        with store.transaction() as db:store.audit(db,actor_id,'backup.created',path.stem)
        return {'id':path.stem,'encrypted':True}

    from cloud.content import content_router
    app.include_router(content_router(store,identity))
    from cloud.releases import release_router
    from engine.update_protocol import UpdateError
    app.add_exception_handler(UpdateError,storage_error)
    app.include_router(release_router(store,identity))
    from cloud.privacy import privacy_router
    app.include_router(privacy_router(store,identity))
    from cloud.improvement import improvement_router
    app.include_router(improvement_router(store,identity))
    app.mount('/join',StaticFiles(directory=Path(__file__).resolve().parents[1]/'cloud'/'public'/'join',html=True),name='join')
    app.mount('/admin',StaticFiles(directory=Path(__file__).resolve().parents[1]/'admin',html=True),name='admin')
    app.mount('/account',StaticFiles(directory=Path(__file__).resolve().parents[1]/'cloud'/'public'/'account',html=True),name='account')

    return app
