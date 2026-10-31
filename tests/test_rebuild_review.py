import copy
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

from engine.library import Library, LibraryError, RevisionConflict, SchemaError
from engine.library_backup import create_backup, restore_backup, verify_backup
from engine.memory_readiness import MemoryReadiness
from engine.rebuild_review import RebuildReview
from engine.story_memory import MemoryStore


def uid(): return uuid.uuid4().hex


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name); self.lib=Library(self.root/'library')
        self.p=self.lib.create_project('审查'); self.branch=self.lib.list_projects()[0]['branch_id']
        self.chapter=self.lib.create_chapter(self.p,'赠与'); self.text='甲把铜符给乙。\r\n乙带走铜符。'
        self.version=self.lib.add_version(self.p,self.chapter,self.text.encode())
        self.accept(self.version)
        self.review=RebuildReview(self.lib)

    def accept(self,version):
        state=self.lib.acceptance_state(self.p,version['chapter_id'])
        return self.lib.accept(self.p,version['chapter_id'],version['id'],base_revision=state['base_revision'],
            expected_current_version=state['current_version'],candidate_hash=version['content_hash'],
            review={'decision':'approved','reviewer':'author','reviewed_hash':version['content_hash']},
            request_id=uid(),author_confirmed=True)

    def epoch(self): return MemoryReadiness(self.lib).state(self.p,self.branch)['epoch']

    def request(self,start=0,end=None,chapter=None):
        scope=self.review.prepare(self.p,self.branch,epoch=self.epoch(),chapter_id=chapter or self.chapter,
                                  start=start,end=len(self.text) if end is None else end)['scope']
        return {'request_id':uid(),'scope':scope,'supersedes':None,'memory_review':'checked',
                'continuity_review':'checked','note':'作者核对选区与记忆。','unresolved':[],'resolution_note':None}

    def submit(self,request): return self.review.submit(self.p,self.branch,request,author_confirmed=True)
    def report(self): return self.review.report(self.p,self.branch,epoch=self.epoch())

    def test_coverage_requires_all_ranges_and_all_accepted_chapters(self):
        self.submit(self.request(0,4)); self.submit(self.request(6,len(self.text)))
        report=self.report()
        self.assertEqual(report['chapters'][0]['gaps'],[[4,6]])
        self.assertFalse(report['coverage_complete'])
        self.submit(self.request(3,7))
        report=self.report(); self.assertTrue(report['coverage_complete'])
        self.assertEqual(report['status'],'reviewed_not_ready'); self.assertFalse(report['generation_ready'])
        chapter=self.lib.create_chapter(self.p,'新章'); version=self.lib.add_version(self.p,chapter,b'next')
        self.accept(version)
        report=self.report()
        self.assertEqual([c['reviewed'] for c in report['chapters']],[False,False])

    def test_author_confirmation_exact_source_and_strict_fields(self):
        request=self.request()
        with self.assertRaises(LibraryError): self.review.submit(self.p,self.branch,request)
        for change in ({'epoch':True},{'text_hash':'f'*64},{'text_length':1},{'selection_hash':'a'*64}):
            wrong=copy.deepcopy(request); wrong['scope'].update(change)
            with self.assertRaises(LibraryError): self.submit(wrong)
        with self.assertRaises(LibraryError): self.submit({**request,'generation_ready':True})
        self.assertFalse(self.report()['coverage_complete'])

    def test_range_limit_and_only_requested_chapter_read(self):
        with patch.object(self.lib,'read_blob',wraps=self.lib.read_blob) as read:
            result=self.review.prepare(self.p,self.branch,epoch=1,chapter_id=self.chapter,start=1,end=4)
            self.assertEqual(result['text'],self.text[1:4]); read.assert_called_once_with(self.p,self.version['content_hash'])
        for start,end in ((0,30001),(-1,4),(True,3),(2,2),(0,100)):
            with self.assertRaises(LibraryError):
                self.review.prepare(self.p,self.branch,epoch=1,chapter_id=self.chapter,start=start,end=end)

    def test_lost_ack_returns_historical_receipt_after_epoch_changes(self):
        request=self.request(); receipt=self.submit(request)
        changed=self.lib.add_version(self.p,self.chapter,'甲留下铜符。'.encode(),parent_id=self.version['id'])
        self.accept(changed)
        self.assertEqual(self.submit(request),receipt)
        self.assertEqual(self.review.history(self.p,self.branch,epoch=1),[receipt])
        self.assertTrue(receipt['current_status_not_asserted'])
        self.assertFalse(self.report()['coverage_complete'])
        with self.assertRaises(RevisionConflict): self.submit({**request,'request_id':uid()})
        with self.assertRaises(RevisionConflict): self.submit({**request,'note':'不同操作'})

    def test_conflict_cannot_be_silently_cleared_or_hidden_by_overlap(self):
        request=self.request(); request['unresolved']=[{'start':0,'end':1,'exact_quote':'甲','description':'人物身份待核对'}]
        self.submit(request)
        self.submit(self.request(0,3))
        self.assertEqual(self.report()['status'],'blocked')
        next_request={**request,'request_id':uid(),'unresolved':[],'supersedes':request['request_id']}
        with self.assertRaises(LibraryError): self.submit(next_request)
        next_request['resolution_note']='作者确认这里是甲本人；这只是人工处置记录。'
        self.submit(next_request)
        self.assertEqual(self.report()['author_issues'],[])
        self.assertFalse(self.report()['semantic_consistency_verified'])
        with self.assertRaises(RevisionConflict): self.submit({**next_request,'request_id':uid()})

    def test_wrong_anchor_or_cross_project_cannot_be_reviewed(self):
        request=self.request(2,6)
        for issue in ({'start':0,'end':1,'exact_quote':'甲','description':'越界'},
                      {'start':2,'end':3,'exact_quote':'错误','description':'错引文'}):
            with self.assertRaises(LibraryError): self.submit({**request,'unresolved':[issue]})
        other=self.lib.create_project('另一部')
        with self.assertRaises(LibraryError): self.review.submit(other,self.branch,request,author_confirmed=True)

    def test_metadata_report_never_reads_all_prose_and_checkpoint_is_not_coverage(self):
        MemoryReadiness(self.lib).checkpoint(self.p,self.branch,epoch=1,expected_seq=0,status='rebuilding',
                                            checkpoint={'all_chapters_reviewed':True})
        with patch.object(self.lib,'read_blob',side_effect=AssertionError('must not reread prose')):
            report=self.report()
        self.assertFalse(report['coverage_complete']); self.assertFalse(report['source_integrity_checked'])

    def test_stale_source_propagates_to_later_event_with_both_origins(self):
        hero=uid(); fact=uid(); event=uid()
        evidence={'chapter_id':self.chapter,'version_id':self.version['id'],'text_hash':self.version['content_hash'],
                  'start':0,'end':1,'exact_quote':'甲'}
        time={'axis':'main','start':1,'end':None,'label':'第一天'}
        assertion={'id':fact,'kind':'assertion','subject_id':hero,'predicate':'持有','value':'铜符',
                   'object_id':None,'qualifiers':[],'polarity':'positive','claim_mode':'objective','review_status':'confirmed',
                   'evidence':evidence,'story':time,'narrative':{'chapter':1,'scene':1}}
        later=self.lib.create_chapter(self.p,'使用铜符'); version=self.lib.add_version(self.p,later,'乙使用铜符。'.encode())
        self.accept(version)
        ev={'id':event,'kind':'event','description':'使用铜符','affected_entities':[hero],'preconditions':[fact],
            'additions':[],'closures':[],'after_events':[],'story':{**time,'start':2},'narrative':{'chapter':2,'scene':1},
            'evidence':{'chapter_id':later,'version_id':version['id'],'text_hash':version['content_hash'],
                        'start':0,'end':1,'exact_quote':'乙'}}
        MemoryStore(self.lib).apply_delta(self.p,self.branch,{'schema_version':'0.1.0','request_id':uid(),
            'base_revision':2,'expected_memory_revision':0,'records':[
                {'id':hero,'kind':'entity','entity_type':'character','name':'甲'},assertion,ev]},author_confirmed=True)
        self.assertEqual(self.report()['source_findings'],[])
        changed=self.lib.add_version(self.p,self.chapter,'甲不再持有铜符。'.encode(),parent_id=self.version['id'])
        self.accept(changed)
        report=self.report(); findings={f['record_id']:f for f in report['source_findings']}
        self.assertEqual(findings[fact]['reason'],'source_not_current')
        self.assertEqual(findings[event]['via'],fact)
        self.assertEqual(findings[event]['evidence']['chapter_id'],later)
        self.assertEqual(findings[fact]['evidence']['version_id'],self.version['id'])
        self.assertEqual(self.lib.read_version(self.p,later,version['id']),'乙使用铜符。'.encode())

    def test_backup_restores_immutable_review_and_v8_upgrade_preserves_jobs(self):
        request=self.request(); receipt=self.submit(request)
        with self.lib.connection() as db:
            with self.assertRaises(sqlite3.IntegrityError): db.execute('UPDATE rebuild_reviews SET payload=?',('{}',))
        create_backup(self.lib.directory,self.root/'backup')
        self.assertEqual(verify_backup(self.root/'backup')['rebuild_reviews'],1)
        restore_backup(self.root/'backup',self.root/'restored')
        self.assertEqual(RebuildReview(Library(self.root/'restored')).submit(self.p,self.branch,request,author_confirmed=True),receipt)
        # Dedicated temporary fixture, never a user runtime directory.
        with self.lib.connection() as db:
            from tests.article_schema_fixture import restore_v16_version_table
            restore_v16_version_table(db)
            for table in ('longform_acceptances','longform_outputs','longform_events','longform_sources','longform_batches','detection_attempt_reports','detection_outcomes','detection_attempts','detection_groups'):
                db.execute('DROP TABLE ' + table)
            db.execute('DROP TABLE detection_reports')
            db.execute('DROP TABLE refinement_acceptances')
            db.execute('DROP TABLE refinement_candidates')
            db.execute('DROP TABLE scene_candidates')
            db.execute('DROP TABLE memory_ready_releases')
            db.execute('DROP TABLE memory_retirements')
            db.execute('DROP TABLE rebuild_reviews'); db.execute('PRAGMA user_version=8')
        with self.assertRaises(SchemaError): Library(self.lib.directory)
        upgraded=Library(self.lib.directory,upgrade=True)
        self.assertEqual(MemoryReadiness(upgraded).state(self.p,self.branch)['epoch'],1)
        backup=next((self.lib.directory/'schema-backups').iterdir())
        self.assertEqual(verify_backup(backup)['schema_version'],8)
        self.assertFalse(RebuildReview(upgraded).report(self.p,self.branch,epoch=1)['coverage_complete'])

    def test_cli_prepare_review_and_report_are_explicit(self):
        def run(*args):
            result=subprocess.run([sys.executable,'-m','engine.library_cli','--directory',str(self.lib.directory),*args],
                                  capture_output=True,encoding='utf-8',timeout=30)
            return result.returncode,json.loads(result.stdout)
        code,prepared=run('rebuild-prepare',self.p,self.branch,self.chapter,'--epoch','1','--start','0','--end',str(len(self.text)))
        self.assertEqual(code,0)
        request=self.request(); self.assertEqual(prepared['scope'],request['scope'])
        path=self.root/'review.json'; path.write_text(json.dumps(request,ensure_ascii=False),encoding='utf-8')
        self.assertEqual(run('rebuild-review',self.p,self.branch,str(path))[0],1)
        self.assertEqual(run('rebuild-review',self.p,self.branch,str(path),'--confirm-author')[0],0)
        code,report=run('rebuild-report',self.p,self.branch,'--epoch','1')
        self.assertEqual(code,0); self.assertTrue(report['coverage_complete']); self.assertFalse(report['generation_ready'])
        code,history=run('rebuild-history',self.p,self.branch,'--epoch','1')
        self.assertEqual(code,0); self.assertEqual(history[0]['request'],request)

    def test_concurrent_same_range_has_one_winner_and_keeps_retry(self):
        first=self.request(); second={**first,'request_id':uid()}
        def submit(request):
            try: return self.submit(request)
            except RevisionConflict: return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(submit,[first,second]))
        self.assertEqual(sum(result is not None for result in results),1)
        winner=next(result for result in results if result)
        self.assertEqual(self.submit(winner['request']),winner)
        self.assertEqual(self.report()['active_reviews'],1)

    def test_corrupted_blob_cannot_be_confirmed_and_manifest_changes_with_review(self):
        request=self.request(); before=self.report()['review_manifest_hash']
        self.submit(request)
        self.assertNotEqual(self.report()['review_manifest_hash'],before)
        self.lib.blob_path(self.p,self.version['content_hash']).write_bytes(b'damaged fixture')
        with self.assertRaises(LibraryError): self.submit(self.request())

    def test_v8_migration_failure_rolls_back_with_backup(self):
        with self.lib.connection() as db:
            from tests.article_schema_fixture import restore_v16_version_table
            restore_v16_version_table(db)
            for table in ('longform_acceptances','longform_outputs','longform_events','longform_sources','longform_batches','detection_attempt_reports','detection_outcomes','detection_attempts','detection_groups'):
                db.execute('DROP TABLE ' + table)
            db.execute('DROP TABLE detection_reports')
            db.execute('DROP TABLE refinement_acceptances')
            db.execute('DROP TABLE refinement_candidates')
            db.execute('DROP TABLE scene_candidates')
            db.execute('DROP TABLE memory_ready_releases')
            db.execute('DROP TABLE memory_retirements')
            db.execute('DROP TABLE rebuild_reviews'); db.execute('PRAGMA user_version=8')
        with patch('engine.library.REBUILD_REVIEW_DDL',['CREATE TABLE temporary_schema_probe (id INTEGER)','INVALID SQL']):
            with self.assertRaises(sqlite3.Error): Library(self.lib.directory,upgrade=True)
        with self.lib.connection() as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0],8)
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='temporary_schema_probe'").fetchone())
        self.assertEqual(verify_backup(next((self.lib.directory/'schema-backups').iterdir()))['schema_version'],8)


if __name__=='__main__': unittest.main()
