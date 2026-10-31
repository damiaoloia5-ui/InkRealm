import copy
import unittest
from unittest.mock import patch
import sqlite3
import shutil
from fastapi.testclient import TestClient
from engine.app import create_app
from engine.library import Library, LibraryError, SchemaError
from engine.library_backup import verify_backup
from engine.detection_store import DetectionStore
from tests import test_longform_batch as batches
from tests import test_refinement_workflow as refinements
from engine.documents import DocumentStore


class ArticleRevisionTests(unittest.TestCase):
    def test_accepted_batch_is_a_valid_local_refinement_source(self):
        f=batches.LongformBatchTests();f.setUp();self.addCleanup(f.doCleanups)
        batch=f.create();f.edit(batch)
        for index in range(len(f.state(batch)['blocks'])):f.review(batch,index)
        output=f.service.accept(f.project,batch,f.accept_args(batch))['outputs'][0]
        source=f.docs.source(f.project,f.article['id'],output['version_id'])
        r=refinements.RefinementTests();r.setUp();self.addCleanup(r.doCleanups)
        request=copy.deepcopy(r.request)
        request.update(job_id=batches.uid(),document_id=f.article['id'],source_version=output['version_id'],
            source_revision=source['source_revision'],source_hash=source['source_hash'],
            scope=[{'start':0,'end':len(source['text']),'exact_quote':source['text']}],protected_spans=[])
        job=f.docs.create_job(f.project,request)
        self.assertEqual(job['article_version_id'],output['version_id'])
        self.assertFalse(job['stale'])

    def test_accepted_local_revision_advances_source_without_changing_original(self):
        f=refinements.RefinementTests();f.setUp();self.addCleanup(f.doCleanups)
        call=f.revision();saved=f.service.save(f.project,call,candidate_id=batches.uid(),selected_patches=[0])
        meaning=f.meaning(call,[0])
        args={'meaning_call_id':meaning,'reviewed_hash':saved['content_hash'],'note':'作者回读','resolutions':{},'request_id':batches.uid(),'author_confirmed':True}
        receipt=f.service.accept(f.project,saved['id'],**args)
        self.assertEqual(receipt,f.service.accept(f.project,saved['id'],**args))
        source=f.docs.source(f.project,f.article['id'],saved['id'])
        self.assertEqual(source['source_revision'],1)
        self.assertTrue(source['text'].startswith('那个人'))
        request=copy.deepcopy(f.request)
        request.update(job_id=batches.uid(),source_version=saved['id'],source_revision=1,source_hash=saved['content_hash'],
            scope=[{'start':0,'end':len(source['text']),'exact_quote':source['text']}])
        self.assertFalse(f.docs.create_job(f.project,request)['stale'])
        self.assertEqual(DocumentStore(f.lib).read_article(f.project,f.article['id'],original=True),f.text.encode())
        self.assertEqual(DetectionStore(f.lib).source(f.project,f.article['id'],saved['id'])['current_version_id'],saved['id'])
        ids=[v['version_id'] for v in DetectionStore(f.lib).sources(f.project)]
        self.assertEqual(ids.count(saved['id']),1)

    def accepted_local(self):
        f=refinements.RefinementTests();f.setUp();self.addCleanup(f.doCleanups)
        call=f.revision();saved=f.service.save(f.project,call,candidate_id=batches.uid(),selected_patches=[0])
        with self.assertRaises(LibraryError):f.docs.source(f.project,f.article['id'],saved['id'])
        meaning=f.meaning(call,[0])
        f.service.accept(f.project,saved['id'],meaning_call_id=meaning,reviewed_hash=saved['content_hash'],
            note='作者回读',resolutions={},request_id=batches.uid(),author_confirmed=True)
        return f,saved

    def test_v16_migration_backfills_accepted_index_and_rolls_back_failure(self):
        from tests.article_schema_fixture import restore_v16_version_table
        from engine.article_revision_schema import backfill_article_versions
        f,saved=self.accepted_local()
        with f.lib.connection() as db:
            restore_v16_version_table(db,drop_derived_index=True)
            db.execute('UPDATE text_documents SET active_revision=0')
            db.execute('PRAGMA user_version=16')
        with self.assertRaises(SchemaError):Library(f.lib.directory)
        def fail(db):
            backfill_article_versions(db)
            raise OSError('injected failure after derived index writes')
        with patch('engine.library.backfill_article_versions',side_effect=fail):
            with self.assertRaises(OSError):Library(f.lib.directory,upgrade=True)
        with f.lib.connection() as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0],16)
            self.assertEqual(db.execute('SELECT count(*) FROM document_versions').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT active_revision FROM text_documents').fetchone()[0],0)
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(),[])
        lib=Library(f.lib.directory,upgrade=True);docs=DocumentStore(lib)
        versions=docs.article_versions(f.project,f.article['id'])
        self.assertEqual(versions['current_version_id'],saved['id'])
        self.assertEqual([v['status'] for v in versions['versions']],['refined','original'])
        self.assertEqual(docs.source(f.project,f.article['id'],saved['id'])['source_revision'],1)
        self.assertEqual(docs.read_article(f.project,f.article['id'],original=True),f.text.encode())
        for path in (lib.directory/'schema-backups').iterdir():self.assertEqual(verify_backup(path)['schema_version'],16)
        with lib.connection() as db:
            self.assertEqual(db.execute('PRAGMA foreign_keys').fetchone()[0],1)
            with self.assertRaises(sqlite3.IntegrityError):db.execute("UPDATE document_versions SET status='original'")

    def test_current_article_api_and_explicit_original_are_distinct(self):
        f,saved=self.accepted_local();root=f.root/'api'
        shutil.copytree(f.lib.directory,root/'formal-library')
        with TestClient(create_app(root,'fixture',53419),base_url='http://127.0.0.1:53419',headers={'Authorization':'Bearer fixture'}) as client:
            base=f'/workspace/studio/projects/{f.project}/documents/{f.article["id"]}'
            response=client.get(base+'/source');self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(response.json()['version_id'],saved['id'])
            response=client.get(base+'/source',params={'version_id':f.article['version_id']})
            self.assertEqual(response.json()['text'],f.text)
            self.assertEqual(client.get(base+'/article-versions').json()['current_version_id'],saved['id'])

    def test_v16_accepted_batch_migration_keeps_parent_and_detection_head(self):
        from tests.article_schema_fixture import restore_v16_version_table
        f=batches.LongformBatchTests();f.setUp();self.addCleanup(f.doCleanups)
        batch=f.create();f.edit(batch)
        for index in range(len(f.state(batch)['blocks'])):f.review(batch,index)
        output=f.service.accept(f.project,batch,f.accept_args(batch))['outputs'][0]
        with f.lib.connection() as db:
            restore_v16_version_table(db,drop_derived_index=True);db.execute('PRAGMA user_version=16')
        lib=Library(f.lib.directory,upgrade=True);docs=DocumentStore(lib)
        self.assertEqual(docs.article_versions(f.project,f.article['id'])['current_version_id'],output['version_id'])
        self.assertEqual(docs.source(f.project,f.article['id'],output['version_id'])['source_revision'],1)
        self.assertEqual(DetectionStore(lib).source(f.project,f.article['id'],f.article['version_id'])['current_version_id'],output['version_id'])
        with lib.connection() as db:
            self.assertEqual(db.execute('SELECT source_version FROM longform_outputs WHERE id=?',(output['version_id'],)).fetchone()[0],f.article['version_id'])
