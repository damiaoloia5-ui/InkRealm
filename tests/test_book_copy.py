import asyncio
import tempfile
import unittest
import uuid
from pathlib import Path
import httpx
from engine.book_copy import BookCopy
from engine.copy_contract import CopyTask, title_quantities, engineering_input
from engine.library import Library, LibraryError, RevisionConflict
from engine.skill_registry import SkillRegistry, canonical, digest
from engine.skill_runtime import SkillRuntime
from engine.skill_outputs import validate_output, OutputError
from engine.model_adapter import SubscriptionTextAdapter
from tests.test_skill_execution import SubscriptionPolicyFixture, StreamFixture
from tests.test_scene_runner import BUDGET

ROOT = Path(__file__).resolve().parents[1]


def uid(): return uuid.uuid4().hex


def candidate(inputs):
    source = inputs['sources'][0]
    return {'id': 'copy_a', 'content': '她想远行，母亲却要她留下', 'conflict': '女儿离乡与母亲挽留',
            'emotion': '牵挂', 'rationale': '把关系双方的不同诉求放在一起', 'narrative_person': 'third',
            'evidence': [{'source_id': source['id'], 'start': 0, 'end': len(source['text']), 'quote': source['text']}], 'questions': []}


class BookCopyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.lib = Library(self.root / 'formal-library')
        self.rt = SkillRuntime(self.root / 'formal-runtime')
        self.reg = SkillRegistry(ROOT)
        self.service = BookCopy(self.lib, self.reg, self.rt)
        self.project = self.lib.create_project('文案测试')
        self.task = CopyTask(kind='title', story_brief='女儿想离开家乡，母亲希望她留下，两人仍愿意一起旅行。', emotion='牵挂', max_characters=40).model_dump()
        self.basis = self.service.basis(self.project, self.task)

    def save(self, **changes):
        request = {'request_id': uid(), 'task': self.task, 'basis_hash': self.basis['basis_hash'], 'candidate': candidate(self.basis['inputs']), **changes}
        return self.service.save(self.project, request), request

    def select(self, key, **changes):
        request = {'request_id': uid(), 'version_id': key, 'expected_revision': 0, 'review_note': '回读依据后选用', 'confirmed': True, **changes}
        return self.service.select(self.project, 'title', request), request

    def test_quantities_and_lexical_exceptions(self):
        for text in ('退婚三次后', '失踪１２年', '第壹名', '身家千万', '两个人的秘密', '第①次', '第Ⅳ封信', '一心三用'):
            self.assertTrue(title_quantities(text), text)
        for text in ('一心想离开，她却要我留下', '一旦回头就无法告别', '唯一不肯离开的人', '母亲和她的远方'):
            self.assertFalse(title_quantities(text), text)

    def test_manual_save_select_edit_history_and_withdraw_do_not_touch_manuscript(self):
        value, request = self.save()
        self.assertEqual(value, self.service.save(self.project, request))
        result, selection = self.select(value['id'])
        self.assertEqual(result, self.service.select(self.project, 'title', selection))
        edit = {**value['candidate'], 'content': '她向往远方，母亲等她回家'}
        next_value, _ = self.save(candidate=edit, parent_id=value['id'])
        state = self.service.list(self.project)
        self.assertEqual(state['selected']['title']['id'], value['id'])
        self.assertEqual(state['total'], 2)
        self.select(next_value['id'], expected_revision=1)
        self.select(None, expected_revision=2)
        self.assertIsNone(self.service.list(self.project)['selected']['title'])
        self.assertEqual(self.lib.list_chapters(self.project), [])
        self.assertEqual(self.lib.list_projects()[0]['active_revision'], 0)

    def test_bad_anchor_cross_project_bad_retry_and_stale_selection(self):
        bad = candidate(self.basis['inputs']); bad['evidence'][0]['quote'] = '不存在的背叛'
        with self.assertRaises(ValueError): self.save(candidate=bad)
        value, request = self.save()
        with self.assertRaises(RevisionConflict): self.service.save(self.project, {**request, 'candidate': {**value['candidate'], 'content': '别的文案'}})
        other = self.lib.create_project('另一本')
        with self.assertRaises(LibraryError): self.service.read(other, value['id'])
        self.select(value['id'])
        with self.assertRaises(RevisionConflict): self.select(value['id'])
        with self.assertRaises(LibraryError): self.select(value['id'], expected_revision=1, confirmed=False)

    def test_quantity_candidates_remain_reviewable_but_cannot_be_selected(self):
        value, _ = self.save(candidate={**candidate(self.basis['inputs']), 'content': '离家三年后，母亲仍在等她'})
        self.assertTrue(self.service.read(self.project, value['id'])['quantity_findings'])
        with self.assertRaises(LibraryError): self.select(value['id'])

    def test_missing_material_and_invalid_source_not_silently_filled(self):
        with self.assertRaises(LibraryError): self.service.basis(self.project, {**self.task, 'story_brief': ''})
        chapter = self.lib.create_chapter(self.project, '未接受稿')
        with self.assertRaises(LibraryError): self.service.basis(self.project, {**self.task, 'chapter_ids': [chapter]})
        with self.assertRaises(ValueError): CopyTask.model_validate({**self.task, 'chapter_ids': [chapter, chapter]})

    def test_output_count_length_person_and_citations_are_bound(self):
        inputs = engineering_input(); inputs.pop('author_constraints')
        good = {'candidates': [candidate(inputs)], 'missing_information': []}
        checked = validate_output('title-generate', canonical(good), copy_input=inputs)
        self.assertEqual(checked.record['validation'], 'structure_and_anchors_only')
        for change in ({'content': '字' * 41}, {'narrative_person': 'first'}, {'evidence': []}):
            bad = {**good, 'candidates': [{**good['candidates'][0], **change}]}
            with self.assertRaises(OutputError): validate_output('title-generate', canonical(bad), copy_input=inputs)
        with self.assertRaises(OutputError): validate_output('title-generate', canonical({'candidates': [], 'missing_information': []}), copy_input=inputs)

    def test_real_execution_pipeline_freezes_output_and_does_not_auto_select(self):
        versions = self.rt.register(self.reg)
        key = next(v['key'] for v in versions if v['skill_id'] == 'title-generate')
        profile = self.rt.authorize(self.reg, project_id=self.project, task_types=['title_generate'], models=['fixture-model'],
            skill_keys=[key], max_calls=2, max_input_tokens=200000, confirmed=True)
        scope = self.service.prepare(self.project, task=self.task, model='fixture-model', budget=BUDGET)
        raw = canonical({'candidates': [candidate(scope.record['inputs'])], 'missing_information': []})
        sent = []
        def send(request):
            sent.append(request)
            return httpx.Response(200, headers={'content-type': 'text/event-stream'}, stream=StreamFixture(raw))
        execution = self.service.execution(scope, self.rt, SubscriptionPolicyFixture(), SubscriptionTextAdapter(transport=httpx.MockTransport(send)), profile_id=profile, request_key=uid())
        async def consume(): return [event async for event in execution.stream()]
        events = asyncio.run(consume())
        self.assertTrue(events[-1]['experiment_eligible'], events[-1])
        self.assertEqual(len(sent), 1)
        saved_scope, output = self.service.result(self.project, execution.call['id'])
        self.assertEqual(saved_scope, scope.record)
        self.assertEqual(output['output']['candidates'][0]['content'], candidate(scope.record['inputs'])['content'])
        self.assertIsNone(self.service.list(self.project)['selected']['title'])
        value, _ = self.save(call_id=execution.call['id'])
        self.assertEqual(value['origin'], 'model')
        self.select(value['id'])

    def test_selected_copy_shows_stale_on_plan_change_without_overwrite(self):
        from tests.test_scene_runner import select_plan
        value, _ = self.save(); self.select(value['id'])
        branch = self.lib.list_projects()[0]['branch_id']
        select_plan(self.lib, self.project, branch)
        state = self.service.list(self.project)
        self.assertFalse(state['selected']['title']['basis_current'])
        self.assertEqual(state['selected']['title']['candidate']['content'], value['candidate']['content'])
        with self.assertRaises(RevisionConflict): self.select(value['id'], expected_revision=1)

    def test_pinned_rules_survive_new_version_and_copy_roundtrip_backup(self):
        from engine.writing_rules import WritingRules
        from engine.workspace_backup import create_workspace_backup, restore_workspace_backup
        rules = WritingRules(self.lib, self.rt)
        rule = rules.save(self.project, {'request_id': uid(), 'expected_revision': 0, 'profile': {'genre': '关系日常'}})
        self.task['rules_version_id'] = rule['id']; self.basis = self.service.basis(self.project, self.task)
        value, _ = self.save(); self.select(value['id'])
        rules.save(self.project, {'request_id': uid(), 'expected_revision': 1, 'profile': {'genre': '悬疑'}})
        self.assertTrue(self.service.read(self.project, value['id'])['basis_current'])
        create_workspace_backup(self.root, self.root.parent / (self.root.name + '-backup'))
        # Cleanup only the explicitly created synthetic paths.
        import shutil
        backup = self.root.parent / (self.root.name + '-backup')
        restored = self.root.parent / (self.root.name + '-restored')
        self.addCleanup(lambda: shutil.rmtree(backup))
        self.addCleanup(lambda: shutil.rmtree(restored) if restored.exists() else None)
        restore_workspace_backup(backup, restored)
        service = BookCopy(Library(restored / 'formal-library'), self.reg, SkillRuntime(restored / 'formal-runtime'))
        self.assertEqual(service.read(self.project, value['id']), self.service.read(self.project, value['id']))


