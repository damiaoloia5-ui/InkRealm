import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from engine.library import LibraryError
from engine.local_corpus import LocalCorpus, chapter_stats, tokens
from engine.secure_storage import DataProtector, register, unregister
from engine.skill_registry import canonical, digest
from tests import test_research_intake as fixtures


class LocalCorpusTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ResearchIntakeTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.f = self.fixture
        self.service = LocalCorpus(self.f.lib, self.f.runtime)

    def capture_text(self, text, **options):
        with self.f.f.database() as db:
            db.execute('UPDATE chapters SET paragraphs=? WHERE chapter_id=?', (json.dumps([text]), 'a'))
        return self.f.capture(**options)

    def search(self, query, **options):
        return self.service.search(self.f.p, {'query': query, **options})

    def test_local_only_reuses_after_restart_without_model_records(self):
        key = self.capture_text('她拿起灵石，转身走向山门。\n\n山门仍紧闭。')
        result = self.service.build(self.f.p, key)
        self.assertFalse(result['reused'])
        self.assertEqual(result['model_calls'], 0)
        self.service = LocalCorpus(self.f.lib, self.f.runtime)
        self.assertTrue(self.service.build(self.f.p, key)['reused'])
        self.assertEqual(self.service.status(self.f.p)['indexed_snapshots'], 1)
        result = self.search('灵石 山门')
        self.assertEqual(len(result['items']), 1)
        self.assertFalse(result['items'][0]['remote_processing_allowed'])
        self.assertIn('灵石', result['items'][0]['text'])
        with self.f.runtime._transaction() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM skill_calls').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM experiments').fetchone()[0], 0)
        with self.assertRaises(LibraryError):
            self.f.service.require_analysis(self.f.p, key, remote=True)

    def test_bounds_exact_unicode_evidence_and_overlap_dedup(self):
        text = ('🙂灵石落在门边。她走了过去。' * 350)
        key = self.capture_text(text)
        self.service.build(self.f.p, key)
        result = self.search('灵石', limit=8, max_characters=2000)
        self.assertLessEqual(result['returned_characters'], 2000)
        self.assertTrue(result['limited'])
        for item in result['items']:
            self.assertEqual(item['text'], text[item['start']:item['end']])
        ordered = sorted(result['items'], key=lambda item: item['start'])
        for a, b in zip(ordered, ordered[1:]):
            self.assertGreaterEqual(b['start'], a['end'])

    def test_project_archive_withdrawal_and_holdout_guards(self):
        archived = self.capture_text('灵石落在门边。', analysis_allowed=False)
        with self.assertRaises(LibraryError):
            self.service.build(self.f.p, archived)
        key = self.f.capture()
        self.service.build(self.f.p, key)
        self.assertEqual(self.service.search(self.f.other, {'query': '灵石'})['items'], [])
        with self.assertRaises(LibraryError):
            self.service.build(self.f.other, key)
        with self.assertRaises(LibraryError):
            self.f.service.require_analysis(self.f.p, key, purpose='longform_evaluation')
        self.f.service.withdraw(self.f.p, key, {'request_id': fixtures.uid(), 'reason': '停止研究', 'confirmed': True})
        self.assertEqual(self.search('灵石')['items'], [])
        with self.assertRaises(LibraryError):
            self.service.build(self.f.p, key)

    def test_holdout_cannot_be_organized_or_used_after_indexing(self):
        key = self.capture_text('灵石落在门边。')
        manifest, _ = self.f.service.require_analysis(self.f.p, key)
        identity = digest(canonical([manifest.source_id, manifest.platform_id, manifest.book_id]))
        with self.f.runtime._transaction() as db:
            self.f.runtime._event(db, 'longform_source_reserved', identity, {'chapter_hashes': []})
        with self.assertRaises(LibraryError):
            self.service.build(self.f.p, key)
        self.assertEqual(self.service.status(self.f.p)['indexed_snapshots'], 0)

    def test_new_snapshot_invalidates_old_index_until_organized(self):
        key = self.capture_text('灵石落在旧门边。')
        self.service.build(self.f.p, key)
        new = self.capture_text('灵石落在新山门。')
        self.assertEqual(self.search('灵石')['items'], [])
        with self.assertRaises(LibraryError):
            self.service.build(self.f.p, key)
        self.service.build(self.f.p, new)
        result = self.search('灵石')
        self.assertEqual(len(result['items']), 1)
        self.assertEqual(result['items'][0]['snapshot_id'], new)

    def test_failure_rolls_back_index_and_research_reservation(self):
        key = self.capture_text('灵石落在门边。')
        with patch('engine.local_corpus.chapter_stats', side_effect=OSError('disk/test failure')):
            with self.assertRaises(OSError):
                self.service.build(self.f.p, key)
        self.assertEqual(self.service.status(self.f.p)['indexed_snapshots'], 0)
        with self.f.runtime._transaction() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM lifecycle_events WHERE kind='research_source_reserved'").fetchone()[0], 0)
        self.assertFalse(self.service.build(self.f.p, key)['reused'])

    def test_damaged_passage_does_not_become_evidence(self):
        key = self.capture_text('灵石落在门边。')
        self.service.build(self.f.p, key)
        with self.service._db(write=True) as db:
            db.execute("UPDATE passages SET text='伪造的灵石证据'")
        with self.assertRaises(LibraryError):
            self.search('灵石')
        self.assertFalse(self.service.build(self.f.p, key)['reused'])
        self.assertEqual(self.search('灵石')['items'][0]['text'], '灵石落在门边。')

    def test_query_operators_not_executed_and_statistics_are_literal(self):
        self.assertEqual(tokens('灵石 DeepSeek 2026'), ['灵石', 'deepseek', '2026'])
        with self.assertRaises(LibraryError):
            self.search('石')
        with self.assertRaises(LibraryError):
            self.search('" * : ()')
        self.assertEqual(self.search('" OR delete')['items'], [])
        paragraph = '这是用于检查完全相同长段落的本地合成文字。'
        self.assertEqual(chapter_stats(paragraph + '\n\n' + paragraph)['repeated_paragraphs'], 1)

    def test_rebuildable_cache_is_encrypted_in_portable_vault(self):
        # Use a generated in-memory test key, never migrate existing plaintext DBs.
        from engine.skill_runtime import SkillRuntime
        root = self.f.root / 'encrypted-runtime'
        register(root, DataProtector(b'x' * 32))
        self.addCleanup(unregister, root)
        runtime = SkillRuntime(root)
        from engine.research_intake import ResearchIntake
        intake = ResearchIntake(self.f.lib, runtime)
        key = intake.capture(self.f.p, self.f.request())['id']
        service = LocalCorpus(self.f.lib, runtime)
        service.build(self.f.p, key)
        raw = service.path.read_bytes()
        self.assertFalse(raw.startswith(b'SQLite format 3'))
        self.assertNotIn('原始空格'.encode(), raw)
        self.assertEqual(len(service.search(self.f.p, {'query': '原始空格'})['items']), 1)
        self.assertTrue(LocalCorpus(self.f.lib, runtime).build(self.f.p, key)['reused'])

    def test_backup_restores_sources_and_rebuilds_derived_index(self):
        from engine.library import Library
        from engine.skill_runtime import SkillRuntime
        from engine.workspace_backup import create_workspace_backup, restore_workspace_backup
        key = self.capture_text('灵石落在门边。')
        self.service.build(self.f.p, key)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        target = Path(temporary.name)
        create_workspace_backup(self.f.root, target / 'backup')
        restore_workspace_backup(target / 'backup', target / 'restored')
        restored = target / 'restored'
        self.assertFalse((restored / 'formal-runtime/local-corpus.sqlite3').exists())
        service = LocalCorpus(Library(restored / 'formal-library'), SkillRuntime(restored / 'formal-runtime'))
        self.assertEqual(service.status(self.f.p)['indexed_snapshots'], 0)
        self.assertFalse(service.build(self.f.p, key)['reused'])
        self.assertEqual(service.search(self.f.p, {'query': '灵石'})['items'][0]['text'], '灵石落在门边。')

    def test_http_local_path_needs_no_connection_and_validates_bounds(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from engine.studio_api import studio_router
        app = FastAPI()
        app.include_router(studio_router(self.f.root, lambda: self.f.lib, None))
        base = f'/studio/projects/{self.f.p}/research'
        with TestClient(app) as client:
            key = client.post(base + '/opennovel/capture', json=self.f.request()).json()['id']
            result = client.post(base + f'/snapshots/{key}/organize')
            self.assertEqual(result.status_code, 200)
            self.assertEqual(client.get(base + '/local').json()['indexed_snapshots'], 1)
            result = client.post(base + '/local/search', json={'query': '原始空格'})
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json()['model_calls'], 0)
            self.assertEqual(len(result.json()['items']), 1)
            self.assertEqual(client.post(base + '/local/search', json={'query': '原始', 'limit': 100}).status_code, 422)
