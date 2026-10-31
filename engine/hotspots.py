"""Author-supplied dated material. Review declarations never certify external facts."""
from datetime import date
import json
import time
from typing import Annotated, Literal
from urllib.parse import urlsplit
from pydantic import Field, model_validator
from engine.memory_contract import Contract, Id, Text
from engine.library import LibraryError, RevisionConflict
from engine.skill_registry import canonical, digest

Year=Annotated[int,Field(ge=1,le=9999)]


class HotspotSource(Contract):
    name: Text
    url: Annotated[str,Field(min_length=1,max_length=2000)]
    excerpt: Annotated[str,Field(min_length=1,max_length=1000)]

    @model_validator(mode='after')
    def link(self):
        url=urlsplit(self.url)
        if url.scheme not in ('http','https') or not url.hostname or url.username or url.password:
            raise ValueError('来源须为不含账号口令的 HTTP(S) 链接。')
        return self


class HotspotContent(Contract):
    title: Annotated[str,Field(min_length=1,max_length=200)]
    kind: Literal['event','meme']
    observation: Text
    occurred_on: str | None = None
    expires_at: Annotated[int,Field(ge=1)]
    verification: Literal['unverified','author_reviewed'] = 'unverified'
    verification_note: Text
    sources: Annotated[list[HotspotSource],Field(min_length=1,max_length=8)]
    era_from: Year
    era_to: Year
    genres: Annotated[list[Text],Field(min_length=1,max_length=16)]
    adaptation_note: Text
    remote_processing_allowed: bool = False

    @model_validator(mode='after')
    def bounds(self):
        if self.era_to<self.era_from:raise ValueError('适用年代范围无效。')
        if self.occurred_on is not None:date.fromisoformat(self.occurred_on)
        if self.verification=='author_reviewed' and self.occurred_on is None:raise ValueError('核对后须记录发生或观察到该热梗的日期。')
        if len(self.genres)!=len(set(self.genres)):raise ValueError('题材不能重复。')
        return self


class SaveHotspot(Contract):
    request_id: Id
    parent_id: Id | None = None
    content: HotspotContent
    confirmed: bool = False


class WithdrawHotspot(Contract):
    request_id: Id
    reason: Text
    confirmed: bool = False


class HotspotChoice(Contract):
    ids: Annotated[list[Id],Field(min_length=1,max_length=3)]
    story_year: Year
    genre: Text
    selection_reason: Text

    @model_validator(mode='after')
    def distinct(self):
        if len(self.ids)!=len(set(self.ids)):raise ValueError('热点素材不能重复。')
        return self


class HotspotItem(Contract):
    id: Id
    content_hash: Annotated[str,Field(pattern=r'^[a-f0-9]{64}$')]
    recorded_at: Annotated[int,Field(ge=0)]
    content: HotspotContent


class HotspotContext(Contract):
    kind: Literal['external_dated_material_not_story_facts']
    selection: HotspotChoice
    items: Annotated[list[HotspotItem],Field(min_length=1,max_length=3)]


