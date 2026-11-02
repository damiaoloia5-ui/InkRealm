"""Resumable, source-bound outline DAG. Checkpoints are candidates, never canon."""
import json
from typing import Annotated, Literal
from pydantic import Field
from engine.memory_contract import Contract, Id, Text
from engine.library import LibraryError, RevisionConflict
from engine.research_contract import Hash, Key
from engine.research_intake import ResearchIntake
from engine.context_builder import ContextBudget, ContextBlocked
from engine.outline_contract import OutlineInput, OutlineOutput, validate_outline
from engine.scene_runner import SceneRunScope
from engine.skill_registry import canonical, digest
from engine.skill_prompt import build_skill_request
from engine.model_capabilities import request_input_bound
from engine.skill_execution import SkillExecution


class CreateOutline(Contract):
    request_id: Id
    snapshot_id: Hash
    chapter_ids: Annotated[list[Text], Field(min_length=1, max_length=10000)]
    chunk_characters: Annotated[int, Field(ge=500, le=6000)] = 3000
    model: Text
    budget: ContextBudget
    confirmed: bool = False


class OutlineTask(Contract):
    job_id: Id
    unit_id: Key


class SaveOutline(Contract):
    request_id: Id
    unit_id: Key
    expected_previous: Id | None = None
    call_id: Id | None = None
    output: OutlineOutput
    note: Text
    confirmed: bool = False
    reused_from: dict[str, str] | None = None


class ReuseOutline(Contract):
    request_id: Id
    source_job_id: Id
    plan_hash: Hash
    confirmed: bool = False


class OutlineStatus(Contract):
    request_id: Id
    expected_revision: Annotated[int, Field(ge=0)]
    status: Literal['active', 'paused', 'cancelled']


def merge_spans(spans):
    """Combine adjacent/overlapping spans without filling omitted chapter gaps."""
    grouped = {}
    for s in spans: grouped.setdefault((s['chapter_id'], s['chapter_hash']), []).append((s['start'], s['end']))
    result = []
    for (chapter, sha), ranges in grouped.items():
        merged = []
        for start, end in sorted(ranges):
            if merged and start <= merged[-1][1]: merged[-1][1] = max(end, merged[-1][1])
            else: merged.append([start, end])
        result.extend({'chapter_id': chapter, 'chapter_hash': sha, 'start': a, 'end': b} for a, b in merged)
    return result


