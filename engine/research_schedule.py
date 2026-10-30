"""Opt-in local-source collection. Fenced leases and checkpoints use one runtime transaction."""
from datetime import datetime, timedelta, timezone
import json
import time
import uuid
from typing import Annotated

from pydantic import Field, model_validator
from engine.memory_contract import Contract, Id
from engine.library import LibraryError, RevisionConflict
from engine.research_intake import ResearchIntake, CaptureSource, restored
from engine.skill_registry import canonical, digest
from integrations.opennovel import OpenNovelAdapter
from integrations.novel_source import SourceError

SHANGHAI=timezone(timedelta(hours=8),name='Asia/Shanghai')


class CollectionBook(Contract):
    database: Annotated[str,Field(min_length=1,max_length=4000)]
    local_book_id: Annotated[str,Field(min_length=1,max_length=256)]
    analysis_allowed: bool = False
    remote_processing_allowed: bool = False

    @model_validator(mode='after')
    def permissions(self):
        if self.remote_processing_allowed and not self.analysis_allowed:raise ValueError('远端处理须先允许研究。')
        return self


class CollectionPlan(Contract):
    enabled: bool = False
    weekday: Annotated[int,Field(ge=0,le=6)] = 0
    hour: Annotated[int,Field(ge=0,le=23)] = 3
    minute: Annotated[int,Field(ge=0,le=59)] = 0
    books: Annotated[list[CollectionBook],Field(max_length=100)] = []
    max_books: Annotated[int,Field(ge=1,le=100)] = 3
    max_new_chapters: Annotated[int,Field(ge=1,le=10000)] = 100
    max_input_bytes: Annotated[int,Field(ge=1,le=268435456)] = 8388608
    max_runtime_seconds: Annotated[int,Field(ge=30,le=86400)] = 900
    max_retries: Annotated[int,Field(ge=0,le=3)] = 3

    @model_validator(mode='after')
    def selected(self):
        if self.enabled and not self.books:raise ValueError('启用前请选择书单。')
        keys=[(b.database,b.local_book_id) for b in self.books]
        if len(keys)!=len(set(keys)):raise ValueError('书单不能重复。')
        return self


class SaveCollectionPlan(Contract):
    request_id: Id
    expected_revision: Annotated[int,Field(ge=0)]
    plan: CollectionPlan
    confirmed: bool = False


def latest_due(plan,now):
    local=datetime.fromtimestamp(now,SHANGHAI)
    due=local.replace(hour=plan['hour'],minute=plan['minute'],second=0,microsecond=0)
    due-=timedelta(days=(local.weekday()-plan['weekday'])%7)
    if due>local:due-=timedelta(days=7)
    return due


