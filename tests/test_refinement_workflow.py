import asyncio
import copy
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import uuid

import httpx
from engine.library import Library, LibraryError, SchemaError
from engine.library_backup import create_backup, verify_backup, restore_backup
from engine.documents import DocumentStore
from engine.refinement_workflow import RefinementWorkflow
from engine.refinement_schema import REFINEMENT_DDL
from engine.skill_registry import SkillRegistry, canonical
from engine.skill_runtime import SkillRuntime
from engine.model_adapter import SubscriptionTextAdapter
from engine.memory_readiness import MemoryReadiness
from engine.rebuild_review import RebuildReview
from engine.memory_replay import MemoryReplay
from engine.memory_release import MemoryRelease
from tests.test_skill_execution import SubscriptionPolicyFixture, StreamFixture
from tests.test_scene_runner import BUDGET

ROOT = Path(__file__).resolve().parents[1]
def uid(): return uuid.uuid4().hex


class RefinementTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup); self.root = Path(self.temp.name)
        self.lib = Library(self.root / 'library'); self.project = self.lib.create_project('精修夹具')
        self.docs = DocumentStore(self.lib); self.text = '甲说这个方案可能有效。乙没有立即同意。'
        self.article = self.docs.import_article(self.project, document_id=uid(), title='原件', data=self.text.encode(), filename='original.txt')
        self.request = {'schema_version': '0.1.0', 'job_id': uid(), 'document_id': self.article['id'],
            'source_version': self.article['version_id'], 'source_revision': 0, 'source_hash': self.article['text_hash'], 'text_type': 'essay',
            'scope': [{'start': 0, 'end': len(self.text), 'exact_quote': self.text}], 'mode': 'preserve_style', 'goals': ['保留原意'],
            'protected_spans': [], 'length_policy': None, 'connection_id': None, 'skill_versions': [], 'budget': None,
            'external_search': 'not_authorized', 'external_detection': 'not_authorized'}
        self.docs.create_job(self.project, self.request); self.job = self.request['job_id']
        self.registry = SkillRegistry(ROOT); self.runtime = SkillRuntime(self.root / 'runtime'); rows = self.runtime.register(self.registry)
        self.profile = self.runtime.authorize(self.registry, project_id=self.project,
            task_types=['article_review', 'article_local_revision', 'meaning_review'], models=['fixture-model'],
            skill_keys=[r['key'] for r in rows if r['skill_id'] in ('article-review', 'article-local-revision', 'meaning-preservation-review')],
            max_calls=10, max_input_tokens=1000000, confirmed=True)
        self.policy = SubscriptionPolicyFixture(); self.service = RefinementWorkflow(self.lib, self.registry, self.runtime)

    def prepare(self, stage='review', **kwargs):
        return self.service.prepare(self.project, self.job, stage=stage, model='fixture-model', budget=BUDGET, **kwargs)

    def execute(self, scope, output):
        adapter = SubscriptionTextAdapter(transport=httpx.MockTransport(lambda request: httpx.Response(200,
            headers={'content-type': 'text/event-stream'}, stream=StreamFixture(canonical(output)))))
        execution = self.service.execution(scope, self.runtime, self.policy, adapter, profile_id=self.profile, request_key=uid())
        async def run(): return [e async for e in execution.stream()]
        events = asyncio.run(run()); self.assertEqual(events[-1]['type'], 'completed', events)
        return execution.call['id']

    def revision(self, shared=False):
        scope = self.prepare(); source = scope.record['inputs']['evidence_sources'][0]
        issues = []
        for index in (0, 12):
            span = {'start': index, 'end': index + 1}; quote = self.text[index:index + 1]
            issues.append({'code': 'issue-' + str(index), 'document_hash': source['sha256'], 'codepoint_span': span,
                'exact_quote': quote, 'context_evidence': [{'source_id': source['source_id'], 'source_hash': source['sha256'], 'codepoint_span': span, 'exact_quote': quote}],
                'problem': '称呼待确认', 'reader_effect': '可能影响衔接', 'suggested_scope': {'start': 0, 'end': len(self.text)} if shared else span, 'preserve': [], 'confidence': 'medium'})
        review = self.execute(scope, {'issues': issues})
        revision = self.prepare('revision', parent_call_id=review, selected_issue_codes=[i['code'] for i in issues])
        output = {'revision_candidate': {'base_hash': source['sha256'], 'patches': [
            {'codepoint_span': {'start': i, 'end': i + 1}, 'exact_quote': self.text[i:i + 1], 'replacement': '那个人',
             'accepted_issue_codes': ['issue-0'] if shared else ['issue-' + str(i)]} for i in (0, 12)],
            'change_reasons': ['调整称呼'], 'protected_effects': [], 'fact_effects': [], 'voice_effects': [], 'unresolved_issues': []}}
        return self.execute(revision, output)

    def meaning(self, call_id, patches):
        scope = self.prepare('meaning_review', parent_call_id=call_id, selected_patches=patches)
        inputs = scope.record['inputs']
        return self.execute(scope, {'meaning_review': {'before_hash': inputs['before_hash'], 'after_hash': inputs['after_hash'],
            'risks': [], 'overall': 'not_verified', 'limitations': ['需要作者回读']}})

    def test_partial_selection_meaning_acceptance_original_backup(self):
        revision = self.revision(); selected = self.service.selection(revision, [0])
        self.assertTrue(selected['preview'].startswith('那个人')); self.assertEqual(selected['preview'][len('那个人'):], self.text[1:])
        candidate_id = uid(); saved = self.service.save(self.project, revision, candidate_id=candidate_id, selected_patches=[0])
        self.assertEqual(saved, self.service.save(self.project, revision, candidate_id=candidate_id, selected_patches=[0]))
        meaning = self.meaning(revision, [0]); args = {'meaning_call_id': meaning, 'reviewed_hash': saved['content_hash'],
            'note': '已回读原意与接缝', 'resolutions': {}, 'request_id': uid(), 'author_confirmed': True}
        receipt = self.service.accept(self.project, candidate_id, **args)
        self.assertEqual(receipt, self.service.accept(self.project, candidate_id, **args))
        self.assertEqual(self.docs.read_article(self.project, self.article['id'], original=True), self.text.encode())
        self.assertTrue(self.lib.audit()['healthy']); self.assertEqual(self.lib.audit()['unreferenced'], [])
        create_backup(self.lib.directory, self.root / 'backup'); verify_backup(self.root / 'backup')
        restore_backup(self.root / 'backup', self.root / 'restored'); self.assertTrue(Library(self.root / 'restored').audit()['healthy'])

    def test_shared_issue_patch_dependency_cannot_be_split(self):
        call = self.revision(shared=True)
        with self.assertRaises(LibraryError): self.service.selection(call, [0])
        self.assertEqual(self.service.selection(call, [0, 1])['selected_patches'], [0, 1])

    def test_wrong_meaning_selection_and_project_rejected(self):
        revision = self.revision(); saved = self.service.save(self.project, revision, candidate_id=uid(), selected_patches=[0])
        meaning = self.meaning(revision, [1])
        with self.assertRaises(LibraryError): self.service.accept(self.project, saved['id'], meaning_call_id=meaning,
            reviewed_hash=saved['content_hash'], note='已回读', resolutions={}, request_id=uid(), author_confirmed=True)
        other = self.lib.create_project('其他')
        with self.assertRaises(LibraryError): self.service.save(other, revision, candidate_id=uid(), selected_patches=[0])

    def test_changed_article_revision_and_stopped_authorization_are_stale(self):
        revision = self.revision()
        with self.lib.connection() as db: db.execute('UPDATE text_documents SET active_revision=1 WHERE id=?', (self.article['id'],))
        with self.assertRaises(LibraryError): self.service.selection(revision, [0])

    def test_diagnose_only_and_protected_range_cannot_be_revised(self):
        request = copy.deepcopy(self.request); request.update(job_id=uid(), mode='diagnose')
        self.docs.create_job(self.project, request); self.job = request['job_id']
        review = self.execute(self.prepare(), {'issues': []})
        with self.assertRaises(LibraryError): self.prepare('revision', parent_call_id=review, selected_issue_codes=['missing'])

    def test_schema12_requires_backup_and_explicit_upgrade(self):
        with self.lib.connection() as db:
            from tests.article_schema_fixture import restore_v16_version_table
            restore_v16_version_table(db)
            for table in ('longform_acceptances','longform_outputs','longform_events','longform_sources','longform_batches','detection_attempt_reports','detection_outcomes','detection_attempts','detection_groups','detection_reports', 'refinement_acceptances', 'refinement_candidates'):
                db.execute('DROP TABLE ' + table)
            db.execute('PRAGMA user_version=12')
        with self.assertRaises(SchemaError): Library(self.lib.directory)
        Library(self.lib.directory, upgrade=True)
        backups = list((self.lib.directory / 'schema-backups').iterdir()); self.assertEqual(len(backups), 1)
        verify_backup(backups[0])
        with self.lib.connection() as db:
            with self.assertRaises(sqlite3.IntegrityError):
                # Immutable triggers exist on the new schema, independently of row count.
                db.execute("INSERT INTO refinement_acceptances VALUES ('x','x','x','x','x','x')")

    def test_novel_refinement_uses_ready_gate_and_atomic_acceptance(self):
        chapter = self.lib.create_chapter(self.project, '第一章')
        version = self.lib.add_version(self.project, chapter, self.text.encode())
        self.lib.accept(self.project, chapter, version['id'], base_revision=0, expected_current_version=None,
            candidate_hash=version['content_hash'], review={'decision': 'approved', 'reviewer': 'author', 'reviewed_hash': version['content_hash']},
            request_id=uid(), author_confirmed=True)
        branch = self.lib.list_projects()[0]['branch_id']
        request = copy.deepcopy(self.request); request.update(job_id=uid(), document_id=version['document_id'], source_version=version['id'], source_revision=1, source_hash=version['content_hash'], text_type='novel')
        self.docs.create_job(self.project, request); self.job = request['job_id']
        with self.assertRaises(LibraryError): self.prepare()
        gate = MemoryReadiness(self.lib); epoch = gate.state(self.project, branch)['epoch']
        scope = RebuildReview(self.lib).prepare(self.project, branch, epoch=epoch, chapter_id=chapter, start=0, end=len(self.text))['scope']
        RebuildReview(self.lib).submit(self.project, branch, {'request_id': uid(), 'scope': scope, 'supersedes': None,
            'memory_review': 'no_relevant_memory', 'continuity_review': 'checked', 'note': '合成测试作者回读', 'unresolved': [], 'resolution_note': None}, author_confirmed=True)
        replay = MemoryReplay(self.lib).run(self.project, branch, epoch=epoch)
        MemoryRelease(self.lib).publish(self.project, branch, {'request_id': uid(), 'epoch': epoch, 'replay_hash': replay['replay_hash'], 'author_note': '合成测试发布'}, author_confirmed=True)
        rows = self.runtime.versions()
        from engine.writing_rules import WritingRules
        rules = WritingRules(self.lib, self.runtime)
        saved_rules = rules.save(self.project, {'request_id': uid(), 'expected_revision': 0,
            'profile': {'genre': '都市高武', 'urban_opening': True}})
        ruled = self.prepare(writing_rules_id=saved_rules['id'])
        self.assertEqual(ruled.record['inputs']['opening_check_range']['count'], len(self.text))
        rules.save(self.project, {'request_id': uid(), 'expected_revision': 1, 'profile': {'genre': '悬疑'}})
        self.service.recheck(ruled)
        self.profile = self.runtime.authorize(self.registry, project_id=self.project, task_types=['review', 'local_revision', 'meaning_review'], models=['fixture-model'],
            skill_keys=[r['key'] for r in rows if r['skill_id'] in ('narrative-review', 'local-revision', 'meaning-preservation-review')], max_calls=6, max_input_tokens=1000000, confirmed=True)
        revision = self.revision(); saved = self.service.save(self.project, revision, candidate_id=uid(), selected_patches=[0]); meaning = self.meaning(revision, [0])
        args = {'base_revision': 1, 'expected_current_version': version['id'], 'candidate_hash': saved['content_hash'],
            'review': {'decision': 'approved', 'reviewer': 'author', 'reviewed_hash': saved['content_hash'], 'meaning_call_id': meaning, 'meaning_checked': True, 'seams_checked': True, 'note': '已回读原意接缝', 'resolutions': {}},
            'request_id': uid(), 'author_confirmed': True}
        with self.assertRaises(LibraryError): self.lib.accept(self.project, chapter, saved['id'], **args)
        child = self.lib.add_version(self.project, chapter, b'changed again', parent_id=saved['id'])
        child_args = {**args, 'candidate_hash': child['content_hash'], 'review': {**args['review'], 'reviewed_hash': child['content_hash']}}
        with self.assertRaises(LibraryError): self.service.accept_chapter(self.project, chapter, child['id'], **child_args)
        receipt = self.service.accept_chapter(self.project, chapter, saved['id'], **args)
        self.assertEqual(receipt['revision'], 2); self.assertFalse(gate.state(self.project, branch)['memory_ready'])
        self.assertEqual(receipt, self.service.accept_chapter(self.project, chapter, saved['id'], **args))
        self.assertEqual(self.lib.read_version(self.project, chapter, version['id']).decode(), self.text)
