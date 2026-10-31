"""Fixed two-arm scene experiments for author preferences, without changing preferences."""
import json
import secrets
from typing import Annotated, Literal

from pydantic import Field

from engine.detection_evidence import Contract, Hash
from engine.library import LibraryError, RevisionConflict
from engine.memory_contract import Id
from engine.scene_runner import SceneRunner, SceneRunRequest
from engine.skill_registry import canonical, digest


Arm = Literal['enabled', 'disabled']


class PreferenceComparisonPlan(Contract):
    request_id: Id
    title: Annotated[str, Field(min_length=1, max_length=200)]
    chapter_id: Id
    profile_id: Id
    model: Annotated[str, Field(min_length=1, max_length=128)]
    scene: SceneRunRequest
    confirmed: bool


class PreferenceComparisonBinding(Contract):
    comparison_id: Id
    arm: Arm


class PreferenceComparisonOutcome(Contract):
    request_id: Id
    arm: Arm
    status: Literal['completed','failed','cancelled','unknown']
    version_id: Id | None = None
    note: Annotated[str, Field(min_length=1, max_length=4000)]
    confirmed: bool


class PreferenceComparisonReview(Contract):
    request_id: Id
    pair_hash: Hash
    choice: Literal['A','B','tie','neither']
    reviewer: Annotated[str, Field(min_length=1, max_length=200)]
    reason: Annotated[str, Field(min_length=1, max_length=4000)]
    preference_misapplied: bool
    factual_regression: bool
    author_edit_seconds: dict[Literal['A','B'], Annotated[int, Field(ge=0,le=864000)]]
    confirmed: bool


