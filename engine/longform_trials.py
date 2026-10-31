"""Remaining longform phases and all-phase cost accounting; imported evidence stays declared."""
import json
from typing import Annotated, Literal
from pydantic import Field, model_validator
from engine.library import LibraryError, RevisionConflict
from engine.memory_contract import Contract, Id, Text
from engine.longform_evaluation import LongformEvaluation, Hash
from engine.skill_registry import digest


class PhaseOutcome(Contract):
    request_id: Id
    phase: Literal['initial_build','impact','rebuild','generation','continuous']
    case_id: Text
    status: Literal['completed','failed','cancelled','budget_skipped','unknown']
    input_hash: Hash | None = None
    artifact: Annotated[str,Field(max_length=200000)] = ''
    calls: Annotated[int,Field(ge=0,le=10000)]
    input_tokens: Annotated[int,Field(ge=0,le=1000000000)] | None
    elapsed_seconds: Annotated[int,Field(ge=0,le=2592000)]
    actual_cost_minor: Annotated[int,Field(ge=0,le=10**12)] | None
    selected_record_ids: Annotated[list[Id],Field(max_length=4096)] = []
    original_snapshot_before: Hash | None = None
    original_snapshot_after: Hash | None = None
    isolated_branch: Text | None = None
    dirty_gate_observed: bool = False
    old_epoch_released: bool = False
    critical_violations: Annotated[list[Text],Field(max_length=100)] = []
    residual_issues: Annotated[list[Text],Field(max_length=100)] = []
    author_edit_seconds: Annotated[int,Field(ge=0,le=864000)] = 0
    reviewer: Text
    note: Text
    confirmed: bool

    @model_validator(mode='after')
    def output(self):
        if self.status=='completed' and (not self.input_hash or not self.artifact.strip()):raise ValueError('完成阶段须保存输入指纹和完整产物。')
        if len(self.selected_record_ids)!=len(set(self.selected_record_ids)):raise ValueError('影响记录不能重复。')
        if self.status=='completed' and self.phase in ('impact','rebuild') and (
            not self.isolated_branch or not self.original_snapshot_before or not self.original_snapshot_after):
            raise ValueError('改稿阶段须登记隔离分支和原稿前后指纹。')
        return self


def slots(study):
    plan=study['request'];result={}
    for key in study['sources']:result['initial_build:'+key]={'phase':'initial_build','case_id':key,'snapshot_id':key}
    for case in plan['changes']:
        for phase in ('impact','rebuild'):result[phase+':'+case['id']]={'phase':phase,'case_id':case['id'],'snapshot_id':case['snapshot_id']}
    queries={q['id']:q for q in plan['queries']}
    for key in plan['generation_query_ids']:result['generation:'+key]={'phase':'generation','case_id':key,'snapshot_id':queries[key]['snapshot_id']}
    for key in plan['continuous_chapter_ids']:
        result['continuous:'+key]={'phase':'continuous','case_id':key,'snapshot_id':plan['continuous_snapshot_id']}
    return result


