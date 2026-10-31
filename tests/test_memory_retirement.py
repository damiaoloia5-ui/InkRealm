import copy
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
from engine.story_memory import MemoryStore
from engine.memory_retirement import MemoryRetirement
from engine.memory_extraction import MemoryExtractor
from engine.memory_readiness import MemoryReadiness
from engine.rebuild_review import RebuildReview


def uid(): return uuid.uuid4().hex


class RetirementTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name); self.lib=Library(self.root/'library')
        self.p=self.lib.create_project('撤回夹具'); self.b=self.lib.list_projects()[0]['branch_id']
        self.c=self.lib.create_chapter(self.p,'铜符'); self.v=self.lib.add_version(self.p,self.c,'甲有铜符。'.encode())
        self.lib.accept(self.p,self.c,self.v['id'],base_revision=0,expected_current_version=None,
            candidate_hash=self.v['content_hash'],review={'decision':'approved','reviewer':'author','reviewed_hash':self.v['content_hash']},
            request_id=uid(),author_confirmed=True)
        self.hero={'id':uid(),'kind':'entity','entity_type':'character','name':'甲'}
        source={'story':{'axis':'main','start':1,'end':None,'label':'开篇'},'narrative':{'chapter':1,'scene':1},
                'evidence':{'chapter_id':self.c,'version_id':self.v['id'],'text_hash':self.v['content_hash'],'start':0,'end':1,'exact_quote':'甲'}}
        self.fact={**source,'id':uid(),'kind':'assertion','subject_id':self.hero['id'],'predicate':'持有','value':'铜符',
                   'object_id':None,'qualifiers':[],'polarity':'positive','claim_mode':'objective','review_status':'confirmed'}
        self.event={**source,'id':uid(),'kind':'event','description':'使用铜符','affected_entities':[self.hero['id']],
                    'preconditions':[self.fact['id']],'additions':[],'closures':[],'after_events':[]}
        self.knowledge={**source,'id':uid(),'kind':'knowledge','character_id':self.hero['id'],'assertion_id':self.fact['id'],
                        'mode':'known','acquired_event':self.event['id'],'transmission_source':None}
        self.memory=MemoryStore(self.lib); self.service=MemoryRetirement(self.lib)
        self.apply([self.hero,self.fact,self.event,self.knowledge])

    def apply(self,records):
        state=self.memory.state(self.p,self.b)
        return self.memory.apply_delta(self.p,self.b,{'schema_version':'0.1.0','request_id':uid(),
            'base_revision':state['base_revision'],'expected_memory_revision':state['memory_revision'],'records':records},author_confirmed=True)

    def request(self,roots=None):
        preview=self.service.preview(self.p,self.b,roots or [self.fact['id']]); state=preview['snapshot']
        return {'request_id':uid(),'epoch':state['epoch'],'base_revision':state['manuscript_revision'],
                'expected_memory_revision':state['memory_revision'],'roots':preview['roots'],
                'preview_hash':preview['preview_hash'],'reason':'撤回错误的持有设定与相关依赖'}

    def withdraw(self,request=None):
        return self.service.withdraw(self.p,self.b,request or self.request(),author_confirmed=True)

    def query(self,revision):
        return self.memory.query(self.p,self.b,{'memory_revision':revision,'base_revision':1,'story_axis':'main','story_at':2,
            'narrative':{'chapter':1,'scene':1},'policy':'author_audit','character_id':None,'entity_ids':[self.hero['id']]})

    def test_preview_transitive_closure_and_historical_projection(self):
        preview=self.service.preview(self.p,self.b,[self.fact['id']])
        self.assertEqual({r['record_id'] for r in preview['affected']},{self.fact['id'],self.event['id'],self.knowledge['id']})
        before=self.query(1); receipt=self.withdraw()
        self.assertEqual(receipt['revision'],2)
        self.assertEqual(self.query(1),before)
        self.assertEqual(self.query(2)['facts'],[]); self.assertEqual(self.query(2)['knowledge'],[])
        self.assertEqual(self.memory.record(self.p,self.b,self.fact['id'])['payload'],self.fact)
        self.assertEqual(self.memory.record(self.p,self.b,self.fact['id'])['withdrawal']['revision'],2)
        self.assertEqual(self.lib.read_version(self.p,self.c,self.v['id']),'甲有铜符。'.encode())

    def test_confirm_full_preview_and_lost_ack(self):
        request=self.request()
        with self.assertRaises(LibraryError): self.service.withdraw(self.p,self.b,request)
        with self.assertRaises(RevisionConflict): self.withdraw({**request,'preview_hash':'0'*64})
        receipt=self.withdraw(request); state=MemoryReadiness(self.lib).state(self.p,self.b)
        self.assertEqual(self.withdraw(request),receipt)
        self.assertEqual(MemoryReadiness(self.lib).state(self.p,self.b),state)
        with self.assertRaises(RevisionConflict): self.withdraw({**request,'reason':'更换理由'})

    def test_event_withdrawal_includes_produced_facts_and_their_dependents(self):
        produced={**self.fact,'id':uid(),'value':'新铜符'}
        producer={**self.event,'id':uid(),'preconditions':[],'additions':[produced['id']]}
        knowledge={**self.knowledge,'id':uid(),'assertion_id':produced['id']}
        self.apply([produced,producer,knowledge])
        preview=self.service.preview(self.p,self.b,[producer['id']])
        affected={r['record_id'] for r in preview['affected']}
        self.assertEqual(affected,{producer['id'],produced['id'],knowledge['id']})
        self.withdraw(self.request([producer['id']]))
        self.assertNotIn(produced['id'],{f['id'] for f in self.query(3)['facts']})
        self.assertIsNone(self.memory.record(self.p,self.b,self.fact['id'])['withdrawal'])

    def test_closed_state_is_included_in_author_review_when_closing_event_is_withdrawn(self):
        closing={**self.event,'id':uid(),'preconditions':[],'closures':[self.fact['id']]}
        self.apply([closing])
        preview=self.service.preview(self.p,self.b,[closing['id']])
        self.assertIn(self.fact['id'],{r['record_id'] for r in preview['affected']})
        self.assertIsNone(self.memory.record(self.p,self.b,self.fact['id'])['withdrawal'])

    def test_new_dependent_requires_preview_again(self):
        request=self.request()
        another={**self.event,'id':uid()}; self.apply([another])
        with self.assertRaises(RevisionConflict): self.withdraw(request)
        self.assertIsNone(self.memory.record(self.p,self.b,self.fact['id'])['withdrawal'])

    def test_withdrawn_dependencies_and_extraction_sources_are_rejected(self):
        self.withdraw()
        with self.assertRaises(LibraryError): self.apply([{**self.event,'id':uid()}])
        with self.assertRaises(LibraryError):
            MemoryExtractor(self.lib).prepare(self.p,self.b,self.c,self.v['id'],existing_ids=[self.fact['id']])
        replacement={**self.fact,'id':uid(),'value':'木牌'}; self.apply([replacement])
        self.assertEqual([f['id'] for f in self.query(3)['facts']],[replacement['id']])

    def test_failure_rolls_back_batch_withdrawals_and_epoch(self):
        before=MemoryReadiness(self.lib).state(self.p,self.b)
        with patch('engine.memory_retirement.invalidate',side_effect=RuntimeError('fault')):
            with self.assertRaises(RuntimeError): self.withdraw()
        self.assertEqual(MemoryReadiness(self.lib).state(self.p,self.b),before)
        self.assertIsNone(self.memory.record(self.p,self.b,self.fact['id'])['withdrawal'])

    def test_rebuild_report_excludes_withdrawn_sources_but_not_prose(self):
        changed=self.lib.add_version(self.p,self.c,'甲没有铜符。'.encode(),parent_id=self.v['id'])
        self.lib.accept(self.p,self.c,changed['id'],base_revision=1,expected_current_version=self.v['id'],
            candidate_hash=changed['content_hash'],review={'decision':'approved','reviewer':'author','reviewed_hash':changed['content_hash']},
            request_id=uid(),author_confirmed=True)
        gate=MemoryReadiness(self.lib); review=RebuildReview(self.lib)
        self.assertTrue(review.report(self.p,self.b,epoch=gate.state(self.p,self.b)['epoch'])['source_findings'])
        self.withdraw()
        report=review.report(self.p,self.b,epoch=gate.state(self.p,self.b)['epoch'])
        self.assertEqual(report['source_findings'],[]); self.assertFalse(report['coverage_complete'])

    def test_scope_strictness_and_immutable_backup(self):
        with self.assertRaises(LibraryError): self.service.preview(self.p,self.b,[self.fact['id'],self.fact['id']])
        with self.assertRaises(LibraryError): self.service.preview(uid(),self.b,[self.fact['id']])
        with self.assertRaises(LibraryError): self.withdraw({**self.request(),'epoch':True})
        self.withdraw()
        with self.lib.connection() as db:
            with self.assertRaises(sqlite3.IntegrityError): db.execute('DELETE FROM memory_retirements')
        create_backup(self.lib.directory,self.root/'backup')
        self.assertEqual(verify_backup(self.root/'backup')['memory_retirements'],3)
        restore_backup(self.root/'backup',self.root/'restored')
        restored=MemoryStore(Library(self.root/'restored'))
        self.assertEqual(restored.record(self.p,self.b,self.fact['id']),self.memory.record(self.p,self.b,self.fact['id']))

    def test_v9_explicit_migration_preserves_history(self):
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
            db.execute('DROP TABLE memory_retirements'); db.execute('PRAGMA user_version=9')
        with self.assertRaises(SchemaError): Library(self.lib.directory)
        Library(self.lib.directory,upgrade=True)
        self.assertEqual(verify_backup(next((self.lib.directory/'schema-backups').iterdir()))['schema_version'],9)
        self.assertEqual(len(self.query(1)['facts']),1)

    def test_cli_preview_and_confirm(self):
        def run(command,path,*extra):
            result=subprocess.run([sys.executable,'-m','engine.library_cli','--directory',str(self.lib.directory),
                command,self.p,self.b,str(path),*extra],capture_output=True,encoding='utf-8',timeout=30)
            return result.returncode,json.loads(result.stdout)
        path=self.root/'request.json'; path.write_text(json.dumps([self.fact['id']]),encoding='utf-8')
        code,preview=run('memory-withdraw-preview',path); self.assertEqual(code,0)
        request=self.request(); self.assertEqual(preview['preview_hash'],request['preview_hash'])
        path.write_text(json.dumps(request,ensure_ascii=False),encoding='utf-8')
        self.assertEqual(run('memory-withdraw',path)[0],1)
        self.assertEqual(run('memory-withdraw',path,'--confirm-author')[0],0)


if __name__=='__main__': unittest.main()