class PreferenceComparison:
    event_prefix = "preference_compare"
    review_model = PreferenceComparisonReview

    def __init__(self, library, runtime, registry):
        self.library, self.runtime, self.registry = library, runtime, registry
        self.runner = SceneRunner(library, registry, runtime)

    def arm_request(self, scene, arm):
        return {**scene.model_dump(),'preferences_enabled':arm=='enabled'}

    def _events(self, db, project, comparison):
        events = [{'kind':r['kind'], 'detail':json.loads(r['detail'])} for r in db.execute(
            f"SELECT kind,detail FROM lifecycle_events WHERE entity=? AND kind LIKE '{self.event_prefix}_%' ORDER BY sequence",(comparison,))]
        if not events or events[0]['kind']!=f'{self.event_prefix}_created' or events[0]['detail']['project_id']!=project:
            raise LibraryError('场景对照不属于当前作品。')
        return events[0]['detail'], events

    def _retry(self, events, request):
        for event in events:
            old=event['detail'].get('request')
            if old and old['request_id']==request['request_id']:
                if old!=request: raise RevisionConflict('请求标识已用于其他场景对照内容。')
                return True
        return False

    def create(self, project, request):
        req=PreferenceComparisonPlan.model_validate(request); payload=req.model_dump()
        if not req.confirmed: raise LibraryError('请确认固定场景、模型与两种条件各一次的计划。')
        if req.scene.voice_call_id: raise LibraryError('场景对照请使用未附加声音调用的共同场景，避免混入另一项变化。')
        with self.runtime._transaction() as db:
            if db.execute(f"SELECT 1 FROM lifecycle_events WHERE entity=? AND kind='{self.event_prefix}_created'",(req.request_id,)).fetchone():
                old,_=self._events(db,project,req.request_id)
                if PreferenceComparisonPlan.model_validate(old['request']).model_dump()!=payload: raise RevisionConflict('对照标识已经用于其他场景。')
                return {'id':req.request_id}
        with self.library.connection() as db:
            book=self.library.project(db,project); chapter=self.library.chapter(db,project,req.chapter_id)
        scopes={arm:self.runner.prepare(project,book['branch_id'],self.arm_request(req.scene,arm),model=req.model)
            for arm in ('enabled','disabled')}
        records={arm:scope.record for arm,scope in scopes.items()}
        if any(r['plan_reference']['chapter']['position']!=chapter['position'] for r in records.values()):
            raise LibraryError('目标章节与固定场景位置不符。')
        if records['enabled']['preference_snapshot']!=records['disabled']['preference_snapshot']:
            raise RevisionConflict('准备两种条件时偏好发生变化，请重新固定。')
        if self.event_prefix=='preference_compare' and not records['enabled']['preference_snapshot']['included']:
            raise LibraryError('该场景没有匹配的已确认偏好，不能伪装为有/无偏好实验。')
        for scope in scopes.values(): self.runner.recheck(scope)
        with self.runtime._transaction() as db:
            if db.execute(f"SELECT 1 FROM lifecycle_events WHERE entity=? AND kind='{self.event_prefix}_created'",(req.request_id,)).fetchone():
                old,_=self._events(db,project,req.request_id)
                if PreferenceComparisonPlan.model_validate(old['request']).model_dump()!=payload: raise RevisionConflict('对照标识已使用。')
                return {'id':req.request_id}
            profile=db.execute('SELECT * FROM experiments WHERE id=? AND project_id=?',(req.profile_id,project)).fetchone()
            if not profile or not profile['active']: raise LibraryError('缺少本作品有效实验授权。')
            config=json.loads(profile['configuration'])
            if req.model not in config['models'] or 'scene_draft' not in config['task_types'] or config.get('release_id'):
                raise LibraryError('场景对照须使用覆盖该模型和场景初稿的实验配置。')
            frozen={'project_id':project,'request':payload,'scopes':records,'configuration':config,
                'profile_revision':profile['revision'],'enabled_side':secrets.choice(['A','B'])}
            if len(canonical(frozen).encode())>4_000_000: raise LibraryError('固定对照超过 4 MB，请缩小场景上下文。')
            self.runtime._event(db,f'{self.event_prefix}_created',req.request_id,frozen)
            return {'id':req.request_id}

    def bind(self, project, binding, call_id, scope):
        req=PreferenceComparisonBinding.model_validate(binding)
        with self.runtime._transaction() as db:
            fixed,events=self._events(db,project,req.comparison_id)
            if scope!=fixed['scopes'][req.arm]: raise LibraryError('调用并非固定场景的指定偏好条件。')
            wanted={**req.model_dump(),'call_id':call_id}
            for e in events:
                if e['kind']==f'{self.event_prefix}_bound' and e['detail']['arm']==req.arm:
                    if e['detail']!=wanted: raise RevisionConflict('该条件已绑定调用，不能重抽替换。')
                    return wanted
                if e['kind']==f'{self.event_prefix}_outcome' and e['detail']['request']['arm']==req.arm:
                    raise RevisionConflict('已结算条件不能补充或替换生成。')
            call=db.execute('SELECT * FROM skill_calls WHERE id=?',(call_id,)).fetchone()
            if not call or call['state']!='reserved' or call['experiment_id']!=fixed['request']['profile_id']:
                raise LibraryError('须在固定实验的调用派发前登记。')
            admission=json.loads(call['admission'])
            if (admission['project_id']!=project or admission['model']!=fixed['request']['model'] or admission['task_type']!='scene_draft' or
                admission['profile_revision']!=fixed['profile_revision'] or admission['skill_epoch']!=fixed['configuration']['skill_epochs'].get(call['skill_key'])):
                raise LibraryError('调用的配置版本已变化。')
            if db.execute("SELECT 1 FROM lifecycle_events WHERE kind IN ('preference_compare_bound','research_compare_bound') AND json_extract(detail,'$.call_id')=?",(call_id,)).fetchone():
                raise LibraryError('同一调用不能充作多个对照样本。')
            self.runtime._event(db,f'{self.event_prefix}_bound',req.comparison_id,wanted)
            return wanted

    def outcome(self, project, comparison, request):
        req=PreferenceComparisonOutcome.model_validate(request); payload=req.model_dump()
        if not req.confirmed: raise LibraryError('请确认保留本次结果，包括失败或未知。')
        if (req.status=='completed') != (req.version_id is not None): raise LibraryError('完成条件须绑定保存版本，其他状态不得携带候选。')
        with self.runtime._transaction() as db:
            fixed,events=self._events(db,project,comparison)
            if self._retry(events,payload): return {'id':req.request_id}
            if any(e['kind']==f'{self.event_prefix}_outcome' and e['detail']['request']['arm']==req.arm for e in events):
                raise RevisionConflict('该条件已结算，不能挑稿覆盖。')
            binding=next((e['detail'] for e in events if e['kind']==f'{self.event_prefix}_bound' and e['detail']['arm']==req.arm),None)
            call=db.execute('SELECT * FROM skill_calls WHERE id=?',(binding['call_id'],)).fetchone() if binding else None
            # A completed response can still be unusable (stale scope, rejected saving); counting it as failure cannot inflate success.
            allowed={'completed':{'completed'},'failed':{'failed','incomplete','completed'},'cancelled':{'cancelled_before_dispatch'},'unknown':{'outcome_unknown','unknown_acknowledged'}}
            if call and call['state'] not in allowed[req.status] or not call and req.status!='cancelled':
                raise LibraryError('结果与调用实际状态不一致；未调用条件只能取消。')
            text=None
            if req.version_id:
                with self.library.connection() as manuscript:
                    row=manuscript.execute('SELECT * FROM scene_candidates WHERE project_id=? AND version_id=?',(project,req.version_id)).fetchone()
                if (not row or row['call_id']!=call['id'] or row['root_call_id']!=call['id'] or row['chapter_id']!=fixed['request']['chapter_id'] or
                    json.loads(row['payload'])['root_scope']!=fixed['scopes'][req.arm]):
                    raise LibraryError('候选不是该条件的完整初稿，不能替换或混入后续精修。')
                text=self.library.read_blob(project,row['content_hash']).decode('utf-8')
                if db.execute("SELECT 1 FROM lifecycle_events WHERE entity=? AND kind='workflow_stale'",(call['id'],)).fetchone():
                    raise LibraryError('生成期间来源变化的候选不能作为完成条件。')
            self.runtime._event(db,f'{self.event_prefix}_outcome',comparison,{'request':payload,'text':text,
                'call_id':call['id'] if call else None,'actual_input_tokens':call['actual_input'] if call else 0})
            return {'id':req.request_id}

    def _pair(self, fixed, events):
        results={e['detail']['request']['arm']:e['detail'] for e in events if e['kind']==f'{self.event_prefix}_outcome'}
        if len(results)!=2 or any(r['request']['status']!='completed' for r in results.values()):
            raise LibraryError('两种条件都须有完整候选，失败和未知不伪装成可比较文本。')
        enabled=fixed['enabled_side']; disabled='B' if enabled=='A' else 'A'
        texts={enabled:results['enabled']['text'],disabled:results['disabled']['text']}
        return {'texts':texts,'pair_hash':digest(canonical(texts))}

    def pair(self, project, comparison):
        with self.runtime._transaction() as db:
            fixed,events=self._events(db,project,comparison)
            return self._pair(fixed,events)

    def review(self, project, comparison, request):
        req=self.review_model.model_validate(request); payload=req.model_dump()
        if not req.confirmed or set(req.author_edit_seconds)!={'A','B'}: raise LibraryError('请确认两份文本的实际阅读及修改用时。')
        with self.runtime._transaction() as db:
            fixed,events=self._events(db,project,comparison)
            if self._retry(events,payload): return {'id':req.request_id}
            if any(e['kind']==f'{self.event_prefix}_review' for e in events): raise RevisionConflict('本对照已有评价，不能重复评分。')
            if self._pair(fixed,events)['pair_hash']!=req.pair_hash: raise RevisionConflict('阅读文本与固定对照不一致。')
            self.runtime._event(db,f'{self.event_prefix}_review',comparison,{'request':payload})
            return {'id':req.request_id}

    def report(self, project, comparison):
        with self.runtime._transaction() as db:
            fixed,events=self._events(db,project,comparison); arms={}
            for arm in ('enabled','disabled'):
                binding=next((e['detail'] for e in events if e['kind']==f'{self.event_prefix}_bound' and e['detail']['arm']==arm),None)
                outcome=next((e['detail'] for e in events if e['kind']==f'{self.event_prefix}_outcome' and e['detail']['request']['arm']==arm),None)
                call=db.execute('SELECT state FROM skill_calls WHERE id=?',(binding['call_id'],)).fetchone() if binding else None
                with self.library.connection() as manuscript:
                    saved=manuscript.execute('SELECT version_id FROM scene_candidates WHERE project_id=? AND call_id=?',
                        (project,binding['call_id'])).fetchone() if binding else None
                scope=fixed['scopes'][arm]
                arms[arm]={'scope_hash':digest(canonical(scope)),'scene':scope['request'],'call_id':binding['call_id'] if binding else None,
                    'call_state':call['state'] if call else None,'outcome':outcome['request'] if outcome else None,
                    'candidate_version_id':saved['version_id'] if saved else None,
                    'actual_input_tokens':outcome['actual_input_tokens'] if outcome else None}
            review=next((e['detail']['request'] for e in events if e['kind']==f'{self.event_prefix}_review'),None)
            conclusion='not_reviewed'
            if review:
                conclusion=review['choice'] if review['choice'] in ('tie','neither') else 'enabled_preferred' if review['choice']==fixed['enabled_side'] else 'disabled_preferred'
            return {'id':comparison,'title':fixed['request']['title'],'chapter_id':fixed['request']['chapter_id'],
                'profile_id':fixed['request']['profile_id'],'model':fixed['request']['model'],'arms':arms,'planned_calls':2,
                'preference_revision':fixed['scopes']['enabled']['preference_snapshot']['revision'],
                'conclusion':conclusion,'review':review,'automatic_preference_change':False,'default_release_allowed':False}

    def list(self, project):
        with self.runtime._transaction() as db:
            return [{'id':row['entity'],'title':fixed['request']['title']} for row in db.execute(
                f"SELECT entity,detail FROM lifecycle_events WHERE kind='{self.event_prefix}_created' ORDER BY sequence DESC")
                if (fixed:=json.loads(row['detail']))['project_id']==project][:200]
