from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid

from engine.library import Library, LibraryError, RevisionConflict, SchemaError
from engine.memory_readiness import MemoryReadiness
from engine.library_backup import create_backup, restore_backup, verify_backup
from engine.story_memory import MemoryStore


def uid(): return uuid.uuid4().hex


class ReadinessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.lib = Library(self.root/'library')
        self.p = self.lib.create_project('失效测试')
        self.branch = self.lib.list_projects()[0]['branch_id']
        self.c = self.lib.create_chapter(self.p, '第一章')
        self.v = self.lib.add_version(self.p, self.c, '赠出铜符'.encode())
        self.gate = MemoryReadiness(self.lib)

    def args(self, version):
        state = self.lib.acceptance_state(self.p, self.c)
        return dict(base_revision=state['base_revision'], expected_current_version=state['current_version'],
                    candidate_hash=version['content_hash'], request_id=uid(), author_confirmed=True,
                    review={'decision':'approved', 'reviewer':'author', 'reviewed_hash':version['content_hash']})

    def accept(self, version=None):
        version = version or self.v
        return self.lib.accept(self.p, self.c, version['id'], **self.args(version))

    def test_accept_and_withdraw_atomically_dirty_with_historical_retry(self):
        args = self.args(self.v)
        receipt = self.lib.accept(self.p, self.c, self.v['id'], **args)
        first = self.gate.state(self.p, self.branch)
        self.assertEqual((first['epoch'], first['manuscript_revision'], first['status']), (1,1,'dirty'))
        self.assertEqual(self.lib.accept(self.p, self.c, self.v['id'], **args), receipt)
        self.assertEqual(self.gate.state(self.p, self.branch), first)
        self.lib.withdraw(self.p,self.c,receipt['id'],base_revision=1,expected_current_version=self.v['id'],
                          reason='撤回赠与',request_id=uid(),author_confirmed=True)
        jobs = self.gate.jobs(self.p,self.branch)
        self.assertEqual([job['status'] for job in jobs], ['pending','superseded'])
        self.assertEqual(jobs[0]['cause'], 'manuscript_withdraw')
        self.assertEqual(jobs[0]['target_revision'], 2)

    def test_queue_failure_rolls_back_acceptance_and_formal_head(self):
        with patch('engine.library.invalidate', side_effect=RuntimeError('disk fault')):
            with self.assertRaises(RuntimeError): self.accept()
        self.assertEqual(self.lib.acceptance_state(self.p,self.c)['events'], [])
        self.assertEqual(self.gate.jobs(self.p,self.branch), [])
        self.assertEqual(self.lib.read_version(self.p,self.c,self.v['id']), '赠出铜符'.encode())

    def test_memory_change_invalidates_without_manuscript_change(self):
        self.accept()
        before = self.gate.state(self.p,self.branch)
        delta = {'schema_version':'0.1.0','base_revision':1,'expected_memory_revision':0,'request_id':uid(),
                 'records':[{'id':uid(),'kind':'entity','entity_type':'character','name':'甲'}]}
        # Reuse the public contract, including explicit author confirmation.
        store = MemoryStore(self.lib)
        store.apply_delta(self.p,self.branch,delta,author_confirmed=True)
        after = self.gate.state(self.p,self.branch)
        self.assertEqual(after['epoch'], before['epoch']+1)
        self.assertEqual(after['manuscript_revision'], before['manuscript_revision'])
        self.assertEqual(after['memory_revision'], 1)
        with self.assertRaises(RevisionConflict): self.gate.recheck(before)
        store.apply_delta(self.p,self.branch,delta,author_confirmed=True)
        self.assertEqual(self.gate.state(self.p,self.branch),after)

    def test_checkpoint_resume_lost_ack_and_concurrent_conflict(self):
        self.accept()
        args = dict(epoch=1,expected_seq=0,status='paused_budget',checkpoint={'next_chapter':1,'unresolved':[]})
        receipt = self.gate.checkpoint(self.p,self.branch,**args)
        reopened = MemoryReadiness(Library(self.root/'library'))
        self.assertEqual(reopened.checkpoint(self.p,self.branch,**args),receipt)
        with self.assertRaises(RevisionConflict):
            reopened.checkpoint(self.p,self.branch,**{**args,'checkpoint':{'next_chapter':2}})
        self.assertEqual(reopened.jobs(self.p,self.branch)[0]['checkpoint_seq'],1)
        self.assertFalse(reopened.state(self.p,self.branch)['generation_ready'])

    def test_new_epoch_blocks_old_job_and_old_snapshot(self):
        self.accept(); snapshot = self.gate.state(self.p,self.branch)
        self.gate.checkpoint(self.p,self.branch,epoch=1,expected_seq=0,status='rebuilding',checkpoint={'next_chapter':2})
        changed = self.lib.add_version(self.p,self.c,'留下铜符'.encode(),parent_id=self.v['id'])
        self.accept(changed)
        with self.assertRaises(RevisionConflict): self.gate.recheck(snapshot)
        with self.assertRaises(RevisionConflict):
            self.gate.checkpoint(self.p,self.branch,epoch=1,expected_seq=1,status='rebuilding',checkpoint={})
        self.assertEqual(self.gate.jobs(self.p,self.branch)[1]['checkpoint'], {'next_chapter':2})

    def test_drafts_and_other_projects_do_not_change_epoch(self):
        other = self.lib.create_project('另一部')
        # Locate by identity; ordering is not part of the contract.
        branch = next(p['branch_id'] for p in self.lib.list_projects() if p['id']==other)
        before = self.gate.state(other,branch)
        self.accept(); snapshot = self.gate.state(self.p,self.branch)
        self.lib.add_version(self.p,self.c,b'draft',parent_id=self.v['id'])
        self.assertEqual(self.gate.state(self.p,self.branch),snapshot)
        self.assertEqual(self.gate.state(other,branch),before)
        with self.assertRaises(LibraryError): self.gate.state(other,self.branch)

    def test_checkpoint_cannot_publish_ready_or_accept_bad_payload(self):
        self.accept()
        for changes in ({'status':'ready'},{'epoch':True},{'checkpoint':{'bad':float('nan')}},
                        {'checkpoint':{'text':'大'*65536}}):
            args = dict(epoch=1,expected_seq=0,status='needs_input',checkpoint={}); args.update(changes)
            with self.assertRaises(LibraryError): self.gate.checkpoint(self.p,self.branch,**args)
        with self.assertRaises(LibraryError): self.gate.require_ready(self.p,self.branch)
        self.assertEqual(self.gate.jobs(self.p,self.branch)[0]['checkpoint_seq'],0)

    def test_backup_restore_preserves_dirty_state_and_checkpoint(self):
        self.accept()
        self.gate.checkpoint(self.p,self.branch,epoch=1,expected_seq=0,status='failed',checkpoint={'reason':'fixture'})
        create_backup(self.lib.directory,self.root/'backup')
        self.assertEqual(verify_backup(self.root/'backup')['memory_rebuilds'],1)
        restore_backup(self.root/'backup',self.root/'restored')
        restored = MemoryReadiness(Library(self.root/'restored'))
        self.assertEqual(restored.state(self.p,self.branch),self.gate.state(self.p,self.branch))
        self.assertEqual(restored.jobs(self.p,self.branch),self.gate.jobs(self.p,self.branch))

    def test_v7_explicit_upgrade_seeds_dirty_and_keeps_full_backup(self):
        self.accept()
        # Synthetic v7 fixture: remove only new v8 tables in this temporary test library.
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
            db.execute('DROP TABLE rebuild_reviews')
            db.execute('DROP TABLE memory_rebuilds')
            db.execute('DROP TABLE branch_memory_state')
            db.execute('PRAGMA user_version=7')
        with self.assertRaises(SchemaError): Library(self.lib.directory)
        upgraded = Library(self.lib.directory,upgrade=True)
        jobs = MemoryReadiness(upgraded).jobs(self.p,self.branch)
        self.assertEqual((jobs[0]['cause'],jobs[0]['target_revision']),('migration',1))
        backups = list((self.lib.directory/'schema-backups').iterdir())
        self.assertEqual(len(backups),1)
        self.assertEqual(verify_backup(backups[0])['schema_version'],7)
        self.assertEqual(upgraded.read_version(self.p,self.c,self.v['id']),'赠出铜符'.encode())


if __name__=='__main__': unittest.main()