class Hotspots:
    def __init__(self,library,runtime,*,clock=time.time):self.library,self.runtime,self.clock=library,runtime,clock

    def _project(self,project):
        with self.library.connection() as db:self.library.project(db,project)

    def _read(self,db,project,key):
        row=db.execute("SELECT detail FROM lifecycle_events WHERE kind='hotspot_saved' AND entity=?",(key,)).fetchone()
        if not row:raise LibraryError('找不到热点素材版本。')
        value=json.loads(row['detail'])
        if value['project_id']!=project:raise LibraryError('热点素材不属于当前作品。')
        if digest(canonical(value['request']['content']))!=value['content_hash']:raise LibraryError('热点素材校验失败。')
        withdrawn=bool(db.execute("SELECT 1 FROM lifecycle_events WHERE kind='hotspot_withdrawn' AND entity=?",(key,)).fetchone())
        content=value['request']['content']
        reason='素材已撤回' if withdrawn else '素材已过期' if content['expires_at']<=self.clock() else '尚未由作者核对' if content['verification']!='author_reviewed' else None
        return {**value,'content':content,'active':reason is None,'inactive_reason':reason}

    def save(self,project,request):
        self._project(project);req=SaveHotspot.model_validate(request);payload=req.model_dump()
        if not req.confirmed:raise LibraryError('请确认来源摘录、时间、核实说明及适用范围。')
        with self.runtime._transaction() as db:
            if db.execute("SELECT 1 FROM lifecycle_events WHERE kind='hotspot_saved' AND entity=?",(req.request_id,)).fetchone():
                old=self._read(db,project,req.request_id)
                if old['request']!=payload:raise RevisionConflict('素材请求标识已经用于其他内容。')
                return {'id':req.request_id}
            if req.parent_id:self._read(db,project,req.parent_id)
            now=int(self.clock())
            if not now<req.content.expires_at<=now+366*86400:raise LibraryError('有效期须在当前时间之后，且不超过一年。')
            if req.content.occurred_on and date.fromisoformat(req.content.occurred_on)>date.fromtimestamp(now):raise LibraryError('尚未发生的事件不能记作已经发生。')
            self.runtime._event(db,'hotspot_saved',req.request_id,{'id':req.request_id,'project_id':project,'request':payload,
                'recorded_at':now,'content_hash':digest(canonical(payload['content'])),'source_access':'author_supplied_not_fetched'})
        return {'id':req.request_id}

    def list(self,project,offset=0):
        self._project(project)
        if type(offset) is not int or offset<0:raise LibraryError('分页范围无效。')
        with self.runtime._transaction() as db:
            where="kind='hotspot_saved' AND json_extract(detail,'$.project_id')=?"
            total=db.execute('SELECT count(*) FROM lifecycle_events WHERE '+where,(project,)).fetchone()[0]
            rows=db.execute('SELECT entity FROM lifecycle_events WHERE '+where+' ORDER BY sequence DESC LIMIT 20 OFFSET ?',(project,offset)).fetchall()
            return {'total':total,'offset':offset,'items':[self._read(db,project,r['entity']) for r in rows]}

    def withdraw(self,project,key,request):
        self._project(project);req=WithdrawHotspot.model_validate(request)
        if not req.confirmed:raise LibraryError('请确认撤回此版本并保留历史。')
        payload={'project':project,'id':key,'request':req.model_dump()}
        with self.runtime._transaction() as db:
            self._read(db,project,key)
            row=db.execute("SELECT detail FROM lifecycle_events WHERE kind='hotspot_withdraw_request' AND entity=?",(req.request_id,)).fetchone()
            if row:
                if json.loads(row['detail'])!=payload:raise RevisionConflict('撤回请求标识已使用。')
            else:
                self.runtime._event(db,'hotspot_withdrawn',key,payload)
                self.runtime._event(db,'hotspot_withdraw_request',req.request_id,payload)
        return {'id':key,'withdrawn':True}

    def context(self,project,request):
        self._project(project);req=HotspotChoice.model_validate(request);items=[]
        with self.runtime._transaction() as db:
            for key in req.ids:
                value=self._read(db,project,key);content=value['content']
                if not value['active']:raise LibraryError(value['inactive_reason'])
                if not content['remote_processing_allowed']:raise LibraryError('该素材尚未允许发送模型。')
                if not content['era_from']<=req.story_year<=content['era_to'] or date.fromisoformat(content['occurred_on']).year>req.story_year:
                    raise LibraryError('素材发生时间或适用年代与本场不匹配。')
                if req.genre not in content['genres']:raise LibraryError('素材题材范围与本场不匹配。')
                items.append({k:value[k] for k in ('id','content_hash','recorded_at','content')})
        return HotspotContext(kind='external_dated_material_not_story_facts',selection=req,items=items).model_dump()
