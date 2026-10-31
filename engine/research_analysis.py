"""Opt-in, bounded analysis of collected snapshots; uncertain dispatches are never replayed."""
import asyncio
import json
import time
from typing import Annotated, Literal
from pydantic import Field, model_validator
from engine.memory_contract import Contract, Id, Text
from engine.context_builder import ContextBudget
from engine.library import LibraryError, RevisionConflict
from engine.research_cases import ResearchCases
from engine.research_schedule import ResearchSchedule
from engine.skill_registry import canonical, digest, SkillError
from engine.subscription import AuthFailure


class AnalysisPlan(Contract):
    enabled: bool = False
    model: Text = 'unselected'
    profile_id: Id = '00000000000000000000000000000000'
    connection_id: Annotated[str,Field(min_length=1,max_length=128)] = 'unselected'
    connection_revision: Annotated[int,Field(ge=0)] = 0
    question: Text = '研究选段中的行动、对话与情绪推进，保留适用条件和反例。'
    mode: Literal['strict_plan_only','subscription','api'] = 'strict_plan_only'
    acknowledge_unattended_usage: bool = False
    max_calls: Annotated[int,Field(ge=1,le=100)] = 3
    max_input_tokens: Annotated[int,Field(ge=1,le=1000000)] = 150000
    max_chapters: Annotated[int,Field(ge=1,le=8)] = 3
    chars_per_chapter: Annotated[int,Field(ge=1,le=5000)] = 3000
    max_runtime_seconds: Annotated[int,Field(ge=10,le=1800)] = 180
    budget: ContextBudget = Field(default_factory=lambda:ContextBudget(window_tokens=64000,input_tokens=45000,output_tokens=10000,overhead_tokens=2000,safety_tokens=2000))

    @model_validator(mode='after')
    def selected(self):
        if self.enabled and (not self.acknowledge_unattended_usage or self.profile_id=='0'*32 or 'unselected' in (self.model,self.connection_id)):
            raise ValueError('启用前须选择模型、实验授权和账户，确认无人值守用量。')
        return self


class SaveAnalysisPlan(Contract):
    request_id: Id
    expected_revision: Annotated[int,Field(ge=0)]
    plan: AnalysisPlan
    confirmed: bool = False


