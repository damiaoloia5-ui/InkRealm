import copy
import json
import sqlite3
import subprocess
import sys
import unittest
from unittest.mock import patch

from engine.library import Library, LibraryError, RevisionConflict, SchemaError
from engine.library_backup import create_backup, verify_backup, restore_backup
from engine.memory_replay import MemoryReplay, replay_records
from engine.memory_release import MemoryRelease
from engine.memory_readiness import MemoryReadiness
from engine.rebuild_review import RebuildReview
from engine.context_builder import ContextBuilder, ContextBlocked
from tests import test_memory_retirement as retirement_fixture
from tests.test_memory_retirement import uid


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.f=retirement_fixture.RetirementTests(); self.f.setUp(); self.addCleanup(self.f.doCleanups)
        self.lib=self.f.lib; self.p=self.f.p; self.b=self.f.b
        self.gate=MemoryReadiness(self.lib); self.review=RebuildReview(self.lib)
        self.replay=MemoryReplay(self.lib); self.release=MemoryRelease(self.lib)

    def epoch(self): return self.gate.state(self.p,self.b)['epoch']

    def reviewed(self):
        scope=self.review.prepare(self.p,self.b,epoch=self.epoch(),chapter_id=self.f.c,start=0,end=len('甲有铜符。'))['scope']
        data={'request_id':uid(),'scope':scope,'supersedes':None,'memory_review':'checked',
              'continuity_review':'checked','note':'作者复核全部选区和事件前提。','unresolved':[],'resolution_note':None}
        self.review.submit(self.p,self.b,data,author_confirmed=True)
        return data

    def request(self):
        replay=self.replay.run(self.p,self.b,epoch=self.epoch())
        return {'request_id':uid(),'epoch':self.epoch(),'replay_hash':replay['replay_hash'],'author_note':'确认本次重建审查结论。'}

    def publish(self,request=None):
        return self.release.publish(self.p,self.b,request or self.request(),author_confirmed=True)

    def records(self): return {r['id']:copy.deepcopy(r) for r in (self.f.hero,self.f.fact,self.f.event,self.f.knowledge)}

    def test_review_then_replay_then_author_publish(self):
        self.assertFalse(self.replay.run(self.p,self.b,epoch=self.epoch())['publishable'])
        with self.assertRaises(LibraryError): self.publish()
        self.reviewed()
        result=self.replay.run(self.p,self.b,epoch=self.epoch())
        self.assertEqual(result['issues'],[]); self.assertTrue(result['publishable'])
        self.assertIn(self.f.fact['id'],result['active_facts']['main'])
        request=self.request()
        with self.assertRaises(LibraryError): self.release.publish(self.p,self.b,request)
        receipt=self.publish(request)
        state=self.gate.require_ready(self.p,self.b)
        self.assertTrue(state['memory_ready']); self.assertFalse(state['generation_ready'])
        self.assertEqual(self.publish(request),receipt)

    def test_changed_review_revokes_ready_and_rejects_old_snapshot(self):
        review=self.reviewed(); self.publish(); snapshot=self.gate.state(self.p,self.b)
        changed={**review,'request_id':uid(),'supersedes':review['request_id'],'note':'补充复查。'}
        self.review.submit(self.p,self.b,changed,author_confirmed=True)
        with self.assertRaises(RevisionConflict): self.gate.recheck(snapshot)
        with self.assertRaises(LibraryError): self.gate.require_ready(self.p,self.b)
        self.publish(); self.assertTrue(self.gate.state(self.p,self.b)['memory_ready'])

    def test_context_ready_check_is_bound_to_current_release(self):
        self.reviewed(); self.publish()
        state=self.f.memory.state(self.p,self.b)
        request={'query':{'base_revision':state['base_revision'],'memory_revision':state['memory_revision'],
            'story_axis':'main','story_at':2,'narrative':{'chapter':1,'scene':1},'policy':'author_audit',
            'character_id':None,'entity_ids':[self.f.hero['id']]},
            'scene':{'goal':'使用铜符','entity_ids':[self.f.hero['id']],'actions':[]},'author_constraints':[],
            'required_record_ids':[],'rules':[],'optional_excerpts':[],
            'budget':{'window_tokens':32000,'input_tokens':24000,'output_tokens':6000,'overhead_tokens':1000,'safety_tokens':1000}}
        builder=ContextBuilder(self.lib); pack=builder.build(self.p,self.b,request)
        self.assertTrue(builder.require_memory_ready(pack)['memory_ready'])
        with self.assertRaises(ContextBlocked): pack.require_dispatch()
        self.f.withdraw()
        with self.assertRaises(RevisionConflict): builder.require_memory_ready(pack)

    def test_changed_memory_and_checkpoint_revoke_ready(self):
        self.reviewed(); self.publish()
        self.gate.checkpoint(self.p,self.b,epoch=self.epoch(),expected_seq=0,status='needs_input',checkpoint={'reason':'发现新疑点'})
        self.assertFalse(self.gate.state(self.p,self.b)['memory_ready'])
        with self.assertRaises(LibraryError): self.publish()
        self.gate.checkpoint(self.p,self.b,epoch=self.epoch(),expected_seq=1,status='rebuilding',checkpoint={})
        self.publish(); self.f.withdraw()
        self.assertFalse(self.gate.state(self.p,self.b)['memory_ready'])

    def test_hash_conflict_and_changed_request_do_not_publish(self):
        self.reviewed(); request=self.request()
        with self.assertRaises(RevisionConflict): self.publish({**request,'replay_hash':'f'*64})
        receipt=self.publish(request)
        with self.assertRaises(RevisionConflict): self.publish({**request,'author_note':'更换声明'})
        self.assertEqual(receipt['evidence']['request'],request)

    def test_closed_precondition_blocks_later_event(self):
        records=self.records(); close={**copy.deepcopy(self.f.event),'id':uid(),'preconditions':[],
            'closures':[self.f.fact['id']],'story':{**self.f.event['story'],'start':2}}
        later={**copy.deepcopy(self.f.event),'id':uid(),'after_events':[close['id']],
               'story':{**self.f.event['story'],'start':3}}
        records.update({close['id']:close,later['id']:later})
        result=replay_records(records)
        self.assertTrue(any(i['record_id']==later['id'] and i['reason']=='precondition_not_active' for i in result['issues']))
        self.assertNotIn(later['id'],result['applied_events'])

    def test_same_time_effects_require_order_unknown_time_and_proposed_are_not_facts(self):
        records=self.records(); close={**copy.deepcopy(self.f.event),'id':uid(),'preconditions':[], 'closures':[self.f.fact['id']]}
        records[close['id']]=close
        self.assertIn('same_time_order_needs_review',{i['reason'] for i in replay_records(records)['issues']})
        records=self.records(); records[self.f.fact['id']]['review_status']='proposed'
        self.assertIn('precondition_not_active',{i['reason'] for i in replay_records(records)['issues']})
        records=self.records(); records[self.f.event['id']]['story'].update(axis=None,start=None)
        reasons={i['reason'] for i in replay_records(records)['issues']}
        self.assertIn('unknown_story_time',reasons); self.assertIn('acquisition_event_not_applied',reasons)

    def test_explicit_same_time_order_and_opposite_facts(self):
        records=self.records(); close={**copy.deepcopy(self.f.event),'id':uid(),'preconditions':[],
            'closures':[self.f.fact['id']],'after_events':[self.f.event['id']]}
        records[close['id']]=close
        self.assertEqual(replay_records(records)['issues'],[])
        records=self.records(); opposite={**copy.deepcopy(self.f.fact),'id':uid(),'polarity':'negative'}
        records[opposite['id']]=opposite
        self.assertIn('opposite_active_assertions',{i['reason'] for i in replay_records(records)['issues']})

    def test_replay_is_metadata_only_and_stale_report_cannot_publish(self):
        self.reviewed(); request=self.request()
        with patch.object(self.lib,'read_blob',side_effect=AssertionError('must not reread manuscript')):
            self.replay.run(self.p,self.b,epoch=self.epoch())
        self.f.apply([{'id':uid(),'kind':'entity','entity_type':'place','name':'新地点'}])
        with self.assertRaises(LibraryError): self.publish(request)

    def test_ready_release_backup_restore_and_immutable(self):
        self.reviewed(); self.publish()
        with self.lib.connection() as db:
            with self.assertRaises(sqlite3.IntegrityError): db.execute('DELETE FROM memory_ready_releases')
        create_backup(self.lib.directory,self.f.root/'ready-backup')
        self.assertEqual(verify_backup(self.f.root/'ready-backup')['memory_ready_releases'],1)
        restore_backup(self.f.root/'ready-backup',self.f.root/'restored')
        restored=MemoryReadiness(Library(self.f.root/'restored'))
        self.assertEqual(restored.state(self.p,self.b),self.gate.state(self.p,self.b))

    def test_v10_migration_does_not_invent_ready(self):
        with self.lib.connection() as db:
            from tests.article_schema_fixture import restore_v16_version_table
            restore_v16_version_table(db)
            for table in ('longform_acceptances','longform_outputs','longform_events','longform_sources','longform_batches','detection_attempt_reports','detection_outcomes','detection_attempts','detection_groups'):
                db.execute('DROP TABLE ' + table)
            db.execute('DROP TABLE detection_reports')
            db.execute('DROP TABLE refinement_acceptances')
            db.execute('DROP TABLE refinement_candidates')
            db.execute('DROP TABLE scene_candidates')
            db.execute('DROP TABLE memory_ready_releases'); db.execute('PRAGMA user_version=10')
        with self.assertRaises(SchemaError): Library(self.lib.directory)
        upgraded=Library(self.lib.directory,upgrade=True)
        self.assertFalse(MemoryReadiness(upgraded).state(self.p,self.b)['memory_ready'])
        self.assertEqual(verify_backup(next((self.lib.directory/'schema-backups').iterdir()))['schema_version'],10)

    def test_cli_replay_and_explicit_publish(self):
        self.reviewed()
        def run(*args):
            result=subprocess.run([sys.executable,'-m','engine.library_cli','--directory',str(self.lib.directory),*args],
                                  capture_output=True,encoding='utf-8',timeout=30)
            return result.returncode,json.loads(result.stdout)
        code,result=run('rebuild-replay',self.p,self.b,'--epoch',str(self.epoch()))
        self.assertEqual(code,0); self.assertTrue(result['publishable'])
        path=self.f.root/'publish.json'; path.write_text(json.dumps(self.request(),ensure_ascii=False),encoding='utf-8')
        self.assertEqual(run('rebuild-publish',self.p,self.b,str(path))[0],1)
        self.assertEqual(run('rebuild-publish',self.p,self.b,str(path),'--confirm-author')[0],0)


if __name__=='__main__': unittest.main()
