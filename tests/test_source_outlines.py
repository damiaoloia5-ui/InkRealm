import asyncio
import copy
from pathlib import Path
import unittest
import httpx

from engine.library import LibraryError, RevisionConflict
from engine.source_outlines import SourceOutlines
from engine.skill_registry import SkillRegistry, canonical
from engine.skill_outputs import validate_output, OutputError
from engine.model_adapter import SubscriptionTextAdapter
from tests import test_research_files as file_fixtures
uid = file_fixtures.uid
from tests.test_scene_runner import BUDGET
from tests.test_skill_execution import SubscriptionPolicyFixture, StreamFixture

ROOT = Path(__file__).resolve().parents[1]


def output(inputs):
    e = inputs['excerpts'][0]; text = e['text'][:100]
    return {'snapshot_id': inputs['snapshot_id'], 'unit_id': inputs['unit_id'], 'coverage': 'provided_ranges_only',
        'nodes': [{'id': 'observed-choice', 'kind': 'character' if inputs['stage'] == 'continuity' else 'scene',
            'title': '留下信的举动', 'summary': '人物留下了信，后续动机尚未体现。', 'certainty': 'observed',
            'identity_key': '本片段的她', 'evidence': [{'chapter_id': e['chapter_id'], 'chapter_hash': e['chapter_hash'],
                'start': e['start'], 'end': e['start'] + len(text), 'exact_quote': text}]}], 'missing_information': ['动机仍须后文核对。']}


