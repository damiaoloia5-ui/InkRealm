"""Prospective LG attribution for existing, author-reviewed studio workflows."""
import asyncio
from contextlib import aclosing
import json
import math
import time
from typing import Literal

from engine.library import LibraryError, RevisionConflict
from engine.memory_contract import Contract, Id, Text
from engine.longform_evaluation import LongformEvaluation
from engine.longform_trials import slots
from engine.skill_registry import canonical, digest


class PhaseBinding(Contract):
    project_id: Id
    study_id: Id
    phase: Literal['initial_build','rebuild','generation','continuous']
    case_id: Text


def bound_calls(db, study):
    result=[]
    for row in db.execute("SELECT detail FROM lifecycle_events WHERE kind='longform_phase_bound' AND entity=? ORDER BY sequence",(study,)):
        value=json.loads(row['detail']);call=dict(db.execute('SELECT * FROM skill_calls WHERE id=?',(value['call_id'],)).fetchone())
        finish=db.execute("SELECT created FROM lifecycle_events WHERE entity=? AND kind IN ('call_finished','interruption_acknowledged') ORDER BY sequence LIMIT 1",(call['id'],)).fetchone()
        # A crashed request keeps its full reserved time; acknowledging it never frees that time.
        duration=value['timeout'] if not finish or call['state']=='unknown_acknowledged' else min(value['timeout'],max(0,math.ceil(finish['created']-value['created_at'])))
        result.append({**value,'state':call['state'],'input_tokens':call['actual_input'],
            'elapsed_seconds':duration,'calls':0 if call['state'] in ('reserved','preparing','cancelled_before_dispatch') else 1})
    return result


def phase_usage(db, study):
    rows=bound_calls(db,study)
    return {'calls':len(rows),'input_reserved':sum(max(r['estimated_input'],r['input_tokens'] or 0) for r in rows),
        'seconds':sum(r['elapsed_seconds'] for r in rows),'slots':{r['slot'] for r in rows},
        'pending':any(r['state'] in ('reserved','preparing','dispatched','outcome_unknown') for r in rows)}


