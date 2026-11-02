"""Source-bound title/synopsis runs and immutable author copy selections."""
import json
from typing import Annotated
from pydantic import Field
from engine.memory_contract import Contract, Id, Text
from engine.library import LibraryError, RevisionConflict
from engine.plans import PlanStore
from engine.context_builder import ContextBudget, ContextBlocked
from engine.scene_runner import SceneRunScope
from engine.skill_registry import canonical, digest
from engine.skill_prompt import build_skill_request
from engine.model_capabilities import request_input_bound
from engine.skill_execution import SkillExecution
from engine.copy_contract import CopyTask, CopyInput, CopyCandidate, Hash, validate_copy, title_quantities
from engine.writing_rules import WritingRules, rule_constraints


class SaveCopy(Contract):
    request_id: Id
    task: CopyTask
    basis_hash: Hash
    candidate: CopyCandidate
    parent_id: Id | None = None
    call_id: Id | None = None


class SelectCopy(Contract):
    request_id: Id
    expected_revision: Annotated[int, Field(ge=0)]
    version_id: Id | None
    review_note: Text
    confirmed: bool = False


class BookCopy:
    def __init__(self, library, registry, runtime):
        self.library, self.registry, self.runtime = library, registry, runtime

    def _project(self, project):
        with self.library.connection() as db:
            return dict(self.library.project(db, project))

    def basis(self, project, task):
        req = CopyTask.model_validate(task)
        book = self._project(project)
        plan = PlanStore(self.library).state(project, book['branch_id'])
        sources = []
        def add(key, version, kind, text):
            if not text.strip():
                raise LibraryError('所选故事材料为空。')
            if len(text) > 40000:
                raise LibraryError('单份故事材料超过四万字符，请缩小章节或规划范围。')
            sources.append({'id': key, 'version': version, 'kind': kind, 'text': text, 'sha256': digest(text)})
        if req.story_brief.strip():
            add('author-brief', digest(req.story_brief), 'author_brief', req.story_brief)
        if plan['selected']:
            add('selected-plan', plan['version_id'], 'plan_promise', plan['selected']['narrative_view'])
        with self.library.connection() as db:
            for chapter in req.chapter_ids:
                self.library.chapter(db, project, chapter)
                row = db.execute('SELECT version_id FROM chapter_heads WHERE project_id=? AND chapter_id=?', (project, chapter)).fetchone()
                if not row or not row['version_id']:
                    raise LibraryError('文案来源章节尚无已接受正文。')
                version = row['version_id']
                text = self.library.read_version(project, chapter, version).decode('utf-8-sig')
                add('chapter:' + chapter, version, 'accepted_prose', text)
        if not sources:
            raise LibraryError('请提供故事构想，或选择已有规划／已接受正文，不能凭空编造书名承诺。')
        rules = WritingRules(self.library, self.runtime).resolve(project, {'stage': req.kind, 'version_id': req.rules_version_id}) if req.rules_version_id else None
        if rules and req.narrative_person != rules['narrative_person']:
            raise LibraryError('人称与所选作品规则不一致，请核对后选择。')
        inputs = CopyInput(task=req, sources=sources, rules_snapshot=rules).model_dump()
        if len(canonical(inputs).encode('utf-8')) > 180000:
            raise LibraryError('故事材料超过文案任务上限，请缩小来源。')
        return {'project_id': project, 'branch_id': book['branch_id'], 'plan_revision': plan['revision'],
                'manuscript_revision': plan['manuscript_revision'], 'inputs': inputs,
                'basis_hash': digest(canonical({'plan_revision': plan['revision'], 'manuscript_revision': plan['manuscript_revision'], 'inputs': inputs}))}

    def prepare(self, project_id, *, task, model, budget):
        basis = self.basis(project_id, task)
        inputs = {**basis['inputs'], 'author_constraints': rule_constraints(basis['inputs']['rules_snapshot'])}
        task_type = inputs['task']['kind'] + '_generate'
        context = self.registry.prepare(task_type, inputs)
        request = build_skill_request(self.registry, context, model)
        checked = ContextBudget.model_validate(budget)
        estimate = request_input_bound(request)
        if estimate > checked.input_tokens:
            raise ContextBlocked('full_request_budget_exceeded', {'estimated_input_tokens': estimate, 'input_limit': checked.input_tokens})
        return SceneRunScope(canonical({'kind': 'book_copy_v2', 'project_id': project_id, 'basis': basis,
            'inputs': inputs, 'task_type': task_type, 'options': {'task': inputs['task'], 'model': model, 'budget': checked.model_dump()},
            'estimated_input_tokens': estimate, 'request_hash': request.fingerprint}))

    def recheck(self, scope):
        r = scope.record
        if self.prepare(r['project_id'], **r['options']).encoded != scope.encoded:
            raise RevisionConflict('故事依据、规划或 Skill 已变化；原结果保留，请重新准备。')

    def execution(self, scope, runtime, policy, adapter, *, profile_id, request_key):
        self.recheck(scope)
        r = scope.record
        return SkillExecution(runtime, self.registry, policy, adapter, self.registry.prepare(r['task_type'], r['inputs']),
            profile_id=profile_id, project_id=r['project_id'], model=r['options']['model'], run_id='copy-' + digest(scope.encoded),
            request_key=request_key, estimated_input=r['estimated_input_tokens'], scope_check=lambda: self.recheck(scope), workflow_scope=r)

    def result(self, project, call_id, current=True):
        receipt = self.runtime.execution_record(call_id)
        scopes = [e['detail'] for e in receipt['events'] if e['kind'] == 'workflow_scope']
        outputs = [e['detail'] for e in receipt['events'] if e['kind'] == 'output_checked']
        if len(scopes) != 1 or len(outputs) != 1 or scopes[0].get('kind') != 'book_copy_v2' or scopes[0]['project_id'] != project:
            raise LibraryError('没有属于当前作品的完整文案结果。')
        r = scopes[0]
        if current:
            self.recheck(SceneRunScope(canonical(r)))
            if not self.runtime.result_eligible(self.registry, self.registry.prepare(r['task_type'], r['inputs']), call_id):
                raise LibraryError('文案运行的授权已失效。')
        return r, outputs[0]

    def _read(self, db, project, key):
        row = db.execute("SELECT detail FROM lifecycle_events WHERE kind='book_copy_saved' AND entity=?", (key,)).fetchone()
        if not row:
            raise LibraryError('找不到文案版本。')
        value = json.loads(row['detail'])
        if value['project_id'] != project:
            raise LibraryError('文案版本不属于当前作品。')
        if digest(canonical(value['candidate'])) != value['content_hash']:
            raise LibraryError('文案版本校验失败。')
        basis = value['basis']
        if digest(canonical({k: basis[k] for k in ('plan_revision', 'manuscript_revision', 'inputs')})) != basis['basis_hash']:
            raise LibraryError('文案故事依据校验失败。')
        return value

    def save(self, project, request):
        self._project(project)
        req = SaveCopy.model_validate(request)
        payload = req.model_dump()
        with self.runtime._transaction() as db:
            old = db.execute("SELECT 1 FROM lifecycle_events WHERE kind='book_copy_saved' AND entity=?", (req.request_id,)).fetchone()
            if old:
                value = self._read(db, project, req.request_id)
                if value['request'] != payload:
                    raise RevisionConflict('文案保存标识已用于不同内容。')
                return value
        basis = self.basis(project, req.task.model_dump())
        if basis['basis_hash'] != req.basis_hash:
            raise RevisionConflict('故事依据已变化，请先重新核对文案承诺；当前输入保留。')
        validate_copy({'candidates': [req.candidate.model_dump()], 'missing_information': []}, basis['inputs'])
        origin = 'author'
        if req.call_id:
            scope, output = self.result(project, req.call_id)
            original = next((c for c in output['output']['candidates'] if c['id'] == req.candidate.id), None)
            if not original or scope['basis'] != basis:
                raise LibraryError('生成来源与本次文案候选不一致。')
            origin = 'model' if original == req.candidate.model_dump() else 'author_edited_model'
        with self.runtime._transaction() as db:
            # Recheck duplicate after source reads to fence simultaneous retries.
            old = db.execute("SELECT 1 FROM lifecycle_events WHERE kind='book_copy_saved' AND entity=?", (req.request_id,)).fetchone()
            if old:
                value = self._read(db, project, req.request_id)
                if value['request'] != payload:
                    raise RevisionConflict('文案保存标识冲突。')
                return value
            if req.parent_id:
                parent = self._read(db, project, req.parent_id)
                if parent['kind'] != req.task.kind:
                    raise LibraryError('书名和简介不能互为编辑父版本。')
            value = {'id': req.request_id, 'project_id': project, 'kind': req.task.kind, 'candidate': payload['candidate'],
                     'basis': basis, 'content_hash': digest(canonical(payload['candidate'])), 'request': payload, 'origin': origin,
                     'quantity_findings': title_quantities(req.candidate.content) if req.task.kind == 'title' else []}
            self.runtime._event(db, 'book_copy_saved', req.request_id, value)
            return value

    def read(self, project, key):
        self._project(project)
        with self.runtime._transaction() as db:
            value = self._read(db, project, key)
        try:
            current = self.basis(project, value['basis']['inputs']['task'])['basis_hash'] == value['basis']['basis_hash']
        except LibraryError:
            current = False
        return {**value, 'basis_current': current}

    def _head(self, db, project, kind):
        row = db.execute("SELECT detail FROM lifecycle_events WHERE kind='book_copy_selected' AND json_extract(detail,'$.project_id')=? "
                         "AND json_extract(detail,'$.kind')=? ORDER BY sequence DESC LIMIT 1", (project, kind)).fetchone()
        return json.loads(row['detail']) if row else {'revision': 0, 'version_id': None}

    def list(self, project, offset=0):
        self._project(project)
        if type(offset) is not int or offset < 0:
            raise LibraryError('文案分页范围无效。')
        with self.runtime._transaction() as db:
            where = "kind='book_copy_saved' AND json_extract(detail,'$.project_id')=?"
            total = db.execute('SELECT count(*) FROM lifecycle_events WHERE ' + where, (project,)).fetchone()[0]
            ids = [r['entity'] for r in db.execute('SELECT entity FROM lifecycle_events WHERE ' + where + ' ORDER BY sequence DESC LIMIT 20 OFFSET ?', (project, offset))]
            heads = {kind: self._head(db, project, kind) for kind in ('title', 'synopsis')}
        return {'total': total, 'offset': offset, 'items': [self.read(project, key) for key in ids], 'heads': heads,
                'selected': {kind: self.read(project, h['version_id']) if h['version_id'] else None for kind, h in heads.items()}}

    def select(self, project, kind, request):
        if kind not in ('title', 'synopsis'):
            raise LibraryError('未知文案种类。')
        req = SelectCopy.model_validate(request)
        if not req.confirmed:
            raise LibraryError('请核对故事依据并确认选用或撤回文案。')
        payload = {'project_id': project, 'kind': kind, 'request': req.model_dump()}
        # Freeze manuscript/plan writers while checking the basis and recording selection.
        with self.library.connection() as library_db:
            library_db.execute('BEGIN IMMEDIATE')
            self.library.project(library_db, project)
            with self.runtime._transaction() as db:
                old = db.execute("SELECT detail FROM lifecycle_events WHERE kind='book_copy_selection_receipt' AND entity=?", (req.request_id,)).fetchone()
                if old:
                    value = json.loads(old['detail'])
                    if value['input'] != payload:
                        raise RevisionConflict('选用请求已用于其他内容。')
                    return value['result']
                head = self._head(db, project, kind)
                if head['revision'] != req.expected_revision:
                    raise RevisionConflict('选用文案已变化，请刷新后比较。')
                if req.version_id:
                    value = self._read(db, project, req.version_id)
                    if value['kind'] != kind:
                        raise LibraryError('文案种类不匹配。')
                    if kind == 'title' and title_quantities(value['candidate']['content']):
                        raise LibraryError('书名仍有具体数量或数量边界表达，请修改后另存。')
                    # Rules are immutable and already pinned; avoid taking the runtime lock again.
                    task = value['basis']['inputs']['task']
                    unchecked = {**task, 'rules_version_id': None}
                    now = self.basis(project, unchecked)
                    now['inputs']['task'] = task
                    now['inputs']['rules_snapshot'] = value['basis']['inputs']['rules_snapshot']
                    current_hash = digest(canonical({'plan_revision': now['plan_revision'], 'manuscript_revision': now['manuscript_revision'], 'inputs': now['inputs']}))
                    if current_hash != value['basis']['basis_hash']:
                        raise RevisionConflict('文案的规划或正文依据已变化，先核对后另存；不会自动重写正文。')
                result = {'project_id': project, 'kind': kind, 'revision': head['revision'] + 1, 'version_id': req.version_id,
                          'previous_version': head['version_id'], 'review_note': req.review_note}
                self.runtime._event(db, 'book_copy_selected', req.request_id, result)
                self.runtime._event(db, 'book_copy_selection_receipt', req.request_id, {'input': payload, 'result': result})
                return result