class SourceOutlineTests(unittest.TestCase):
    def setUp(self):
        self.f = file_fixtures.ResearchFilesTests(); self.f.setUp(); self.addCleanup(self.f.doCleanups)
        self.lib, self.rt, self.p = self.f.lib, self.f.runtime, self.f.project
        self.registry = SkillRegistry(ROOT); self.service = SourceOutlines(self.lib, self.registry, self.rt)
        self.snapshot = self.f.service.import_file(self.p, self.f.request(remote_processing_allowed=True,source_key='outline-fixture'))['id']
        chapters = self.f.service.read(self.p, self.snapshot)['chapters']
        self.request = {'request_id': uid(), 'snapshot_id': self.snapshot, 'chapter_ids': [c['chapter_id'] for c in chapters],
            'chunk_characters': 500, 'model': 'fixture-model', 'budget': BUDGET, 'confirmed': True}
        self.job = self.service.create(self.p, self.request)

    def basis(self, unit): return self.service.basis(self.p, {'job_id': self.job['id'], 'unit_id': unit})

    def save(self, unit, **kw):
        basis = self.basis(unit)
        return self.service.save(self.p, self.job['id'], {'request_id': uid(), 'unit_id': unit, 'output': output(basis['inputs']),
            'confirmed': True, 'note': '受控样本回读', **kw})

    def test_dependency_tree_partial_coverage_export_and_restart(self):
        first = self.service.state(self.p, self.job['id'])
        self.assertEqual(first['processed_characters'], 0)
        self.assertEqual(first['source_coverage'], 'partial')
        for task in self.job['tasks']:
            self.save(task['id'])
        done = self.service.state(self.p, self.job['id'])
        self.assertTrue(done['processing_complete'])
        self.assertEqual(done['processed_characters'], done['selected_characters'])
        self.assertEqual(done['quality_status'], 'author_review_required')
        self.assertFalse(done['automatic_acceptance'])
        self.assertIn('后续动机尚未体现', self.service.export(self.p, self.job['id'])['markdown'])
        self.assertEqual(self.lib.list_chapters(self.p), [])

    def test_missing_dependencies_stale_ancestors_and_preserved_history(self):
        with self.assertRaises(LibraryError): self.basis(self.job['root_unit'])
        for task in self.job['tasks']: self.save(task['id'])
        before = self.service.state(self.p, self.job['id']); leaf = self.job['tasks'][0]['id']
        old = before['checkpoints'][leaf]
        new = self.save(leaf, expected_previous=old['id'])
        after = self.service.state(self.p, self.job['id'])
        self.assertFalse(after['processing_complete'])
        self.assertEqual(len(after['history']), len(before['history']) + 1)
        self.assertNotEqual(new['id'], old['id'])
        self.assertFalse(next(t for t in after['tasks'] if t['id'] == self.job['root_unit'])['current'])
        other_leaf = next(t['id'] for t in self.job['tasks'] if t['stage'] == 'extract' and t['id'] != leaf)
        self.assertTrue(next(t for t in after['tasks'] if t['id'] == other_leaf)['current'])
        with self.assertRaises(RevisionConflict): self.save(leaf, expected_previous=old['id'])

    def test_wrong_anchor_false_scope_duplicate_and_missing_identity_rejected(self):
        basis = self.basis(self.job['tasks'][0]['id'])['inputs']; good = output(basis)
        validate_output('source-outline-extract', canonical(good), outline_input=basis)
        for changed in ('quote','offset','scope','identity','duplicate'):
            bad = copy.deepcopy(good)
            if changed == 'quote': bad['nodes'][0]['evidence'][0]['exact_quote'] = '捏造'
            if changed == 'offset': bad['nodes'][0]['evidence'][0]['end'] = 99999
            if changed == 'scope': bad['coverage'] = 'whole_book'
            if changed == 'identity': bad['nodes'][0].update(kind='character', identity_key='')
            if changed == 'duplicate': bad['nodes'].append(bad['nodes'][0])
            with self.assertRaises(OutputError): validate_output('source-outline-extract', canonical(bad), outline_input=basis)

    def test_idempotence_status_cross_project_and_scope_order(self):
        self.assertEqual(self.service.create(self.p, self.request), self.job)
        other = self.lib.create_project('其他作品')
        with self.assertRaises(LibraryError): self.service.state(other, self.job['id'])
        with self.assertRaises(LibraryError): self.service.create(self.p, self.request | {'request_id': uid(), 'chapter_ids': list(reversed(self.request['chapter_ids']))})
        control = {'request_id': uid(), 'expected_revision': 0, 'status': 'paused'}
        self.service.control(self.p, self.job['id'], control)
        self.service.control(self.p, self.job['id'], control)
        self.assertEqual(self.service.state(self.p, self.job['id'])['revision'], 1)
        with self.assertRaises(RevisionConflict): self.service.control(self.p, self.job['id'], control | {'request_id': uid()})

    def test_model_execution_saves_checkpoint_without_canon_and_freezes_scope(self):
        versions = self.rt.register(self.registry)
        profile = self.rt.authorize(self.registry, project_id=self.p, task_types=['source_outline'], models=['fixture-model'],
            skill_keys=[v['key'] for v in versions if v['skill_id'] == 'source-outline-extract'], max_calls=2, max_input_tokens=200000, confirmed=True)
        unit = self.job['tasks'][0]['id']; task = {'job_id': self.job['id'], 'unit_id': unit}
        scope = self.service.prepare(self.p, task=task, model='fixture-model', budget=BUDGET)
        response = output(scope.record['inputs'])
        adapter = SubscriptionTextAdapter(transport=httpx.MockTransport(lambda r: httpx.Response(200,
            headers={'content-type':'text/event-stream'}, stream=StreamFixture(canonical(response)))))
        execution = self.service.execution(scope, self.rt, SubscriptionPolicyFixture(), adapter, profile_id=profile, request_key=uid())
        async def run(): return [e async for e in execution.stream()]
        events = asyncio.run(run()); self.assertTrue(events[-1]['experiment_eligible'], events[-1])
        _, checked = self.service.result(self.p, execution.call['id'])
        saved = self.save(unit, output=checked['output'], call_id=execution.call['id'])
        self.assertEqual(saved['origin'], 'model'); self.assertEqual(self.lib.list_chapters(self.p), [])
        self.assertEqual(self.service.state(self.p, self.job['id'])['calls'][0]['id'], execution.call['id'])
        self.service.control(self.p, self.job['id'], {'request_id': uid(), 'expected_revision': 0, 'status': 'paused'})
        with self.assertRaises(LibraryError): self.service.execution(scope, self.rt, SubscriptionPolicyFixture(), adapter, profile_id=profile, request_key=uid())

    def test_whole_chapter_splits_do_not_count_summary_as_unread_completion(self):
        data = ('第一章\n' + '她留下了信。' * 200).encode()
        snapshot = self.f.service.import_file(self.p, self.f.request(data, remote_processing_allowed=True))['id']
        job = self.service.create(self.p, self.request | {'request_id':uid(), 'snapshot_id': snapshot, 'chapter_ids':['txt-1']})
        leaves = [t for t in job['tasks'] if t['stage'] == 'extract']
        self.assertEqual(len(leaves), 3)
        state = self.service.state(self.p, job['id'])
        self.assertEqual(state['selected_characters'], 1200)
        self.assertFalse(state['processing_complete'])

    def test_backup_history_and_http_preparation(self):
        import tempfile
        from engine.workspace_backup import create_workspace_backup, restore_workspace_backup
        from engine.library import Library
        from engine.skill_runtime import SkillRuntime
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from engine.studio_api import studio_router
        leaf = self.job['tasks'][0]['id']; saved = self.save(leaf)
        self.save(leaf, expected_previous=saved['id'])
        self.assertEqual(self.service.checkpoint(self.p, self.job['id'], saved['id']), saved)
        target = tempfile.TemporaryDirectory(); self.addCleanup(target.cleanup); root = Path(target.name)
        create_workspace_backup(self.f.root, root/'backup'); restore_workspace_backup(root/'backup', root/'restored')
        new = SourceOutlines(Library(root/'restored/formal-library'), self.registry, SkillRuntime(root/'restored/formal-runtime'))
        self.assertEqual(new.state(self.p, self.job['id']), self.service.state(self.p, self.job['id']))
        app = FastAPI(); app.include_router(studio_router(self.f.root, lambda:self.lib, None))
        with TestClient(app) as client:
            base = f'/studio/projects/{self.p}'
            self.assertEqual(client.get(base+'/source-outlines').json()[0]['id'], self.job['id'])
            result = client.post(base+'/runs/prepare', json={'stage':'source_outline','outline_task':{'job_id':self.job['id'],'unit_id':leaf},'model':'fixture-model','budget':BUDGET})
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(result.json()['scope']['kind'], 'source_outline_v2')

    def test_unknown_call_cannot_silently_reissue_with_new_key(self):
        versions = self.rt.register(self.registry)
        profile = self.rt.authorize(self.registry, project_id=self.p, task_types=['source_outline'], models=['fixture-model'],
            skill_keys=[v['key'] for v in versions if v['skill_id']=='source-outline-extract'],max_calls=3,max_input_tokens=200000,confirmed=True)
        task = {'job_id':self.job['id'],'unit_id':self.job['tasks'][0]['id']}
        scope = self.service.prepare(self.p,task=task,model='fixture-model',budget=BUDGET)
        adapter = SubscriptionTextAdapter(transport=httpx.MockTransport(lambda r:httpx.Response(200,headers={'content-type':'text/event-stream'},stream=StreamFixture(canonical(output(scope.record['inputs']))))))
        call = self.service.execution(scope,self.rt,SubscriptionPolicyFixture(),adapter,profile_id=profile,request_key=uid())
        async def interrupt():
            flow=call.stream(); await anext(flow); await flow.aclose()
        asyncio.run(interrupt())
        with self.assertRaises(LibraryError): self.service.execution(scope,self.rt,SubscriptionPolicyFixture(),adapter,profile_id=profile,request_key=uid())
        self.rt.acknowledge_interrupted(call.call['id'],confirmed=True)
        self.assertNotEqual(self.service.execution(scope,self.rt,SubscriptionPolicyFixture(),adapter,profile_id=profile,request_key=uid()).call['id'],call.call['id'])