class SourceOutlines:
    def __init__(self, library, registry, runtime):
        self.library, self.registry, self.runtime = library, registry, runtime
        self.intake = ResearchIntake(library, runtime)

    def _event(self, db, kind, key):
        row = db.execute('SELECT detail FROM lifecycle_events WHERE kind=? AND entity=? ORDER BY sequence DESC LIMIT 1', (kind, key)).fetchone()
        return json.loads(row['detail']) if row else None

    def _job(self, db, project, key):
        job = self._event(db, 'source_outline_job', key)
        if not job or job['project_id'] != project: raise LibraryError('拆书任务不属于当前作品。')
        if digest(canonical(job['request'])) != job['request_hash']: raise LibraryError('拆书任务校验失败。')
        return job

    def create(self, project, request):
        req = CreateOutline.model_validate(request); payload = req.model_dump()
        if not req.confirmed: raise LibraryError('请确认处理范围、分块与模型预算。')
        with self.runtime._transaction() as db:
            previous = self._event(db, 'source_outline_job', req.request_id)
            if previous:
                if previous['project_id'] != project or previous['request'] != payload: raise RevisionConflict('任务标识已用于其他范围。')
                return previous
        manifest, texts = self.intake.require_analysis(project, req.snapshot_id)
        ordered = [c.chapter_id for c in manifest.chapters if c.chapter_id in req.chapter_ids]
        if ordered != req.chapter_ids: raise LibraryError('章节须按来源目录排序，不能重复或包含未取得章节。')
        leaf_count = sum((len(texts[k].text) + req.chunk_characters - 1) // req.chunk_characters for k in ordered)
        if leaf_count * 2 + len(ordered) + 2 > 30000: raise LibraryError('预计处理单元过多，请缩小章节范围或增大计算分块。')
        tasks = []; task_index = {}
        def add(stage, scope, dependencies, note):
            key = 'u-' + digest(canonical([stage, scope, dependencies, note]))[:40]
            tasks.append({'id': key, 'stage': stage, 'scope': scope, 'dependencies': dependencies, 'note': note})
            task_index[key] = tasks[-1]
            return key
        def reduce_layer(ids, label):
            if len(ids) == 1:
                return add('aggregate', task_index[ids[0]]['scope'], ids, label)
            while len(ids) > 1:
                next_ids = []
                for at in range(0, len(ids), 2):
                    pair = ids[at:at + 2]
                    if len(pair) == 1: next_ids.extend(pair); continue
                    scope = merge_spans([s for child in pair for s in task_index[child]['scope']])
                    next_ids.append(add('aggregate', scope, pair, label))
                ids = next_ids
            return ids[0]
        chapter_roots = []
        for chapter in req.chapter_ids:
            text = texts[chapter].text; leaves = []
            ref = next(c for c in manifest.chapters if c.chapter_id == chapter)
            for start in range(0, len(text), req.chunk_characters):
                end = min(len(text), start + req.chunk_characters)
                note = f'来源章位 {ref.ordinal}，标题 {ref.title[:100]}。按原文提取场景及档案；分块边缘允许未收束。只读接缝不能作为当前片段已覆盖的证据：前文「{text[max(0,start-180):start]}」；后文「{text[end:end+180]}」。'
                leaves.append(add('extract', [{'chapter_id': chapter, 'chapter_hash': digest(text), 'start': start,
                    'end': end}], [], note))
            chapter_roots.append(reduce_layer(leaves, '合并同章场景为章纲，保持动作与情绪衔接，未闭合事件不强行结尾。'))
        root = reduce_layer(chapter_roots, '跨章整理事件单元与已读范围总纲；计算批次不是故事单元边界。')
        root_task = next(t for t in tasks if t['id'] == root)
        continuity = add('continuity', root_task['scope'], [root], '核对本次提供结论涉及的人物、关系和线索，未展示的细节仍保留未知。')
        if len(tasks) > 30000: raise LibraryError('处理单元超过三万，请缩小本次章节范围。')
        job = {'id': req.request_id, 'project_id': project, 'request': payload, 'request_hash': digest(canonical(payload)),
            'tasks': tasks, 'root_unit': root, 'continuity_unit': continuity, 'source_identity': [manifest.source_id, manifest.platform_id, manifest.book_id],
            'source_coverage': self.intake.read(project, req.snapshot_id)['coverage'], 'quality_status': 'not_reviewed',
            'skill_versions': self.skill_versions()}
        with self.runtime._transaction() as db:
            old = self._event(db, 'source_outline_job', req.request_id)
            if old:
                if old != job: raise RevisionConflict('任务保存期间依据发生变化。')
                return old
            self.runtime._event(db, 'source_outline_job', req.request_id, job)
        return job

    def list(self, project):
        self.intake._project(project)
        with self.runtime._transaction() as db:
            rows = db.execute("SELECT entity,detail FROM lifecycle_events WHERE kind='source_outline_job' AND json_extract(detail,'$.project_id')=? ORDER BY sequence DESC LIMIT 100", (project,)).fetchall()
            return [{'id': r['entity'], 'snapshot_id': json.loads(r['detail'])['request']['snapshot_id'],
                     'chapter_count': len(json.loads(r['detail'])['request']['chapter_ids'])} for r in rows]

    def skill_versions(self):
        return {s.spec['id']: s.bundle_hash for s in self.registry.skills if s.spec['id'] in ('source-outline-extract','source-continuity-track')}

    def state(self, project, key):
        with self.runtime._transaction() as db:
            job = self._job(db, project, key)
            changed_source = set(self.intake.changed_chapters(db, project, job['request']['snapshot_id'], job['request']['chapter_ids']))
            control = self._event(db, 'source_outline_control', key) or {'status': 'active', 'revision': 0}
            rows = db.execute("SELECT detail FROM lifecycle_events WHERE kind='source_outline_checkpoint' AND json_extract(detail,'$.job_id')=? ORDER BY sequence", (key,)).fetchall()
            calls = [dict(row) for row in db.execute("SELECT c.id,c.state,json_extract(e.detail,'$.basis.unit_id') AS unit_id,json_extract(e.detail,'$.basis.dependencies') AS dependencies FROM lifecycle_events e JOIN skill_calls c ON c.id=e.entity WHERE e.kind='workflow_scope' AND json_extract(e.detail,'$.kind')='source_outline_v2' AND json_extract(e.detail,'$.basis.job_id')=? ORDER BY e.sequence", (key,))]
        heads = {}; history = []
        for row in rows:
            value = json.loads(row['detail'])
            if value['project_id'] != project: raise LibraryError('拆书检查点作品不匹配。')
            if digest(canonical(value['output'])) != value['output_hash']: raise LibraryError('拆书检查点校验失败。')
            heads[value['unit_id']] = value; history.append({'id': value['id'], 'unit_id': value['unit_id'], 'origin': value['origin']})
        current = {}; tasks = []
        for task in job['tasks']:
            old = heads.get(task['id'])
            dependencies = {child: current[child]['id'] for child in task['dependencies'] if child in current}
            source_stale = any(s['chapter_id'] in changed_source for s in task['scope'])
            valid = old and not source_stale and len(dependencies) == len(task['dependencies']) and old['dependencies'] == dependencies and self._reuse_current(project, old)
            if valid: current[task['id']] = old
            tasks.append({**task, 'checkpoint_id': old['id'] if old else None, 'current': bool(valid),
                'source_stale': source_stale, 'ready': not valid and not source_stale and len(dependencies) == len(task['dependencies'])})
        leaves = [t for t in tasks if t['stage'] == 'extract']
        for call in calls:
            dependencies = json.loads(call.pop('dependencies'))
            call['current'] = all(current.get(child, {}).get('id') == version for child, version in dependencies.items())
        return {**job, **control, 'tasks': tasks, 'checkpoints': heads, 'history': history, 'calls': calls, 'changed_source_chapters': sorted(changed_source),
            'completed_units': len(current), 'total_units': len(tasks), 'processing_complete': len(current) == len(tasks),
            'processed_characters': sum(s['end'] - s['start'] for t in leaves if t['current'] for s in t['scope']),
            'selected_characters': sum(s['end'] - s['start'] for t in leaves for s in t['scope']),
            'quality_status': 'author_review_required', 'automatic_acceptance': False}

    def _reuse_current(self, project, point):
        reference = point['request'].get('reused_from')
        if not reference: return True
        with self.runtime._transaction() as db:
            for _ in range(32):
                original = self._event(db,'source_outline_checkpoint',reference['checkpoint_id'])
                if not original or original['project_id'] != project or original['job_id'] != reference['job_id']: return False
                latest = db.execute("SELECT entity FROM lifecycle_events WHERE kind='source_outline_checkpoint' AND json_extract(detail,'$.job_id')=? AND json_extract(detail,'$.unit_id')=? ORDER BY sequence DESC LIMIT 1", (original['job_id'],original['unit_id'])).fetchone()
                if not latest or latest['entity'] != original['id']: return False
                reference = original['request'].get('reused_from')
                if not reference:return True
        return False

    def control(self, project, key, request):
        req = OutlineStatus.model_validate(request)
        with self.runtime._transaction() as db:
            self._job(db, project, key)
            old = self._event(db, 'source_outline_control_request', req.request_id)
            payload = {'project_id': project, 'job_id': key, 'request': req.model_dump()}
            if old:
                if old['payload'] != payload: raise RevisionConflict('状态请求标识冲突。')
                return old['receipt']
            current = self._event(db, 'source_outline_control', key) or {'status': 'active', 'revision': 0}
            if current['revision'] != req.expected_revision: raise RevisionConflict('任务状态已更新。')
            result = {'status': req.status, 'revision': current['revision'] + 1}
            self.runtime._event(db, 'source_outline_control', key, result)
            self.runtime._event(db, 'source_outline_control_request', req.request_id, {'payload': payload, 'receipt': result})
            return result

    def basis(self, project, task, *, remote=False):
        req = OutlineTask.model_validate(task); state = self.state(project, req.job_id)
        unit = next((t for t in state['tasks'] if t['id'] == req.unit_id), None)
        if unit is None: raise LibraryError('处理单元不属于此拆书任务。')
        if unit['source_stale']: raise RevisionConflict('此范围的来源已有新版，请针对新快照建立增量任务；历史结果保留。')
        manifest, texts = self.intake.require_analysis(project, state['request']['snapshot_id'], remote=remote)
        prior, dependencies, spans = [], {}, []
        for child in unit['dependencies']:
            child_task = next(t for t in state['tasks'] if t['id'] == child)
            if not child_task['current']: raise LibraryError('先完成或复查所依赖的下层拆解。')
            point = state['checkpoints'][child]; dependencies[child] = point['id']; prior.append(point['output'])
            spans.extend({'chapter_id': a['chapter_id'], 'chapter_hash': a['chapter_hash'], 'start': a['start'], 'end': a['end']}
                         for n in point['output']['nodes'] for a in n['evidence'])
        if not unit['dependencies']: spans = unit['scope']
        if not spans:
            s = unit['scope'][0]; spans = [s | {'end': min(s['end'], s['start'] + 160)}]
        excerpts = [{'chapter_id': s['chapter_id'], 'chapter_hash': s['chapter_hash'], 'start': s['start'],
                     'text': texts[s['chapter_id']].text[s['start']:s['end']]} for s in merge_spans(spans)]
        inputs = OutlineInput(snapshot_id=state['request']['snapshot_id'], unit_id=req.unit_id, stage=unit['stage'],
            scope=unit['scope'], excerpts=excerpts, prior_results=prior, context_note=unit['note']).model_dump()
        return {'project_id': project, 'job_id': req.job_id, 'unit_id': req.unit_id, 'inputs': inputs, 'dependencies': dependencies,
            'model': state['request']['model'], 'budget': state['request']['budget'], 'source_snapshot_id': manifest.snapshot_id}

    def prepare(self, project, *, task, model, budget):
        with self.runtime._transaction() as db:
            job = self._job(db, project, task['job_id'])
        if job['skill_versions'] != self.skill_versions(): raise RevisionConflict('拆书 Skill 已更新，请建立新版本任务，旧检查点保留。')
        basis = self.basis(project, task, remote=True)
        if model != basis['model'] or ContextBudget.model_validate(budget).model_dump() != basis['budget']:
            raise LibraryError('本次模型与预算须与拆书任务固定配置一致；更换配置请新建任务。')
        inputs = basis['inputs'] | {'author_constraints': []}
        task_type = 'source_continuity' if inputs['stage'] == 'continuity' else 'source_outline'
        context = self.registry.prepare(task_type, inputs); request = build_skill_request(self.registry, context, model)
        estimate = request_input_bound(request)
        if estimate > basis['budget']['input_tokens']: raise ContextBlocked('full_request_budget_exceeded', {'estimated_input_tokens': estimate, 'input_limit': basis['budget']['input_tokens']})
        return SceneRunScope(canonical({'kind': 'source_outline_v2', 'project_id': project, 'basis': basis, 'inputs': inputs,
            'task_type': task_type, 'options': {'task': task, 'model': model, 'budget': basis['budget']},
            'request_hash': request.fingerprint, 'estimated_input_tokens': estimate}))

    def recheck(self, scope):
        r = scope.record
        if self.prepare(r['project_id'], **r['options']).encoded != scope.encoded: raise RevisionConflict('来源、下层结果或 Skill 已变化，请重新准备。')

    def execution(self, scope, runtime, policy, adapter, *, profile_id, request_key):
        self.recheck(scope); r = scope.record
        if self.state(r['project_id'], r['basis']['job_id'])['status'] != 'active': raise LibraryError('任务暂停或取消，未派发新调用。')
        with runtime._transaction() as db:
            prior = db.execute("SELECT c.id,c.state,c.request_key FROM lifecycle_events e JOIN skill_calls c ON c.id=e.entity WHERE e.kind='workflow_scope' AND json_extract(e.detail,'$.kind')='source_outline_v2' AND json_extract(e.detail,'$.basis.job_id')=? AND json_extract(e.detail,'$.basis.unit_id')=?", (r['basis']['job_id'], r['basis']['unit_id'])).fetchall()
            if any(c['state'] in ('reserved','preparing','dispatched','outcome_unknown') and c['request_key'] != request_key for c in prior):
                raise LibraryError('此单元已有未结算调用，请先恢复或明确确认中断用量未知，不能重复派发。')
            manifest, _ = self.intake._require_analysis(db, r['project_id'], r['inputs']['snapshot_id'], remote=True)
            identity = digest(canonical([manifest.source_id, manifest.platform_id, manifest.book_id]))
            runtime._event(db, 'research_source_reserved', identity, {'project_id': r['project_id'], 'snapshot_id': r['inputs']['snapshot_id'],
                'chapter_hashes': [s['chapter_hash'] for s in r['inputs']['scope']], 'reason': 'outline_dispatch'})
        return SkillExecution(runtime, self.registry, policy, adapter, self.registry.prepare(r['task_type'], r['inputs']),
            profile_id=profile_id, project_id=r['project_id'], model=r['options']['model'], run_id='outline-' + digest(canonical([digest(scope.encoded), request_key])),
            request_key=request_key, estimated_input=r['estimated_input_tokens'], scope_check=lambda: self.recheck(scope), workflow_scope=r)

    def result(self, project, call_id):
        receipt = self.runtime.execution_record(call_id)
        scopes = [e['detail'] for e in receipt['events'] if e['kind'] == 'workflow_scope']
        outputs = [e['detail'] for e in receipt['events'] if e['kind'] == 'output_checked']
        if len(scopes) != 1 or len(outputs) != 1 or scopes[0].get('kind') != 'source_outline_v2' or scopes[0]['project_id'] != project:
            raise LibraryError('没有属于当前作品的完整拆解结果。')
        r = scopes[0]; self.recheck(SceneRunScope(canonical(r)))
        if not self.runtime.result_eligible(self.registry, self.registry.prepare(r['task_type'], r['inputs']), call_id):
            raise LibraryError('运行尚未完整校验或授权已失效。')
        return r, outputs[0]

    def save(self, project, key, request):
        req = SaveOutline.model_validate(request); payload = req.model_dump()
        if not req.note.strip() or not req.confirmed: raise LibraryError('请确认保存研究候选及修改说明。')
        with self.runtime._transaction() as db:
            self._job(db, project, key)
            old = self._event(db, 'source_outline_checkpoint', req.request_id)
            if old:
                if old['project_id'] != project or old['job_id'] != key or old['request'] != payload: raise RevisionConflict('保存请求标识冲突。')
                return old
        basis = self.basis(project, {'job_id': key, 'unit_id': req.unit_id})
        validate_outline(req.output, basis['inputs']); origin = 'author'
        if req.reused_from:
            if req.call_id or set(req.reused_from) != {'job_id', 'checkpoint_id'}: raise LibraryError('复用来源字段无效。')
            old = self.checkpoint(project, req.reused_from['job_id'], req.reused_from['checkpoint_id'])
            plan = self.reuse_plan(project, key, req.reused_from['job_id'])
            if req.unit_id not in plan['reusable_units'] or old['unit_id'] != req.unit_id or plan['reuse_candidates'][req.unit_id] != old['id']:
                raise RevisionConflict('原片段、接缝或配置已变化，不可复用此检查点。')
            original = old['output'] | {'snapshot_id': basis['inputs']['snapshot_id']}
            if req.output.model_dump() != original: raise LibraryError('复用不能同时改写结论，请复用后另存纠正版。')
            origin = 'reused_checkpoint'
        if req.call_id:
            scope, output = self.result(project, req.call_id)
            if scope['basis'] != basis: raise RevisionConflict('模型结果不属于当前处理单元及依赖。')
            origin = 'model' if output['output'] == req.output.model_dump() else 'author_edited_model'
        if basis['inputs']['stage'] == 'continuity' and any(n.kind not in ('character','relation','clue') for n in req.output.nodes):
            raise LibraryError('连续性阶段只保存人物、关系和线索。')
        with self.runtime._transaction() as db:
            # Serialize the checkpoint publication and dependency compare-and-swap.
            rows = db.execute("SELECT detail FROM lifecycle_events WHERE kind='source_outline_checkpoint' AND json_extract(detail,'$.job_id')=? ORDER BY sequence", (key,)).fetchall()
            heads = {v['unit_id']: v for v in (json.loads(row['detail']) for row in rows)}
            previous = heads.get(req.unit_id)
            if previous and previous['id'] == req.request_id:
                if previous['request'] != payload: raise RevisionConflict('保存请求标识冲突。')
                return previous
            if (previous['id'] if previous else None) != req.expected_previous: raise RevisionConflict('本单元已被修改，请先刷新。')
            if any(heads.get(child, {}).get('id') != value for child, value in basis['dependencies'].items()):
                raise RevisionConflict('下层结果已变化。')
            value = {'id': req.request_id, 'project_id': project, 'job_id': key, 'unit_id': req.unit_id, 'request': payload,
                'output': req.output.model_dump(), 'output_hash': digest(canonical(req.output.model_dump())),
                'dependencies': basis['dependencies'], 'origin': origin, 'quality_status': 'author_review_required'}
            self.runtime._event(db, 'source_outline_checkpoint', req.request_id, value)
            return value

    def export(self, project, key):
        state = self.state(project, key); lines = ['# 已读范围拆解', '', '来源覆盖：' + state['source_coverage'],
            f"已处理 {state['processed_characters']} / {state['selected_characters']} 个原文字符；工程处理完成不等于文学结论已核实。", '']
        for unit in state['tasks']:
            point = state['checkpoints'].get(unit['id'])
            if not point: continue
            lines += ['## ' + unit['stage'] + ('（待复查）' if not unit['current'] else ''), '']
            for n in point['output']['nodes']:
                lines += ['### ' + n['title'], n['summary'], f"判断：{n['certainty']}；状态：{n['state']}"]
                for field, value in n.items():
                    if field in ('id','kind','title','summary','certainty','state','evidence') or not value: continue
                    lines.append(field + '：' + ('；'.join(value) if isinstance(value, list) else value))
                lines.extend(f"- {e['chapter_id']} [{e['start']},{e['end']}) {e['exact_quote']}" for e in n['evidence'])
                lines.append('')
            lines.extend('待核：' + text for text in point['output']['missing_information'])
        return {'data': state, 'markdown': '\n'.join(lines)}

    def checkpoint(self, project, job_id, checkpoint_id):
        with self.runtime._transaction() as db:
            self._job(db, project, job_id)
            value = self._event(db, 'source_outline_checkpoint', checkpoint_id)
        if not value or value['project_id'] != project or value['job_id'] != job_id:
            raise LibraryError('历史检查点不属于本任务。')
        if digest(canonical(value['output'])) != value['output_hash']: raise LibraryError('检查点校验失败。')
        return value

    def reuse_plan(self, project, target_id, source_id):
        if target_id == source_id: raise LibraryError('请选择另一个旧任务作为增量来源。')
        new = self.state(project, target_id); old = self.state(project, source_id)
        if new['source_identity'] != old['source_identity']: raise LibraryError('不能跨不同来源作品复用拆解。')
        current_manifest, _ = self.intake.require_analysis(project, new['request']['snapshot_id'])
        previous_manifest, _ = self.intake.require_analysis(project, old['request']['snapshot_id'])
        before = {c.chapter_id: c for c in previous_manifest.chapters}; after = {c.chapter_id: c for c in current_manifest.chapters}
        same_config = new['skill_versions'] == old['skill_versions'] and all(new['request'][k] == old['request'][k] for k in ('model','budget','chunk_characters'))
        previous_tasks = {t['id']: t for t in old['tasks']}
        reusable = [t['id'] for t in new['tasks'] if t['stage'] == 'extract' and same_config
            and previous_tasks.get(t['id'], {}).get('current')]
        result = {'source_job_id': source_id, 'target_job_id': target_id, 'same_configuration': same_config,
            'added_chapters': [k for k in after if k not in before],
            'changed_chapters': [k for k in after if k in before and after[k].text_sha256 != before[k].text_sha256],
            'reordered_or_renamed': [k for k in after if k in before and (after[k].ordinal,after[k].title)!=(before[k].ordinal,before[k].title)],
            'removed_chapters': [k for k in before if k not in after] if current_manifest.catalog_complete else [],
            'not_available_in_new_snapshot': [k for k in before if k not in after], 'reusable_units': reusable,
            'reuse_candidates': {k: old['checkpoints'][k]['id'] for k in reusable},
            'explanation': '只复用原文、章序标题、接缝和配置一致的逐段检查点；上层汇总重新核对。缺失目录不推断删章。'}
        return result | {'plan_hash':digest(canonical(result))}

    def reuse(self, project, key, request):
        req = ReuseOutline.model_validate(request); payload = req.model_dump()
        if not req.confirmed: raise LibraryError('请确认复用范围和需要重算的上层结果。')
        with self.runtime._transaction() as db:
            prior = self._event(db, 'source_outline_reuse', req.request_id)
            if prior:
                if (prior['project_id'], prior['job_id'], prior['request']) != (project,key,payload): raise RevisionConflict('复用请求标识冲突。')
                return prior
        plan = self.reuse_plan(project, key, req.source_job_id); saved = []
        if plan['plan_hash'] != req.plan_hash: raise RevisionConflict('复用计划与预览不一致，请重新核对。')
        current = self.state(project, key)
        for unit in plan['reusable_units']:
            point_id = digest(canonical([req.request_id,unit]))[:32]
            old = self.checkpoint(project, req.source_job_id, plan['reuse_candidates'][unit])
            existing = current['checkpoints'].get(unit)
            if existing and existing['id'] != point_id: continue
            value = self.save(project,key,{'request_id':point_id,'unit_id':unit,'expected_previous':None,
                'output':old['output'] | {'snapshot_id':current['request']['snapshot_id']},
                'note':'来源原文、章位接缝与配置一致，复用旧逐段检查点；上层待重算。','confirmed':True,
                'reused_from':{'job_id':req.source_job_id,'checkpoint_id':old['id']}})
            saved.append(value['id'])
        result = {'project_id':project,'job_id':key,'request':payload,'saved_checkpoints':saved,'plan':plan}
        with self.runtime._transaction() as db:
            prior = self._event(db,'source_outline_reuse',req.request_id)
            if prior:
                if prior != result: raise RevisionConflict('复用过程有并发变化，请刷新。')
                return prior
            self.runtime._event(db,'source_outline_reuse',req.request_id,result)
        return result
