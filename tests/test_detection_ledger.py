import base64
import copy
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch

from engine.detection_attempts import DetectionAttempts
from engine.detection_contract import EvidenceExport
from engine.detection_store import ReportImport
from engine.library import Library, LibraryError, RevisionConflict, SchemaError
from engine.library_backup import create_backup, verify_backup, restore_backup
from engine.skill_registry import canonical
from engine.detection_evidence import digest
from tests import test_detection_store as fixtures


class LedgerTests(unittest.TestCase):
    def setUp(self):
        fixtures.DetectionStoreTests.setUp(self)
        self.ledger = DetectionAttempts(self.lib)

    def create(self, **changes):
        m = self.req['mapping']
        req = {'request_id':fixtures.uid(), 'document_id':self.doc['id'], 'version_id':self.doc['version_id'],
               **{k:m[k] for k in ('provider','endpoint','provider_version','scope','spans')},
               'goals':[{k:m[k] for k in ('metric','field_path','unit','goal')}],
               'max_attempts':3,'max_cost_minor':100,'author_confirmed':True, **changes}
        receipt = self.ledger.create(self.project,req)
        self.assertEqual(receipt,self.ledger.create(self.project,req))
        return receipt['id']

    def start(self, group):
        req = {'request_id':fixtures.uid(),'author_confirmed':True}
        receipt = self.ledger.start(self.project,group,req)
        self.assertEqual(receipt,self.ledger.start(self.project,group,req))
        return receipt['id']

    def save_report(self, req=None):
        req = req or self.req
        command = {'request_id':fixtures.uid(),'report':req,'author_confirmed':True,
                   'preview_hash':self.store.prepare(self.project,req)['preview_hash']}
        return self.store.save(self.project,command)['id']

    def finish(self, group, attempt, **changes):
        req = {'request_id':fixtures.uid(),'status':'failed','actual_cost_minor':0,
               'note':'合成记录','author_confirmed':True,**changes}
        receipt = self.ledger.finish(self.project,group,attempt,req)
        self.assertEqual(receipt,self.ledger.finish(self.project,group,attempt,req))
        return receipt

    def test_failure_retry_success_and_denominator(self):
        g = self.create(max_attempts=2)
        a = self.start(g); self.finish(g,a)
        b = self.start(g); report = self.save_report()
        self.finish(g,b,status='completed',report_ids=[report],actual_cost_minor=20)
        state = self.ledger.get(self.project,g)
        self.assertEqual(state['total_attempts'],2)
        self.assertEqual((state['counts']['failed'],state['counts']['completed'],state['counts']['met']),(1,1,1))
        self.assertEqual(state['known_cost_minor'],20)
        self.assertFalse(state['can_start'])
        with self.assertRaises(LibraryError): self.start(g)

    def test_unknown_cost_and_overrun_are_retained_and_stop_next_attempt(self):
        g = self.create(); a = self.start(g)
        with self.assertRaises(LibraryError): self.start(g)
        self.finish(g,a,status='unknown',actual_cost_minor=None)
        state = self.ledger.get(self.project,g)
        self.assertEqual(state['unknown_cost_attempts'],1); self.assertFalse(state['can_start'])
        g = self.create(); a = self.start(g); self.finish(g,a,actual_cost_minor=150)
        state = self.ledger.get(self.project,g)
        self.assertEqual(state['known_cost_minor'],150); self.assertFalse(state['can_start'])

    def test_atomic_limit_with_concurrent_starts(self):
        g = self.create(max_attempts=1,max_cost_minor=None)
        def start(_):
            try: return self.start(g)
            except LibraryError: return 'blocked'
        with ThreadPoolExecutor(max_workers=2) as pool: results = list(pool.map(start,range(2)))
        self.assertEqual(results.count('blocked'),1)
        self.assertEqual(self.ledger.get(self.project,g)['total_attempts'],1)

    def test_historical_report_and_wrong_endpoint_cannot_complete(self):
        old = self.save_report(); g = self.create(); a = self.start(g)
        with self.assertRaises(LibraryError): self.finish(g,a,status='completed',report_ids=[old])
        bad = copy.deepcopy(self.req); bad['mapping']['endpoint'] = 'other'
        report = self.save_report(bad)
        with self.assertRaises(LibraryError): self.finish(g,a,status='completed',report_ids=[report])
        self.assertEqual(self.ledger.get(self.project,g)['counts']['pending'],1)

    def test_same_report_cannot_be_counted_twice_or_outcome_rewritten(self):
        g = self.create(max_cost_minor=None); a = self.start(g); b = self.start(g)
        report = self.save_report(); self.finish(g,a,status='completed',report_ids=[report])
        with self.assertRaises(LibraryError): self.finish(g,b,status='completed',report_ids=[report])
        with self.assertRaises(RevisionConflict): self.finish(g,a,status='cancelled')
        with self.assertRaises(sqlite3.IntegrityError), self.lib.connection() as db:
            db.execute('DELETE FROM detection_outcomes')

    def test_cross_project_and_invalid_confirmation_or_ranges_rejected(self):
        with self.assertRaises(LibraryError): self.create(author_confirmed=False)
        with self.assertRaises(LibraryError): self.create(spans=[{'start':0,'end':3}])
        g = self.create(); other = self.lib.create_project('其他')
        with self.assertRaises(LibraryError): self.ledger.get(other,g)
        with self.assertRaises(ValueError): self.ledger.start(self.project,g,{'request_id':fixtures.uid(),'author_confirmed':'true'})

    def test_segment_completion_does_not_count_as_whole_target(self):
        g = self.create(scope='segments',spans=[{'start':0,'end':2}]); a = self.start(g)
        req = copy.deepcopy(self.req); req['submission_text'] = req['submission_text'][:2]
        req['mapping'].update(scope='segments',spans=[{'start':0,'end':2}],submission_hash=digest(req['submission_text'].encode()))
        report = self.save_report(req); self.finish(g,a,status='completed',report_ids=[report])
        self.assertEqual(self.ledger.get(self.project,g)['counts']['indeterminate'],1)

    def test_backup_restore_includes_plan_attempt_and_outcome(self):
        g = self.create(); a = self.start(g); self.finish(g,a)
        backup = self.root/'ledger-backup'; info = create_backup(self.lib.directory,backup)
        self.assertEqual((info['detection_groups'],info['detection_attempts'],info['detection_outcomes']),(1,1,1))
        restore_backup(backup,self.root/'restored')
        recovered = DetectionAttempts(Library(self.root/'restored')).get(self.project,g)
        self.assertEqual(recovered,self.ledger.get(self.project,g))

    def test_changed_formal_text_removes_success_without_erasing_attempt(self):
        chapter = self.lib.create_chapter(self.project,'台账过期')
        first = self.lib.add_version(self.project,chapter,self.req['submission_text'].encode(),status='original')
        second = self.lib.add_version(self.project,chapter,'改变后的稿件。'.encode(),parent_id=first['id'])
        def accept(version, revision, previous):
            self.lib.accept(self.project,chapter,version['id'],base_revision=revision,
                expected_current_version=previous,candidate_hash=version['content_hash'],
                review={'decision':'approved','reviewer':'author','reviewed_hash':version['content_hash']},
                request_id=fixtures.uid(),author_confirmed=True)
        accept(first,0,None)
        with self.lib.connection() as db:
            document = db.execute('SELECT document_id FROM chapters WHERE id=?',(chapter,)).fetchone()[0]
        self.doc={'id':document,'version_id':first['id']}
        self.req.update(document_id=document,version_id=first['id'])
        self.req['mapping']['document_version']=first['id']
        g=self.create();a=self.start(g);report=self.save_report()
        self.finish(g,a,status='completed',report_ids=[report])
        self.assertEqual(self.ledger.get(self.project,g)['counts']['met'],1)
        accept(second,1,first['id'])
        state=self.ledger.get(self.project,g)
        self.assertEqual((state['counts']['completed'],state['counts']['met'],state['counts']['indeterminate']),(1,0,1))
        self.assertEqual(state['total_attempts'],1)

    def test_both_goals_are_required_and_negative_metric_is_not_averaged(self):
        goals=[{k:self.req['mapping'][k] for k in ('metric','field_path','unit','goal')},
               {'metric':'suspected','field_path':['suspected'],'unit':'percent','goal':'exact_numeric_zero'}]
        g=self.create(goals=goals);a=self.start(g);ai=self.save_report()
        self.finish(g,a,status='completed',report_ids=[ai])
        self.assertEqual(self.ledger.get(self.project,g)['counts']['indeterminate'],1)
        b=self.start(g);ai=self.save_report()
        req=copy.deepcopy(self.req);req['mapping'].update(metric='suspected',field_path=['suspected'])
        suspected=self.save_report(req)
        self.finish(g,b,status='completed',report_ids=[ai,suspected])
        state=self.ledger.get(self.project,g)
        self.assertEqual((state['counts']['met'],state['counts']['not_met'],state['counts']['indeterminate']),(0,1,1))

    def test_v14_requires_backup_and_ddl_failure_rolls_back(self):
        with self.lib.connection() as db:
            from tests.article_schema_fixture import restore_v16_version_table
            restore_v16_version_table(db)
            for table in ('longform_acceptances','longform_outputs','longform_events','longform_sources','longform_batches','detection_attempt_reports','detection_outcomes','detection_attempts','detection_groups'):
                db.execute('DROP TABLE '+table)
            db.execute('PRAGMA user_version=14')
        with self.assertRaises(SchemaError): Library(self.lib.directory)
        with patch('engine.library.ATTEMPT_DDL',['CREATE TABLE injected(x)','INVALID SQL']):
            with self.assertRaises(sqlite3.OperationalError): Library(self.lib.directory,upgrade=True)
        with self.lib.connection() as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0],14)
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='injected'").fetchone())
        Library(self.lib.directory,upgrade=True)
        self.assertTrue(all(verify_backup(p)['schema_version']==14 for p in (self.lib.directory/'schema-backups').iterdir()))


