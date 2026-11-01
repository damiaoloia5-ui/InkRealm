import tempfile
import unittest
import uuid
from pathlib import Path

from engine.library import Library, LibraryError, RevisionConflict
from engine.skill_runtime import SkillRuntime
from engine.writing_rules import WritingRules, opening_window, rule_constraints


class WritingRuleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.lib = Library(self.root / 'library')
        self.rt = SkillRuntime(self.root / 'runtime')
        self.project = self.lib.create_project('规则测试')
        self.service = WritingRules(self.lib, self.rt)

    def save(self, **changes):
        profile = {'genre': '都市高武', 'narrative_person': 'third', 'urban_opening': True, 'rules': [], **changes}
        request = {'request_id': uuid.uuid4().hex, 'expected_revision': self.service.state(self.project)['revision'], 'profile': profile}
        return self.service.save(self.project, request), request

    def test_no_profile_preserves_legacy_and_version_survives_reopen(self):
        self.assertIsNone(self.service.resolve(self.project, {'stage': 'draft'}))
        value, request = self.save()
        self.assertEqual(value, self.service.save(self.project, request))
        reopened = WritingRules(Library(self.root / 'library'), SkillRuntime(self.root / 'runtime'))
        self.assertEqual(reopened.read(self.project, value['id']), value)
        self.assertEqual(self.lib.list_projects()[0]['active_revision'], 0)

    def test_opening_is_genre_and_chapter_scoped(self):
        self.save()
        for stage, chapter, expected in [('draft', 1, True), ('review', 2, False), ('title', 1, False), ('planning', None, False)]:
            result = self.service.resolve(self.project, {'stage': stage, 'chapter_position': chapter})
            self.assertEqual(any(r['key'] == 'urban_opening' for r in result['included']), expected)
        with self.assertRaises(ValueError):
            self.save(genre='关系日常')
        self.save(genre='关系日常', urban_opening=False)
        self.assertFalse(any(r['key'] == 'urban_opening' for r in self.service.resolve(self.project, {'stage': 'draft', 'chapter_position': 1})['included']))

    def test_pinned_version_not_changed_by_later_edits(self):
        old, _ = self.save()
        before = self.service.resolve(self.project, {'version_id': old['id'], 'stage': 'draft', 'chapter_position': 1})
        self.save(genre='悬疑', urban_opening=False)
        after = self.service.resolve(self.project, {'version_id': old['id'], 'stage': 'draft', 'chapter_position': 1})
        self.assertEqual(before, after)
        self.assertNotEqual(self.service.resolve(self.project, {'stage': 'draft'})['version_id'], old['id'])

    def test_stale_save_and_changed_retry_cannot_overwrite(self):
        _, request = self.save()
        with self.assertRaises(RevisionConflict):
            self.service.save(self.project, {**request, 'profile': {**request['profile'], 'genre': '悬疑', 'urban_opening': False}})
        with self.assertRaises(RevisionConflict):
            self.service.save(self.project, {**request, 'request_id': uuid.uuid4().hex})
        self.assertEqual(self.service.state(self.project)['revision'], 1)

    def test_cross_project_version_and_identifier_rejected(self):
        value, request = self.save()
        other = self.lib.create_project('另一作品')
        for task in (lambda: self.service.read(other, value['id']), lambda: self.service.save(other, request),
                     lambda: self.service.resolve(other, {'stage': 'draft', 'version_id': value['id']})):
            with self.assertRaises(LibraryError):
                task()

    def test_conflicting_custom_rules_are_visible_and_block_dispatch_constraints(self):
        rule = {'key': 'quiet', 'instruction': '保留安静旅行', 'mode': 'require', 'stages': ['draft'], 'exception': '无', 'source': '作者'}
        self.save(rules=[rule, {**rule, 'key': 'no_quiet', 'mode': 'avoid'}])
        result = self.service.resolve(self.project, {'stage': 'draft'})
        self.assertEqual(len(result['conflicts']), 1)
        with self.assertRaises(LibraryError):
            rule_constraints(result)
        result = self.service.resolve(self.project, {'stage': 'synopsis'})
        self.assertFalse(result['conflicts'])
        self.assertEqual(len(result['excluded']), 2)

    def test_counter_unicode_whitespace_punctuation_and_no_word_ban(self):
        window = opening_window(' \n' + '你。' * 249 + '🙂x' + '尾声')
        self.assertEqual(window, {'algorithm': 'visible_codepoints_v1', 'start': 0, 'end': 502, 'count': 500})
        self.assertEqual(opening_window('雨 停了。')['count'], 4)
        self.save(genre='日常', urban_opening=False)
        result = self.service.resolve(self.project, {'stage': 'review'})
        self.assertTrue(any('不设全局禁令' in r['instruction'] for r in result['included']))
        self.assertTrue(any('有意回环' in r['exception'] for r in result['included']))

    def test_duplicate_rules_and_empty_stages_rejected(self):
        rule = {'key': 'quiet', 'instruction': '安静旅行', 'stages': ['draft']}
        for rules in ([rule, rule], [{**rule, 'stages': []}], [{**rule, 'instruction': ' '}], [{**rule, 'stages': ['draft', 'draft']}]):
            with self.assertRaises(ValueError):
                self.save(rules=rules)

    def test_complete_workspace_backup_keeps_all_rule_versions(self):
        from engine.workspace_backup import create_workspace_backup, restore_workspace_backup
        source = self.root / 'backup-source'
        lib = Library(source / 'formal-library')
        rt = SkillRuntime(source / 'formal-runtime')
        project = lib.create_project('规则备份')
        rules = WritingRules(lib, rt)
        for revision, genre in enumerate(('都市高武', '悬疑')):
            rules.save(project, {'request_id': uuid.uuid4().hex, 'expected_revision': revision,
                                 'profile': {'genre': genre, 'urban_opening': genre == '都市高武'}})
        expected = rules.state(project)
        create_workspace_backup(source, self.root / 'backup')
        restore_workspace_backup(self.root / 'backup', self.root / 'restored')
        restored = WritingRules(Library(self.root / 'restored/formal-library'), SkillRuntime(self.root / 'restored/formal-runtime'))
        self.assertEqual(restored.state(project), expected)


class WritingRuleApiTests(unittest.TestCase):
    def test_routes_scope_auth_conflict_and_restore(self):
        from tests.test_workspace_api import WorkspaceTests
        fixture = WorkspaceTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        _, project = fixture.initialize()
        base = f"/workspace/studio/projects/{project['id']}/writing-rules"
        client = fixture.client
        self.assertEqual(client.get(base).json()['revision'], 0)
        request = {'request_id': uuid.uuid4().hex, 'expected_revision': 0, 'profile': {'genre': '关系日常'}}
        response = client.put(base, json=request)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(client.put(base, json=request).json(), response.json())
        self.assertEqual(client.get(base + '/versions/' + request['request_id']).json(), response.json())
        self.assertEqual(client.get(base, headers={'Authorization': ''}).status_code, 401)
        self.assertEqual(client.put(base, json={**request, 'request_id': uuid.uuid4().hex}).status_code, 409)
        resolved = client.post(base + '/resolve', json={'stage': 'review', 'chapter_position': 1})
        self.assertEqual(resolved.status_code, 200, resolved.text)
        self.assertFalse(any(r['key'] == 'urban_opening' for r in resolved.json()['snapshot']['included']))
