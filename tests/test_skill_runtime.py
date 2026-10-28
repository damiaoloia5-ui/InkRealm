from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import threading
import unittest

from engine.skill_registry import SkillError, SkillRegistry
from engine.skill_runtime import SkillRuntime

ROOT = Path(__file__).resolve().parents[1]


class SkillRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        shutil.copytree(ROOT/'skills', self.root/'skills')
        shutil.copytree(ROOT/'research', self.root/'research')
        self.registry = SkillRegistry(self.root)
        self.runtime = SkillRuntime(self.root/'runtime')
        rows = self.runtime.register(self.registry)
        self.key = next(row['key'] for row in rows if row['skill_id']=='character-voice')
        self.context = self.registry.prepare('scene_design', {'scene':'fixture','character_knowledge':[],
            'relationship_state':[], 'author_constraints':[]})

    def authorize(self, **changes):
        args = {'project_id':'project-1','task_types':['scene_design'],'models':['fixture-model'],
            'skill_keys':[self.key], 'max_calls':3,'max_input_tokens':1000,'confirmed':True, **changes}
        return self.runtime.authorize(self.registry, **args)

    def reserve(self, profile, **changes):
        args = {'profile_id':profile,'project_id':'project-1','model':'fixture-model', 'run_id':'run-1',
                'request_key':'request-1','estimated_input':128, **changes}
        return self.runtime.reserve(self.registry,self.context,**args)

    def test_import_is_candidate_not_automatically_executable(self):
        self.assertTrue(all(row['activation']=='candidate' and row['evaluation']=='not_run' for row in self.runtime.versions()))
        with self.assertRaises(SkillError): self.reserve('missing-profile')
        with self.assertRaises(SkillError): self.authorize(confirmed=False)
        self.assertTrue(all(row['activation']=='candidate' for row in self.runtime.versions()))

    def test_authorize_restart_and_unchanged_catalog(self):
        original = (self.root/'skills/catalog.json').read_bytes()
        profile = self.authorize()
        restarted = SkillRuntime(self.root/'runtime')
        state = next(row for row in restarted.versions() if row['key']==self.key)
        self.assertEqual(state['activation'],'experimental')
        self.assertEqual(state['evaluation'],'not_run')
        self.assertEqual((self.root/'skills/catalog.json').read_bytes(),original)
        call = self.reserve(profile)
        restarted.dispatch(self.registry,self.context,call['id'])
        restarted.finish(call['id'],'completed',actual_input=20)
        self.assertTrue(restarted.result_eligible(self.registry,self.context,call['id']))

    def test_scope_project_model_and_task_rejected(self):
        profile = self.authorize()
        for changes in ({'project_id':'other'}, {'model':'other-model'}):
            with self.assertRaises(SkillError): self.reserve(profile,**changes)
        other = self.registry.prepare('prose_draft',self.context.record['inputs'])
        with self.assertRaises(SkillError):
            self.runtime.reserve(self.registry,other,profile_id=profile,project_id='project-1',model='fixture-model',
                run_id='run-1',request_key='request-1',estimated_input=128)

    def test_budget_shape_and_unknown_keys_rejected(self):
        for changes in ({'max_calls':True},{'max_input_tokens':0},{'models':[]},{'skill_keys':['unknown']},
                        {'models':[{}]}, {'task_types':['not-existing']}, {'skill_keys':[self.key,self.key]}):
            with self.subTest(changes=changes), self.assertRaises(SkillError): self.authorize(**changes)

    def test_idempotency_does_not_duplicate_or_change_input(self):
        profile = self.authorize()
        first = self.reserve(profile)
        self.assertEqual(self.reserve(profile)['id'],first['id'])
        with self.assertRaises(SkillError): self.reserve(profile,estimated_input=129)
        self.runtime.dispatch(self.registry,self.context,first['id'])
        with self.assertRaises(SkillError): self.runtime.dispatch(self.registry,self.context,first['id'])

    def test_shared_budget_and_per_run_limit(self):
        profile = self.authorize(max_calls=2)
        call = self.reserve(profile)
        self.runtime.dispatch(self.registry,self.context,call['id'])
        self.runtime.finish(call['id'],'completed')
        with self.assertRaises(SkillError): self.reserve(profile,request_key='second')
        another_profile = self.authorize()
        with self.assertRaises(SkillError): self.reserve(another_profile,request_key='same-run-new-profile')
        second = self.reserve(profile,request_key='second',run_id='run-2')
        self.runtime.dispatch(self.registry,self.context,second['id'])
        self.runtime.finish(second['id'],'failed')
        with self.assertRaises(SkillError): self.reserve(profile,request_key='third',run_id='run-3')

    def test_actual_overrun_blocks_future_and_unknown_is_not_zero(self):
        profile = self.authorize(max_input_tokens=200)
        call = self.reserve(profile)
        self.runtime.dispatch(self.registry,self.context,call['id'])
        self.runtime.finish(call['id'],'completed',actual_input=250)
        with self.assertRaises(SkillError): self.reserve(profile,run_id='run-2',request_key='next')

    def test_cancel_before_dispatch_releases_budget_unknown_after_does_not(self):
        profile = self.authorize(max_calls=1)
        call = self.reserve(profile)
        self.runtime.finish(call['id'],'cancelled_before_dispatch')
        second = self.reserve(profile,request_key='next')
        self.runtime.dispatch(self.registry,self.context,second['id'])
        self.runtime.finish(second['id'],'outcome_unknown')
        with self.assertRaises(SkillError): self.reserve(profile,run_id='run-2',request_key='third')
        with self.assertRaises(SkillError): self.runtime.acknowledge_interrupted(second['id'])
        self.runtime.acknowledge_interrupted(second['id'],confirmed=True)
        with self.assertRaises(SkillError): self.reserve(profile,run_id='run-2',request_key='third')

    def test_stop_between_reserve_and_dispatch(self):
        profile = self.authorize()
        call = self.reserve(profile)
        self.runtime.stop_experiment(profile)
        with self.assertRaises(SkillError): self.runtime.dispatch(self.registry,self.context,call['id'])

    def test_disable_inflight_and_reinstate_invalidates_old_authorization(self):
        profile = self.authorize()
        call = self.reserve(profile)
        self.runtime.dispatch(self.registry,self.context,call['id'])
        self.runtime.disable(self.key)
        self.runtime.finish(call['id'],'completed')
        self.assertFalse(self.runtime.result_eligible(self.registry,self.context,call['id']))
        with self.assertRaises(SkillError): self.authorize()
        with self.assertRaises(SkillError): self.runtime.reinstate_candidate(self.registry,self.key)
        self.runtime.reinstate_candidate(self.registry,self.key,confirmed=True)
        next_profile = self.authorize()
        with self.assertRaises(SkillError): self.reserve(profile,run_id='run-2',request_key='old-auth')
        self.reserve(next_profile,run_id='run-2',request_key='new-auth')

    def test_content_change_requires_new_key_and_new_authorization(self):
        profile = self.authorize()
        call = self.reserve(profile)
        path = self.root/'skills/character-voice/SKILL.md'
        path.write_text(path.read_text('utf-8')+'\n新增规则。','utf-8')
        with self.assertRaises(SkillError): self.runtime.dispatch(self.registry,self.context,call['id'])
        fresh = SkillRegistry(self.root)
        rows = self.runtime.register(fresh)
        new = [row for row in rows if row['skill_id']=='character-voice' and row['key']!=self.key]
        self.assertEqual(len(new),1)
        self.assertEqual(new[0]['activation'],'candidate')
        with self.assertRaises(SkillError): self.authorize()

    def test_parallel_reservations_have_one_winner(self):
        profile = self.authorize()
        gate = threading.Barrier(2)
        def attempt(index):
            runtime = SkillRuntime(self.root/'runtime')
            gate.wait()
            try:
                runtime.reserve(self.registry,self.context,profile_id=profile,project_id='project-1',model='fixture-model',
                    run_id=f'run-{index}',request_key=f'key-{index}',estimated_input=128)
                return 'reserved'
            except SkillError:
                return 'blocked'
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(attempt,(1,2))),['blocked','reserved'])

    def test_unknown_and_foreign_databases_are_not_migrated(self):
        foreign = self.root/'foreign'
        foreign.mkdir()
        path = foreign/'skill-runtime.sqlite3'
        with closing(sqlite3.connect(path)) as db:
            db.execute('CREATE TABLE user_data(value TEXT)')
            db.execute("INSERT INTO user_data VALUES ('preserve')")
            db.commit()
        before = path.read_bytes()
        with self.assertRaises(SkillError): SkillRuntime(foreign)
        self.assertEqual(before,path.read_bytes())
        with closing(sqlite3.connect(self.runtime.path)) as db:
            db.execute('PRAGMA user_version=99')
        with self.assertRaises(SkillError): SkillRuntime(self.root/'runtime')

    def test_lifecycle_events_immutable_and_default_blocked(self):
        profile = self.authorize()
        with closing(sqlite3.connect(self.runtime.path)) as db:
            self.assertGreater(db.execute('SELECT count(*) FROM lifecycle_events').fetchone()[0], 4)
            with self.assertRaises(sqlite3.IntegrityError): db.execute('DELETE FROM lifecycle_events')
        with self.assertRaises(SkillError): self.runtime.publish_default(self.key,evaluation='passed',confirmed=True)
        self.assertIsNotNone(profile)

    def test_missing_database_fails_closed(self):
        self.runtime.path.unlink()
        with self.assertRaises(SkillError): self.runtime.versions()
        self.assertFalse(self.runtime.path.exists())


if __name__=='__main__':
    unittest.main()
