"""Versioned author annotations linking setups/payoffs to exact accepted prose.

This ledger is not character knowledge and does not certify narrative semantics.
"""
from datetime import datetime, timezone
import json
from typing import Annotated, Literal

from pydantic import Field, model_validator
from engine.library import LibraryError, RevisionConflict
from engine.memory_contract import Contract, Evidence, Id, Tick, Text


class SaveForeshadowing(Contract):
    request_id: Id
    tracking_id: Id
    parent_id: Id | None
    base_revision: Tick
    title: Annotated[str, Field(min_length=1, max_length=200, pattern=r'\S')]
    status: Literal['planned', 'open', 'partial', 'resolved', 'abandoned']
    setups: Annotated[list[Evidence], Field(max_length=32)]
    payoffs: Annotated[list[Evidence], Field(max_length=32)]
    first_chapter: Annotated[int, Field(ge=1, le=100000)] | None
    last_chapter: Annotated[int, Field(ge=1, le=100000)] | None
    reviewer: Annotated[str, Field(min_length=1, max_length=200, pattern=r'\S')]
    note: Text
    confirmed: bool

    @model_validator(mode='after')
    def coherent(self):
        if (self.first_chapter is None) != (self.last_chapter is None):
            raise ValueError('预计回收区间须同时填写起止章节。')
        if self.first_chapter is not None and self.last_chapter < self.first_chapter:
            raise ValueError('预计回收区间的结束不能早于开始。')
        if self.status in ('open', 'partial', 'resolved') and not self.setups:
            raise ValueError('已设置的伏笔需要正文设置证据。')
        if self.status in ('partial', 'resolved') and not self.payoffs:
            raise ValueError('标记回收需要正文回收证据。')
        if self.payoffs and not self.setups:
            raise ValueError('登记回收证据前须关联设置证据。')
        if self.status == 'planned' and (self.setups or self.payoffs):
            raise ValueError('已有正文证据时请选择已设置或回收状态。')
        for anchors in (self.setups, self.payoffs):
            keys=[(a.chapter_id,a.version_id,a.start,a.end) for a in anchors]
            if len(keys)!=len(set(keys)):raise ValueError('同类证据不能重复登记。')
        return self