class LongformPhaseCalls:
    def __init__(self,library,runtime,registry,policy):
        self.library,self.runtime,self.registry,self.policy=library,runtime,registry,policy
        self.evaluation=LongformEvaluation(library,runtime)

    def configuration(self,model):
        connection=self.policy.connections.status()
        body={'runner':'longform-studio-phases-v1','catalog_hash':self.registry.catalog_hash,
            'sources_hash':self.registry.sources_hash,'model':model,
            'adapter_profile':connection.get('adapter_profile','chatgpt-subscription-text-v1'),
            'output_bound':'utf8_bytes','workflow_versions':['studio_auxiliary_v1','scene_draft_run_v1']}
        return {**body,'hash':digest(canonical(body))}

    def freeze(self,project,study,confirmed):
        if confirmed is not True:raise LibraryError('请确认冻结阶段执行配置，旧配置不能覆盖。')
        with self.runtime._transaction() as db:
            fixed=self.evaluation._study(db,project,study)
            config=self.configuration(fixed['request']['configuration']['model'])
            old=db.execute("SELECT detail FROM lifecycle_events WHERE kind='longform_phase_configuration' AND entity=?",(study,)).fetchone()
            if old:
                if json.loads(old['detail'])!=config:raise RevisionConflict('阶段配置已冻结，变更配置须新建验收计划。')
                return config
            if db.execute("SELECT 1 FROM lifecycle_events WHERE entity=? AND (kind='longform_phase_bound' OR (kind='longform_phase_outcome' AND json_extract(detail,'$.request.phase')!='impact'))",(study,)).fetchone():
                raise LibraryError('已有阶段记录的计划不能事后补冻结实际执行配置。')
            self.runtime._event(db,'longform_phase_configuration',study,config)
            return config

    def options(self,execution_project,stage):
        result=[]
        with self.runtime._transaction() as db:
            copies=[json.loads(r['detail']) for r in db.execute("SELECT detail FROM lifecycle_events WHERE kind='longform_workspace' AND json_extract(detail,'$.copy_project_id')=?",(execution_project,))]
            for copy in copies:
                study=self.evaluation._study(db,copy['project_id'],copy['study_id'])
                config=db.execute("SELECT detail FROM lifecycle_events WHERE kind='longform_phase_configuration' AND entity=?",(copy['study_id'],)).fetchone()
                for slot in slots(study).values():
                    if slot['snapshot_id']!=copy['request']['snapshot_id']:continue
                    case_id=copy['request'].get('case_id')
                    if case_id and (slot['phase']!='rebuild' or slot['case_id']!=case_id):continue
                    if (stage=='memory' and slot['phase'] in ('initial_build','rebuild') or stage=='draft' and slot['phase'] in ('generation','continuous')):
                        result.append({'project_id':copy['project_id'],'study_id':copy['study_id'],
                            'title':study['request']['title'],'phase':slot['phase'],'case_id':slot['case_id'],
                            'configuration_frozen':config is not None,'model':study['request']['configuration']['model']})
        return result

    def _source(self,db,req,scope):
        study=self.evaluation._study(db,req.project_id,req.study_id);slot=slots(study).get(req.phase+':'+req.case_id)
        if not slot:raise LibraryError('阶段不属于固定验收计划。')
        manifest,texts=self.evaluation.intake._require_analysis(db,req.project_id,slot['snapshot_id'],remote=True,purpose='longform_evaluation')
        row=db.execute("SELECT detail FROM lifecycle_events WHERE kind='longform_workspace' AND json_extract(detail,'$.study_id')=? AND json_extract(detail,'$.copy_project_id')=?",(req.study_id,scope['project_id'])).fetchone()
        if not row:raise LibraryError('实际调用必须在本计划的独立测试副本中进行。')
        copy=json.loads(row['detail'])
        if copy['request']['snapshot_id']!=slot['snapshot_id']:raise LibraryError('测试副本来源与阶段不一致。')
        case_id=copy['request'].get('case_id')
        if case_id and (req.phase!='rebuild' or req.case_id!=case_id):raise LibraryError('此独立副本只用于对应改稿案例的重建。')
        expected={c['chapter_id']:c['hash'] for c in copy['chapters']}
        if req.phase=='rebuild':
            case=next(c for c in study['request']['changes'] if c['id']==req.case_id);anchor=case['source']
            original=texts[anchor['chapter_id']].text
            changed=original[:anchor['start']]+case['replacement']+original[anchor['end']:]
            chapter=next(c for c in copy['chapters'] if c['source_id']==anchor['chapter_id'])
            expected[chapter['chapter_id']]=digest(changed)
        with self.library.connection() as manuscript:
            rows=manuscript.execute('SELECT c.id,c.position,v.content_hash,h.version_id FROM chapters c LEFT JOIN chapter_heads h ON h.project_id=c.project_id AND h.chapter_id=c.id LEFT JOIN versions v ON v.project_id=c.project_id AND v.id=h.version_id WHERE c.project_id=? ORDER BY c.position',(scope['project_id'],)).fetchall()
        if len(rows)!=len(copy['chapters']) or any(r['id']!=c['chapter_id'] or r['position']!=c['position'] for r,c in zip(rows,copy['chapters'])):
            raise LibraryError('测试副本章节序列不完整或已改变。')
        if req.phase in ('initial_build','rebuild'):
            if scope.get('kind')!='studio_auxiliary_v1' or scope.get('task_type')!='memory_extract':raise LibraryError('记忆阶段只能绑定记忆提取调用。')
            if any(r['content_hash']!=expected[r['id']] for r in rows):raise LibraryError('记忆阶段正文不符合固定原稿或本次唯一改稿。')
            options=scope['options'];current=next((r for r in rows if r['id']==options['chapter_id']),None)
            if not current or current['version_id']!=options['version_id']:raise LibraryError('提取版本不是测试副本当前正文。')
        else:
            if scope.get('kind')!='scene_draft_run_v1':raise LibraryError('试写阶段只能绑定完整场景初稿。')
            source_id=(next(q['chapter_id'] for q in study['request']['queries'] if q['id']==req.case_id)
                if req.phase=='generation' else req.case_id)
            chapter=next(c for c in copy['chapters'] if c['source_id']==source_id)
            # Plan chapter identifiers differ from manuscript chapter identifiers; position is the shared key.
            if scope['plan_reference']['chapter']['position']!=chapter['position']:raise LibraryError('试写规划章位与固定阶段不符。')
            if req.phase=='continuous':
                order=study['request']['continuous_chapter_ids'];prior=order[:order.index(req.case_id)]
                done={json.loads(r['detail'])['slot'] for r in db.execute("SELECT detail FROM lifecycle_events WHERE kind='longform_phase_outcome' AND entity=? AND json_extract(detail,'$.request.status')='completed'",(req.study_id,))}
                if any('continuous:'+key not in done for key in prior):raise LibraryError('先完成并核对前章，不能跳过失败继续试写。')
                for prior_id in prior:
                    previous=next(c for c in copy['chapters'] if c['source_id']==prior_id)
                    call_ids={json.loads(r['detail'])['call_id'] for r in db.execute("SELECT detail FROM lifecycle_events WHERE kind='longform_phase_bound' AND entity=? AND json_extract(detail,'$.slot')=?",(req.study_id,'continuous:'+prior_id))}
                    head=next(r for r in rows if r['id']==previous['chapter_id'])
                    with self.library.connection() as manuscript:
                        candidate=manuscript.execute('SELECT call_id,root_call_id,content_hash FROM scene_candidates WHERE project_id=? AND chapter_id=? AND version_id=?',(scope['project_id'],previous['chapter_id'],head['version_id'])).fetchone()
                    if not candidate or candidate['call_id'] not in call_ids or candidate['root_call_id']!=candidate['call_id']:
                        raise LibraryError('前章须接受本计划实际连续试写的完整候选，不能替换为其他稿件。')
                    expected[previous['chapter_id']]=candidate['content_hash']
            if any(r['content_hash']!=expected[r['id']] for r in rows):raise LibraryError('试写副本混入计划外修改，或前章实际候选尚未接受。')
        return study

    def bind(self,raw,execution,scope):
        req=PhaseBinding.model_validate(raw);call_id=execution.call['id'];slot=req.phase+':'+req.case_id
        if execution.workflow_scope!=canonical(scope) or scope.get('request_hash')!=execution.request.fingerprint:
            raise LibraryError('阶段来源快照必须与实际执行器的完整输入一致。')
        with self.runtime._transaction() as db:
            existing=db.execute("SELECT detail FROM lifecycle_events WHERE kind='longform_phase_bound' AND json_extract(detail,'$.call_id')=?",(call_id,)).fetchone()
            if existing:
                value=json.loads(existing['detail'])
                if value['binding']!=req.model_dump() or value['scope_hash']!=digest(canonical(scope)):raise RevisionConflict('同一调用已绑定其他阶段或输入。')
                return value
            study=self._source(db,req,scope);config=study['request']['configuration']
            frozen=db.execute("SELECT detail FROM lifecycle_events WHERE kind='longform_phase_configuration' AND entity=?",(req.study_id,)).fetchone()
            if not frozen or json.loads(frozen['detail'])!=self.configuration(config['model']):raise LibraryError('请先冻结当前阶段配置；配置变化须新建计划。')
            call=db.execute('SELECT * FROM skill_calls WHERE id=?',(call_id,)).fetchone();admission=json.loads(call['admission'])
            if call['state']!='reserved' or admission['project_id']!=scope['project_id'] or admission['model']!=config['model']:
                raise LibraryError('只能在调用发送前绑定固定模型与测试作品。')
            if db.execute("SELECT 1 FROM lifecycle_events WHERE entity=? AND kind='longform_phase_outcome' AND json_extract(detail,'$.slot')=?",(req.study_id,slot)).fetchone():raise LibraryError('该阶段已结束，不能追加较好的结果。')
            if db.execute("SELECT 1 FROM lifecycle_events WHERE kind IN ('evaluation_bound','preference_compare_bound','research_compare_bound') AND json_extract(detail,'$.call_id')=?",(call_id,)).fetchone():raise LibraryError('同一调用不能重复归入多个评估。')
            from engine.longform_execution import LongformExecution
            runs,usage=LongformExecution(self.library,self.runtime,self.policy)._usage(db,req.project_id,req.study_id)
            from engine.model_capabilities import request_input_bound
            estimated=request_input_bound(execution.request)
            if usage.get('phase_pending') or any(r['state'] in ('running','unknown') for r in runs.values()):raise LibraryError('本计划仍有进行中或未知调用，请先处理。')
            if usage['unknown_declared_input'] or usage['calls']>=config['max_calls'] or usage['input_reserved']+estimated>config['max_input_tokens'] or usage['seconds']>=config['max_seconds']:
                raise LibraryError('长稿计划的共享预算不足或已声明用量未知，尚未发送。')
            connection=self.policy.connections.status()
            value={'binding':req.model_dump(),'slot':slot,'call_id':call_id,'scope_hash':digest(canonical(scope)),
                'input_hash':execution.request.fingerprint,'estimated_input':estimated,'configuration_hash':json.loads(frozen['detail'])['hash'],
                'created_at':time.time(),'timeout':min(600,config['max_seconds']-usage['seconds']),
                'connection_id':connection.get('id'),'connection_revision':connection.get('revision')}
            self.runtime._event(db,'longform_phase_bound',req.study_id,value)
            return value

    async def stream(self,binding,execution,scope):
        req=PhaseBinding.model_validate(binding['binding'])
        remaining=binding['created_at']+binding['timeout']-time.time()
        if remaining<=0:raise LibraryError('阶段调用已超过预留时间，尚未发送。')
        original_check=execution.scope_check
        def recheck():
            original_check()
            with self.runtime._transaction() as db:
                self._source(db,req,scope)
                frozen=db.execute("SELECT detail FROM lifecycle_events WHERE kind='longform_phase_configuration' AND entity=?",(req.study_id,)).fetchone()
                if json.loads(frozen['detail'])!=self.configuration(execution.request.body['model']):raise LibraryError('阶段执行配置已变化。')
        execution.scope_check=recheck
        execution.local_output_bytes=execution._output_limit()
        execution.expected_connection=(binding['connection_id'],binding['connection_revision'])
        async with asyncio.timeout(remaining),aclosing(execution.stream()) as events:
            async for event in events:yield event

    def report(self,project,study):
        with self.runtime._transaction() as db:
            self.evaluation._study(db,project,study);rows=bound_calls(db,study)
            config=db.execute("SELECT detail FROM lifecycle_events WHERE kind='longform_phase_configuration' AND entity=?",(study,)).fetchone()
            groups={}
            for row in rows:
                events=db.execute('SELECT kind,detail FROM lifecycle_events WHERE entity=? ORDER BY sequence',(row['call_id'],)).fetchall()
                output=''.join(json.loads(e['detail'])['text'] for e in events if e['kind']=='output_chunk')
                row['output']=output;row['stale']=any(e['kind']=='workflow_stale' for e in events)
                row['model_links']=[json.loads(e['detail']) for e in events if e['kind']=='execution_link']
                groups.setdefault(row['slot'],[]).append(row)
            summaries={slot:self.aggregate(values) for slot,values in groups.items()}
        return {'configuration':json.loads(config['detail']) if config else None,'calls':rows,'phases':summaries,
            'boundary':'实际调用与用量记录；记忆覆盖、连续性、正确性及原稿安全仍须独立复核。','release_ready':False}

    @staticmethod
    def aggregate(rows):
        return {'input_hash':digest(canonical([r['input_hash'] for r in rows])),
            'artifact':canonical({'format':'longform-phase-output-manifest-v1','count':len(rows),
                'manifest_hash':digest(canonical([{'call_id':r['call_id'],'output_hash':digest(r['output'])} for r in rows]))}),
            'calls':sum(r['calls'] for r in rows),'input_tokens':None if any(r['input_tokens'] is None and r['calls'] for r in rows) else sum(r['input_tokens'] or 0 for r in rows),
            'elapsed_seconds':sum(r['elapsed_seconds'] for r in rows),'actual_cost_minor':None,
            'states':[r['state'] for r in rows],'stale':any(r['stale'] for r in rows)}

    @staticmethod
    def verify_outcome(db,study,request):
        slot=request['phase']+':'+request['case_id'];rows=[r for r in bound_calls(db,study) if r['slot']==slot]
        if not rows:return False
        for row in rows:
            events=db.execute('SELECT kind,detail FROM lifecycle_events WHERE entity=? ORDER BY sequence',(row['call_id'],)).fetchall()
            row['output']=''.join(json.loads(e['detail'])['text'] for e in events if e['kind']=='output_chunk')
            row['stale']=any(e['kind']=='workflow_stale' for e in events)
        value=LongformPhaseCalls.aggregate(rows)
        if any(r['state'] in ('reserved','preparing','dispatched') for r in rows):raise LibraryError('阶段调用尚未结束，不能结算。')
        for key in ('input_hash','artifact','calls','input_tokens','elapsed_seconds','actual_cost_minor'):
            if request[key]!=value[key]:raise LibraryError('阶段结果与实际调用原件或用量不一致。')
        if request['status']=='completed' and (value['stale'] or any(s!='completed' for s in value['states'])):
            raise LibraryError('包含失败、未知或过期调用的阶段不能声明全部完成。')
        return True