class LongformTrials:
    def __init__(self,library,runtime):self.evaluation=LongformEvaluation(library,runtime);self.runtime=runtime

    def record(self,project,key,request):
        req=PhaseOutcome.model_validate(request);payload=req.model_dump()
        if not req.confirmed:raise LibraryError('请确认实际阶段产物、检查结果和全部失败/重试用量。')
        with self.runtime._transaction() as db:
            study=self.evaluation._study(db,project,key);expected=slots(study);slot=req.phase+':'+req.case_id
            if slot not in expected:raise LibraryError('阶段结果不属于固定验收计划。')
            previous=[json.loads(r['detail']) for r in db.execute("SELECT detail FROM lifecycle_events WHERE kind='longform_phase_outcome' AND entity=?",(key,))]
            for old in previous:
                if old['request']['request_id']==req.request_id:
                    if old['request']!=payload:raise RevisionConflict('阶段请求标识已用于其他内容。')
                    return {'id':req.request_id}
                if old['slot']==slot:raise RevisionConflict('固定阶段已有结果，不能用后续结果覆盖失败。')
            if req.phase=='continuous':
                order=study['request']['continuous_chapter_ids'];index=order.index(req.case_id)
                completed={old['slot'] for old in previous if old['request']['status']=='completed'}
                if req.status=='completed' and any('continuous:'+prior not in completed for prior in order[:index]):
                    raise LibraryError('连续试写须保留前章完成记录，不能跳过失败冒充连续完成。')
            # Bad source fingerprints are retained as failed safety evidence rather than silently discarded.
            original=study['sources'][expected[slot]['snapshot_id']]['source_snapshot_id']
            source_preserved=req.original_snapshot_before==req.original_snapshot_after==original if req.phase in ('impact','rebuild') else None
            from engine.longform_phase_calls import LongformPhaseCalls
            bound=LongformPhaseCalls.verify_outcome(db,key,payload)
            from engine.longform_changes import LongformChanges
            observed=LongformChanges.verify_outcome(db,key,payload)
            self.runtime._event(db,'longform_phase_outcome',key,{'request':payload,'slot':slot,
                'artifact_hash':digest(req.artifact),'declared_source_preserved':source_preserved,
                'evidence_origin':'verified_local_impact_with_reviewer_declaration' if observed else
                    'verified_calls_with_reviewer_declaration' if bound else 'imported_reviewer_declaration'})
        return {'id':req.request_id}

    def report(self,project,key):
        with self.runtime._transaction() as db:
            study=self.evaluation._study(db,project,key);expected=slots(study)
            records=[json.loads(r['detail']) for r in db.execute("SELECT detail FROM lifecycle_events WHERE kind='longform_phase_outcome' AND entity=?",(key,))]
            queries=[json.loads(r['detail']) for r in db.execute("SELECT detail FROM lifecycle_events WHERE kind='longform_query_outcome' AND entity=?",(key,))]
        by_slot={r['slot']:r for r in records};changes={c['id']:c for c in study['request']['changes']};rows=[]
        for slot,planned in expected.items():
            value=by_slot.get(slot);req=value['request'] if value else {};impact=None
            if planned['phase']=='impact':
                case=changes[planned['case_id']];selected=set(req.get('selected_record_ids',[])) if req.get('status')=='completed' else set()
                impact={'recall':len(selected&set(case['affected_ids']))/len(case['affected_ids']),
                    'false_positive':len(selected&set(case['unaffected_ids']))/len(case['unaffected_ids']),
                    'unlabelled_selected':len(selected-set(case['affected_ids'])-set(case['unaffected_ids']))}
            rows.append({**planned,'status':req.get('status','not_run'),'impact':impact,
                'declared_source_preserved':value['declared_source_preserved'] if value else None,'dirty_gate_observed':req.get('dirty_gate_observed',False),
                'old_epoch_released':req.get('old_epoch_released',False),'critical_violations':req.get('critical_violations',[]),
                'residual_issues':req.get('residual_issues',[]),'author_edit_seconds':req.get('author_edit_seconds',0),
                'artifact_hash':value['artifact_hash'] if value else None})
        all_attempts=queries+[r['request'] for r in records]
        def usage(values):return {'calls':sum(v['calls'] for v in values),'known_input_tokens':sum(v['input_tokens'] or 0 for v in values),
            'unknown_input_attempts':sum(v['input_tokens'] is None for v in values),'elapsed_seconds':sum(v['elapsed_seconds'] for v in values),
            'known_cost_minor':sum(v['actual_cost_minor'] or 0 for v in values),'unknown_cost_attempts':sum(v['actual_cost_minor'] is None for v in values)}
        costs=usage(all_attempts);config=study['request']['configuration']
        return {'id':key,'phases':rows,'complete':bool(rows) and all(r['status']=='completed' for r in rows),
            'recorded':len(records),'planned':len(expected),'costs':costs,
            'by_phase_costs':{'query':usage(queries),**{p:usage([r['request'] for r in records if r['request']['phase']==p]) for p in ('initial_build','impact','rebuild','generation','continuous')}},
            'budget_exceeded':costs['calls']>config['max_calls'] or costs['known_input_tokens']>config['max_input_tokens'] or costs['elapsed_seconds']>config['max_seconds'],
            'original_changed_or_unproven':sum(r['declared_source_preserved'] is not True for r in rows if r['phase'] in ('impact','rebuild')),
            'old_epoch_releases':sum(r['old_epoch_released'] for r in rows),'critical_violations':sum(len(r['critical_violations']) for r in rows),
            'frozen_thresholds':study.get('thresholds'),'release_ready':False,
            'boundary':'阶段产物与人工检查声明已归档；尚未独立核对原稿隔离、实际模型调用或服务费用，不能据此发布真实长篇达标结论。'}
