"""Fixed-source single-document refinement, grouped patches and explicit acceptance."""
from datetime import datetime, timezone
import json

from engine.documents import DocumentStore
from engine.library import LibraryError, RevisionConflict
from engine.context_builder import ContextBudget, ContextBlocked
from engine.memory_readiness import MemoryReadiness
from engine.refinement_router import refinement_task_type, meaning_signals
from engine.scene_runner import SceneRunScope
from engine.skill_execution import SkillExecution
from engine.skill_outputs import SourceText
from engine.skill_prompt import build_skill_request
from engine.model_capabilities import request_input_bound
from engine.skill_registry import canonical, digest
from engine.writing_rules import WritingRules, rule_constraints, opening_window


def source_record(source):
    return {'source_id': source.source_id, 'version_id': source.version_id, 'text': source.text, 'sha256': source.sha256}


class RefinementWorkflow:
    scope_kind = 'refinement_run_v1'

    def __init__(self, library, registry, runtime):
        self.library, self.registry, self.runtime = library, registry, runtime
        self.documents = DocumentStore(library)

    def basis(self, project_id, job_id):
        job = self.documents.job(project_id, job_id)
        if job['stale']: raise RevisionConflict('精修来源已变化，请重新建立任务。')
        task = job['payload']; source = self.documents.source(project_id, task['document_id'], task['source_version'])
        if len(source['text']) > 200000: raise LibraryError('单篇精修最多 20 万字符，请拆分选段。')
        readiness = None
        if source['document_kind'] == 'chapter':
            with self.library.connection() as db:
                project = self.library.project(db, project_id)
                head = db.execute('SELECT version_id FROM chapter_heads WHERE project_id=? AND chapter_id=?', (project_id, source['chapter_id'])).fetchone()
                if not head or head['version_id'] != task['source_version']: raise LibraryError('小说精修必须以当前已接受章节为基准。')
            readiness = MemoryReadiness(self.library).require_ready(project_id, project['branch_id'])
        return {'project_id': project_id, 'job_id': job_id, 'job_fingerprint': job['fingerprint'], 'task': task, 'source': source, 'readiness': readiness}

    def node(self, call_id, depth=0):
        if depth > 3: raise LibraryError('精修调用父链过长。')
        receipt = self.runtime.execution_record(call_id)
        scopes = [e['detail'] for e in receipt['events'] if e['kind'] == 'workflow_scope']
        checked = [e['detail'] for e in receipt['events'] if e['kind'] == 'output_checked']
        if len(scopes) != 1 or len(checked) != 1 or scopes[0].get('kind') != self.scope_kind: raise LibraryError('没有完整的精修结果。')
        scope = scopes[0]
        if self.basis(scope['basis']['project_id'], scope['basis']['job_id']) != scope['basis']: raise RevisionConflict('精修来源或记忆已变化。')
        context = self.registry.prepare(scope['task_type'], scope['inputs'])
        if not self.runtime.result_eligible(self.registry, context, call_id): raise LibraryError('精修结果授权或完整性检查未通过。')
        if scope['parent_call_id']: self.node(scope['parent_call_id'], depth + 1)
        return scope, checked[0]

    def selection(self, call_id, selected_patches):
        scope, proposal = self.node(call_id)
        if scope['stage'] != 'revision': raise LibraryError('只能从修订结果选择补丁。')
        patches = proposal['output']['revision_candidate']['patches']
        if (not isinstance(selected_patches, list) or not selected_patches or len(set(selected_patches)) != len(selected_patches)
                or any(type(i) is not int or not 0 <= i < len(patches) for i in selected_patches)):
            raise LibraryError('请选择有效且不重复的补丁。')
        codes = {code for i in selected_patches for code in patches[i]['accepted_issue_codes']}
        if any(codes.intersection(p['accepted_issue_codes']) and i not in selected_patches for i, p in enumerate(patches)):
            raise LibraryError('共享问题的补丁属于同一依赖组，必须一起选择。')
        original = scope['basis']['source']['text']; text = original
        for patch in sorted((patches[i] for i in selected_patches), key=lambda p: p['codepoint_span']['start'], reverse=True):
            span = patch['codepoint_span']
            if not any(s['start'] <= span['start'] < span['end'] <= s['end'] for s in scope['basis']['task']['scope']):
                raise LibraryError('补丁超出作者允许的精修范围。')
            text = text[:span['start']] + patch['replacement'] + text[span['end']:]
        length = scope['basis']['task']['length_policy']
        if length and not length['min_characters'] <= len(text) <= length['max_characters']: raise LibraryError('所选结果不满足作者长度限制。')
        return {'selected_patches': sorted(selected_patches), 'preview': text, 'content_hash': digest(text),
                'signals': meaning_signals(original, text), 'unresolved': proposal['output']['revision_candidate']['unresolved_issues']}

    def prepare(self, project_id, job_id, *, stage, model, budget, parent_call_id=None, selected_issue_codes=None, selected_patches=None, writing_rules_id=None):
        if stage not in ('review', 'revision', 'meaning_review'): raise LibraryError('不支持的精修阶段。')
        basis = self.basis(project_id, job_id); task = basis['task']
        if stage != 'review' and task['mode'] in ('diagnose', 'suggest_only', 'structure_plan'): raise LibraryError('此任务仅诊断或建议，不允许直接修订。')
        selected_issue_codes = selected_issue_codes or []; selected_patches = selected_patches or []
        source = SourceText(basis.get('source_id','document:' + task['document_id']), task['source_version'], basis['source']['text'])
        protected = [{'source_id': source.source_id, 'source_hash': source.sha256,
                      'codepoint_span': {'start': s['start'], 'end': s['end']}, 'exact_quote': s['exact_quote']} for s in task['protected_spans']]
        sources = [source_record(source),*basis.get('context_sources',[])]; accepted = []; selection = None
        if stage != 'review':
            parent, proposal = self.node(parent_call_id)
            pinned = parent['inputs'].get('writing_rules_snapshot', {}).get('version_id')
            if writing_rules_id and writing_rules_id != pinned:
                raise LibraryError('修订必须沿用初次诊断的规则版本。')
            writing_rules_id = pinned
            if parent['basis'] != basis or parent['stage'] != ('review' if stage == 'revision' else 'revision'):
                raise LibraryError('精修父调用阶段或固定来源不匹配。')
            if stage == 'revision':
                available = {i['code']: i for i in proposal['output']['issues']}
                if not selected_issue_codes or len(set(selected_issue_codes)) != len(selected_issue_codes) or set(selected_issue_codes) - set(available):
                    raise LibraryError('请明确选择当前诊断中的问题。')
                accepted = [available[code] for code in selected_issue_codes]
                if any(not any(s['start'] <= i['suggested_scope']['start'] < i['suggested_scope']['end'] <= s['end'] for s in task['scope']) for i in accepted):
                    raise LibraryError('所选问题的建议范围超出精修选区。')
            else:
                selection = self.selection(parent_call_id, selected_patches)
                after = SourceText('refined:' + task['document_id'], parent_call_id, selection['preview'])
                sources.append(source_record(after))
        elif parent_call_id or selected_issue_codes or selected_patches:
            raise LibraryError('初次诊断不能携带修订父链或补丁。')
        inputs = {'text_type': task['text_type'], 'goals': task['goals'], 'author_constraints': task['goals'],
                  'protected_spans': protected, 'evidence_sources': sorted(sources, key=lambda s: s['source_id']),
                  'scope': task['scope'], 'mode': task['mode'], 'claim_map': basis.get('claim_map',[]),
                  'adjacent_context': basis.get('adjacent_context',''), 'voice_constraints': [], 'unresolved': []}
        if writing_rules_id:
            if task['text_type'] != 'novel': raise LibraryError('作品规则只用于小说精修。')
            position = None
            # A batch block is not the whole opening chapter. Do not apply an opening
            # rule to an arbitrary middle block as though it started at character zero.
            if not basis.get('batch_id') and basis['source'].get('chapter_id'):
                position = next(c['position'] for c in self.library.list_chapters(project_id)
                                if c['id'] == basis['source']['chapter_id'])
            rules = WritingRules(self.library, self.runtime).resolve(project_id, {
                'version_id': writing_rules_id, 'stage': 'review' if stage == 'meaning_review' else stage,
                'chapter_position': position})
            inputs['writing_rules_snapshot'] = rules
            inputs['author_constraints'] = [*task['goals'], *rule_constraints(rules)]
            if any(r['key'] == 'urban_opening' for r in rules['included']):
                inputs['opening_check_range'] = opening_window(source.text)
        if stage == 'review': inputs.update(document_version=source.version_id, document_hash=source.sha256, full_scene=source.text)
        elif stage == 'revision': inputs.update(base_hash=source.sha256, source_text=source.text, accepted_issues=accepted)
        else: inputs.update(before_text=source.text, after_text=after.text, before_hash=source.sha256, after_hash=after.sha256)
        task_type = refinement_task_type(task['text_type'], stage)
        context = self.registry.prepare(task_type, inputs); request = build_skill_request(self.registry, context, model)
        checked_budget = ContextBudget.model_validate(budget); estimate = request_input_bound(request)
        limit = min(checked_budget.input_tokens, task['budget']['max_input_tokens'] if task['budget'] else checked_budget.input_tokens)
        if estimate > limit: raise ContextBlocked('full_request_budget_exceeded', {'estimated_input_tokens': estimate, 'input_limit': limit})
        return SceneRunScope(canonical({'kind': self.scope_kind, 'basis': basis, 'stage': stage, 'model': model,
            'budget': checked_budget.model_dump(), 'parent_call_id': parent_call_id, 'selected_issue_codes': selected_issue_codes,
            'selected_patches': selected_patches, 'selection': selection, 'task_type': task_type, 'inputs': inputs,
            'estimated_input_tokens': estimate, 'request_hash': request.fingerprint, 'accepted_issues': accepted}))

    def recheck(self, scope):
        r = scope.record
        current = self.prepare(r['basis']['project_id'], r['basis']['job_id'],
            writing_rules_id=r['inputs'].get('writing_rules_snapshot', {}).get('version_id'),
            **{key: r[key] for key in ('stage', 'model', 'budget', 'parent_call_id', 'selected_issue_codes', 'selected_patches')})
        if current.encoded != scope.encoded: raise RevisionConflict('精修依据已变化。')

    def execution(self, scope, runtime, policy, adapter, *, profile_id, request_key):
        self.recheck(scope); r = scope.record
        sources = [SourceText(s['source_id'], s['version_id'], s['text']) for s in r['inputs']['evidence_sources']]
        primary=next(s for s in sources if s.source_id==r['basis'].get('source_id','document:'+r['basis']['task']['document_id']))
        comparison=next((s for s in sources if s.source_id=='refined:'+r['basis']['task']['document_id']),None)
        return SkillExecution(runtime, self.registry, policy, adapter, self.registry.prepare(r['task_type'], r['inputs']),
            profile_id=profile_id, project_id=r['basis']['project_id'], model=r['model'], run_id='refine-' + r['basis']['job_id'],
            request_key=request_key, estimated_input=r['estimated_input_tokens'], source=primary, evidence_sources=sources,
            comparison_source=comparison, protected_spans=r['inputs']['protected_spans'],
            accepted_issues=r['accepted_issues'], scope_check=lambda: self.recheck(scope), workflow_scope=r)

    def save(self, project_id, call_id, *, candidate_id, selected_patches):
        self.library.identifier(candidate_id)
        with self.library.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            old = db.execute('SELECT * FROM refinement_candidates WHERE id=?', (candidate_id,)).fetchone()
            if old:
                payload = json.loads(old['payload'])
                if old['project_id'] != project_id or old['call_id'] != call_id or payload['selection']['selected_patches'] != sorted(selected_patches):
                    raise RevisionConflict('精修候选 ID 已绑定其他结果。')
                self.library.read_blob(project_id, old['content_hash']); return dict(old)
            scope, _ = self.node(call_id)
            if scope['basis']['project_id'] != project_id: raise LibraryError('精修调用不属于本作品。')
            selection = self.selection(call_id, selected_patches)
            content_hash = self.library.write_blob(project_id, selection['preview'].encode('utf-8'))
            payload = canonical({'scope': scope, 'selection': selection})
            chapter = scope['basis']['source']['chapter_id']; now = datetime.now(timezone.utc).isoformat()
            if chapter:
                db.execute('INSERT INTO versions VALUES (?,?,?,?,?,?,?,?)', (candidate_id, project_id, chapter, scope['basis']['task']['source_version'], content_hash, 'candidate', 'refinement-workflow', now))
            db.execute('INSERT INTO refinement_candidates VALUES (?,?,?,?,?,?,?,?,?,?)', (candidate_id, project_id, scope['basis']['job_id'], call_id, content_hash, payload, digest(payload), chapter, candidate_id if chapter else None, now))
            return dict(db.execute('SELECT * FROM refinement_candidates WHERE id=?', (candidate_id,)).fetchone())

    def candidate(self, project_id, candidate_id):
        with self.library.connection() as db:
            row = db.execute('SELECT * FROM refinement_candidates WHERE project_id=? AND id=?', (project_id, candidate_id)).fetchone()
            if not row: raise LibraryError('精修候选不属于当前作品。')
            accepted = [dict(r) for r in db.execute('SELECT * FROM refinement_acceptances WHERE project_id=? AND candidate_id=?', (project_id, candidate_id))]
            if row['chapter_id']:
                accepted += [dict(r) for r in db.execute("SELECT * FROM acceptance_events WHERE project_id=? AND chapter_id=? AND version_id=? AND operation='accept'", (project_id, row['chapter_id'], row['chapter_version_id']))]
        return {**dict(row), 'payload': json.loads(row['payload']), 'content': self.library.read_blob(project_id, row['content_hash']).decode('utf-8'), 'acceptances': accepted}

    def accept(self, project_id, candidate_id, *, meaning_call_id, reviewed_hash, note, resolutions, request_id, author_confirmed=False):
        if author_confirmed is not True or not isinstance(note, str) or not note.strip() or len(note) > 4000: raise LibraryError('须明确确认原意与接缝回读，并记录说明。')
        self.library.identifier(request_id)
        review = {'meaning_call_id': meaning_call_id, 'reviewed_hash': reviewed_hash, 'note': note, 'resolutions': resolutions}
        fingerprint = digest(canonical([candidate_id, review]))
        with self.library.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            old = db.execute('SELECT * FROM refinement_acceptances WHERE request_id=?', (request_id,)).fetchone()
            if old:
                if old['project_id'] != project_id or old['fingerprint'] != fingerprint: raise RevisionConflict('接受回执已用于其他内容。')
                return dict(old)
            candidate = self.candidate(project_id, candidate_id)
            if candidate['content_hash'] != reviewed_hash: raise RevisionConflict('回读文本 hash 不一致。')
            meaning_scope, _ = self.node(meaning_call_id)
            if (meaning_scope['stage'] != 'meaning_review' or meaning_scope['parent_call_id'] != candidate['call_id']
                    or meaning_scope['selection'] != candidate['payload']['selection']): raise LibraryError('原意复核没有绑定当前选中补丁。')
            unresolved = candidate['payload']['selection']['unresolved']
            if not isinstance(resolutions, dict) or set(resolutions) != set(unresolved) or any(not isinstance(v, str) or not v.strip() or len(v) > 4000 for v in resolutions.values()): raise LibraryError('须逐项处置精修中的未决问题。')
            if candidate['chapter_id']:
                # A single transaction owns both author acceptance and invalidation.
                # Use the same connection by delegating through the nested-write guard below.
                raise LibraryError('小说精修请使用章节专用接受入口。')
            db.execute('INSERT INTO refinement_acceptances VALUES (?,?,?,?,?,?)', (request_id, project_id, candidate_id, fingerprint, canonical(review), datetime.now(timezone.utc).isoformat()))
            from engine.article_revision_schema import record_article_version
            document=candidate['payload']['scope']['basis']['task']['document_id']
            record_article_version(db,project_id,document,candidate_id,candidate['content_hash'],'refined')
            db.execute('UPDATE text_documents SET active_revision=active_revision+1 WHERE project_id=? AND id=?',(project_id,document))
            return dict(db.execute('SELECT * FROM refinement_acceptances WHERE request_id=?', (request_id,)).fetchone())

    def accept_chapter(self, project_id, chapter_id, version_id, **arguments):
        review = arguments.get('review', {})
        if review.get('decision') != 'approved' or review.get('reviewer') != 'author' or review.get('reviewed_hash') != arguments.get('candidate_hash'):
            raise LibraryError('须明确回读精修候选。')
        def guard(db, bound):
            if version_id != bound['chapter_version_id']:
                raise LibraryError('手改精修候选需要对新文本重新复核原意，不能沿用旧复核。')
            candidate = self.candidate(project_id, bound['id'])
            scope, _ = self.node(review.get('meaning_call_id'))
            if (scope['stage'] != 'meaning_review' or scope['parent_call_id'] != candidate['call_id'] or scope['selection'] != candidate['payload']['selection']):
                raise LibraryError('原意复核与选中补丁不匹配。')
            unresolved = candidate['payload']['selection']['unresolved']; resolutions = review.get('resolutions')
            if not isinstance(resolutions, dict) or set(resolutions) != set(unresolved) or any(not isinstance(v, str) or not v.strip() for v in resolutions.values()): raise LibraryError('精修未决问题尚未处置。')
            if any(review.get(k) is not True for k in ('meaning_checked', 'seams_checked')) or not str(review.get('note', '')).strip(): raise LibraryError('须确认原意和接缝回读。')
        args = dict(arguments); candidate_hash = args.pop('candidate_hash'); expected = args.pop('expected_current_version')
        return self.library._change_head(project_id, chapter_id, 'accept', version_id, expected=expected, digest=candidate_hash, refinement_guard=guard, **args)
