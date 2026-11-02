"""Public editorial content. Plain text only; publication is revision-checked."""
import base64
from datetime import datetime, timezone
import io
import json
from typing import Literal
import uuid

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import Response, JSONResponse
import hashlib
from pydantic import AwareDatetime, Field, StrictBool, StrictInt, StrictStr
from PIL import Image, UnidentifiedImageError
from cloud.contracts import Announcement, Contract, Identifier


class NoticeEdit(Contract):
    expected_revision: StrictInt = Field(ge=0)
    notice: Announcement
    state: Literal['draft', 'published', 'withdrawn']


class CommunityEdit(Contract):
    expected_revision: StrictInt = Field(ge=0)
    name: StrictStr = Field(min_length=1, max_length=80)
    purpose: StrictStr = Field(default='交流写作与软件使用', max_length=240)
    state: Literal['draft', 'published', 'paused', 'full']
    expires_at: AwareDatetime
    verified_at: AwareDatetime | None = None
    scanned_confirmed: StrictBool = False
    priority: StrictInt = Field(default=0, ge=0, le=100)
    image_base64: StrictStr = Field(min_length=4, max_length=400000)


def image_data(encoded):
    try:
        raw = base64.b64decode(encoded, validate=True)
        if len(raw) > 300000: raise ValueError()
        with Image.open(io.BytesIO(raw)) as image:
            if image.format not in ('PNG', 'JPEG') or min(image.size) < 64 or max(image.size) > 1600:
                raise ValueError()
            image.load()
            output = io.BytesIO()
            image.convert('RGB').save(output, format='PNG')
        if output.tell() > 300000: raise ValueError()
        return base64.b64encode(output.getvalue()).decode()
    except (ValueError, OSError, UnidentifiedImageError, Image.DecompressionBombError):
        raise HTTPException(422, '请上传 64–1600 像素且小于 300 KB 的 PNG 或 JPG 群码。') from None


def save_document(db, store, kind, doc_id, expected, state, payload, actor, now):
    row = db.execute('SELECT revision,payload,state FROM documents WHERE kind=? AND id=?', (kind,doc_id)).fetchone()
    if (row['revision'] if row else 0) != expected: raise HTTPException(409, '内容已被修改，请刷新后再编辑。')
    revision = expected + 1
    if row:
        db.execute('INSERT INTO documents VALUES (?,?,?,?,?,?,?,?)',
                   (kind+'_revision',doc_id+'-'+str(expected),'',expected,row['state'],row['payload'],now,now))
    db.execute('INSERT INTO documents VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(kind,id) DO UPDATE SET revision=excluded.revision,state=excluded.state,payload=excluded.payload,updated=excluded.updated',
               (kind,doc_id,'',revision,state,json.dumps(payload,ensure_ascii=False),now,now))
    store.audit(db,actor,kind+'.'+state,doc_id,now=now)
    return revision