class ResearchSchedule:
    def __init__(self,library,runtime,*,clock=time.time):
        self.intake=ResearchIntake(library,runtime);self.runtime=runtime;self.clock=clock

    def _last(self,db,kind,key):
        row=db.execute('SELECT detail FROM lifecycle_events WHERE kind=? AND entity=? ORDER BY sequence DESC LIMIT 1',(kind,key)).fetchone()
        return json.loads(row['detail']) if row else None

    def _config(self,db,project):
        return self._last(db,'research_schedule',project) or {'project_id':project,'revision':0,'plan':CollectionPlan().model_dump()}

    def save(self,project,request):
        self.intake._project(project);req=SaveCollectionPlan.model_validate(request);payload=req.model_dump()
        if not req.confirmed:raise LibraryError('请确认书单、资料使用范围、时间和预算。')
        with self.runtime._transaction() as db:
            old=self._last(db,'research_schedule_request',req.request_id)
            if old:
                if old['project_id']!=project or old['request']!=payload:raise RevisionConflict('计划请求标识已经用于其他内容。')
                return old['receipt']
            config=self._config(db,project)
            if config['revision']!=req.expected_revision:raise RevisionConflict('定期研究计划已变化，请重新读取。')
            value={'project_id':project,'revision':config['revision']+1,'plan':req.plan.model_dump()}
            self.runtime._event(db,'research_schedule',project,value)
            self.runtime._event(db,'research_schedule_request',req.request_id,{'project_id':project,'request':payload,'receipt':value})
            return value

    def status(self,project):
        self.intake._project(project)
        with self.runtime._transaction() as db:
            config=self._config(db,project)
            rows=db.execute("SELECT entity FROM lifecycle_events WHERE kind='research_collection' AND json_extract(detail,'$.project_id')=? GROUP BY entity ORDER BY max(sequence) DESC LIMIT 20",(project,)).fetchall()
            runs=[self._last(db,'research_collection',r['entity']) for r in rows]
            analysis=self._last(db,'research_analysis_config',project)
            calls=db.execute("SELECT count(DISTINCT json_extract(detail,'$.call_id')) FROM lifecycle_events WHERE kind='research_analysis_job' AND json_extract(detail,'$.project')=?",(project,)).fetchone()[0]
        return {**config,'timezone':'Asia/Shanghai','latest_due':latest_due(config['plan'],self.clock()).isoformat(),
            'runs':runs,'analysis_enabled':bool(analysis and analysis['plan']['enabled']),'model_calls':calls}

    def projects(self):
        with self.runtime._transaction() as db:
            rows=db.execute("SELECT entity FROM lifecycle_events WHERE kind='research_schedule' GROUP BY entity ORDER BY min(sequence)").fetchall()
            return [r['entity'] for r in rows if self._config(db,r['entity'])['plan']['enabled']]

    def _write(self,db,run):self.runtime._event(db,'research_collection',run['id'],run)

    def claim(self,project,*,foreground_busy=False):
        self.intake._project(project)
        if foreground_busy:return None
        now=self.clock()
        with self.runtime._transaction() as db:
            config=self._config(db,project);plan=config['plan']
            if not plan['enabled']:return None
            due=latest_due(plan,now);iso=due.isocalendar()
            key=digest(canonical([project,iso.year,iso.week]))
            run=self._last(db,'research_collection',key)
            if run is None:
                run={'id':key,'project_id':project,'configuration_revision':config['revision'],'plan':plan,
                    'due':due.isoformat(),'started':now,'state':'queued','input_bytes':0,'new_chapters':0,
                    'model_calls':0,'items':[{'book':b,'state':'pending','attempts':0,'errors':[],
                        'next_attempt':now,'snapshot_id':None} for b in plan['books'][:plan['max_books']]],
                    'unselected_books':max(0,len(plan['books'])-plan['max_books']),'lease':None}
            if run['state'] in ('collected','partial','paused_budget'):return None
            lease=run['lease']
            if lease and lease['expires']>now:return None
            if lease:
                item=run['items'][lease['index']]
                item['errors'].append({'code':'interrupted','message':'执行租约到期，读取结果未知；已计入的字节不退回。','at':now})
                item['state']='pending' if item['attempts']<=run['plan']['max_retries'] else 'failed'
                item['next_attempt']=now+60
                run['lease']=None
            if now-run['started']>=run['plan']['max_runtime_seconds']:
                run['state']='paused_budget';run['reason']='本次运行的时间预算已用完。';self._write(db,run);return None
            index=next((i for i,b in enumerate(run['items']) if b['state']=='pending' and b['next_attempt']<=now),None)
            if index is None:
                if all(b['state'] in ('collected','failed','needs_input') for b in run['items']):
                    run['state']='collected' if all(b['state']=='collected' for b in run['items']) else 'partial'
                self._write(db,run);return None
            item=run['items'][index];item['state']='reading';item['attempts']+=1
            run['state']='collecting';run['lease']={'token':uuid.uuid4().hex,'index':index,
                'expires':min(now+60,run['started']+run['plan']['max_runtime_seconds'])}
            self._write(db,run);return run

    def _owned(self,db,claimed):
        run=self._last(db,'research_collection',claimed['id'])
        if not run or run['lease']!=claimed['lease'] or run['lease']['expires']<=self.clock():
            raise RevisionConflict('任务租约已失效，旧执行者不能写入结果。')
        if not self._config(db,run['project_id'])['plan']['enabled']:raise RevisionConflict('计划已关闭，当前结果未写入。')
        return run

    def _reserve(self,claimed,count):
        with self.runtime._transaction() as db:
            run=self._owned(db,claimed)
            if run['input_bytes']+count>run['plan']['max_input_bytes']:
                run['state']='paused_budget';run['reason']='读取前检查发现字节预算不足。';run['lease']=None
                run['items'][claimed['lease']['index']]['state']='pending'
                self._write(db,run)
                raise_after=True
            else:
                run['input_bytes']+=count;self._write(db,run);raise_after=False
        if raise_after:raise LibraryError('读取前检查发现字节预算不足。')

    def _finish(self,claimed,snapshot):
        manifest,texts=restored(snapshot);now=self.clock()
        with self.runtime._transaction() as db:
            run=self._owned(db,claimed);item=run['items'][claimed['lease']['index']];project=run['project_id']
            previous=db.execute("SELECT json_extract(detail,'$.snapshot.manifest') AS manifest FROM lifecycle_events WHERE kind='research_snapshot' "
                "AND json_extract(detail,'$.metadata.project_id')=? AND json_extract(detail,'$.snapshot.manifest.source_id')=? "
                "AND json_extract(detail,'$.snapshot.manifest.platform_id')=? AND json_extract(detail,'$.snapshot.manifest.book_id')=? ORDER BY sequence DESC LIMIT 1",
                (project,manifest.source_id,manifest.platform_id,manifest.book_id)).fetchone()
            old={c['chapter_id']:c['text_sha256'] for c in json.loads(previous['manifest'])['chapters']} if previous else {}
            changed=sum(old.get(c.chapter_id)!=c.text_sha256 for c in manifest.chapters)
            if run['new_chapters']+changed>run['plan']['max_new_chapters']:
                run['state']='paused_budget';run['reason']='新增或改稿章节超过本次预算；已读取的字节仍计入。';run['lease']=None
                item['state']='pending';self._write(db,run);return
            request=CaptureSource(request_id=digest(canonical([run['id'],claimed['lease']['index']]))[:32],**item['book'],confirmed=True).model_dump()
            receipt=self.intake._save_snapshot(db,project,request,snapshot)
            item.update(state='collected',snapshot_id=receipt['id'],reused=receipt['reused'],new_chapters=changed,
                reused_chapters=len(texts)-changed,coverage=snapshot['coverage'],finished=now)
            run['new_chapters']+=changed;run['lease']=None
            if all(b['state'] in ('collected','failed','needs_input') for b in run['items']):
                run['state']='collected' if all(b['state']=='collected' for b in run['items']) else 'partial'
            self._write(db,run)

    def _failed(self,claimed,error):
        with self.runtime._transaction() as db:
            run=self._owned(db,claimed);item=run['items'][claimed['lease']['index']]
            retryable=isinstance(error,SourceError) and error.retryable
            code=error.code if isinstance(error,SourceError) else 'invalid_payload'
            item['errors'].append({'code':code,'message':str(error)[:1000],'at':self.clock()})
            item['state']='pending' if retryable and item['attempts']<=run['plan']['max_retries'] else 'needs_input' if code in ('auth_required','access_unavailable') else 'failed'
            item['next_attempt']=self.clock()+min(3600,60*2**(item['attempts']-1));run['lease']=None
            if all(b['state'] in ('collected','failed','needs_input') for b in run['items']):run['state']='partial'
            self._write(db,run)

    def tick(self,project,*,foreground_busy=False):
        claimed=self.claim(project,foreground_busy=foreground_busy)
        if claimed is None:return {'worked':False}
        item=claimed['items'][claimed['lease']['index']]
        try:
            snapshot=OpenNovelAdapter(**item['book'],reserve_read=lambda n:self._reserve(claimed,n)).export_snapshot()
            self._finish(claimed,snapshot)
        except (SourceError,LibraryError) as exc:
            try:self._failed(claimed,exc)
            except RevisionConflict:pass  # Budget pause, disabled plan or a newer lease owns the checkpoint.
        return {'worked':True,'run_id':claimed['id']}
