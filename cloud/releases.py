"""Release staging is offline; the web role can only publish verified staged artifacts."""
import json
from pathlib import Path
import shutil
from typing import Literal
from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import FileResponse
from pydantic import Field, StrictBool, StrictInt, StrictStr
from cloud.contracts import Contract, Identifier
from cloud.store import safe_path
from engine.update_protocol import verify_policy, verify_manifest, validate_archive, UpdateError, canonical
from engine import update_trust


class ReleaseState(Contract):
    expected_revision: StrictInt=Field(ge=1)
    state: Literal['published','paused','withdrawn']
    reviewed: StrictBool=False
    evidence: StrictStr=Field(min_length=1,max_length=1000)


def trust_policy(store,now):
    path=safe_path(store.root/'releases'/'trust.json')
    if not path.is_file():raise UpdateError('尚未配置签名发布。')
    envelope=json.loads(path.read_text('utf-8'))
    return envelope,verify_policy(envelope,update_trust.ROOT_KEYS,now,threshold=update_trust.ROOT_THRESHOLD)


def stage_release(store,archive,manifest_file,now):
    """Operator-owned files only. Never accepts a path from a public HTTP request."""
    envelope=json.loads(Path(manifest_file).read_text('utf-8'))
    _policy,policy=trust_policy(store,now)
    value=verify_manifest(envelope,policy,now,channel=envelope['signed']['channel'],current_version='0.0.0')
    validate_archive(Path(archive),value)
    directory=safe_path(store.root/'releases');directory.mkdir(exist_ok=True)
    target=safe_path(directory/(value.release_id+'.zip'))
    if target.exists():raise UpdateError('该发布包已存在，禁止覆盖。')
    with store.transaction() as db:
        for row in db.execute("SELECT payload FROM documents WHERE kind='release'"):
            old=json.loads(row['payload'])['envelope']['signed']
            if old['channel']==value.channel and old['sequence']>=value.sequence:raise UpdateError('发布序号必须递增。')
        # Exclusive copy means retries cannot replace an artifact already under review.
        with Path(archive).open('rb') as source,target.open('xb') as destination:shutil.copyfileobj(source,destination,1024*1024)
        validate_archive(target,value)
        db.execute('INSERT INTO documents VALUES (?,?,?,?,?,?,?,?)',
            ('release',value.release_id,'',1,'draft',json.dumps({'envelope':envelope,'evidence':''}),now,now))
        store.audit(db,'operator','release.staged',value.release_id,now=now)
    return value.release_id


def release_router(store,identity):
    from cloud.app import bearer
    router=APIRouter()

    def active(row,policy):
        if not row or row['state']!='published':raise HTTPException(404,'版本尚未发布、已暂停或已撤回。')
        envelope=json.loads(row['payload'])['envelope']
        value=verify_manifest(envelope,policy,identity.clock(),channel=envelope['signed']['channel'],current_version='0.0.0')
        return envelope,value

    @router.get('/v1/public/update-trust')
    def public_trust():return trust_policy(store,identity.clock())[0]

    @router.get('/v1/public/releases')
    def latest(channel:Literal['stable','preview']='stable'):
        _envelope,policy=trust_policy(store,identity.clock());values=[]
        with store.transaction() as db:
            for row in db.execute("SELECT * FROM documents WHERE kind='release' AND state='published'"):
                try:
                    envelope,value=active(row,policy)
                    if value.channel==channel:values.append((value.sequence,envelope))
                except UpdateError:continue
        return {'release':max(values,key=lambda item:item[0])[1] if values else None}

    @router.get('/v1/public/releases/{release_id}')
    def release(release_id:Identifier):
        _envelope,policy=trust_policy(store,identity.clock())
        with store.transaction() as db:
            row=db.execute("SELECT * FROM documents WHERE kind='release' AND id=?",(release_id,)).fetchone()
            return active(row,policy)[0]

    @router.get('/v1/public/releases/{release_id}/artifact')
    def artifact(release_id:Identifier):
        envelope=release(release_id)
        path=safe_path(store.root/'releases'/(release_id+'.zip'))
        if not path.is_file() or path.stat().st_size!=envelope['signed']['size']:raise HTTPException(503,'下载包暂不可用。')
        return FileResponse(path,media_type='application/zip',filename='InkRealm-update.zip')

    @router.get('/v1/admin/releases')
    def releases(authorization:str|None=Header(default=None)):
        with store.transaction() as db:
            identity.authorize(db,bearer(authorization),'release.publish')
            return {'items':[{'id':row['id'],'revision':row['revision'],'state':row['state'],**json.loads(row['payload'])}
                            for row in db.execute("SELECT * FROM documents WHERE kind='release' ORDER BY updated DESC LIMIT 100")]}

    @router.put('/v1/admin/releases/{release_id}')
    def publish(release_id:Identifier,payload:ReleaseState,authorization:str|None=Header(default=None)):
        with store.transaction() as db:
            actor=identity.authorize(db,bearer(authorization),'release.publish' if payload.state=='published' else 'release.pause')
            row=db.execute("SELECT * FROM documents WHERE kind='release' AND id=?",(release_id,)).fetchone()
            if not row or row['revision']!=payload.expected_revision:raise HTTPException(409,'发布记录已变化，请刷新。')
            if row['state']=='withdrawn':raise HTTPException(409,'已撤回的版本不可重新发布，请建立新发布记录。')
            value=json.loads(row['payload'])
            if payload.state=='published':
                if not payload.reviewed:raise HTTPException(422,'请完成试装和恢复演练后确认。')
                _root,policy=trust_policy(store,identity.clock())
                manifest=verify_manifest(value['envelope'],policy,identity.clock(),channel=value['envelope']['signed']['channel'],current_version='0.0.0')
                validate_archive(safe_path(store.root/'releases'/(release_id+'.zip')),manifest)
            value['evidence']=payload.evidence
            db.execute('UPDATE documents SET state=?,revision=revision+1,payload=?,updated=? WHERE kind=? AND id=?',
                       (payload.state,json.dumps(value),identity.clock(),'release',release_id))
            store.audit(db,actor['id'],'release.'+payload.state,release_id,now=identity.clock())
        return {'revision':payload.expected_revision+1}

    return router