def content_router(store, identity):
    from cloud.app import bearer
    router = APIRouter()

    @router.get('/v1/public/announcements')
    def notices(request:Request):
        now = identity.clock(); result = []
        with store.transaction() as db:
            for row in db.execute("SELECT payload FROM documents WHERE kind='notice' AND state='published' ORDER BY updated DESC LIMIT 200"):
                value = Announcement.model_validate_json(row['payload'])
                if value.published_at.timestamp() <= now < value.expires_at.timestamp(): result.append(value.model_dump(mode='json'))
        etag='"'+hashlib.sha256(json.dumps(result,sort_keys=True).encode()).hexdigest()+'"'
        if request.headers.get('if-none-match')==etag:return Response(status_code=304,headers={'ETag':etag})
        return JSONResponse({'items':result, 'server_time':now},headers={'ETag':etag})

    @router.get('/v1/admin/announcements')
    def list_notices(authorization:str|None=Header(default=None)):
        with store.transaction() as db:
            identity.authorize(db,bearer(authorization),'announcement.edit')
            return {'items':[{'state':row['state'],'notice':json.loads(row['payload'])} for row in db.execute("SELECT * FROM documents WHERE kind='notice' ORDER BY updated DESC LIMIT 200")]}

    @router.put('/v1/admin/announcements/{doc_id}')
    def edit_notice(doc_id:Identifier, payload:NoticeEdit, authorization:str|None=Header(default=None)):
        if payload.notice.id != doc_id or payload.notice.revision != payload.expected_revision+1:
            raise HTTPException(422,'公告编号或修订号不一致。')
        with store.transaction() as db:
            actor = identity.authorize(db,bearer(authorization),'announcement.edit')
            old = db.execute("SELECT state FROM documents WHERE kind='notice' AND id=?",(doc_id,)).fetchone()
            if payload.state != 'draft' or old and old['state'] == 'published':
                identity.authorize(db,bearer(authorization),'announcement.publish')
            if payload.notice.release_id:
                release = db.execute("SELECT 1 FROM documents WHERE kind='release' AND id=?",(payload.notice.release_id,)).fetchone()
                if not release: raise HTTPException(409,'更新公告必须关联已经建立的真实发布记录。')
            revision = save_document(db,store,'notice',doc_id,payload.expected_revision,payload.state,
                                     payload.notice.model_dump(mode='json'),actor['id'],identity.clock())
        return {'revision':revision}

    @router.get('/v1/admin/content/{kind}/{doc_id}/history')
    def history(kind:Literal['notice','community'],doc_id:Identifier,authorization:str|None=Header(default=None)):
        with store.transaction() as db:
            identity.authorize(db,bearer(authorization),'announcement.edit' if kind=='notice' else 'community.edit')
            prefix=doc_id+'-'
            rows=db.execute('SELECT revision,state,payload,updated FROM documents WHERE kind=? AND substr(id,1,?)=? ORDER BY revision DESC LIMIT 100',
                            (kind+'_revision',len(prefix),prefix)).fetchall()
            return {'items':[{'revision':r['revision'],'state':r['state'],'content':json.loads(r['payload']),'updated':r['updated']} for r in rows]}

    def available():
        now=identity.clock(); result=[]
        with store.transaction() as db:
            for row in db.execute("SELECT * FROM documents WHERE kind='community' AND state='published'"):
                value=json.loads(row['payload'])
                if value['verified_at'] <= now < value['expires_at']:
                    result.append(value|{'id':row['id'],'revision':row['revision']})
        return sorted(result,key=lambda item:(item['priority'],item['id']))

    @router.get('/v1/public/community')
    def community():
        values=available()
        return {'state':'available' if values else 'refreshing', 'join_url':store.settings.public_origin.rstrip('/')+'/join/',
                'items':[{key:value for key,value in item.items() if key!='image_base64'} for item in values],
                'server_time':identity.clock()}

    @router.get('/v1/public/community/{doc_id}/{revision}/image')
    def image(doc_id:Identifier,revision:int):
        for item in available():
            if item['id']==doc_id and item['revision']==revision:
                return Response(base64.b64decode(item['image_base64']),media_type='image/png')
        raise HTTPException(404,'群码已更新或停用，请刷新入群页面。')

    @router.get('/v1/public/community/fixed-code')
    def fixed_code():
        import qrcode
        output=io.BytesIO()
        qrcode.make(store.settings.public_origin.rstrip('/')+'/join/').save(output,format='PNG')
        return Response(output.getvalue(),media_type='image/png')

    @router.get('/v1/admin/community')
    def list_community(authorization:str|None=Header(default=None)):
        with store.transaction() as db:
            identity.authorize(db,bearer(authorization),'community.edit')
            result=[]
            for row in db.execute("SELECT * FROM documents WHERE kind='community' ORDER BY updated DESC LIMIT 100"):
                value=json.loads(row['payload'])
                result.append(value|{'id':row['id'],'revision':row['revision'],'state':row['state'],
                                     'expires_in_hours':round((value['expires_at']-identity.clock())/3600,1)})
            return {'items':result}

    @router.put('/v1/admin/community/{doc_id}')
    def edit_community(doc_id:Identifier,payload:CommunityEdit,authorization:str|None=Header(default=None)):
        with store.transaction() as db:
            actor=identity.authorize(db,bearer(authorization),'community.edit')
            now=identity.clock()
            if payload.state=='published' and (not payload.scanned_confirmed or not payload.verified_at
                    or payload.verified_at.timestamp()>now or payload.verified_at.timestamp()>payload.expires_at.timestamp()
                    or payload.expires_at.timestamp()<=now):
                raise HTTPException(422,'发布前请填写有效期，并用手机试扫后确认。')
            value={'name':payload.name,'purpose':payload.purpose,'priority':payload.priority,
                   'expires_at':payload.expires_at.timestamp(),
                   'verified_at':payload.verified_at.timestamp() if payload.verified_at else 0,
                   'image_base64':image_data(payload.image_base64)}
            revision=save_document(db,store,'community',doc_id,payload.expected_revision,payload.state,value,actor['id'],now)
        return {'revision':revision}

    return router
