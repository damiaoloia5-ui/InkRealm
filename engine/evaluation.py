"""Frozen paired reading studies; evidence is separate from default activation."""
import json
import secrets
from contextlib import nullcontext
from typing import Annotated, Literal

from pydantic import Field, model_validator

from engine.detection_evidence import Contract, Hash
from engine.detection_store import DetectionStore
from engine.library import LibraryError, RevisionConflict
from engine.memory_contract import Id
from engine.skill_registry import canonical, digest


class Sample(Contract):
    id: Id
    document_id: Id
    version_id: Id
    scene_key: Annotated[str, Field(min_length=1, max_length=200)]
    split: Literal['development', 'holdout']


class Study(Contract):
    request_id: Id
    title: Annotated[str, Field(min_length=1, max_length=200)]
    experiment_id: Id
    model: Annotated[str, Field(min_length=1, max_length=128)]
    task_type: Annotated[str, Field(min_length=1, max_length=128)]
    samples: Annotated[list[Sample], Field(min_length=2, max_length=100)]
    attempts_per_sample: Annotated[int, Field(ge=1, le=3)] = 1
    minimum_holdout_reviews: Annotated[int, Field(ge=1, le=300)]
    minimum_win_rate: Annotated[float, Field(gt=0, le=1)]
    maximum_regressions: Annotated[int, Field(ge=0, le=300)] = 0
    confirmed: bool

    @model_validator(mode='after')
    def disjoint(self):
        if len({s.id for s in self.samples}) != len(self.samples):
            raise ValueError('样本标识不能重复。')
        if len({s.scene_key for s in self.samples}) != len(self.samples):
            raise ValueError('同一场景不能重复或跨开发/留出集合。')
        if len({(s.document_id,s.version_id) for s in self.samples}) != len(self.samples):
            raise ValueError('相同稿件版本不能重复入样。')
        if {s.split for s in self.samples} != {'development','holdout'}:
            raise ValueError('必须分别指定开发与留出样本。')
        if self.minimum_holdout_reviews > sum(s.split=='holdout' for s in self.samples)*self.attempts_per_sample:
            raise ValueError('留出评价门槛超过固定样本数。')
        return self


class Outcome(Contract):
    request_id: Id
    sample_id: Id
    attempt: Annotated[int, Field(ge=0, le=2)]
    status: Literal['completed','failed','cancelled','unknown']
    candidate_version_id: Id | None = None
    actual_cost_minor: Annotated[int, Field(ge=0, le=10**12)] | None = None
    note: Annotated[str, Field(min_length=1, max_length=4000)]
    confirmed: bool

    @model_validator(mode='after')
    def evidence(self):
        if (self.status=='completed') != (self.candidate_version_id is not None):
            raise ValueError('完成结果须绑定候选版本；其他状态不能伪装成完成。')
        return self


class ReadingReview(Contract):
    request_id: Id
    outcome_id: Id
    pair_hash: Hash
    choice: Literal['A','B','tie','neither']
    reviewer: Annotated[str, Field(min_length=1, max_length=200)]
    reason: Annotated[str, Field(min_length=1, max_length=4000)]
    factual_regression: bool
    voice_regression: bool
    author_edit_seconds: Annotated[int, Field(ge=0, le=864000)]
    confirmed: bool


class EvaluationBinding(Contract):
    study_id: Id
    sample_id: Id
    attempt: Annotated[int, Field(ge=0, le=2)]