class EvidenceContractTests(unittest.TestCase):
    setUp = fixtures.DetectionStoreTests.setUp

    def save(self, req):
        return self.store.save(self.project,{'request_id':fixtures.uid(),'report':req,'author_confirmed':True,
            'preview_hash':self.store.prepare(self.project,req)['preview_hash']})['id']

    def test_export_contains_exact_bytes_hashes_profile_and_source(self):
        req = {**self.req,'evidence':{'origin':'official_download','semantics_source':'author manual',
               'capability_confirmed_at':'2026-10-29T10:00:00+08:00','length_unit':'unicode_characters','length_limit':20000}}
        report = self.save(req); output = self.store.export(self.project,report)
        self.assertEqual(base64.b64decode(output['original']['base64']),self.raw)
        self.assertEqual(output['submission']['source_hash'],output['source']['sha256'])
        self.assertEqual(output['metrics'][0]['raw_value'],0)
        self.assertIs(type(output['metrics'][0]['raw_value']),int)
        self.assertFalse(output['provider_profile']['service_verified'])
        self.assertEqual(output['provider_profile']['metadata']['origin'],'official_download')
        EvidenceExport.model_validate_json(json.dumps(output))
        output['original']['base64']=base64.b64encode(b'changed').decode()
        with self.assertRaises(ValueError): EvidenceExport.model_validate(output)

    def test_legacy_claim_met_is_preserved_but_not_inherited_or_followed_as_path(self):
        old = json.loads(Path('examples/detection-record.json').read_text(encoding='utf-8'))
        old.update(status='completed',source_hash='a'*64,submission_hash='a'*64,provider='old',coverage=1,
            goal_result='met',completed_at='2026-01-01T00:00:00Z',
            result={'numeric_score':0,'score_unit':'percent','displayed_score':'0%','label':'人工','interpretation_verified':True},
            raw_report={'path':'../../must-not-read','sha256':'b'*64,'provider_version':'old','adapter_version':'old'})
        raw = json.dumps(old).encode(); req={'filename':'old.json','format':'json','legacy_v01':True,
            'report_base64':base64.b64encode(raw).decode()}
        report=self.save(req); output=self.store.export(self.project,report)
        self.assertEqual(output['legacy_claims']['goal_result'],'met')
        self.assertEqual(output['current_assessment']['goal_result'],'not_evaluated')
        self.assertTrue(all(m['metric']=='unknown' and m['interpretation']=='unverified' for m in output['metrics']))
        self.assertIsNone(output['provider_profile']['endpoint'])
        self.assertEqual(base64.b64decode(output['original']['base64']),raw)
        with self.assertRaises(ValueError): ReportImport.model_validate({**req,'mapping':self.req['mapping']})

    def test_metadata_defaults_preserve_prior_preview_and_request_fingerprint(self):
        original = ReportImport.model_validate(self.req).stable_dump()
        self.assertNotIn('evidence',original); self.assertNotIn('legacy_v01',original)
        old_fingerprint = digest(canonical(original).encode())
        report=self.save(self.req)
        self.assertEqual(self.store.get(self.project,report)['fingerprint'],old_fingerprint)

    def test_foreign_derived_report_and_invalid_timestamp_rejected(self):
        with self.assertRaises(LibraryError): self.save({**self.req,'evidence':{'derived_from_report_id':fixtures.uid()}})
        with self.assertRaises(ValueError): self.save({**self.req,'evidence':{'capability_confirmed_at':'2026-10-29'}})

    def test_generated_schema_matches_runtime_contract(self):
        stored=json.loads(Path('schemas/detection-evidence-v02.schema.json').read_text(encoding='utf-8'))
        stored.pop('$schema'); stored.pop('$id')
        self.assertEqual(stored,EvidenceExport.model_json_schema())

    def test_legacy_long_text_preserved_and_empty_path_rejected(self):
        old = json.loads(Path('examples/detection-record.json').read_text(encoding='utf-8'))
        old.update(note='旧说明'*1000, raw_report={'path':'old.json','sha256':'a'*64,
                   'provider_version':'v'*2001,'adapter_version':'v'*2001})
        def request():
            return {'filename':'old.json','format':'json','legacy_v01':True,
                    'report_base64':base64.b64encode(json.dumps(old).encode()).decode()}
        output = self.store.export(self.project,self.save(request()))
        self.assertEqual(output['legacy_claims']['note'],old['note'])
        self.assertEqual(output['provider_profile']['metadata']['adapter_version'],'v'*2001)
        old['raw_report']['path']=''
        with self.assertRaisesRegex(LibraryError,'旧格式记录无效'): self.save(request())
