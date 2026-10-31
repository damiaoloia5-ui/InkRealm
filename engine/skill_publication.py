"""Scoped publication of locally reviewed refinement skills; never model self-grading."""
import json
from typing import Annotated, Literal

from pydantic import Field

from engine.detection_evidence import Contract
from engine.evaluation import EvaluationStore
from engine.library import LibraryError, RevisionConflict
from engine.memory_contract import Id
from engine.skill_registry import SkillRegistry, canonical, digest


class PublicationDecision(Contract):
    request_id: Id
    decision: Literal['publish_default', 'keep_experimental']
    reviewer: Annotated[str, Field(min_length=1, max_length=200)]
    note: Annotated[str, Field(min_length=1, max_length=4000)]
    confirmed: bool


class WithdrawPublication(Contract):
    request_id: Id
    reviewer: Annotated[str, Field(min_length=1, max_length=200)]
    note: Annotated[str, Field(min_length=1, max_length=4000)]
    confirmed: bool


class SkillPublication:
    def __init__(self, library, runtime, registry):
        self.library, self.runtime, self.registry = library, runtime, registry
        self.evaluations = EvaluationStore(library, runtime)

    def _check(self, db, project, study_id):
        study, events = self.evaluations._study(db, project, study_id)
        report = self.evaluations.report(project, study_id, _db=db)
        plan = study['request']; reasons = []; scope = None
        if plan['task_type'] not in ('local_revision', 'article_local_revision','scene_draft'):
            reasons.append('当前发布校验支持完整场景初稿和小说/文章局部修订；其他技能需各自适用的评价方案。')
        if report['evaluation_status'] != 'passed': reasons.append('留出阅读结果尚未达到预登记门槛。')
        if any(c['pending'] or c['reviewed'] != c['completed'] for c in report['counts'].values()):
            reasons.append('开发和留出样本仍有未结束或未评价的尝试。')
        if any(c['regressions'] for c in report['counts'].values()):
            reasons.append('存在事实或声音退化，不能发布默认。')
        bindings = {(b['sample_id'], b['attempt']): b for b in report['generation_bindings']}
        planned = sum(c['planned'] for c in report['counts'].values())
        if len(bindings) != planned: reasons.append('不是全部预定尝试都在派发前绑定了实际生成。')
        profile = db.execute('SELECT * FROM experiments WHERE id=?', (plan['experiment_id'],)).fetchone()
        if not profile or not profile['active'] or profile['revision'] != study['profile_revision']:
            reasons.append('原实验授权已变化或停用。')
        fresh = SkillRegistry(self.registry.root)
        config = study['configuration']
        if config['catalog_hash'] != fresh.catalog_hash or config['sources_hash'] != fresh.sources_hash:
            reasons.append('技能目录或来源资产已变化，需新一轮评价。')
        keys = set(); text_types = set(); ancestry = set(); plan_versions=set()
        for outcome in report['outcomes']:
            binding = bindings.get((outcome['sample_id'], outcome['attempt']))
            if not binding: continue
            call = db.execute('SELECT * FROM skill_calls WHERE id=?', (binding['call_id'],)).fetchone()
            if not call: reasons.append('生成调用缺失。'); continue
            keys.add(call['skill_key'])
            if plan['task_type']=='scene_draft':
                if not binding.get('scene_plan_version_id'):reasons.append('场景尝试缺少派发前冻结的规划版本。')
                else:plan_versions.add(binding['scene_plan_version_id'])
            if outcome['status'] != 'completed': continue
            if report['attribution'][outcome['request_id']]['status'] != 'matched_local_record':
                reasons.append('完成候选无法归因于冻结配置。'); continue
            if plan['task_type']=='scene_draft':
                with self.library.connection() as manuscript:
                    saved=manuscript.execute('SELECT payload,call_id,root_call_id FROM scene_candidates WHERE project_id=? AND version_id=?',(project,outcome['candidate_version_id'])).fetchone()
                if not saved or saved['call_id']!=saved['root_call_id']:
                    reasons.append('场景评估须保留完整初稿，不能混入后续修改。');continue
                root=json.loads(saved['payload'])['root_scope']
                if digest(canonical(root))!=binding['scope_hash']:reasons.append('场景候选与预先固定的输入不一致。')
                text_types.add('novel');plan_versions.add(root['plan_reference']['version_id'])
                continue
            with self.library.connection() as manuscript:
                saved = manuscript.execute('SELECT payload FROM refinement_candidates WHERE project_id=? AND id=?',
                    (project, outcome['candidate_version_id'])).fetchone()
            if not saved: reasons.append('精修候选来源缺失。'); continue
            candidate = json.loads(saved['payload']); bound_scope = candidate['scope']
            if digest(canonical(bound_scope)) != binding['scope_hash']:
                reasons.append('候选与派发前固定的生成范围不一致。')
            text_types.add(bound_scope['basis']['task']['text_type'])
            outputs = [json.loads(e['detail']) for e in db.execute(
                "SELECT detail FROM lifecycle_events WHERE entity=? AND kind='output_checked'", (call['id'],))]
            patches = outputs[0].get('output', {}).get('revision_candidate', {}).get('patches', []) if len(outputs) == 1 else []
            if not patches or candidate['selection']['selected_patches'] != list(range(len(patches))):
                reasons.append('发布评估必须保留本次全部修订输出，不能只选择较好的局部补丁。')
            current = bound_scope.get('parent_call_id'); visited = {call['id']}
            while current:
                if current in visited or len(visited) > 16:
                    reasons.append('生成父链循环或超出范围。'); break
                visited.add(current); ancestry.add(current)
                parent = db.execute('SELECT * FROM skill_calls WHERE id=?', (current,)).fetchone()
                records = [(e['kind'], json.loads(e['detail'])) for e in db.execute(
                    'SELECT kind,detail FROM lifecycle_events WHERE entity=? ORDER BY sequence', (current,))]
                scopes = [d for k, d in records if k == 'workflow_scope']
                if (not parent or parent['state'] != 'completed' or parent['experiment_id'] != plan['experiment_id'] or
                    len(scopes) != 1 or scopes[0].get('basis') != bound_scope['basis'] or
                    any(k == 'workflow_stale' for k, _ in records) or sum(k == 'output_checked' for k, _ in records) != 1):
                    reasons.append('诊断/修订父链缺失、过期或不属于固定实验。'); break
                current = scopes[0].get('parent_call_id')
        if len(keys) != 1 or not text_types:
            reasons.append('不能确定单一技能版本及已评体裁。')
        else:
            key = next(iter(keys)); version = db.execute('SELECT * FROM skill_versions WHERE key=?', (key,)).fetchone()
            if (not version or version['activation'] not in ('experimental', 'default') or
                version['engineering'] != 'passed_static_checks' or version['epoch'] != config['skill_epochs'].get(key) or
                version['bundle_hash'] not in {s.bundle_hash for s in fresh.skills}):
                reasons.append('技能包版本、工程检查或启用状态已变化。')
            else:
                scope = {'project_id': project, 'skill_key': key, 'skill_epoch': version['epoch'],
                    'task_type': plan['task_type'], 'model': plan['model'], 'text_types': sorted(text_types),
                    'catalog_hash': fresh.catalog_hash, 'sources_hash': fresh.sources_hash}
                if plan['task_type']=='scene_draft':scope['plan_version_ids']=sorted(plan_versions)
        if len(text_types) > 1:
            reasons.append('混合体裁的总胜率不能作为每种体裁的发布证据，请按体裁分别评估。')
        if plan['task_type']=='scene_draft' and len(plan_versions)!=1:
            reasons.append('场景默认发布须在同一规划版本内完成开发与留出对照，不能用混合规划的总胜率发布。')
        return {'eligible': not reasons, 'reasons': list(dict.fromkeys(reasons)), 'scope': scope,
            'evidence_hash': digest(canonical([e for e in events if e['kind'] != 'evaluation_decision'])),
            'parent_call_ids': sorted(ancestry)}

    def status(self, project, study_id):
        with self.runtime._transaction() as db:
            result = self._check(db, project, study_id)
            _, events = self.evaluations._study(db, project, study_id)
            result['decisions'] = [e['detail'] for e in events if e['kind'] == 'evaluation_decision']
            result['releases'] = self._list(db, project, study_id)
            return result

    def decide(self, project, study_id, request):
        req = PublicationDecision.model_validate(request); payload = req.model_dump()
        if not req.confirmed: raise LibraryError('请确认发布范围及阅读证据，不能由模型自评代替。')
        with self.runtime._transaction() as db:
            _, events = self.evaluations._study(db, project, study_id)
            old = self.evaluations._retry(events, payload)
            if old: return old
            check = self._check(db, project, study_id)
            result = {'request': payload, 'release_id': None, 'check': check}
            if req.decision == 'publish_default':
                if not check['eligible']: raise LibraryError('；'.join(check['reasons']))
                if db.execute("SELECT 1 FROM lifecycle_events WHERE entity=? AND kind='skill_default_published'", (req.request_id,)).fetchone():
                    raise RevisionConflict('发布标识已经使用。')
                scope = check['scope']
                db.execute("UPDATE skill_versions SET activation='default',evaluation='passed_scoped_reading' WHERE key=?", (scope['skill_key'],))
                result['release_id'] = req.request_id
                self.runtime._event(db, 'skill_default_published', req.request_id,
                    {'project_id': project, 'study_id': study_id, 'request': payload, **check})
            self.runtime._event(db, 'evaluation_decision', study_id, result)
            return result

    def _list(self, db, project, study_id=None):
        result = []
        fresh = SkillRegistry(self.registry.root)
        for row in db.execute("SELECT entity,detail FROM lifecycle_events WHERE kind='skill_default_published' ORDER BY sequence DESC"):
            detail = json.loads(row['detail'])
            if detail['project_id'] != project or study_id is not None and detail['study_id'] != study_id: continue
            active = self.runtime._release(db, row['entity'], required=False) is not None
            active = active and detail['scope']['catalog_hash'] == fresh.catalog_hash and detail['scope']['sources_hash'] == fresh.sources_hash
            result.append({'id': row['entity'], 'study_id': detail['study_id'], 'scope': detail['scope'], 'active': active})
        return result

    def list(self, project):
        with self.runtime._transaction() as db: return self._list(db, project)

    def withdraw(self, project, release_id, request):
        req = WithdrawPublication.model_validate(request); payload = req.model_dump()
        if not req.confirmed: raise LibraryError('请确认撤回默认发布。')
        with self.runtime._transaction() as db:
            row = db.execute("SELECT detail FROM lifecycle_events WHERE entity=? AND kind='skill_default_published'", (release_id,)).fetchone()
            if not row or json.loads(row['detail'])['project_id'] != project: raise LibraryError('默认发布不属于当前作品。')
            old = db.execute("SELECT detail FROM lifecycle_events WHERE entity=? AND kind='skill_default_withdrawn'", (release_id,)).fetchone()
            if old:
                if json.loads(old['detail']) != payload: raise RevisionConflict('发布已撤回，不能改写撤回记录。')
                return {'withdrawn': True}
            self.runtime._event(db, 'skill_default_withdrawn', release_id, payload)
            key = json.loads(row['detail'])['scope']['skill_key']
            others = db.execute("SELECT entity FROM lifecycle_events WHERE kind='skill_default_published' AND json_extract(detail,'$.scope.skill_key')=?", (key,)).fetchall()
            if not any(self.runtime._release(db, r['entity'], required=False) for r in others):
                db.execute("UPDATE skill_versions SET activation='experimental',evaluation='not_run' WHERE key=? AND activation='default'", (key,))
            return {'withdrawn': True}
