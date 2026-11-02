"""Optional signed updater transport. Downloads never carry a cloud account token."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import sys
import threading
import time

from fastapi import APIRouter, HTTPException
import httpx
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictStr
from engine.secure_storage import atomic_write
from engine.portable_update import PortableUpdate, safe, atomic
from engine.update_protocol import UpdateError, canonical, verify_policy, verify_manifest
from engine import update_trust
from engine.version import APP_VERSION


class UpdatePreferences(BaseModel):
    model_config=ConfigDict(extra='forbid')
    auto_check: StrictBool
    auto_download: StrictBool
    install_on_exit: StrictBool
    channel: StrictStr=Field(pattern=r'^(stable|preview)$')


class UIHealth(BaseModel):
    version: StrictStr=Field(max_length=50)


class UpdateService:
    def __init__(self,bridge,*,root=None,roots=None,gate=lambda:True,cancel=lambda:None):
        self.bridge=bridge
        self.root=Path(root) if root else Path(sys.executable).parent if getattr(sys,'frozen',False) else None
        self.roots=update_trust.ROOT_KEYS if roots is None else roots
        self.gate=gate;self.cancel=cancel;self.lock=threading.RLock();self.running=False;self.progress=0;self.error=''
        self.defaults={'auto_check':True,'auto_download':True,'install_on_exit':False,'channel':'stable'}

    def _read(self):
        _path,protector=self.bridge._path();path=self.bridge.directory/'updates.enc'
        if not path.exists():return {'preferences':dict(self.defaults)}
        value=json.loads(protector.unprotect(path.read_bytes()))
        if value.get('origin')!=self.bridge.origin:return {'preferences':dict(self.defaults)}
        return value

    def _save(self,value):
        _path,protector=self.bridge._path();value['origin']=self.bridge.origin
        atomic_write(self.bridge.directory/'updates.enc',protector.protect(json.dumps(value,ensure_ascii=False).encode()))

    def enabled(self):
        return bool(self.root and self.roots and self.bridge.origin and
                    (self.root/'portable.json').is_file() and (self.root/'inkrealm-update.exe').is_file())
    def updater(self):return PortableUpdate(self.root,self.roots,update_trust.ROOT_THRESHOLD)

    def status(self):
        with self.lock:
            value=self._read();manifest=(value.get('release') or {}).get('signed')
            state=self.updater().state() if self.enabled() else None
            return {'configured':self.enabled(),'current_version':APP_VERSION,'preferences':value['preferences'],
                    'release':manifest,'running':self.running,'downloaded_bytes':self.progress,'error':self.error,
                    'state':state['state'] if state else 'idle','last_checked':value.get('last_checked')}

    def preferences(self,payload):
        with self.lock:
            if self.running:raise UpdateError('请等待当前下载结束后再修改更新方式。')
            value=self._read()
            if value['preferences']['channel']!=payload.channel:
                if self.enabled():self.updater().discard_prepared()
                value.pop('release',None)
            value['preferences']=payload.model_dump();self._save(value)
        return self.status()

    def _verified(self,value,release=None):
        now=int(time.time())
        if now<value.get('last_verified_time',0)-300:raise UpdateError('电脑时间明显回退，请校准时间后重试。')
        policy_envelope=self.bridge.request('GET','/v1/public/update-trust')
        policy=verify_policy(policy_envelope,self.roots,now,minimum_sequence=value.get('trust_sequence',0),threshold=update_trust.ROOT_THRESHOLD)
        channel=value['preferences']['channel']
        envelope=release or self.bridge.request('GET','/v1/public/releases?channel='+channel).get('release')
        if envelope:
            prior=value.get('high_water',{}).get(channel,{'sequence':0})
            manifest=verify_manifest(envelope,policy,now,channel=channel,current_version=APP_VERSION,
                                     minimum_sequence=prior['sequence'],installing=False)
            digest=hashlib.sha256(canonical(envelope)).hexdigest()
            if manifest.sequence==prior['sequence'] and prior.get('digest')!=digest:raise UpdateError('同一发布序号出现不同内容，已停止更新。')
            value.setdefault('high_water',{})[channel]={'sequence':manifest.sequence,'digest':digest}
            # Version is used only after signature verification.
            if tuple(map(int,manifest.version.split('.'))) <= tuple(map(int,APP_VERSION.split('.'))):envelope=None
        value.update(trust_sequence=policy.sequence,last_verified_time=now,last_checked=now,policy=policy_envelope,release=envelope)
        return value

    def check(self):
        if not self.enabled():return self.status()
        with self.lock:
            if self.running:raise UpdateError('更新包正在下载。')
            value=self._verified(self._read())
            state=self.updater().state()
            if state and state['state']=='prepared' and state['manifest']['signed']['release_id']!=((value.get('release') or {}).get('signed') or {}).get('release_id'):
                self.updater().discard_prepared()
            self._save(value);self.error=''
        return self.status()

    def download(self):
        with self.lock:
            if not self.enabled():raise UpdateError('自动更新尚未开放。')
            if self.running:return self.status()
            value=self._read()
            if not value.get('release'):raise UpdateError('请先检查新版本。')
            self.running=True;self.progress=0;self.error=''
        threading.Thread(target=self._download,args=(value,),daemon=True).start()
        return self.status()

    def _download(self,value):
        try:
            updater=self.updater();release=value['release']['signed']
            if shutil.disk_usage(self.root).free<release['size']*4+50_000_000:raise UpdateError('空间不足，未开始下载。')
            target=safe(updater.area/'download.zip');temporary=safe(updater.area/'download.part')
            digest=hashlib.sha256();size=0
            with httpx.Client(transport=self.bridge.transport,timeout=30,follow_redirects=False,trust_env=False) as client:
                with client.stream('GET',self.bridge.origin+'/v1/public/releases/'+release['release_id']+'/artifact') as response:
                    if response.status_code!=200:raise UpdateError('版本已暂停或下载暂不可用。')
                    with temporary.open('wb') as stream:
                        for chunk in response.iter_bytes(1024*1024):
                            size+=len(chunk)
                            if size>release['size']:raise UpdateError('下载体积超过已签名清单。')
                            stream.write(chunk);digest.update(chunk)
                            with self.lock:self.progress=size
                        stream.flush();os.fsync(stream.fileno())
            if size!=release['size'] or digest.hexdigest()!=release['sha256']:raise UpdateError('下载不完整或校验失败，请重试。')
            os.replace(temporary,target)
            # Refresh revocation and publication immediately before preparing the transaction.
            current=self.bridge.request('GET','/v1/public/releases/'+release['release_id'])
            if canonical(current)!=canonical(value['release']):raise UpdateError('发布内容已改变，请重新检查。')
            with self.lock:
                value=self._verified(self._read(),current);self._save(value)
                updater.prepare(target,current,value['policy'],APP_VERSION)
        except (UpdateError,HTTPException,httpx.HTTPError,OSError,ValueError):
            with self.lock:self.error='更新未准备完成。请检查网络、磁盘空间或稍后重试；当前作品未改动。'
        finally:
            with self.lock:self.running=False

    def authorize_install(self):
        with self.lock:
            if not self.enabled() or self.running:raise UpdateError('更新尚未准备好。')
            state=self.updater().state()
            if not state or state['state']!='prepared':raise UpdateError('更新尚未准备好。')
            release=state['manifest']['signed']
            current=self.bridge.request('GET','/v1/public/releases/'+release['release_id'])
            if canonical(current)!=canonical(state['manifest']):raise UpdateError('发布状态已改变，请重新检查。')
            value=self._verified(self._read(),current);self._save(value)
            if not self.gate():raise UpdateError('还有写作任务或模型调用未结束，请先处理后再更新。')
            ticket=secrets.token_hex(32)
            try:
                atomic(self.updater().area/'restart-ticket.json',canonical({'digest':hashlib.sha256(ticket.encode()).hexdigest(),
                     'expires':int(time.time())+90,'release_id':release['release_id']}))
            except BaseException:self.cancel();raise
            return {'ticket':ticket}


def update_router(bridge,gate=lambda:True,cancel=lambda:None):
    router=APIRouter(prefix='/updates');service=UpdateService(bridge,gate=gate,cancel=cancel)

    @router.get('/status')
    def status():return service.status()
    @router.put('/preferences')
    def preferences(payload:UpdatePreferences):return service.preferences(payload)
    @router.post('/check')
    def check():return service.check()
    @router.post('/download')
    def download():return service.download()
    @router.post('/authorize-install')
    def authorize():return service.authorize_install()
    @router.post('/cancel-install')
    def cancel_install():
        service.cancel()
        if service.enabled():
            path=safe(service.updater().area/'restart-ticket.json')
            if path.exists():path.unlink()
        return {'cancelled':True}
    @router.post('/health')
    def health(payload:UIHealth):
        if not service.enabled():return {'accepted':False}
        return {'accepted':service.updater().accept_health(payload.version,APP_VERSION,unlocked=True)}
    return router