class BookCopyApiTests(unittest.TestCase):
    def test_manual_copy_routes_and_model_prepare(self):
        from tests.test_workspace_api import WorkspaceTests
        fixture = WorkspaceTests(); fixture.setUp(); self.addCleanup(fixture.doCleanups)
        _, project = fixture.initialize()
        base = f"/workspace/studio/projects/{project['id']}"
        task = CopyTask(kind='synopsis', story_brief='女儿想离开家乡，母亲希望她留下，两人仍愿意一起旅行。', emotion='牵挂', style='relationship').model_dump()
        client = fixture.client
        result = client.post(base + '/book-copy/basis', json=task)
        self.assertEqual(result.status_code, 200, result.text)
        basis = result.json()
        request = {'request_id': uid(), 'task': task, 'basis_hash': basis['basis_hash'], 'candidate': candidate(basis['inputs'])}
        saved = client.post(base + '/book-copy', json=request)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(client.get(base + '/book-copy').json()['total'], 1)
        self.assertEqual(client.get(base + '/book-copy/' + request['request_id']).status_code, 200)
        selected = client.post(base + '/book-copy/selection/synopsis', json={'request_id': uid(), 'expected_revision': 0, 'version_id': request['request_id'], 'review_note': '核对过故事', 'confirmed': True})
        self.assertEqual(selected.status_code, 200, selected.text)
        prepared = client.post(base + '/runs/prepare', json={'stage': 'book_copy', 'copy_task': task, 'model': 'fixture-model', 'budget': BUDGET})
        self.assertEqual(prepared.status_code, 200, prepared.text)
        self.assertFalse(prepared.json()['dispatched'])
        self.assertEqual(prepared.json()['scope']['task_type'], 'synopsis_generate')
        self.assertEqual(client.get(base + '/book-copy', headers={'Authorization': ''}).status_code, 401)
        self.assertEqual(client.post(base + '/book-copy/basis', json={**task, 'read_path': 'C:/private'}).status_code, 422)