class ResearchAnalysis:
    def __init__(self,library,runtime,registry,*,clock=time.time):
        self.library,self.runtime,self.registry,self.clock=library,runtime,registry,clock
        self.collection=ResearchSchedule(library,runtime,clock=clock)
        self.cases=ResearchCases(library,registry,runtime)

    def _last(self,db,kind,key):return self.collection._last(db,kind,key)

    def _config(self,db,project):
        return self._last(db,'research_analysis_config',project) or {'revision':0,'plan':AnalysisPlan().model_dump()}

    def save(self,project,request):
        self.cases.intake._project(project);req=SaveAnalysisPlan.model_validate(request);payload=req.model_dump()
        if not req.confirmed:raise LibraryError('请确认模型、选段范围、用量策略与每轮上限。')
        with self.runtime._transaction() as db:
            old=self._last(db,'research_analysis_request',req.request_id)
            if old:
                if old['project']!=project or old['request']!=payload:raise RevisionConflict('计划标识已用于其他内容。')
                return old['receipt']
            config=self._config(db,project)
            if config['revision']!=req.expected_revision:raise RevisionConflict('分析计划已变化。')
            value={'revision':config['revision']+1,'plan':req.plan.model_dump()}
            self.runtime._event(db,'research_analysis_config',project,value)
            self.runtime._event(db,'research_analysis_request',req.request_id,{'project':project,'request':payload,'receipt':value})
            return value

    def status(self,project):
        self.cases.intake._project(project)
        with self.runtime._transaction() as db:
            rows=db.execute("SELECT entity FROM lifecycle_events WHERE kind='research_analysis_job' AND json_extract(detail,'$.project')=? GROUP BY entity ORDER BY max(sequence) DESC LIMIT 100",(project,)).fetchall()
            return {**self._config(db,project),'jobs':[self._last(db,'research_analysis_job',r['entity']) for r in rows],
                    'automatic_acceptance':False,'automatic_replay':False}

    def _guard(self,project,plan,policy):
        with self.runtime._transaction() as db:
            current=self._config(db,project)['plan']
            collecting=self.collection._config(db,project)['plan']['enabled']
        if not collecting or not current['enabled'] or current!=plan:raise LibraryError('收集或分析计划已停用/变化，固定任务暂停。')
        if policy is None:raise LibraryError('账户用量控制不可用。')
        connection=policy.connections.status()
        if connection.get('id')!=plan['connection_id'] or connection.get('revision')!=plan['connection_revision']:
            raise LibraryError('模型账户或连接版本变化，请重新确认计划。')
        if (connection.get('billing_route')=='deepseek_api')!=(plan['mode']=='api'):
            raise LibraryError('定期分析的计费确认与当前连接不一致，请重新确认。')
        status=policy.status()
        if plan['mode']=='strict_plan_only' and not status.get('strict_plan_supported'):
            raise LibraryError('当前账户没有可验证的严格套餐支出保障，自动分析暂停。')
        if status.get('pending'):raise LibraryError('账户存在未结束请求，先处理已有调用。')

    async def tick(self,project,policy,adapter,*,foreground_busy=False):
        if foreground_busy:return {'worked':False}
        collected=self.collection.status(project)
        with self.runtime._transaction() as db:config=self._config(db,project)
        if not config['plan']['enabled'] or not collected['plan']['enabled']:return {'worked':False}
        # Enabling automation must not replay weeks of historical collections.
        for run in collected['runs'][:1]:
            with self.runtime._transaction() as db:
                fixed=self._last(db,'research_analysis_round',run['id'])
                if not fixed:
                    fixed={'project':project,'plan':config['plan']}
                    self.runtime._event(db,'research_analysis_round',run['id'],fixed)
            plan=fixed['plan']
            for item in run['items']:
                if item['state']!='collected':continue
                key=digest(canonical([run['id'],item['snapshot_id']]))
                with self.runtime._transaction() as db:
                    old=self._last(db,'research_analysis_job',key)
                    if old and old['state']=='running' and old.get('expires',float('inf'))<=self.clock():
                        old.update(state='unknown',reason='执行窗口已过，保留未知结果，不自动重发。')
                        self.runtime._event(db,'research_analysis_job',key,old)
                    if old and (old['state']!='paused' or old.get('next_check',0)>self.clock()):continue
                job={'id':key,'project':project,'round_id':run['id'],'snapshot_id':item['snapshot_id'],
                     'state':'paused','reason':'','call_id':None,'created_at':self.clock()}
                try:
                    self._guard(project,plan,policy)
                    manifest,texts=self.cases.intake.require_analysis(project,item['snapshot_id'],remote=True)
                    ranges=[{'chapter_id':c.chapter_id,'start':0,'end':min(len(texts[c.chapter_id].text),plan['chars_per_chapter'])}
                            for c in manifest.chapters[:plan['max_chapters']] if texts[c.chapter_id].text]
                    scope=self.cases.prepare(project,task={'snapshot_id':item['snapshot_id'],'question':plan['question'],'ranges':ranges},model=plan['model'],budget=plan['budget'])
                    fingerprint=digest(canonical([scope.record['request_hash'],plan['profile_id'],plan['connection_id'],plan['connection_revision']]))
                    with self.runtime._transaction() as db:
                        old=self._last(db,'research_analysis_job',key)
                        if old and old['state']!='paused':continue
                        if db.execute("SELECT 1 FROM lifecycle_events WHERE kind='research_analysis_reserved' AND entity=?",(fingerprint,)).fetchone():
                            job.update(state='reused',reason='相同资料与分析配置已登记，未重复调用。')
                        else:
                            reservations=[json.loads(r['detail']) for r in db.execute("SELECT detail FROM lifecycle_events WHERE kind='research_analysis_reserved' AND json_extract(detail,'$.round_id')=?",(run['id'],))]
                            estimate=scope.record['estimated_input_tokens']
                            if len(reservations)>=plan['max_calls'] or sum(r['estimate'] for r in reservations)+estimate>plan['max_input_tokens']:
                                job.update(state='paused_budget',reason='达到本轮固定调用或输入预算。')
                            else:
                                self.runtime._event(db,'research_analysis_reserved',fingerprint,{'round_id':run['id'],'job_id':key,'estimate':estimate})
                                job.update(state='running',expires=self.clock()+plan['max_runtime_seconds']+60,reason='中断后保留未知结果，不自动重发。',selected_chapters=len(ranges),available_chapters=len(manifest.chapters))
                        self.runtime._event(db,'research_analysis_job',key,job)
                    if job['state']!='running':return {'worked':True,'job_id':key}
                    execution=self.cases.execution(scope,self.runtime,policy,adapter,profile_id=plan['profile_id'],request_key=key)
                    check=execution.scope_check
                    def guard():
                        # ModelCall has its own pending reservation during dispatch; the general pending check applies only before reservation.
                        with self.runtime._transaction() as db:
                            current=self._last(db,'research_analysis_job',key)
                            if current['state']!='running' or self.clock()>=job['expires']:raise LibraryError('执行窗口已失效，不能继续派发或接受结果。')
                            if self._config(db,project)['plan']!=plan or not self.collection._config(db,project)['plan']['enabled']:
                                raise LibraryError('分析计划或收集开关已变化。')
                        connection=policy.connections.status()
                        if (connection.get('id'),connection.get('revision'))!=(plan['connection_id'],plan['connection_revision']):raise LibraryError('账户连接变化。')
                        check()
                    execution.scope_check=guard
                    job['call_id']=execution.call['id']
                    with self.runtime._transaction() as db:self.runtime._event(db,'research_analysis_job',key,job)
                    async def consume():
                        final=None
                        async for event in execution.stream():final=event
                        return final
                    final=await asyncio.wait_for(consume(),timeout=plan['max_runtime_seconds'])
                    job.update(state='completed' if final and final.get('experiment_eligible') else 'failed',reason='结果待作者回读接受。' if final and final.get('experiment_eligible') else '结果未通过完整性或授权检查。')
                except (LibraryError,SkillError,AuthFailure,ValueError,TimeoutError) as exc:
                    job.update(state='unknown' if job['state']=='running' else 'paused',reason=str(exc)[:1000] or '运行超时，保留未知结果。')
                    job['next_check']=self.clock()+60
                with self.runtime._transaction() as db:
                    previous=self._last(db,'research_analysis_job',key)
                    if previous!=job and not (previous and previous['state']!='paused' and job['state']=='paused'):
                        self.runtime._event(db,'research_analysis_job',key,job)
                return {'worked':True,'job_id':key}
        return {'worked':False}
