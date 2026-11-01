import base64
import copy
import io
import json
from pathlib import Path
import tempfile
import unittest
import uuid
import zipfile

from engine.library import Library, LibraryError, RevisionConflict
from engine.research_intake import ResearchIntake, restored
from engine.skill_runtime import SkillRuntime
from integrations.research_files import snapshot, MAX_FILE
from integrations.novel_source import text_hash


def uid(): return uuid.uuid4().hex


def zipped(files):
    target = io.BytesIO()
    with zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items(): z.writestr(name, data)
    return target.getvalue()


def epub():
    return {
        'mimetype': 'application/epub+zip',
        'META-INF/container.xml': '<container><rootfiles><rootfile full-path="OEBPS/content.opf"/></rootfiles></container>',
        'OEBPS/content.opf': '<package><manifest><item id="b" href="b.xhtml" media-type="application/xhtml+xml"/><item id="a" href="a.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="a"/><itemref idref="b"/></spine></package>',
        'OEBPS/a.xhtml': '<html><head><title>不是正文</title></head><body><h1>甲章</h1><p>她说 &amp; 他答🙂。</p><script>禁止进入正文</script></body></html>',
        'OEBPS/b.xhtml': '<html><body><p>第二段。</p></body></html>',
    }


def manifest():
    return {'protocol': 'inkrealm-source-v1', 'platform_id': 'fixture', 'book_id': 'book-a', 'title': '合成样本',
        'author': '测试', 'source_url': 'local:fixture', 'snapshot_id': 'upstream-a', 'exported_at': '2026-11-01T00:00:00+00:00',
        'publication_status': 'ongoing', 'published_chapter_count': 3, 'catalog_complete': False,
        'analysis_allowed': True, 'remote_processing_allowed': False, 'missing': [{'ordinal': 2, 'reason': '尚未保存'}],
        'chapters': [{'chapter_id': 'a', 'ordinal': 1, 'title': '甲', 'file': 'text/a.txt', 'sha256': text_hash('甲说🙂。')},
                     {'chapter_id': 'c', 'ordinal': 3, 'title': '丙', 'file': 'text/c.txt', 'sha256': text_hash('丙沉默。')}]}


class ResearchFilesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name); self.lib = Library(self.root / 'formal-library')
        self.project = self.lib.create_project('导入测试'); self.runtime = SkillRuntime(self.root / 'formal-runtime')
        self.service = ResearchIntake(self.lib, self.runtime)

    def request(self, data='第一章 回信\r\n  她留下信🙂。\r\n第二章 离开\n他没有回头。'.encode(), **kw):
        return {'request_id': uid(), 'filename': 'story.txt', 'content_base64': base64.b64encode(data).decode(),
                'title': '原创测试', 'analysis_allowed': True, 'confirmed': True, **kw}

    def pack(self, value=None):
        return zipped({'manifest.json': json.dumps(value or manifest(), ensure_ascii=False), 'text/a.txt': '甲说🙂。', 'text/c.txt': '丙沉默。'})

    def test_txt_preview_exact_mapping_preserved_original_and_restart(self):
        req = self.request(); before = self.lib.list_projects()
        preview = self.service.preview_file(self.project, req)
        self.assertEqual(preview['manifest']['published_chapter_count'], None)
        self.assertEqual(len(preview['manifest']['chapters']), 2)
        self.assertEqual(self.service.list(self.project)['total'], 0)
        req['expected_snapshot'] = preview['manifest']['snapshot_id']
        key = self.service.import_file(self.project, req)['id']
        reopened = ResearchIntake(self.lib, SkillRuntime(self.root / 'formal-runtime'))
        saved = reopened.export(self.project, key); _, texts = restored(saved)
        original = base64.b64decode(saved['raw']['original']['base64']).decode()
        for mapping in saved['raw']['conversion']['mapping']:
            self.assertEqual(original[mapping['start']:mapping['end']], texts[mapping['chapter_id']].text)
        self.assertEqual(before, self.lib.list_projects())
        self.assertEqual(saved['coverage'], 'partial')
        self.assertIsNone(reopened.read(self.project, key)['missing_chapters'])

    def test_idempotence_changes_scope_and_wrong_project(self):
        req = self.request(); first = self.service.import_file(self.project, req)
        self.assertEqual(self.service.import_file(self.project, req), first)
        other = self.lib.create_project('另一作品')
        with self.assertRaises(RevisionConflict): self.service.import_file(other, req)
        with self.assertRaises(RevisionConflict): self.service.import_file(self.project, req | {'title': '改名'})
        repeated = self.service.import_file(self.project, req | {'request_id': uid()})
        self.assertEqual(first['id'], repeated['id']); self.assertTrue(repeated['reused'])
        wrong = self.request(expected_snapshot='0' * 64)
        with self.assertRaises(RevisionConflict): self.service.import_file(self.project, wrong)

    def test_explicit_encoding_and_empty_chapters_not_counted_as_available(self):
        data = '序言\n第一章 暂缺\n第二章 已存\n  有正文。'.encode('gb18030')
        with self.assertRaises(ValueError): snapshot(data, 'a.txt', title='a')
        result = snapshot(data, 'a.txt', title='a', encoding='gb18030', analysis_allowed=True)
        self.assertEqual(len(result['manifest']['chapters']), 2)
        self.assertEqual(result['provenance']['missing'][0]['ordinal'], 2)
        self.assertEqual(result['manifest']['chapters'][1]['ordinal'], 3)
        with self.assertRaises(ValueError): snapshot(b'\x00abc', 'a.txt', title='a')

    def test_epub_spine_order_suppressed_script_and_html_anchor(self):
        result = snapshot(zipped(epub()), 'book.epub', title='样本', analysis_allowed=True)
        m, texts = restored(result)
        self.assertEqual(m.chapters[0].title, '甲章')
        first = texts[m.chapters[0].chapter_id].text
        self.assertIn('她说 & 他答🙂。', first); self.assertNotIn('禁止', first); self.assertNotIn('不是正文', first)
        self.assertEqual(result['raw']['conversion']['mapping'][0]['file'], 'OEBPS/a.xhtml')
        self.assertFalse(m.catalog_complete)

    def test_zip_traversal_external_paths_entities_missing_spine_and_encryption(self):
        variations = []
        for path in ('../escape.txt', '/absolute', 'C:/absolute'):
            variations.append(epub() | {path: 'bad'})
        variations += [epub() | {'META-INF/encryption.xml': '<encrypted/>'},
            epub() | {'META-INF/container.xml': '<!DOCTYPE x [<!ENTITY a "b">]><container/>'},
            epub() | {'OEBPS/content.opf': epub()['OEBPS/content.opf'].replace('a.xhtml', 'https://invalid/a')}]
        missing = epub(); del missing['OEBPS/a.xhtml']; variations.append(missing)
        for files in variations:
            with self.subTest(files=list(files)):
                with self.assertRaises(ValueError): snapshot(zipped(files), 'a.epub', title='a')
        # zipfile's Windows writer normalizes separators; construct the exact unsafe
        # central/local header bytes so the reader must validate orig_filename.
        unsafe = zipped(epub() | {'a/b': 'bad'}).replace(b'a/b', b'a\\b')
        with self.assertRaises(ValueError): snapshot(unsafe, 'a.epub', title='a')
        with self.assertRaises(ValueError): snapshot(b'x' * (MAX_FILE + 1), 'a.txt', title='a')

    def test_exchange_sparse_identity_hash_permissions_and_scope(self):
        req = self.request(self.pack(), filename='handoff.zip', remote_processing_allowed=True)
        key = self.service.import_file(self.project, req)['id']; saved = self.service.export(self.project, key)
        m, _ = restored(saved)
        self.assertEqual([c.ordinal for c in m.chapters], [1, 3]); self.assertFalse(m.remote_processing_allowed)
        self.assertEqual(m.book_id, 'book-a'); self.assertEqual(saved['provenance']['missing_from_saved_count'], 1)
        self.assertEqual(saved['provenance']['upstream_snapshot_id'], 'upstream-a')
        with self.assertRaises(LibraryError): self.service.require_analysis(self.project, key, remote=True)

    def test_exchange_bad_hash_order_wrong_protocol_and_false_complete(self):
        variants = []
        bad = manifest(); bad['chapters'][0]['sha256'] = '0' * 64; variants.append(bad)
        bad = manifest(); bad['chapters'].reverse(); variants.append(bad)
        variants += [manifest() | {'protocol': 'future-v4'}, manifest() | {'catalog_complete': True}, manifest() | {'analysis_allowed': 'yes'}]
        for value in variants:
            with self.assertRaises(ValueError): snapshot(self.pack(value), 'a.zip', title='a', analysis_allowed=True)
        self.assertEqual(self.service.list(self.project)['total'], 0)

    def test_inline_manifest_complete_and_original_tampering(self):
        value = manifest(); value.update(catalog_complete=True, published_chapter_count=2, missing=[])
        for ordinal, c in enumerate(value['chapters'], 1):
            c['ordinal'] = ordinal; c['text'] = '甲说🙂。' if ordinal == 1 else '丙沉默。'; c.pop('file')
        result = snapshot(json.dumps(value, ensure_ascii=False).encode(), 'a.json', title='a', analysis_allowed=True)
        self.assertEqual(result['coverage'], 'published_to_snapshot')
        bad = copy.deepcopy(result); bad['raw']['original']['base64'] = 'tampered'
        with self.assertRaises(LibraryError): restored(bad)

    def test_workspace_backup_preserves_imported_original_and_mapping(self):
        from engine.workspace_backup import create_workspace_backup, restore_workspace_backup
        target = tempfile.TemporaryDirectory(); self.addCleanup(target.cleanup)
        backup = Path(target.name) / 'backup'; destination = Path(target.name) / 'restored'
        key = self.service.import_file(self.project, self.request())['id']
        create_workspace_backup(self.root, backup)
        restore_workspace_backup(backup, destination)
        new = ResearchIntake(Library(destination / 'formal-library'), SkillRuntime(destination / 'formal-runtime'))
        self.assertEqual(new.export(self.project, key), self.service.export(self.project, key))

    def test_http_file_routes_use_same_snapshot_store(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from engine.studio_api import studio_router
        app = FastAPI(); app.include_router(studio_router(self.root, lambda: self.lib, None))
        base = f'/studio/projects/{self.project}/research'
        with TestClient(app) as client:
            req = self.request(); response = client.post(base + '/files/preview', json=req)
            self.assertEqual(response.status_code, 200, response.text)
            req['expected_snapshot'] = response.json()['manifest']['snapshot_id']
            saved = client.post(base + '/files', json=req)
            self.assertEqual(saved.status_code, 200, saved.text)
            self.assertEqual(client.get(base + '/snapshots').json()['total'], 1)


if __name__ == '__main__': unittest.main()
