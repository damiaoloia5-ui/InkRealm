"""Persist before external detection; archive only after author review, never replay."""
import asyncio
import base64
from datetime import datetime, timezone
import json
import time
from typing import Annotated

from pydantic import Field

from engine.credential_vault import CredentialVault
from engine.detection_attempts import DetectionAttempts
from engine.detection_evidence import Contract, Hash, digest as byte_digest
from engine.detection_store import DetectionStore
from engine.library import LibraryError, RevisionConflict
from engine.memory_contract import Id
from engine.skill_registry import canonical, digest
from engine.zhuque_provider import ZhuqueProvider, PROFILE, SEMANTICS, ROUTE, LOCAL_TEXT_LIMIT, gateway_origin, gateway_key


class GatewayConfig(Contract):
    request_id: Id
    expected_revision: Annotated[int,Field(ge=0)]
    origin: Annotated[str,Field(min_length=1,max_length=253)]
    api_key: Annotated[str,Field(min_length=8,max_length=2048,repr=False)]
    max_calls: Annotated[int,Field(ge=1,le=1000)]
    confirmed: bool = False


class GatewayPlan(Contract):
    request_id: Id
    connection_id: Id
    connection_revision: Annotated[int,Field(ge=1)]
    document_id: Id
    version_id: Id
    start: Annotated[int,Field(ge=0)]
    end: Annotated[int,Field(gt=0)]
    confirmed: bool = False


class GatewaySend(Contract):
    plan_id: Id
    confirmed_upload_and_cost: bool = False


class GatewayArchive(Contract):
    report_hash: Hash
    confirmed: bool = False


class GatewayConfirm(Contract):
    confirmed: bool = False


