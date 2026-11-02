"""Public notices with encrypted local reading state; no account token on requests."""
import base64
import json
import time
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, StrictStr
from engine.secure_storage import atomic_write
from cloud.contracts import Announcement


class ReadNotice(BaseModel):
    notice_id: StrictStr = Field(pattern=r'^[a-zA-Z0-9_-]{1,64}$')


def content_router(bridge):
    router=APIRouter()

    def read():
        _path,protector=bridge._path();path=bridge.directory/'notices.enc'
        if not path.exists():return {'items':[],'read':{}}
        value=json.loads(protector.unprotect(path.read_bytes()))
        return value if value.get('origin')==bridge.origin else {'items':[],'read':{}}

    def save(value):
        _path,protector=bridge._path()
        atomic_write(bridge.directory/'notices.enc',protector.protect(json.dumps(value,ensure_ascii=False).encode()))

    def present(value,offline):
        now=max(time.time(),value.get('server_time',0)+max(0,time.time()-value.get('synced_at',time.time())))
        items=[]
        for item in value['items']:
            notice=Announcement.model_validate(item)
            if notice.expires_at.timestamp()<=now:continue
            marker=value.get('read',{}).get(notice.id,0)
            items.append(item|{'read':bool(marker) and (not notice.important_correction or marker>=notice.revision)})
        return {'items':items,'offline':offline,'synced_at':value.get('synced_at'), 'configured':bool(bridge.origin)}

    @router.get('/notices')
    def cached():
        if not bridge.origin:return {'items':[],'offline':True,'synced_at':None,'configured':False}
        with bridge.lock:return present(read(),True)

    @router.post('/notices/refresh')
    def refresh():
        if not bridge.origin:return {'items':[],'offline':True,'synced_at':None,'configured':False}
        with bridge.lock:
            value=read()
            try:
                data=bridge.request('GET','/v1/public/announcements',etag=value.get('etag'))
                if data.get('not_modified'):
                    value['synced_at']=time.time();save(value)
                    return present(value,False)
                items=[Announcement.model_validate(item).model_dump(mode='json') for item in data['items']]
                if len(items)>200:raise ValueError()
                value.update(items=items,origin=bridge.origin,synced_at=time.time(),server_time=data['server_time'],etag=data.get('_etag'))
                save(value)
                return present(value,False)
            except HTTPException:return present(value,True)
            except (ValueError,KeyError,TypeError):raise HTTPException(502,'公告内容暂时不可用。') from None

    @router.post('/notices/read')
    def mark_read(payload:ReadNotice):
        with bridge.lock:
            value=read();notice=next((item for item in value['items'] if item['id']==payload.notice_id),None)
            if not notice:raise HTTPException(404,'公告已更新，请刷新。')
            value.setdefault('read',{})[notice['id']]=notice['revision'];save(value)
            return {'saved':True}

    @router.get('/community')
    def community():
        # Community images are never cached offline: this avoids showing an expired invitation.
        result=bridge.request('GET','/v1/public/community')
        return result

    @router.get('/community/{doc_id}/{revision}/image')
    def image(doc_id:str,revision:int):
        import re
        import httpx
        if not re.fullmatch('[a-zA-Z0-9_-]{1,64}',doc_id) or revision<1:raise HTTPException(422,'群入口无效。')
        if not bridge.origin:raise HTTPException(503,'交流群尚未开放。')
        try:
            with httpx.Client(transport=bridge.transport,timeout=15,follow_redirects=False,trust_env=False) as client:
                with client.stream('GET',bridge.origin+f'/v1/public/community/{doc_id}/{revision}/image') as response:
                    if response.status_code!=200 or response.headers.get('content-type')!='image/png':raise ValueError()
                    data=bytearray()
                    for chunk in response.iter_bytes():
                        data.extend(chunk)
                        if len(data)>300000:raise ValueError()
            if not data.startswith(b'\x89PNG\r\n\x1a\n'):raise ValueError()
            return {'image_base64':base64.b64encode(data).decode()}
        except (httpx.HTTPError,ValueError):raise HTTPException(503,'群码已更新或暂时不可用，请刷新。') from None

    return router
