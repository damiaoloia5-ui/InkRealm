from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import codecs
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid

from engine.library import Library, LibraryError, RevisionConflict, IntegrityError, SchemaError, SCHEMA_VERSION, DDL, ACCEPTANCE_DDL, DRAFT_DDL
from engine.preference_schema import PREFERENCE_DDL
from engine.documents import DocumentStore
from engine.text_import import decode_source, original_byte_span
from engine.refinement_contract import RefinementTask
from engine.library_backup import create_backup, verify_backup, restore_backup


class DocumentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.lib = Library(self.root / '资料 library')
        self.store = DocumentStore(self.lib)
        self.p = self.lib.create_project('文章项目')
        self.raw = codecs.BOM_UTF8 + '标题😀\r\n一些情况下可能有效。\r原意保留。'.encode()
        self.article = self.ingest()

    def ingest(self, **changes):
        args = dict(document_id=uuid.uuid4().hex, title='作者文章', data=self.raw, filename='原件.md')
        args.update(changes)
        return self.store.import_article(self.p, **args)

    def request(self, **changes):
        source = self.store.source(self.p, self.article['id'], self.article['version_id'])
        text = source['text']
        request = dict(schema_version='0.1.0', job_id=uuid.uuid4().hex, document_id=self.article['id'],
                       source_version=self.article['version_id'], source_revision=0, source_hash=source['source_hash'],
                       text_type='essay', scope=[dict(start=0, end=len(text), exact_quote=text)],
                       mode='preserve_style', goals=['保留原意与声音'], protected_spans=[], length_policy=None,
                       connection_id=None, skill_versions=[], budget=None,
                       external_search='not_authorized', external_detection='not_authorized')
        request.update(changes)
        return request

    def test_independent_article_no_fake_chapter_or_canon_change(self):
        self.assertEqual(self.lib.list_chapters(self.p), [])
        self.assertEqual(self.lib.list_projects()[0]['active_revision'], 0)
        self.assertEqual(self.article['document_kind'], 'article')
        self.assertEqual(self.store.read_article(self.p, self.article['id'], original=True), self.raw)
        self.assertEqual(self.store.read_article(self.p, self.article['id']).decode(), '标题😀\n一些情况下可能有效。\n原意保留。')
        self.assertTrue(self.lib.audit()['healthy'])
        self.assertEqual(self.lib.audit()['unreferenced'], [])
        self.assertEqual(DocumentStore(Library(self.lib.directory)).article(self.p, self.article['id']), self.article)

    def test_encoding_bom_newlines_and_every_unicode_boundary(self):
        source = 'A😀中\r\nB\rC\n'
        expected = 'A😀中\nB\nC\n'
        cases = [('utf-8', source.encode()), ('utf-8-sig', codecs.BOM_UTF8 + source.encode()),
                 ('utf-16', source.encode('utf-16')), ('utf-16-be', codecs.BOM_UTF16_BE + source.encode('utf-16-be')),
                 ('utf-16-le', source.encode('utf-16-le')), ('gb18030', source.encode('gb18030'))]
        for encoding, raw in cases:
            with self.subTest(encoding=encoding):
                article = self.ingest(data=raw, encoding=encoding)
                self.assertEqual(self.store.read_article(self.p, article['id'], original=True), raw)
                self.assertEqual(self.store.read_article(self.p, article['id']).decode(), expected)
                for index, char in enumerate(expected):
                    mapped = self.store.map_span(self.p, article['id'], index, index + 1)
                    piece = raw[mapped['byte_start']:mapped['byte_end']].decode(article['metadata']['codec'])
                    self.assertEqual(piece.replace('\r\n', '\n').replace('\r', '\n'), char)
                self.assertEqual(article['metadata']['newline_counts'], {'crlf': 1, 'cr': 1, 'lf': 1})
                left, right = original_byte_span(article['metadata'], 3, 3)
                self.assertEqual(left, right)

    def test_invalid_encoding_binary_and_format_rejected_without_document(self):
        for raw, encoding, filename in [(b'\xff', 'utf-8', 'x.txt'), (b'a', 'utf-16', 'x.txt'),
                                        (b'x\x00y', 'utf-8', 'x.txt'), (b'zip', 'utf-8', 'x.docx'),
                                        (b'x', 'auto', 'x.txt'), (b'x', 'utf-8', '../x.txt'),
                                        (codecs.BOM_UTF16_BE + b'\x00a', 'utf-16-le', 'x.txt')]:
            with self.assertRaises(LibraryError):
                self.ingest(data=raw, encoding=encoding, filename=filename)
        self.assertEqual(len(self.store.list_documents(self.p)), 1)

    def test_empty_source_preserved_but_nonempty_job_scope_required(self):
        article = self.ingest(data=codecs.BOM_UTF8)
        self.assertEqual(self.store.read_article(self.p, article['id']), b'')
        self.assertEqual(self.store.map_span(self.p, article['id'], 0, 0)['byte_start'], 3)
        with self.assertRaises(LibraryError):
            self.store.create_job(self.p, self.request(scope=[]))

    def test_import_idempotency_duplicate_content_and_collision(self):
        self.assertEqual(self.ingest(document_id=self.article['id']), self.article)
        with self.assertRaises(RevisionConflict):
            self.ingest(document_id=self.article['id'], title='不同标题')
        duplicate = self.ingest()
        self.assertNotEqual(duplicate['id'], self.article['id'])
        self.assertEqual(duplicate['text_hash'], self.article['text_hash'])
        self.assertEqual(len(list((self.lib.blobs / self.p).iterdir())), 2)
        self.lib.create_chapter(self.p, '一')
        with self.assertRaises(RevisionConflict):
            self.ingest(document_id=self.lib.list_chapters(self.p)[0]['document_id'])

    def test_concurrent_import_retry_creates_one_document(self):
        identifier, barrier = uuid.uuid4().hex, threading.Barrier(2)
        def worker():
            barrier.wait()
            return self.ingest(document_id=identifier)
        with ThreadPoolExecutor(2) as executor:
            futures = [executor.submit(worker) for _ in range(2)]
            one, two = [future.result() for future in futures]
        self.assertEqual(one, two)
        self.assertEqual(len(self.store.list_documents(self.p)), 2)

    def test_import_transaction_failure_retains_original_and_audits_orphans(self):
        with self.lib.connection() as db:
            db.execute("CREATE TRIGGER fail_import BEFORE INSERT ON document_versions BEGIN SELECT RAISE(ABORT,'injected'); END")
        with self.assertRaises(sqlite3.Error):
            self.ingest(data=b'new original\r\ntext')
        self.assertEqual(len(self.store.list_documents(self.p)), 1)
        self.assertEqual(len(self.lib.audit()['unreferenced']), 2)
        self.assertEqual(self.store.read_article(self.p, self.article['id'], original=True), self.raw)

    def test_file_failure_never_creates_document(self):
        with patch.object(self.lib, 'write_blob', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                self.ingest()
        self.assertEqual(len(self.store.list_documents(self.p)), 1)

    def test_job_modes_preserve_source_and_remain_nonexecutable(self):
        for mode in ('diagnose', 'suggest_only', 'proofread', 'preserve_style', 'structure_plan'):
            job = self.store.create_job(self.p, self.request(mode=mode))
            self.assertEqual(job['status'], 'created')
            self.assertFalse(job['executable'])
            self.assertFalse(job['stale'])
            self.assertEqual(self.store.job(self.p, job['id']), job)
        self.assertEqual(self.store.read_article(self.p, self.article['id'], original=True), self.raw)
        self.assertEqual(self.lib.list_projects()[0]['active_revision'], 0)

    def test_scope_protection_quotes_overlap_and_utf16_mistakes(self):
        text = self.store.read_article(self.p, self.article['id']).decode()
        selected = dict(start=4, end=15, exact_quote=text[4:15])
        protected = dict(start=4, end=9, exact_quote=text[4:9], reason='不得增强结论')
        job = self.store.create_job(self.p, self.request(scope=[selected], protected_spans=[protected]))
        self.assertEqual(job['payload']['scope'], [selected])
        self.assertEqual(job['payload']['protected_spans'], [protected])
        cases = [dict(scope=[dict(start=3, end=5, exact_quote='\n')]),
                 dict(scope=[selected, selected]), dict(scope=[dict(start=4, end=999, exact_quote='x')]),
                 dict(scope=[dict(start=True, end=2, exact_quote='标')]),
                 dict(protected_spans=[{**protected, 'exact_quote': '所有情况下有效'}]),
                 dict(protected_spans=[protected, protected])]
        for changes in cases:
            with self.assertRaises(LibraryError):
                self.store.create_job(self.p, self.request(**changes))

    def test_contract_rejects_unknown_fields_budgets_skills_and_execution_claims(self):
        cases = [dict(status='accepted'), dict(mode='auto_rewrite'), dict(external_search='authorized'),
                 dict(source_revision=True), dict(source_hash='bad'), dict(goals=[' ']),
                 dict(length_policy={'min_characters': 5, 'max_characters': 1}),
                 dict(budget={'max_input_tokens': 1, 'max_output_tokens': 0, 'max_rounds': 1}),
                 dict(skill_versions=[{'id': 'x', 'version': '1', 'sha256': 'a' * 64}] * 2)]
        for changes in cases:
            with self.assertRaises(LibraryError):
                self.store.create_job(self.p, self.request(**changes))
        valid = self.request(connection_id=uuid.uuid4().hex,
                             budget={'max_input_tokens': 3000, 'max_output_tokens': 1000, 'max_rounds': 1},
                             length_policy={'min_characters': 5, 'max_characters': 100})
        self.assertFalse(self.store.create_job(self.p, valid)['executable'])

    def test_job_retries_and_wrong_source_hash_or_version(self):
        request = self.request()
        job = self.store.create_job(self.p, request)
        self.assertEqual(self.store.create_job(self.p, request), job)
        with self.assertRaises(RevisionConflict):
            self.store.create_job(self.p, {**request, 'mode': 'diagnose'})
        for changes in (dict(source_hash='f' * 64), dict(source_revision=1), dict(source_version=uuid.uuid4().hex)):
            with self.assertRaises(LibraryError):
                self.store.create_job(self.p, self.request(**changes))

    def test_cross_project_document_source_job_and_id_reuse_rejected(self):
        other = self.lib.create_project('其他')
        job = self.store.create_job(self.p, self.request())
        for action in (lambda: self.store.article(other, self.article['id']),
                       lambda: self.store.create_job(other, self.request()),
                       lambda: self.store.job(other, job['id']),
                       lambda: self.store.import_article(other, document_id=self.article['id'], title='作者文章',
                                                         data=self.raw, filename='原件.md')):
            with self.assertRaises(LibraryError):
                action()
        self.assertEqual(self.store.list_documents(other), [])

    def test_chapter_adapter_and_stale_job_after_acceptance(self):
        chapter = self.lib.create_chapter(self.p, '真实章节')
        raw = codecs.BOM_UTF8 + '他以为她背叛了他。\r\n'.encode()
        version = self.lib.add_version(self.p, chapter, raw)
        source = self.store.source(self.p, version['document_id'], version['id'])
        self.assertEqual(source['text'], raw.decode())
        request = self.request(document_id=version['document_id'], source_version=version['id'],
                               source_hash=version['content_hash'], text_type='novel',
                               scope=[dict(start=0, end=len(source['text']), exact_quote=source['text'])])
        with self.assertRaises(LibraryError):
            self.store.create_job(self.p, {**request, 'text_type': 'essay'})
        job = self.store.create_job(self.p, request)
        self.lib.accept(self.p, chapter, version['id'], base_revision=0, expected_current_version=None,
                        candidate_hash=version['content_hash'],
                        review={'decision': 'approved', 'reviewer': 'author', 'reviewed_hash': version['content_hash']},
                        request_id=uuid.uuid4().hex, author_confirmed=True)
        self.assertTrue(self.store.job(self.p, job['id'])['stale'])
        self.assertTrue(self.store.create_job(self.p, request)['stale'])
        self.assertFalse(self.store.create_job(self.p, self.request())['stale'])
        self.assertEqual({d['document_kind'] for d in self.store.list_documents(self.p)}, {'article', 'chapter'})

    def test_damaged_original_text_and_mapping_rejected(self):
        original = self.lib.blob_path(self.p, self.article['original_hash'])
        original.write_bytes(b'corrupt')
        with self.assertRaises(IntegrityError):
            self.store.map_span(self.p, self.article['id'], 0, 1)
        with self.assertRaises(IntegrityError):
            self.store.create_job(self.p, self.request())
        self.assertFalse(self.lib.audit()['healthy'])
        original.write_bytes(self.raw)
        self.lib.blob_path(self.p, self.article['text_hash']).write_bytes(b'bad')
        with self.assertRaises(IntegrityError):
            self.store.create_job(self.p, self.request())

    def test_immutable_import_version_job(self):
        self.store.create_job(self.p, self.request())
        for table, field in (('document_imports', 'metadata'), ('document_versions', 'content_hash'), ('refinement_jobs', 'payload')):
            for sql in (f"UPDATE {table} SET {field}='bad'", f'DELETE FROM {table}'):
                with self.assertRaises(sqlite3.Error), self.lib.connection() as db:
                    db.execute(sql)

    def test_backup_restore_covers_raw_text_mapping_and_job(self):
        job = self.store.create_job(self.p, self.request())
        backup, restored = self.root / 'backup', self.root / 'restored'
        create_backup(self.lib.directory, backup)
        manifest = verify_backup(backup)
        self.assertEqual((manifest['schema_version'], manifest['articles'], manifest['refinement_jobs']), (SCHEMA_VERSION, 1, 1))
        restore_backup(backup, restored)
        library = Library(restored)
        store = DocumentStore(library)
        self.assertEqual(store.article(self.p, self.article['id']), self.article)
        self.assertEqual(store.job(self.p, job['id']), job)
        self.assertEqual(store.read_article(self.p, self.article['id'], original=True), self.raw)
        self.assertTrue(library.audit()['healthy'])
        self.lib.blob_path(self.p, self.article['original_hash']).write_bytes(b'bad')
        with self.assertRaises(IntegrityError):
            create_backup(self.lib.directory, self.root / 'bad-backup')

    def test_v4_explicit_migration_backup_and_rollback(self):
        old = self.root / 'v4'
        old.mkdir()
        with closing(sqlite3.connect(old / 'library.sqlite3')) as db:
            for sql in DDL + ACCEPTANCE_DDL + DRAFT_DDL + PREFERENCE_DDL:
                db.execute(sql)
            db.execute('PRAGMA user_version=4')
            db.execute('INSERT INTO projects VALUES (?,?,?,0)', (self.p, 'old', uuid.uuid4().hex))
            db.commit()
        with self.assertRaises(SchemaError):
            Library(old)
        with patch('engine.library.DOCUMENT_DDL', ['CREATE TABLE partial(id)', 'INVALID SQL']):
            with self.assertRaises(sqlite3.Error):
                Library(old, upgrade=True)
        with closing(sqlite3.connect(old / 'library.sqlite3')) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 4)
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='partial'").fetchone())
        package = next((old / 'schema-backups').iterdir())
        self.assertEqual(verify_backup(package)['schema_version'], 4)
        self.assertTrue(restore_backup(package, self.root / 'v4-restored')['requires_migration'])
        self.assertEqual(DocumentStore(Library(old, upgrade=True)).list_documents(self.p), [])

    def test_exported_schema_matches_runtime_model(self):
        schema = json.loads(Path('schemas/refinement-task.schema.json').read_text('utf-8'))
        schema.pop('$schema')
        schema.pop('$id')
        self.assertEqual(schema, RefinementTask.model_json_schema())

    def test_cli_import_mapping_export_and_job_roundtrip(self):
        source, output, normalized = self.root / '原件.txt', self.root / 'export.txt', self.root / 'normalized.txt'
        source.write_bytes(self.raw)
        identifier = uuid.uuid4().hex
        def run(*args, expected=0):
            command = [sys.executable, '-m', 'engine.library_cli', '--directory', str(self.lib.directory), *map(str, args)]
            result = subprocess.run(command, capture_output=True, timeout=15)
            self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
            return json.loads(result.stdout)
        article = run('article-import', self.p, identifier, source, '--title', '真实导入')
        self.assertEqual(run('article-info', self.p, identifier), article)
        self.assertEqual(len(run('documents', self.p)), 2)
        run('article-map', self.p, identifier, 0, 3)
        run('article-export', self.p, identifier, output, '--original')
        run('article-export', self.p, identifier, normalized)
        run('article-export', self.p, identifier, output, '--original', expected=1)
        self.assertEqual(output.read_bytes(), self.raw)
        self.assertEqual(source.read_bytes(), self.raw)
        self.assertEqual(normalized.read_bytes(), self.store.read_article(self.p, identifier))
        run('document-source', self.p, identifier, article['version_id'])
        request = self.request(document_id=identifier, source_version=article['version_id'])
        config = self.root / 'job.json'
        config.write_text(json.dumps(request, ensure_ascii=False), encoding='utf-8-sig')
        job = run('refinement-create', self.p, config)
        self.assertEqual(run('refinement-state', self.p, job['id']), job)