class ForeshadowingStore:
    def __init__(self, library, runtime):
        self.library,self.runtime=library,runtime

    def _latest(self, db, project, key):
        self.library.identifier(key)
        row=db.execute("SELECT detail FROM lifecycle_events WHERE kind='foreshadowing_saved' AND entity=? ORDER BY sequence DESC LIMIT 1",(key,)).fetchone()
        if row is None:return None
        item=json.loads(row['detail'])
        if item['project_id']!=project:raise LibraryError('伏笔记录不属于该作品。')
        return item

    def _anchor(self, db, project, anchor, cache):
        key=(anchor['chapter_id'],anchor['version_id'])
        if key not in cache:
            if len(cache)>=32:cache.clear()
            row=db.execute('SELECT v.content_hash,c.title,c.position,h.version_id AS current_version FROM versions v JOIN chapters c ON c.id=v.chapter_id LEFT JOIN chapter_heads h ON h.chapter_id=c.id AND h.project_id=c.project_id WHERE v.project_id=? AND v.chapter_id=? AND v.id=?',(project,*key)).fetchone()
            if row is None:raise LibraryError('证据版本不属于该作品章节。')
            path=self.library.blob_path(project,row['content_hash'])
            try:size=path.stat().st_size
            except OSError as exc:raise LibraryError('正文文件缺失或不可读。') from exc
            if size>800000:raise LibraryError('单章超过伏笔审查上限，请先拆分章节。')
            try:text=self.library.read_blob(project,row['content_hash']).decode('utf-8')
            except UnicodeError as exc:raise LibraryError('伏笔证据需要 UTF-8 正文。') from exc
            if len(text)>200000:raise LibraryError('单章超过伏笔审查上限，请先拆分章节。')
            cache[key]=(dict(row),text)
        row,text=cache[key]
        if (anchor['text_hash']!=row['content_hash'] or not 0<=anchor['start']<anchor['end']<=len(text)
                or text[anchor['start']:anchor['end']]!=anchor['exact_quote']):
            raise LibraryError('证据原文、位置或 hash 不匹配。')
        return {'chapter_title':row['title'],'position':row['position'],
                'current':row['current_version']==anchor['version_id']}

    def _view(self, db, project, item, cache, *, summary=False):
        checks=[]
        for role in ('setups','payoffs'):
            for anchor in item['request'][role]:
                try:check=self._anchor(db,project,anchor,cache)
                except LibraryError as exc:check={'current':False,'error':str(exc)}
                checks.append({'role':role,**check,**({} if summary else {'source':anchor})})
        request=item['request']
        outside=[c for c in checks if c['role']=='payoffs' and c.get('position') is not None and request['first_chapter'] is not None and not request['first_chapter']<=c['position']<=request['last_chapter']]
        result={'tracking_id':request['tracking_id'],'version_id':request['request_id'],
                'title':request['title'],'status':request['status'],'created_at':item['created_at'],
                'first_chapter':request['first_chapter'],'last_chapter':request['last_chapter'],
                'setup_count':len(request['setups']),'payoff_count':len(request['payoffs']),
                'needs_review':any(not c['current'] for c in checks),'outside_window':bool(outside),
                'semantics_verified':False}
        if not summary:result.update(request=request,evidence=checks)
        return result

    def save(self, project, request):
        req=SaveForeshadowing.model_validate(request); payload=req.model_dump()
        if not req.confirmed:raise LibraryError('请确认已核对伏笔及其原文证据。')
        with self.runtime._transaction() as db, self.library.connection() as manuscript:
            manuscript.execute('BEGIN IMMEDIATE'); state=self.library.project(manuscript,project)
            old=db.execute("SELECT detail FROM lifecycle_events WHERE kind='foreshadowing_saved' AND json_extract(detail,'$.request.request_id')=?",(req.request_id,)).fetchone()
            if old:
                item=json.loads(old['detail'])
                if item['project_id']!=project or item['request']!=payload:raise RevisionConflict('伏笔请求标识已用于其他内容。')
                return self._view(manuscript,project,item,{})
            latest=self._latest(db,project,req.tracking_id)
            if req.parent_id!=(latest['request']['request_id'] if latest else None):
                raise RevisionConflict('伏笔已由其他操作更新，请重新打开再登记。')
            if state['active_revision']!=req.base_revision:raise RevisionConflict('正文已变化，请刷新原文后重新确认。')
            cache={}
            for anchor in payload['setups']+payload['payoffs']:
                check=self._anchor(manuscript,project,anchor,cache)
                if not check['current'] and req.status!='abandoned':
                    raise RevisionConflict('证据已不是当前正式稿，请替换引用后复核。放弃记录可保留历史证据。')
            item={'project_id':project,'request':payload,'created_at':datetime.now(timezone.utc).isoformat()}
            self.runtime._event(db,'foreshadowing_saved',req.tracking_id,item)
            return self._view(manuscript,project,item,cache)

    def list(self, project, *, search='', offset=0):
        if not isinstance(search,str) or len(search)>200 or type(offset) is not int or not 0<=offset<=50000:
            raise LibraryError('伏笔检索或分页无效。')
        with self.runtime._transaction() as db,self.library.connection() as manuscript:
            manuscript.execute('BEGIN');state=self.library.project(manuscript,project)
            sql="FROM lifecycle_events WHERE sequence IN (SELECT max(sequence) FROM lifecycle_events WHERE kind='foreshadowing_saved' AND json_extract(detail,'$.project_id')=? GROUP BY entity) AND instr(lower(json_extract(detail,'$.request.title')),lower(?))>0"
            total=db.execute('SELECT count(*) '+sql,(project,search)).fetchone()[0]
            if total>50000:raise LibraryError('伏笔超过五万条，请缩小检索范围。')
            rows=db.execute('SELECT detail '+sql+' ORDER BY sequence DESC LIMIT 50 OFFSET ?',(project,search,offset)).fetchall()
            cache={}
            return {'items':[self._view(manuscript,project,json.loads(r['detail']),cache,summary=True) for r in rows],
                    'total':total,'offset':offset,'base_revision':state['active_revision']}

    def detail(self, project, key, *, offset=0):
        if type(offset) is not int or not 0<=offset<=50000:raise LibraryError('伏笔历史分页无效。')
        with self.runtime._transaction() as db,self.library.connection() as manuscript:
            manuscript.execute('BEGIN');state=self.library.project(manuscript,project)
            item=self._latest(db,project,key)
            if item is None:raise LibraryError('伏笔不存在。')
            rows=db.execute("SELECT detail FROM lifecycle_events WHERE kind='foreshadowing_saved' AND entity=? ORDER BY sequence DESC LIMIT 20 OFFSET ?",(key,offset)).fetchall()
            total=db.execute("SELECT count(*) FROM lifecycle_events WHERE kind='foreshadowing_saved' AND entity=?",(key,)).fetchone()[0]
            cache={}
            return {'current':self._view(manuscript,project,item,cache),
                    'history':[self._view(manuscript,project,json.loads(r['detail']),cache) for r in rows],
                    'total':total,'offset':offset,'base_revision':state['active_revision']}
