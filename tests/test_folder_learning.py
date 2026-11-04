import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx
from engine.folder_learning import FolderLearning, FolderPlan, TOPICS
from engine.library import LibraryError, RevisionConflict
from engine.model_adapter import SubscriptionTextAdapter
from engine.skill_registry import SkillRegistry, canonical, digest
from tests import test_research_files as fixtures
from tests.test_source_outlines import output as outline_output
from tests.test_skill_execution import SubscriptionPolicyFixture, StreamFixture

ROOT = Path(__file__).resolve().parents[1]


class FolderLearningTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.ResearchFilesTests(); self.f.setUp(); self.addCleanup(self.f.doCleanups)
        self.p, self.rt, self.lib = self.f.project, self.f.runtime, self.f.lib
        self.registry = SkillRegistry(ROOT)
        self.now = [1000.0]
        self.service = FolderLearning(self.lib, self.rt, self.registry, clock=lambda: self.now[0])
        self.folder = self.f.root / 'inbox'; self.folder.mkdir()
        self.file = self.folder / '合成全文.txt'
        self.file.write_text('第一章 山门\n她把地图摊开，指向山门。\n第二章 副本\n门内的规则是交出信件才能通行。', encoding='utf-8')
        self.policy = SubscriptionPolicyFixture()
        self.policy.status = lambda: {'id': 'fixture-account', 'revision': 1, 'models': [{'id': 'fixture-model'}]}
        self.sent = []
        self.plan = FolderPlan(enabled=True, directory=str(self.folder), analysis_allowed=True).model_dump()

    def save(self, remote=False, **changes):
        status = self.service.status(self.p)
        plan = {**self.plan, 'remote_processing_allowed': remote, 'model': 'fixture-model' if remote else '', **changes}
        return self.service.save(self.p, {'request_id': fixtures.uid(), 'expected_revision': status['revision'], 'plan': plan, 'confirmed': True}, self.policy)

    def scans(self):
        self.service.scan(self.p); self.now[0] += 3; self.service.scan(self.p)

    def tick(self, callback=None, malformed=False):
        basis = {}
        old_outline, old_cases = self.service.outlines.prepare, self.service.cases.prepare
        def prepare(method):
            def capture(*a, **kw):
                scope = method(*a, **kw); basis['scope'] = scope; return scope
            return capture
        def send(request):
            self.sent.append(request)
            inputs = basis['scope'].record['inputs']
            if 'unit_id' in inputs:
                result = outline_output(inputs)
            else:
                e = inputs['excerpts'][0]; quote = e['text'][:40]
                result = {'snapshot_id': inputs['snapshot_id'], 'coverage': 'selected_excerpts_only', 'cases': [
                    {'id': 'map-a', 'observation': '人物面对空间与通行要求。', 'interpretation': '可能将路线选择与代价联系。',
                     'mechanism': '用通行条件推进场景', 'applicable_context': ['当前合成场景'], 'genre_scope': ['合成测试'],
                     'counterexample': '无空间冲突时不必使用', 'unknowns': ['未证明读者效果'],
                     'evidence': [{'chapter_id': e['chapter_id'], 'chapter_hash': e['chapter_hash'], 'start': e['start'],
                                   'end': e['start'] + len(quote), 'exact_quote': quote}]}]}
            if callback: callback()
            return httpx.Response(200, headers={'content-type': 'text/event-stream'}, stream=StreamFixture('invalid' if malformed else canonical(result)))
        with patch.object(self.service.outlines, 'prepare', side_effect=prepare(old_outline)), patch.object(self.service.cases, 'prepare', side_effect=prepare(old_cases)):
            return asyncio.run(self.service.tick(self.p, self.policy, SubscriptionTextAdapter(transport=httpx.MockTransport(send))))

    def test_default_off_then_stable_local_import_dedup_and_restart(self):
        self.assertFalse(self.service.scan(self.p)['worked'])
        self.assertEqual(self.f.service.list(self.p)['total'], 0)
        self.save(); self.service.scan(self.p)
        self.assertEqual(self.f.service.list(self.p)['total'], 0)
        self.now[0] += 3; self.service.scan(self.p)
        self.assertEqual(self.f.service.list(self.p)['total'], 1)
        self.service = FolderLearning(self.lib, self.rt, self.registry, clock=lambda: self.now[0])
        self.service.scan(self.p)
        self.assertEqual(len(self.service.status(self.p)['jobs']), 1)
        self.assertEqual(self.service.status(self.p)['jobs'][0]['state'], 'local_only')
        copy = self.folder / '重复副本.txt'; copy.write_bytes(self.file.read_bytes())
        self.scans()
        self.assertEqual(self.f.service.list(self.p)['total'], 1)
        self.assertEqual(self.service.status(self.p)['calls'], 0)

    def test_whole_file_pipeline_notes_categories_and_author_adoption(self):
        self.save(remote=True, max_calls=30, max_input_tokens=1500000); self.scans()
        for _ in range(16):
            self.tick()
            if self.service.status(self.p)['jobs'][0]['state'] == 'completed': break
        job = self.service.status(self.p)['jobs'][0]
        self.assertEqual(job['state'], 'completed', job)
        self.assertEqual(job['learned_passages'], 3)
        self.assertEqual(job['outline_completed'], job['outline_total'])
        notes = self.service.knowledge(self.p, topic='map')
        self.assertEqual(len(notes['items']), 3)
        self.assertTrue(all(n['quality_status'] == 'candidate' for n in notes['items']))
        self.assertEqual(len(self.sent), job['outline_total'] + 3)
        self.assertEqual(self.service.cases.list(self.p)['total'], 0)
        note = notes['items'][0]
        self.service.cases.accept(self.p, {'request_id': fixtures.uid(), 'call_id': note['call_id'], 'selected_ids': [note['case']['id']],
            'review_note': '合成测试的作者回读确认', 'confirmed': True})
        self.assertEqual(self.service.cases.list(self.p)['total'], 1)
        before = len(self.sent); self.tick(); self.assertEqual(len(self.sent), before)
        self.assertEqual(self.lib.list_chapters(self.p), [])
        self.assertEqual(set(self.service.status(self.p)['topics']), set(TOPICS))

    def test_changed_file_new_snapshot_and_old_job_stops(self):
        self.save(remote=True); self.scans(); self.tick()
        original = self.service.status(self.p)['jobs'][0]
        self.file.write_text('第一章 山门\n她收起了新地图。', encoding='utf-8')
        self.scans(); self.tick()
        jobs = self.service.status(self.p)['jobs']
        self.assertEqual(len(jobs), 2)
        old = next(j for j in jobs if j['id'] == original['id'])
        self.assertEqual(old['state'], 'stale')
        self.assertEqual(self.f.service.list(self.p)['total'], 2)

    def test_pause_resume_does_not_reset_budget_or_repeat_completed_unit(self):
        config = self.save(remote=True, max_calls=1); self.scans(); self.tick()
        profile = config['profile_id']
        current = self.service.status(self.p)
        self.service.control(self.p, {'expected_revision': current['revision'], 'enabled': False})
        self.assertFalse(self.tick()['worked'])
        current = self.service.status(self.p)
        self.service.control(self.p, {'expected_revision': current['revision'], 'enabled': True})
        self.tick()
        status = self.service.status(self.p)
        self.assertEqual(status['profile_id'], profile)
        self.assertEqual(status['calls'], 1)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(status['jobs'][0]['state'], 'waiting')
        self.assertIn('额度', status['jobs'][0]['reason'])
        self.assertEqual(self.save(remote=True, max_calls=1)['profile_id'], profile)
        self.save(remote=True, max_calls=3)
        self.now[0] += 61; self.tick()
        self.assertEqual(len(self.service.status(self.p)['jobs']), 1)
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(len(self.service.knowledge(self.p)['items']), 1)

    def test_pause_during_dispatch_does_not_adopt_output_or_auto_retry(self):
        self.save(remote=True); self.scans()
        def stop():
            self.service.control(self.p, {'expected_revision': self.service.status(self.p)['revision'], 'enabled': False})
        self.tick(callback=stop)
        job = self.service.status(self.p)['jobs'][0]
        self.assertEqual(job['state'], 'unknown')
        self.assertEqual(self.service.outlines.state(self.p, job['outline_job_id'])['completed_units'], 0)
        self.service.control(self.p, {'expected_revision': self.service.status(self.p)['revision'], 'enabled': True})
        self.tick(); self.assertEqual(len(self.sent), 1)

    def test_bad_response_or_crash_never_silently_replays(self):
        self.save(remote=True); self.scans(); self.tick(malformed=True)
        self.assertEqual(self.service.status(self.p)['jobs'][0]['state'], 'unknown')
        self.now[0] += 1000; self.tick()
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.service.knowledge(self.p)['items'], [])

    def test_connection_change_and_remote_permission_are_guarded(self):
        self.save(remote=True); self.scans()
        self.policy.status = lambda: {'id': 'different', 'revision': 2}
        self.tick(); self.assertEqual(self.sent, [])
        self.assertIn('连接已变化', self.service.status(self.p)['jobs'][0]['reason'])

    def test_incomplete_file_unsupported_and_oversize_do_not_import(self):
        self.save(); self.service.scan(self.p)
        self.file.write_text('第一章\n还在写入的内容。', encoding='utf-8')
        self.now[0] += 3; self.service.scan(self.p)
        self.assertEqual(self.f.service.list(self.p)['total'], 0)
        self.now[0] += 3; self.service.scan(self.p)
        self.assertEqual(self.f.service.list(self.p)['total'], 1)
        (self.folder / 'ignored.docx').write_bytes(b'not a novel')
        with (self.folder / 'too-large.txt').open('wb') as out: out.truncate(16 * 1024 * 1024 + 1)
        self.scans()
        self.assertEqual(self.f.service.list(self.p)['total'], 1)
        self.assertIn('16 MiB', self.service.status(self.p)['scan']['reason'])

    def test_invalid_file_does_not_block_later_valid_files(self):
        (self.folder / '000坏文件.epub').write_bytes(b'invalid zip')
        self.save(); self.scans()
        self.assertEqual(self.f.service.list(self.p)['total'], 1)
        self.assertTrue(self.service.status(self.p)['scan']['reason'])

    def test_source_withdrawal_hides_active_knowledge_and_blocks_more_calls(self):
        self.save(remote=True); self.scans(); self.tick(); self.tick()
        job = self.service.status(self.p)['jobs'][0]
        self.f.service.withdraw(self.p, job['snapshot_id'], {'request_id': fixtures.uid(), 'reason': '测试撤回', 'confirmed': True})
        count = len(self.sent); self.tick()
        self.assertEqual(len(self.sent), count)
        self.assertFalse(self.service.knowledge(self.p)['items'][0]['active'])

    def test_backup_restore_disables_watcher_and_model_authority(self):
        from engine.library import Library
        from engine.skill_runtime import SkillRuntime
        from engine.workspace_backup import create_workspace_backup, restore_workspace_backup
        self.save(remote=True); self.scans(); self.tick(); self.tick()
        temporary = tempfile.TemporaryDirectory(); self.addCleanup(temporary.cleanup); target = Path(temporary.name)
        create_workspace_backup(self.f.root, target / 'backup')
        restore_workspace_backup(target / 'backup', target / 'restored')
        restored = FolderLearning(Library(target / 'restored/formal-library'), SkillRuntime(target / 'restored/formal-runtime'), self.registry)
        status = restored.status(self.p)
        self.assertFalse(status['plan']['enabled'])
        self.assertEqual(len(restored.knowledge(self.p)['items']), 1)
        with self.assertRaises(LibraryError): restored.control(self.p, {'expected_revision': status['revision'], 'enabled': True})

    def test_configuration_idempotence_scope_and_revision(self):
        request = {'request_id': fixtures.uid(), 'expected_revision': 0, 'plan': self.plan, 'confirmed': True}
        value = self.service.save(self.p, request)
        self.assertEqual(self.service.save(self.p, request), value)
        with self.assertRaises(RevisionConflict): self.service.save(self.p, {**request, 'request_id': fixtures.uid()})
        other = self.lib.create_project('另一本书')
        self.assertEqual(self.service.status(other)['jobs'], [])
        self.assertEqual(self.service.knowledge(other)['items'], [])
        with self.assertRaises(LibraryError): self.service.save(self.p, {**request, 'confirmed': False})

    def test_http_routes_and_background_registration(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from engine.studio_api import studio_router
        ticks = []; app = FastAPI(); app.include_router(studio_router(self.f.root, lambda: self.lib, None, ticks))
        with TestClient(app) as client:
            base = f'/studio/projects/{self.p}/folder-learning'
            self.assertFalse(client.get(base).json()['plan']['enabled'])
            result = client.put(base, json={'request_id': fixtures.uid(), 'expected_revision': 0, 'plan': self.plan, 'confirmed': True})
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(client.post(base+'/check').status_code, 200)
            self.assertEqual(client.get(base+'/knowledge').json()['items'], [])
            with self.assertRaises(LibraryError): client.get(base+'/knowledge?offset=-1')
        self.assertIn('folder_background', [t.__name__ for t in ticks])

    def test_background_processes_without_research_page_open(self):
        from fastapi.testclient import TestClient
        import threading
        from engine.app import create_app
        from engine.source_outlines import SourceOutlines
        self.save(remote=True); self.scans()
        sent = threading.Event(); basis = {}
        original = SourceOutlines.prepare
        def prepare(service, *args, **kwargs):
            scope = original(service, *args, **kwargs); basis['scope'] = scope; return scope
        def send(request):
            sent.set()
            return httpx.Response(200, headers={'content-type': 'text/event-stream'}, stream=StreamFixture(canonical(outline_output(basis['scope'].record['inputs']))))
        adapter = SubscriptionTextAdapter(transport=httpx.MockTransport(send))
        with patch('engine.app.UsagePolicy', return_value=self.policy), patch('engine.studio_api.SubscriptionTextAdapter', return_value=adapter), patch.object(SourceOutlines, 'prepare', prepare):
            app = create_app(self.f.root, 'folder-fixture-session', 53638, connection_manager=self.policy)
            with TestClient(app):
                self.assertTrue(sent.wait(5), 'no automatic background dispatch')
        job = self.service.status(self.p)['jobs'][0]
        self.assertEqual(self.service.outlines.state(self.p, job['outline_job_id'])['completed_units'], 1)

    def test_concurrent_scans_and_linked_files_cannot_duplicate_or_escape(self):
        from concurrent.futures import ThreadPoolExecutor
        self.save(); self.service.scan(self.p); self.now[0] += 3
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda _: self.service.scan(self.p), range(2)))
        self.assertEqual(self.f.service.list(self.p)['total'], 1)
        linked = self.folder / 'linked.txt'; linked.write_text('不应读取', encoding='utf-8')
        original = Path.is_symlink
        with patch.object(Path, 'is_symlink', lambda path: path == linked or original(path)):
            self.scans()
        self.assertEqual(self.f.service.list(self.p)['total'], 1)

    def test_resume_cannot_bypass_local_analysis_permission(self):
        config = self.save(enabled=False, analysis_allowed=False)
        with self.assertRaises(ValueError):
            self.service.control(self.p, {'expected_revision': config['revision'], 'enabled': True})
        self.assertFalse(self.service.status(self.p)['plan']['enabled'])
        self.scans()
        self.assertEqual(self.f.service.list(self.p)['total'], 0)

    def test_old_queued_book_is_not_hidden_by_large_completed_history(self):
        config = self.save(remote=True); self.scans()
        with self.rt._transaction() as db:
            for index in range(1005):
                self.rt._event(db, 'folder_learning_job', 'history-' + str(index),
                    {'id': 'history-' + str(index), 'project': self.p, 'signature': config['signature'], 'state': 'completed'})
        self.tick()
        self.assertEqual(len(self.sent), 1)