class EvaluationStore:
    def __init__(self, library, runtime):
        self.library, self.runtime = library, runtime
        self.sources = DetectionStore(library)

    def _scene_source(self,study,sample,scope,*,current=False):
        fixed=study.get('scene_sources',{}).get(sample['id'])
        if (not fixed or scope.get('kind')!='scene_draft_run_v1' or scope.get('project_id')!=study['project_id'] or
                scope.get('plan_reference',{}).get('chapter',{}).get('position')!=fixed['position']):
            raise LibraryError('场景初稿与固定章节样本不一致。')
        if current:
            with self.library.connection() as manuscript:
                row=manuscript.execute('SELECT c.position,h.version_id FROM chapters c LEFT JOIN chapter_heads h ON h.project_id=c.project_id AND h.chapter_id=c.id WHERE c.project_id=? AND c.id=?',(study['project_id'],fixed['chapter_id'])).fetchone()
            if not row or row['position']!=fixed['position'] or row['version_id']!=sample['version_id']:
                raise LibraryError('评估原稿或章位已变化，请另建评估计划。')

    def bind_generation(self, project, binding, call_id, scope):
        req=EvaluationBinding.model_validate(binding)
        with self.runtime._transaction() as db:
            study,events=self._study(db,project,req.study_id)
            sample=next((s for s in study['request']['samples'] if s['id']==req.sample_id),None)
            if not sample or req.attempt>=study['request']['attempts_per_sample']:
                raise LibraryError('生成不属于固定评估样本或次数范围。')
            basis=scope.get('basis',{})
            if study['request']['task_type']=='scene_draft':
                self._scene_source(study,sample,scope,current=True)
            elif (scope.get('kind')!='refinement_run_v1' or scope.get('task_type')!=study['request']['task_type'] or
                basis.get('project_id')!=project or basis.get('task',{}).get('document_id')!=sample['document_id'] or
                basis.get('task',{}).get('source_version')!=sample['version_id'] or
                basis.get('source',{}).get('source_hash')!=study['sources'][sample['id']]['source_hash']):
                raise LibraryError('生成任务或原稿与固定评估不一致。')
            wanted={**req.model_dump(),'call_id':call_id,'scope_hash':digest(canonical(scope))}
            if study['request']['task_type']=='scene_draft':wanted['scene_plan_version_id']=scope['plan_reference']['version_id']
            for event in events:
                if event['kind']=='evaluation_bound' and event['detail']['sample_id']==req.sample_id and event['detail']['attempt']==req.attempt:
                    if event['detail']!=wanted: raise RevisionConflict('这次评估尝试已绑定生成，不能重抽替换。')
                    return wanted
                if event['kind']=='evaluation_outcome' and event['detail']['request']['sample_id']==req.sample_id and event['detail']['request']['attempt']==req.attempt:
                    raise RevisionConflict('已有结果的评估不能补登记生成。')
            call=db.execute('SELECT * FROM skill_calls WHERE id=?',(call_id,)).fetchone()
            if not call or call['state']!='reserved' or call['experiment_id']!=study['request']['experiment_id']:
                raise LibraryError('必须在派发之前绑定同一实验配置的预留调用。')
            admission=json.loads(call['admission'])
            if (admission['project_id']!=project or admission['model']!=study['request']['model'] or
                admission['task_type']!=study['request']['task_type'] or
                admission['profile_revision']!=study['profile_revision'] or
                admission['skill_epoch']!=study['configuration']['skill_epochs'].get(call['skill_key'])):
                raise LibraryError('生成模型、技能或配置版本与固定评估不同。')
            used=db.execute("SELECT 1 FROM lifecycle_events WHERE kind IN ('evaluation_bound','longform_phase_bound','preference_compare_bound','research_compare_bound') AND json_extract(detail,'$.call_id')=?",(call_id,)).fetchone()
            if used: raise LibraryError('同一调用不能重复归入不同评估尝试。')
            self.runtime._event(db,'evaluation_bound',req.study_id,wanted)
            return wanted

    def _attribution(self, db, study, outcome):
        """Only server-owned provenance can associate a saved candidate with a model call."""
        request=outcome['request']; project=study['project_id']
        missing={'status':'unverified','call_id':None,'reason':'未取得匹配的生成记录，不能归因于指定技能。'}
        if request['status']!='completed': return missing
        scene=study['request']['task_type']=='scene_draft'
        with self.library.connection() as library_db:
            row=library_db.execute('SELECT * FROM scene_candidates WHERE project_id=? AND version_id=?' if scene else
                'SELECT call_id,content_hash,payload FROM refinement_candidates WHERE project_id=? AND id=?',
                (project,request['candidate_version_id'])).fetchone()
        if not row: return missing
        candidate=json.loads(row['payload']);scope=candidate.get('root_scope' if scene else 'scope',{});basis=scope.get('basis',{})
        sample=next(s for s in study['request']['samples'] if s['id']==request['sample_id'])
        if scene:
            try:self._scene_source(study,sample,scope)
            except LibraryError:return missing
            if row['root_call_id']!=row['call_id'] or row['content_hash']!=outcome['candidate']['source_hash']:return missing
        elif (basis.get('project_id')!=project or basis.get('task',{}).get('source_version')!=sample['version_id'] or
            basis.get('source',{}).get('source_hash')!=study['sources'][sample['id']]['source_hash'] or
            row['content_hash']!=outcome['candidate']['source_hash']): return missing
        call=db.execute('SELECT * FROM skill_calls WHERE id=?',(row['call_id'],)).fetchone()
        if not call or call['state']!='completed' or call['experiment_id']!=study['request']['experiment_id']: return missing
        admission=json.loads(call['admission']);config=study['configuration']
        if (admission.get('project_id')!=project or admission.get('model')!=study['request']['model'] or
            admission.get('task_type')!=study['request']['task_type'] or call['skill_key'] not in config['skill_keys'] or
            admission.get('skill_epoch')!=config['skill_epochs'].get(call['skill_key']) or
            admission.get('profile_revision')!=study['profile_revision']): return missing
        records=[(r['kind'],json.loads(r['detail'])) for r in db.execute('SELECT kind,detail FROM lifecycle_events WHERE entity=? ORDER BY sequence',(call['id'],))]
        scopes=[value for kind,value in records if kind=='workflow_scope']
        if (scopes!=[scope] or sum(kind=='output_checked' for kind,_ in records)!=1 or
            not any(kind=='execution_link' for kind,_ in records) or any(kind=='workflow_stale' for kind,_ in records)): return missing
        return {'status':'matched_local_record','call_id':call['id'],'skill_key':call['skill_key'],
                'reason':'已匹配本地运行和原稿来源；不代表真实服务或文学效果已独立验证。'}

    def _events(self, db, study_id):
        return [{'kind':r['kind'],'detail':json.loads(r['detail'])} for r in db.execute(
            "SELECT kind,detail FROM lifecycle_events WHERE entity=? AND kind LIKE 'evaluation_%' ORDER BY sequence",(study_id,))]

    def _study(self, db, project, study_id):
        events = self._events(db,study_id)
        if not events or events[0]['kind']!='evaluation_created' or events[0]['detail']['project_id']!=project:
            raise LibraryError('评估不属于当前作品。')
        return events[0]['detail'],events

    def _retry(self, events, request):
        for event in events:
            old=event['detail']
            if old.get('request',{}).get('request_id')==request['request_id']:
                if old['request']!=request: raise RevisionConflict('评估请求标识已用于不同内容。')
                return old
        return None

    def create(self, project, request):
        req=Study.model_validate(request); payload=req.model_dump()
        if not req.confirmed: raise LibraryError('请确认固定样本、配置及评价门槛。')
        with self.runtime._transaction() as db:
            if self._events(db,req.request_id):
                old,_=self._study(db,project,req.request_id)
                if old['request']!=payload:raise RevisionConflict('评估请求标识已用于其他计划。')
                return {'id':req.request_id}
        with self.library.connection() as db:
            self.library.project(db,project)
            sources={s.id:self.sources._source(db,project,s.document_id,s.version_id) for s in req.samples}
            scene_sources={}
            if req.task_type=='scene_draft':
                for sample in req.samples:
                    row=db.execute('SELECT c.id,c.position,h.version_id FROM chapters c LEFT JOIN chapter_heads h ON h.project_id=c.project_id AND h.chapter_id=c.id WHERE c.project_id=? AND c.document_id=?',(project,sample.document_id)).fetchone()
                    if not row or row['version_id']!=sample.version_id:raise LibraryError('场景评估须选择当前已接受的章节原稿。')
                    scene_sources[sample.id]={'chapter_id':row['id'],'position':row['position']}
                if len({v['chapter_id'] for v in scene_sources.values()})!=len(req.samples):raise LibraryError('同章不同版本不能跨开发与留出集合。')
        hashes=[s['source_hash'] for s in sources.values()]
        if len(set(hashes))!=len(hashes): raise LibraryError('重复文本不能伪装为独立开发/留出样本。')
        if sum(len(s['text'].encode()) for s in sources.values())>2_000_000:
            raise LibraryError('本次评估样本超过 2 MB，请缩小固定样本集。')
        with self.runtime._transaction() as db:
            events=self._events(db,req.request_id)
            if events:
                old,_=self._study(db,project,req.request_id)
                if old['request']!=payload: raise RevisionConflict('评估请求标识已用于其他计划。')
                return {'id':req.request_id}
            profile=db.execute('SELECT * FROM experiments WHERE id=? AND project_id=?',(req.experiment_id,project)).fetchone()
            if not profile or not profile['active']: raise LibraryError('缺少有效的本作品实验配置。')
            config=json.loads(profile['configuration'])
            if req.model not in config['models'] or req.task_type not in config['task_types']:
                raise LibraryError('评估模型或任务超出实验范围。')
            frozen={'project_id':project,'request':payload,'configuration':config,
                    'profile_revision':profile['revision'],'sources':sources}
            if scene_sources:frozen['scene_sources']=scene_sources
            self.runtime._event(db,'evaluation_created',req.request_id,frozen)
            return {'id':req.request_id}

    def record_outcome(self, project, study_id, request):
        req=Outcome.model_validate(request); payload=req.model_dump()
        if not req.confirmed: raise LibraryError('请确认本次结果和费用。')
        with self.runtime._transaction() as db:
            study,events=self._study(db,project,study_id)
            old=self._retry(events,payload)
            if old: return {'id':req.request_id}
            sample=next((s for s in study['request']['samples'] if s['id']==req.sample_id),None)
            if not sample or req.attempt>=study['request']['attempts_per_sample']:
                raise LibraryError('尝试不在预先固定的样本计划内。')
            if any(e['kind']=='evaluation_outcome' and e['detail']['request']['sample_id']==req.sample_id and
                   e['detail']['request']['attempt']==req.attempt for e in events):
                raise RevisionConflict('该次尝试已保存，不能挑选新结果覆盖。')
            candidate=None
            if req.candidate_version_id:
                candidate=self.sources.source(project,sample['document_id'],req.candidate_version_id)
                if req.candidate_version_id==sample['version_id']:
                    raise LibraryError('候选必须是独立保存的版本。')
            bound=next((e['detail'] for e in events if e['kind']=='evaluation_bound' and e['detail']['sample_id']==req.sample_id and e['detail']['attempt']==req.attempt),None)
            if bound:
                call=db.execute('SELECT state FROM skill_calls WHERE id=?',(bound['call_id'],)).fetchone()
                allowed={'completed':{'completed'},'failed':{'failed','incomplete'},'cancelled':{'cancelled_before_dispatch'},'unknown':{'outcome_unknown','unknown_acknowledged'}}
                if not call or call['state'] not in allowed[req.status]:
                    raise LibraryError('结果与已绑定生成的实际状态不一致。')
                if candidate:
                    with self.library.connection() as library_db:
                        scene=study['request']['task_type']=='scene_draft'
                        saved=library_db.execute('SELECT call_id,root_call_id FROM scene_candidates WHERE project_id=? AND version_id=?' if scene else
                            'SELECT call_id FROM refinement_candidates WHERE project_id=? AND id=?',(project,req.candidate_version_id)).fetchone()
                    if not saved or saved['call_id']!=bound['call_id'] or scene and saved['root_call_id']!=saved['call_id']:
                        raise LibraryError('候选不是本次预登记生成的结果。')
            # Random assignment is persisted before any reader request and never returned as a role label.
            result={'request':payload,'candidate':candidate,'candidate_side':secrets.choice(['A','B'])}
            self.runtime._event(db,'evaluation_outcome',study_id,result)
            return {'id':req.request_id}

    def _pair(self, study, outcome):
        req=outcome['request']; original=study['sources'][req['sample_id']]['text']
        candidate=outcome['candidate']['text']
        sides={'A':candidate,'B':original} if outcome['candidate_side']=='A' else {'A':original,'B':candidate}
        return {'outcome_id':req['request_id'],'texts':sides,'pair_hash':digest(canonical(sides))}

    def pair(self, project, study_id, outcome_id):
        with self.runtime._transaction() as db:
            study,events=self._study(db,project,study_id)
            outcome=next((e['detail'] for e in events if e['kind']=='evaluation_outcome' and
                          e['detail']['request']['request_id']==outcome_id),None)
            if not outcome or not outcome['candidate']: raise LibraryError('该尝试没有可盲读的完整候选。')
            return self._pair(study,outcome)

    def review(self, project, study_id, request):
        req=ReadingReview.model_validate(request); payload=req.model_dump()
        if not req.confirmed: raise LibraryError('请确认实际阅读后的评价。')
        with self.runtime._transaction() as db:
            study,events=self._study(db,project,study_id)
            if self._retry(events,payload): return {'id':req.request_id}
            if any(e['kind']=='evaluation_review' and e['detail']['request']['outcome_id']==req.outcome_id for e in events):
                raise RevisionConflict('本次盲评已有结果，不能用重复评分改变统计。')
            outcome=next((e['detail'] for e in events if e['kind']=='evaluation_outcome' and e['detail']['request']['request_id']==req.outcome_id),None)
            if not outcome or not outcome['candidate']: raise LibraryError('没有完整候选，不能填写成功评价。')
            if req.pair_hash!=self._pair(study,outcome)['pair_hash']: raise RevisionConflict('阅读文本与当前固定对照不一致。')
            self.runtime._event(db,'evaluation_review',study_id,{'request':payload})
            return {'id':req.request_id}

    def report(self, project, study_id, *, _db=None):
        with (nullcontext(_db) if _db is not None else self.runtime._transaction()) as db:
            study,events=self._study(db,project,study_id)
            outcomes=[e['detail'] for e in events if e['kind']=='evaluation_outcome']
            reviews={e['detail']['request']['outcome_id']:e['detail']['request'] for e in events if e['kind']=='evaluation_review'}
            splits={s['id']:s['split'] for s in study['request']['samples']}
            counts={s:{'planned':sum(v==s for v in splits.values())*study['request']['attempts_per_sample'],
                'completed':0,'failed':0,'cancelled':0,'unknown':0,'reviewed':0,'wins':0,'original_wins':0,
                'tie':0,'neither':0,'regressions':0} for s in ('development','holdout')}
            for outcome in outcomes:
                request=outcome['request']; count=counts[splits[request['sample_id']]];count[request['status']]+=1
                review=reviews.get(request['request_id'])
                if review:
                    count['reviewed']+=1
                    choice=review['choice']
                    key=choice if choice in ('tie','neither') else 'wins' if choice==outcome['candidate_side'] else 'original_wins'
                    count[key]+=1;count['regressions']+=int(review['factual_regression'] or review['voice_regression'])
            for count in counts.values():
                count['pending']=count['planned']-sum(count[k] for k in ('completed','failed','cancelled','unknown'))
                count['win_rate']=count['wins']/count['planned']
            hold=counts['holdout'];plan=study['request']
            verdict='inconclusive'
            if not hold['pending'] and hold['reviewed']==hold['completed'] and hold['reviewed']>=plan['minimum_holdout_reviews']:
                verdict='passed' if hold['win_rate']>=plan['minimum_win_rate'] and hold['regressions']<=plan['maximum_regressions'] else 'failed'
            costs=[o['request']['actual_cost_minor'] for o in outcomes]
            calls=[]
            for row in db.execute('SELECT * FROM skill_calls WHERE experiment_id=? ORDER BY created,id',(plan['experiment_id'],)):
                records=[(e['kind'],json.loads(e['detail'])) for e in db.execute('SELECT kind,detail FROM lifecycle_events WHERE entity=? ORDER BY sequence',(row['id'],))]
                scopes=[detail for kind,detail in records if kind=='workflow_scope']
                scope=scopes[0] if len(scopes)==1 else {}
                calls.append({'id':row['id'],'state':row['state'],'skill_key':row['skill_key'],
                    'parent_call_id':scope.get('parent_call_id'), 'task_type':json.loads(row['admission'])['task_type'],
                    'estimated_input_tokens':row['estimated_input'],'actual_input_tokens':row['actual_input'],
                    'model_call_ids':[detail['model_call_id'] for kind,detail in records if kind=='execution_link']})
            return {'id':study_id,'title':plan['title'],'counts':counts,'evaluation_status':verdict,
                'known_cost_minor':sum(c for c in costs if c is not None),
                'unknown_cost_attempts':sum(c is None for c in costs)+sum(c['pending'] for c in counts.values()),
                'outcomes':[o['request'] for o in outcomes], 'plan':plan,
                'generation_bindings':[e['detail'] for e in events if e['kind']=='evaluation_bound'],
                'configuration_calls':calls,
                'configuration_usage':{'calls':len(calls),'known_input_tokens':sum(c['actual_input_tokens'] or 0 for c in calls),
                    'unknown_input_calls':sum(c['actual_input_tokens'] is None and c['state']!='cancelled_before_dispatch' for c in calls),
                    'scope':'整个实验配置，包含辅助、失败及其他评估调用；不等于本评估独占费用。'},
                'attribution':{o['request']['request_id']:self._attribution(db,study,o) for o in outcomes},
                'default_release_allowed':False,
                'note':'盲评统计不证明候选生成配置与真实服务归因；默认发布仍需运行来源与范围校验。'}

    def list(self, project):
        with self.runtime._transaction() as db:
            rows=db.execute("SELECT entity,detail FROM lifecycle_events WHERE kind='evaluation_created' ORDER BY sequence DESC")
            return [{'id':r['entity'],'title':d['request']['title']} for r in rows if (d:=json.loads(r['detail']))['project_id']==project][:200]
