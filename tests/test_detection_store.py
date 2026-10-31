import base64
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import uuid

from engine.detection_evidence import digest
from engine.detection_store import DetectionStore
from engine.library import Library, LibraryError, RevisionConflict, SchemaError
from engine.library_backup import create_backup, restore_backup, verify_backup
from tests.test_workspace_api import WorkspaceTests


def uid(): return uuid.uuid4().hex


def fixture(lib, project):
    from engine.documents import DocumentStore
    doc = DocumentStore(lib).import_article(project, document_id=uid(), title='原稿', data='内容😀。'.encode(), filename='稿.txt')
    text = DocumentStore(lib).read_article(project, doc['id']).decode()
    raw = b'{"ai":0,"suspected":15}'
    request = dict(document_id=doc['id'], version_id=doc['version_id'], filename='report.json', format='json',
                   report_base64=base64.b64encode(raw).decode(), submission_text=text,
                   mapping=dict(schema_version='0.2.0', document_version=doc['version_id'], source_hash=digest(text.encode()),
                                submission_hash=digest(text.encode()), raw_report_hash=digest(raw), provider='fixture',
                                endpoint='fixture-endpoint', provider_version='unknown', scope='full_document',
                                spans=[dict(start=0,end=len(text))], preprocessing='none', metric='ai', field_path=['ai'],
                                unit='percent', interpretation='author_confirmed', goal='exact_numeric_zero'))
    return doc, request, raw


class DetectionStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name); self.lib = Library(self.root/'library')
        self.project = self.lib.create_project('作品'); self.store = DetectionStore(self.lib)
        self.doc, self.req, self.raw = fixture(self.lib, self.project)

    def command(self):
        preview = self.store.prepare(self.project, self.req)
        return dict(request_id=uid(), preview_hash=preview['preview_hash'], author_confirmed=True, report=self.req)

    def test_preview_save_retry_original_and_no_manuscript_change(self):
        command=self.command()
        self.assertEqual(self.store.list(self.project)['items'], [])
        receipt=self.store.save(self.project,command)
        self.assertEqual(self.store.save(self.project,command),receipt)
        row=self.store.get(self.project,receipt['id'])
        self.assertEqual(row['current_result']['goal_result'],'met')
        self.assertEqual(self.lib.read_blob(self.project,row['report_hash']),self.raw)
        self.assertEqual(self.lib.list_projects()[0]['active_revision'],0)
        self.assertTrue(self.lib.audit()['healthy'])
        self.assertEqual(self.lib.audit()['unreferenced'],[])

    def test_confirmation_changed_preview_and_cross_project_denied(self):
        command=self.command()
        with self.assertRaises(LibraryError):self.store.save(self.project,{**command,'author_confirmed':False})
        with self.assertRaises(RevisionConflict):self.store.save(self.project,{**command,'preview_hash':'a'*64})
        other=self.lib.create_project('其他')
        with self.assertRaises(LibraryError):self.store.prepare(other,self.req)
        receipt=self.store.save(self.project,command)
        with self.assertRaises(LibraryError):self.store.get(other,receipt['id'])
        with self.assertRaises(RevisionConflict):self.store.save(self.project,{**command,'report':{**self.req,'note':'changed'}})

    def test_simultaneous_retry_saves_one_record(self):
        command=self.command()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda _:self.store.save(self.project,command),range(2)))
        self.assertEqual(results[0],results[1]);self.assertEqual(len(self.store.list(self.project)['items']),1)

    def test_changed_formal_version_invalidates_preview_and_saved_report(self):
        chapter = self.lib.create_chapter(self.project, '版本测试')
        first = self.lib.add_version(self.project, chapter, '内容😀。'.encode(), status='original')
        second = self.lib.add_version(self.project, chapter, '内容已修改。'.encode(), parent_id=first['id'])
        def accept(version, revision, current):
            return self.lib.accept(self.project, chapter, version['id'], base_revision=revision,
                expected_current_version=current, candidate_hash=version['content_hash'],
                review={'decision':'approved','reviewer':'author','reviewed_hash':version['content_hash']},
                request_id=uid(), author_confirmed=True)
        accept(first, 0, None)
        with self.lib.connection() as db:
            document_id = db.execute('SELECT document_id FROM chapters WHERE id=?', (chapter,)).fetchone()[0]
        self.req = {**self.req, 'document_id':document_id, 'version_id':first['id'],
                    'mapping':{**self.req['mapping'], 'document_version':first['id']}}
        command = self.command()
        saved = self.store.save(self.project, command)
        accept(second, 1, first['id'])
        with self.assertRaises(RevisionConflict):
            self.store.save(self.project, {**command, 'request_id':uid()})
        # An ACK retry returns the original receipt; it never creates fresh evidence.
        self.assertEqual(self.store.save(self.project, command), saved)
        row = self.store.get(self.project, saved['id'])
        self.assertEqual(row['payload']['preview']['goal_result'], 'met')
        self.assertEqual(row['current_result']['status'], 'stale')
        self.assertEqual(row['current_result']['goal_result'], 'not_evaluated')
        self.assertEqual(self.lib.read_blob(self.project, row['report_hash']), self.raw)

    def test_raw_only_and_manual_transcription_do_not_invent_machine_response(self):
        raw=b'%PDF-1.7\nfixture only'
        req=dict(filename='report.pdf',format='pdf',report_base64=base64.b64encode(raw).decode())
        prepared=self.store.prepare(self.project,req)
        self.assertEqual(prepared['record']['preview']['goal_result'],'not_evaluated')
        self.store.save(self.project,dict(request_id=uid(),preview_hash=prepared['preview_hash'],author_confirmed=True,report=req))
        req={**self.req,**req,'mapping':{**self.req['mapping'],'raw_report_hash':digest(raw)},'transcription':'{"ai":0}'}
        self.assertEqual(self.store.prepare(self.project,req)['record']['preview']['goal_result'],'not_evaluated')
        req.update(transcription_reviewed=True,reviewer='author')
        output=self.store.prepare(self.project,req)['record']['preview']
        self.assertEqual(output['goal_result'],'met');self.assertFalse(output['service_verified'])

    def test_invalid_filename_format_and_missing_raw_rejected(self):
        for changes in [dict(filename='../x'),dict(filename='a\nb'),dict(report_base64='@@@'),dict(format='png')]:
            with self.assertRaises(LibraryError):self.store.prepare(self.project,{**self.req,**changes})

    def test_backup_restore_and_immutability(self):
        row=self.store.save(self.project,self.command())
        with self.assertRaises(sqlite3.IntegrityError):
            with self.lib.connection() as db:db.execute('DELETE FROM detection_reports')
        info=create_backup(self.lib.directory,self.root/'backup');self.assertEqual(info['detection_reports'],1)
        verify_backup(self.root/'backup');restore_backup(self.root/'backup',self.root/'restored')
        recovered=DetectionStore(Library(self.root/'restored')).get(self.project,row['id'])
        self.assertEqual(recovered,self.store.get(self.project,row['id']))

    def test_explicit_v13_upgrade_backup_and_failed_ddl_rollback(self):
        with self.lib.connection() as db:
            from tests.article_schema_fixture import restore_v16_version_table
            restore_v16_version_table(db)
            for table in ('longform_acceptances','longform_outputs','longform_events','longform_sources','longform_batches','detection_attempt_reports','detection_outcomes','detection_attempts','detection_groups'):
                db.execute('DROP TABLE ' + table)
            db.execute('DROP TABLE detection_reports');db.execute('PRAGMA user_version=13')
        with self.assertRaises(SchemaError):Library(self.lib.directory)
        with patch('engine.library.DETECTION_DDL',['CREATE TABLE bad(x)','NOT SQL']):
            with self.assertRaises(sqlite3.OperationalError):Library(self.lib.directory,upgrade=True)
        with self.lib.connection() as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0],13)
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='bad'").fetchone())
        lib=Library(self.lib.directory,upgrade=True)
        self.assertEqual(DetectionStore(lib).list(self.project)['items'],[])
        backups=list((lib.directory/'schema-backups').iterdir());self.assertEqual(len(backups),2)
        self.assertTrue(all(verify_backup(p)['schema_version']==13 for p in backups))