class ZhuqueGateway:
    def __init__(self,library,runtime,directory,*,vault=None,provider=None,clock=time.time):
        self.library,self.runtime=library,runtime
        self.vault=vault or CredentialVault(directory/'detection-credentials')
        self.provider=provider or ZhuqueProvider();self.clock=clock
        self.attempts=DetectionAttempts(library);self.reports=DetectionStore(library)

    def _last(self,db,kind,key):
        row=db.execute('SELECT detail FROM lifecycle_events WHERE kind=? AND entity=? ORDER BY sequence DESC LIMIT 1',(kind,key)).fetchone()
        return json.loads(row['detail']) if row else None

    def _jobs(self,db):
        return [json.loads(row['detail']) for row in db.execute("SELECT detail FROM lifecycle_events WHERE sequence IN (SELECT max(sequence) FROM lifecycle_events WHERE kind='zhuque_job' GROUP BY entity) ORDER BY sequence DESC")]

    def _busy(self,db):
        return any(job['state'] in ('dispatched','unknown') for job in self._jobs(db))

    def _profile(self):
        state=self.vault.read()
        return state.get('profile') if state else None

    @staticmethod
    def _public(profile):
        if not profile:return {'configured':False,'revision':0,'service_verified':False}
        return {key:profile[key] for key in ('id','revision','origin','max_calls','paused')} | {
            'configured':bool(profile.get('key')),'service_verified':False,'adapter_profile':PROFILE,'local_text_limit':LOCAL_TEXT_LIMIT}

    @staticmethod
    def _public_job(job):return {key:value for key,value in job.items() if key!='raw_base64'}

    def status(self,project):
        with self.library.connection() as db:self.library.project(db,project)
        with self.runtime._transaction() as db:jobs=self._jobs(db)
        profile=self._profile()
        return {'connection':self._public(profile),'calls_used':sum(j['connection_id']==profile['id'] for j in jobs) if profile else 0,
            'pending_global':sum(j['state'] in ('dispatched','unknown') for j in jobs),
            'jobs':[self._public_job(j) for j in jobs if j['project']==project][:100],
            'automatic_replay':False,'cost':'unknown'}

    def configure(self,project,request):
        req=GatewayConfig.model_validate(request)
        if not req.confirmed:raise LibraryError('请确认网关来自自己的腾讯云控制台、已开通检测服务及独立计费。')
        origin=gateway_origin(req.origin);key=gateway_key(req.api_key)
        with self.library.connection() as db:self.library.project(db,project)
        with self.runtime._transaction() as db,self.vault.transaction() as (state,save):
            old=state.get('profile') if state else None
            if old and old['id']==req.request_id:
                if (old['origin'],old.get('key'),old['max_calls'])!=(origin,key,req.max_calls):raise RevisionConflict('连接标识已用于不同配置。')
                return self._public(old)
            if self._busy(db):raise LibraryError('检测仍在进行或结果未知，请先处理旧调用。')
            if (old['revision'] if old else 0)!=req.expected_revision:raise RevisionConflict('网关连接已变化，请刷新。')
            profile={'id':req.request_id,'revision':req.expected_revision+1,'origin':origin,'key':key,'max_calls':req.max_calls,'paused':False}
            save({'version':1,'profile':profile})
            return self._public(profile)

    def disconnect(self,project,confirmed):
        if confirmed is not True:raise LibraryError('请确认清除本地检测密钥。')
        with self.library.connection() as db:self.library.project(db,project)
        with self.runtime._transaction() as db,self.vault.transaction() as (state,save):
            if self._busy(db):raise LibraryError('请先处理进行中或结果未知的检测。')
            if state and state.get('profile'):
                state['profile'].update(key=None,revision=state['profile']['revision']+1,paused=True);save(state)
        return {'cleared':True,'remote_revocation':'unconfirmed'}

    def _usable(self,profile):
        if not profile or not profile.get('key') or profile['paused']:raise LibraryError('检测连接未配置或已暂停，请检查账户后重新确认预算。')

    def prepare(self,project,request):
        req=GatewayPlan.model_validate(request);payload=req.model_dump()
        if not req.confirmed:raise LibraryError('请确认固定的稿件版本和检测范围。')
        with self.runtime._transaction() as db:
            old=self._last(db,'zhuque_plan',req.request_id)
            if old:
                if old['project']!=project or old['request']!=payload:raise RevisionConflict('检测计划标识已用于不同内容。')
                return old
        profile=self._profile();self._usable(profile)
        if (profile['id'],profile['revision'])!=(req.connection_id,req.connection_revision):raise RevisionConflict('检测连接已变化。')
        with self.library.connection() as db:
            source=self.reports._source(db,project,req.document_id,req.version_id)
        if not 0<=req.start<req.end<=len(source['text']) or req.end-req.start>LOCAL_TEXT_LIMIT:raise LibraryError('当前选区须为 1–20000 个 Unicode 字符，不自动截断。')
        group={'request_id':req.request_id,'document_id':req.document_id,'version_id':req.version_id,
            'provider':'tencent-zhuque','endpoint':profile['origin']+ROUTE,'provider_version':'unknown',
            'scope':'full_document' if req.start==0 and req.end==len(source['text']) else 'segments',
            'spans':[{'start':req.start,'end':req.end}],
            'goals':[{'metric':metric,'field_path':['labels_ratio',field],'unit':'probability','goal':'exact_numeric_zero'} for metric,field in (('ai','1'),('suspected','2'))],
            'max_attempts':1,'max_cost_minor':None,'currency':'CNY','note':'官方网关同步检测；费用未知，AI 与疑似分开记录。','author_confirmed':True}
        self.attempts.create(project,group)
        plan={'project':project,'request':payload,'group_id':req.request_id,'endpoint':group['endpoint'],
              'source_hash':source['source_hash'],'submission_hash':digest(source['text'][req.start:req.end]),'characters':req.end-req.start}
        with self.runtime._transaction() as db:
            old=self._last(db,'zhuque_plan',req.request_id)
            if old and old!=plan:raise RevisionConflict('检测计划发生并发冲突。')
            if not old:self.runtime._event(db,'zhuque_plan',req.request_id,plan)
        return plan

    def _plan(self,project,plan_id):
        with self.runtime._transaction() as db:plan=self._last(db,'zhuque_plan',plan_id)
        if not plan or plan['project']!=project:raise LibraryError('网关计划不属于当前作品。')
        return plan

    def _job(self,project,job_id):
        with self.runtime._transaction() as db:job=self._last(db,'zhuque_job',job_id)
        if not job or job['project']!=project:raise LibraryError('检测调用不属于当前作品。')
        return job

    def _record(self,job):
        with self.runtime._transaction() as db:
            current=self._last(db,'zhuque_job',job['id'])
            if current and current['state']=='unknown_acknowledged':
                if 'raw_base64' not in job:
                    job.clear();job.update(current);return
                job.update(state='late_report',settled_unknown=True,
                    reason='未知结果确认后才收到报告，仅保留原件；原尝试仍计为未知。')
            self.runtime._event(db,'zhuque_job',job['id'],job)

    def _outcome(self,job,status,report_ids=()):
        return self.attempts.finish(job['project'],job['plan_id'],job['id'],{
            'request_id':digest(job['id']+'-outcome')[:32],'status':status,'report_ids':list(report_ids),
            'actual_cost_minor':None,'note':job['outcome_note'],'author_confirmed':True})

    async def send(self,project,request):
        req=GatewaySend.model_validate(request)
        if not req.confirmed_upload_and_cost:raise LibraryError('请确认把固定选区上传到所选网关，并承担该次未知检测费用。')
        plan=self._plan(project,req.plan_id);job_id=digest(req.plan_id+'-dispatch')[:32]
        with self.runtime._transaction() as db:old=self._last(db,'zhuque_job',job_id)
        if old:
            if old['state']=='failed':self._outcome(old,'failed')
            return self._public_job(old)
        profile=self._profile();self._usable(profile)
        expected=plan['request']
        if (profile['id'],profile['revision'])!=(expected['connection_id'],expected['connection_revision']):raise RevisionConflict('网关账户或预算已变化，请重新固定计划。')
        # Resolve before reserving or uploading. Only the explicitly confirmed public gateway is used.
        try:await asyncio.wait_for(asyncio.to_thread(self.provider.resolver,profile['origin']),timeout=15)
        except TimeoutError:raise LibraryError('网关解析超时，尚未上传正文。') from None
        with self.library.connection() as db:
            source=self.reports._source(db,project,expected['document_id'],expected['version_id'])
        text=source['text'][expected['start']:expected['end']]
        if (source['source_hash'],digest(text))!=(plan['source_hash'],plan['submission_hash']):raise RevisionConflict('检测来源指纹已变化。')
        self.attempts.start(project,req.plan_id,{'request_id':job_id,'span_index':0,'author_confirmed':True})
        with self.runtime._transaction() as db:
            old=self._last(db,'zhuque_job',job_id)
            if old:return self._public_job(old)
            current=self._profile();self._usable(current)
            if (current['id'],current['revision'])!=(profile['id'],profile['revision']):raise RevisionConflict('派发前网关连接变化。')
            jobs=self._jobs(db)
            if self._busy(db):raise LibraryError('已有检测进行中或结果未知，不能重复上传。')
            if sum(j['connection_id']==profile['id'] for j in jobs)>=profile['max_calls']:raise LibraryError('当前检测调用预算已用尽。')
            job={'id':job_id,'project':project,'plan_id':req.plan_id,'connection_id':profile['id'],
                 'connection_revision':profile['revision'],'endpoint':plan['endpoint'],'adapter_profile':PROFILE,
                 'submission_hash':plan['submission_hash'],'state':'dispatched','created_at':self.clock(),'recover_after':self.clock()+90,
                 'reason':'已登记派发；中断后不可自动重发。','cost':None}
            self.runtime._event(db,'zhuque_job',job_id,job)
        try:
            result=await self.provider.classify(profile['origin'],profile['key'],text)
        except BaseException:
            job.update(state='unknown',reason='检测中断，结果与费用未知，不自动重发。');self._record(job)
            raise
        raw=result.pop('raw',None);job.update({key:value for key,value in result.items() if key!='pause'})
        if raw is not None:job.update(raw_base64=base64.b64encode(raw).decode(),report_hash=byte_digest(raw))
        job['received_at']=datetime.now(timezone.utc).isoformat()
        if job['state']=='failed':job['outcome_note']='官方网关请求失败；'+job['reason']
        self._record(job)
        if result.get('pause'):
            with self.vault.transaction() as (state,save):
                if state and state['profile']['id']==profile['id']:
                    state['profile']['paused']=True;save(state)
        if job['state']=='failed':self._outcome(job,'failed')
        return self._public_job(job)

    def preview(self,project,job_id):
        job=self._job(project,job_id)
        if 'raw_base64' not in job:raise LibraryError('这次调用尚无可预览原件。')
        return {**self._public_job(job),'raw_base64':job['raw_base64']}

    def acknowledge_unknown(self,project,job_id,confirmed):
        if confirmed is not True:raise LibraryError('请确认结果及费用未知，本次不会重发。')
        with self.runtime._transaction() as db:
            job=self._last(db,'zhuque_job',job_id)
            if not job or job['project']!=project:raise LibraryError('检测调用不属于当前作品。')
            if job['state']=='unknown_acknowledged':return self._public_job(job)
            if job['state'] not in ('dispatched','unknown'):raise LibraryError('此调用不是待确认的中断记录。')
            if job['state']=='dispatched' and self.clock()<job['recover_after']:raise LibraryError('请求仍在运行窗口内，请稍后刷新再确认。')
            job['outcome_note']='作者确认检测结果与费用未知，不重发。'
            self._outcome(job,'unknown');job.update(state='unknown_acknowledged',reason=job['outcome_note'])
            self.runtime._event(db,'zhuque_job',job_id,job)
        return self._public_job(job)

    def archive(self,project,job_id,request):
        req=GatewayArchive.model_validate(request);job=self._job(project,job_id)
        if not req.confirmed or req.report_hash!=job.get('report_hash'):raise LibraryError('请先预览准确原件并确认归档。')
        if job['state'] in ('archived','unverified_archived'):return self._public_job(job)
        if job['state'] not in ('received','unverified_report','late_report'):raise LibraryError('当前调用没有可归档的报告。')
        plan=self._plan(project,job['plan_id']);group=self.attempts.get(project,job['plan_id'])['group']['payload']
        with self.library.connection() as db:source=self.reports._source(db,project,group['document_id'],group['version_id'])
        span=group['spans'][0];text=source['text'][span['start']:span['end']]
        raw=base64.b64decode(job['raw_base64'],validate=True)
        if byte_digest(raw)!=req.report_hash or digest(text)!=job['submission_hash']:raise LibraryError('报告或原文指纹不一致。')
        report_ids=[];valid=job['state']=='received'
        for goal in group['goals'] if valid else [None]:
            mapping=None if goal is None else {'schema_version':'0.2.0','document_version':group['version_id'],
                'source_hash':source['source_hash'],'submission_hash':job['submission_hash'],'raw_report_hash':job['report_hash'],
                **{key:group[key] for key in ('provider','endpoint','provider_version','scope','spans')},
                'preprocessing':'none','interpretation':'author_confirmed',**goal}
            report={'document_id':group['document_id'],'version_id':group['version_id'],'filename':'zhuque-'+job_id+'.json',
                'format':'json','report_base64':job['raw_base64'],'submission_text':text,'mapping':mapping,
                'note':'官方网关 API 原始响应；网页结果不作等价推断；账单未知。',
                'evidence':{'origin':'api_response','adapter_version':PROFILE,'semantics_source':SEMANTICS}}
            prepared=self.reports.prepare(project,report)
            saved=self.reports.save(project,{'request_id':digest(job_id+'-'+(goal['metric'] if goal else 'unverified'))[:32],
                'preview_hash':prepared['preview_hash'],'author_confirmed':True,'report':report})
            report_ids.append(saved['id'])
        job['outcome_note']='作者预览后归档官方网关原件；AI 与疑似分别记录，费用未知。' if valid else '已归档无法核对的原始响应，不能判断检测目标。'
        if not job.get('settled_unknown'):self._outcome(job,'completed' if valid else 'failed',report_ids if valid else [])
        job.update(state='archived' if valid else 'unverified_archived',report_ids=report_ids,reason=job['outcome_note']);self._record(job)
        return self._public_job(job)