class DetectionApiTests(WorkspaceTests):
    def test_ledger_routes_export_and_local_auth(self):
        _,p=self.initialize();base='/workspace/studio/projects/'+p['id']+'/detection'
        lib=Library(self.root/'formal-library');doc,req,raw=fixture(lib,p['id']);m=req['mapping']
        group={'request_id':uid(),'document_id':doc['id'],'version_id':doc['version_id'],
            **{k:m[k] for k in ('provider','endpoint','provider_version','scope','spans')},
            'goals':[{k:m[k] for k in ('metric','field_path','unit','goal')}],
            'max_attempts':1,'author_confirmed':True}
        made=self.client.post(base+'/groups',json=group);self.assertEqual(made.status_code,200,made.text)
        path=base+'/groups/'+made.json()['id']
        self.assertEqual(len(self.client.get(base+'/groups').json()),1)
        started=self.client.post(path+'/attempts',json={'request_id':uid(),'author_confirmed':True})
        self.assertEqual(started.status_code,200,started.text)
        preview=self.client.post(base+'/preview',json=req).json()
        saved=self.client.post(base+'/reports',json={'request_id':uid(),'preview_hash':preview['preview_hash'],'author_confirmed':True,'report':req}).json()
        evidence=self.client.get(base+'/reports/'+saved['id']+'/evidence')
        self.assertEqual(evidence.status_code,200,evidence.text)
        self.assertEqual(base64.b64decode(evidence.json()['original']['base64']),raw)
        finished=self.client.post(path+'/attempts/'+started.json()['id']+'/outcome',json={
            'request_id':uid(),'status':'completed','report_ids':[saved['id']],
            'actual_cost_minor':0,'note':'offline fixture','author_confirmed':True})
        self.assertEqual(finished.status_code,200,finished.text)
        self.assertEqual(self.client.get(path).json()['counts']['met'],1)
        self.assertEqual(self.client.get(path,headers={'Authorization':''}).status_code,401)

    def test_preview_save_list_original_and_auth(self):
        _,p=self.initialize();base='/workspace/studio/projects/'+p['id']+'/detection'
        lib=Library(self.root/'formal-library');doc,req,raw=fixture(lib,p['id'])
        self.assertEqual(len(self.client.get(base+'/sources').json()),1)
        self.assertEqual(self.client.get(base+'/source/'+doc['id']+'/'+doc['version_id']).json()['text'],'内容😀。')
        preview=self.client.post(base+'/preview',json=req);self.assertEqual(preview.status_code,200,preview.text)
        cmd=dict(request_id=uid(),preview_hash=preview.json()['preview_hash'],author_confirmed=True,report=req)
        saved=self.client.post(base+'/reports',json=cmd);self.assertEqual(saved.status_code,200,saved.text)
        path=base+'/reports/'+saved.json()['id']
        self.assertEqual(base64.b64decode(self.client.get(path+'/original').json()['base64']),raw)
        self.assertEqual(len(self.client.get(base+'/reports').json()['items']),1)
        compared = self.client.post(base+'/comparison',json={'report_ids':[saved.json()['id']],
            'goals':[{'metric':'ai','goal':'exact_numeric_zero'}]})
        self.assertEqual(compared.status_code,200,compared.text)
        self.assertEqual(compared.json()['groups'][0]['selected_reports_result'],'met')
        self.assertEqual(self.client.get(path,headers={'Authorization':''}).status_code,401)
        self.assertEqual(self.client.post(base+'/reports',json={**cmd,'goal_result':'met'}).status_code,422)
