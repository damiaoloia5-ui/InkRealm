import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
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

import httpx

from engine.library import Library, LibraryError, RevisionConflict, SchemaError, DDL, ACCEPTANCE_DDL, DRAFT_DDL, SCHEMA_VERSION
from engine.preference_schema import PREFERENCE_DDL
from engine.document_schema import DOCUMENT_DDL
from engine.memory_schema import MEMORY_DDL
from engine.library_backup import create_backup, verify_backup, restore_backup
from engine.plans import PlanStore
from engine.story_memory import MemoryStore
from engine.skill_registry import SkillRegistry
from engine.skill_outputs import validate_output, OutputError
from engine.skill_runtime import SkillRuntime
from engine.skill_execution import SkillExecution
from engine.model_adapter import SubscriptionTextAdapter
from tests.test_skill_execution import SubscriptionPolicyFixture, StreamFixture

ROOT=Path(__file__).resolve().parents[1]
def uid(): return uuid.uuid4().hex


def fixture_plan(chosen=True):
    return {'title':'旧宅来信','audience':'喜欢悬疑与亲情冲突的读者',
        'directions':[{'id':'direction-a','title':'回来的人','premise':'甲替父亲偿债时收到父亲的来信。',
            'reader_promise':'追查债务时逐渐理解父亲的隐瞒。','central_conflict':'救父亲须先让债主失去证据。',
            'emotional_cost':'救人意味着牺牲自己求证真相的机会。'}],
        'chosen_direction_id':'direction-a' if chosen else None,
        'arcs':[{'id':'arc-a','title':'来信','narrative':'甲不相信来信，却因母亲认出笔迹而前往旧宅。',
            'turning_points':['母亲要求烧信，甲第一次隐瞒母亲。']}] if chosen else [],
        'chapters':[{'id':'chapter-a','position':1,'arc_id':'arc-a','title':'信的背面',
            'narrative':'甲藏起来信，与母亲争吵，决定独自回旧宅。',
            'scene_beats':['甲想套出母亲认识寄信人的证据，母亲转而追问债款。'],
            'depends_on':[]}] if chosen else [],
        'protected_constraints':['父亲的身份不能在第一章揭示。'],'unresolved':[]}


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.lib=Library(self.root/'library')
        self.project=self.lib.create_project('合成规划')
        self.branch=self.lib.list_projects()[0]['branch_id']
        self.store=PlanStore(self.lib)

    def save(self,content=None,**changes):
        state=self.store.state(self.project,self.branch)
        args={'version_id':uid(),'parent_id':None,'expected_plan_revision':state['revision'],
            'expected_manuscript_revision':state['manuscript_revision'],'content':content or fixture_plan(),**changes}
        return self.store.save(self.project,self.branch,**args)

    def select_args(self,version_id):
        state=self.store.state(self.project,self.branch)
        return {'version_id':version_id,'expected_plan_revision':state['revision'],
            'expected_current_version':state['version_id'],'expected_manuscript_revision':state['manuscript_revision'],
            'request_id':uid(),'author_confirmed':True}

    def select(self,version_id): return self.store.select(self.project,self.branch,**self.select_args(version_id))

    def reference(self,version):
        return self.store.generation_reference(self.project,self.branch,version_id=version['id'],
            expected_plan_revision=self.store.state(self.project,self.branch)['revision'],chapter_node_id='chapter-a')

    def test_versions_are_candidates_and_do_not_change_memory_or_manuscript(self):
        before=MemoryStore(self.lib).state(self.project,self.branch)
        version=self.save()
        self.assertIsNone(self.store.state(self.project,self.branch)['version_id'])
        self.assertFalse(version['is_canon'])
        self.select(version['id'])
        self.assertEqual(before,MemoryStore(self.lib).state(self.project,self.branch))
        self.assertEqual(len(self.store.versions(self.project,self.branch)),1)
        self.assertIn('甲藏起来信',version['narrative_view'])

    def test_save_idempotency_and_payload_conflict(self):
        version_id=uid()
        first=self.save(version_id=version_id)
        self.assertEqual(first,self.save(version_id=version_id))
        content=fixture_plan(); content['title']='不同标题'
        with self.assertRaises(RevisionConflict): self.save(content,version_id=version_id)

    def test_selection_requires_confirmation_and_retry_preserves_receipt(self):
        version=self.save(); args=self.select_args(version['id'])
        with self.assertRaises(LibraryError): self.store.select(self.project,self.branch,**{**args,'author_confirmed':False})
        first=self.store.select(self.project,self.branch,**args)
        self.assertEqual(first,self.store.select(self.project,self.branch,**args))
        with self.assertRaises(RevisionConflict):
            self.store.select(self.project,self.branch,**{**args,'version_id':None})

    def test_concurrent_selection_has_one_winner(self):
        versions=[self.save(),self.save()]
        args=[self.select_args(version['id']) for version in versions]
        def run(request):
            try: self.store.select(self.project,self.branch,**request); return 'selected'
            except RevisionConflict: return 'conflict'
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(run,args))
        self.assertCountEqual(results,['selected','conflict'])

    def test_local_edit_preserves_parent_and_derived_narrative_view(self):
        version=self.save(); self.select(version['id'])
        revised=self.store.revise(self.project,self.branch,parent_id=version['id'],version_id=uid(),
            expected_plan_revision=1,expected_manuscript_revision=0,
            replacements=[{'path':['chapters',0,'narrative'],'old':version['content']['chapters'][0]['narrative'],
                'text':'甲坦白收信，母亲却拒绝承认笔迹。'}])
        self.assertIn('甲坦白收信',revised['narrative_view'])
        self.assertIn('甲藏起来信',self.store.version(self.project,self.branch,version['id'])['narrative_view'])
        self.assertEqual(self.store.state(self.project,self.branch)['version_id'],version['id'])

    def test_failed_patch_is_atomic_and_cannot_change_ids(self):
        version=self.save()
        for replacement in ({'path':['chapters',0,'narrative'],'old':'错误','text':'新'},
                            {'path':['chapters',-1,'narrative'],'old':'错误','text':'新'},
                            {'path':['chapters',0,'id'],'old':'chapter-a','text':'chapter-b'},
                            {'path':['chapters',True,'narrative'],'old':'错误','text':'新'}):
            with self.assertRaises(LibraryError):
                self.store.revise(self.project,self.branch,parent_id=version['id'],version_id=uid(),
                    expected_plan_revision=0,expected_manuscript_revision=0,replacements=[replacement])
        self.assertEqual(len(self.store.versions(self.project,self.branch)),1)

    def test_invalid_nodes_forward_dependency_and_order_are_rejected(self):
        invalid=[]
        data=fixture_plan(); data['chosen_direction_id']='missing'; invalid.append(data)
        data=fixture_plan(); data['chapters'][0]['arc_id']='missing'; invalid.append(data)
        data=fixture_plan(); data['chapters'][0]['depends_on']=['chapter-a']; invalid.append(data)
        data=fixture_plan(); data['chapters'][0]['id']='arc-a'; invalid.append(data)
        data=fixture_plan(); data['chapters'][0]['position']=True; invalid.append(data)
        for content in invalid:
            with self.assertRaises(LibraryError): self.save(content)

    def test_reference_binds_selected_plan_and_is_not_fact(self):
        version=self.save()
        with self.assertRaises(RevisionConflict): self.reference(version)
        self.select(version['id']); reference=self.reference(version)
        self.assertEqual(reference['status'],'planned_not_occurred')
        self.assertFalse(reference['generation_authorized'])
        self.assertTrue(self.store.recheck_reference(reference))
        self.select(None)
        with self.assertRaises(RevisionConflict): self.store.recheck_reference(reference)

    def test_unresolved_or_unselected_direction_blocks_generation_reference(self):
        for content in (fixture_plan(False),{**fixture_plan(),'unresolved':['母亲为什么不肯承认？']}):
            version=self.save(content); self.select(version['id'])
            with self.assertRaises(LibraryError): self.reference(version)

    def test_manuscript_change_invalidates_existing_reference_not_plan_history(self):
        version=self.save(); self.select(version['id']); reference=self.reference(version)
        chapter=self.lib.create_chapter(self.project,'第一章')
        text=self.lib.add_version(self.project,chapter,'甲收信。'.encode())
        self.lib.accept(self.project,chapter,text['id'],base_revision=0,expected_current_version=None,
            candidate_hash=text['content_hash'],review={'reviewer':'author','decision':'approved','reviewed_hash':text['content_hash']},
            request_id=uid(),author_confirmed=True)
        with self.assertRaises(RevisionConflict): self.store.recheck_reference(reference)
        self.assertEqual(self.reference(version)['manuscript_revision'],1)
        self.assertEqual(self.store.version(self.project,self.branch,version['id'])['base_manuscript_revision'],0)

    def test_cross_project_parent_and_selection_denied(self):
        version=self.save()
        other=self.lib.create_project('其他作品')
        branch=next(item['branch_id'] for item in self.lib.list_projects() if item['id']==other)
        with self.assertRaises(LibraryError): self.store.version(other,branch,version['id'])
        with self.assertRaises(LibraryError): self.store.save(other,branch,version_id=uid(),parent_id=version['id'],
            expected_plan_revision=0,expected_manuscript_revision=0,content=fixture_plan())

    def test_plans_backup_restore_and_immutable_sql_history(self):
        version=self.save(); self.select(version['id'])
        with self.lib.connection() as db:
            with self.assertRaises(sqlite3.IntegrityError): db.execute('UPDATE plan_versions SET payload=?',('{}',))
        package=self.root/'backup'; create_backup(self.lib.directory,package)
        info=verify_backup(package)
        self.assertEqual((info['schema_version'],info['plan_versions'],info['plan_selections']),(SCHEMA_VERSION,1,1))
        restored=self.root/'restored'; restore_backup(package,restored)
        self.assertEqual(PlanStore(Library(restored)).state(self.project,self.branch),self.store.state(self.project,self.branch))

    def test_v6_explicit_migration_backup_and_atomic_failure(self):
        old=self.root/'v6'; old.mkdir()
        with closing(sqlite3.connect(old/'library.sqlite3')) as db:
            for sql in DDL+ACCEPTANCE_DDL+DRAFT_DDL+PREFERENCE_DDL+DOCUMENT_DDL+MEMORY_DDL: db.execute(sql)
            db.execute('INSERT INTO projects VALUES (?,?,?,0)',(self.project,'old',self.branch))
            db.execute('PRAGMA user_version=6'); db.commit()
        with self.assertRaises(SchemaError): Library(old)
        with patch('engine.library.PLAN_DDL',['CREATE TABLE incomplete(id)','INVALID SQL']):
            with self.assertRaises(sqlite3.Error): Library(old,upgrade=True)
        with closing(sqlite3.connect(old/'library.sqlite3')) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0],6)
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='incomplete'").fetchone())
        self.assertEqual(verify_backup(next((old/'schema-backups').iterdir()))['schema_version'],6)
        upgraded=PlanStore(Library(old,upgrade=True))
        self.assertEqual(upgraded.state(self.project,self.branch)['revision'],0)

    def test_plan_cli_flow(self):
        file=self.root/'request.json'
        def run(command,request=None,*flags):
            args=[sys.executable,'-m','engine.library_cli','--directory',str(self.lib.directory),command,self.project,self.branch]
            if request is not None: file.write_text(json.dumps(request),encoding='utf-8'); args.append(str(file))
            result=subprocess.run(args+list(flags),cwd=ROOT,capture_output=True)
            return result.returncode,json.loads(result.stdout)
        version_id=uid()
        result=run('plan-save',{'version_id':version_id,'parent_id':None,'expected_plan_revision':0,
            'expected_manuscript_revision':0,'content':fixture_plan()})
        self.assertEqual(result[0],0,result)
        args=self.select_args(version_id); args.pop('author_confirmed')
        self.assertEqual(run('plan-select',args)[0],1)
        self.assertEqual(run('plan-select',args,'--confirm-author')[0],0)
        self.assertEqual(run('plan-state')[1]['version_id'],version_id)


class PlanningSkillTests(unittest.TestCase):
    def test_brainstorm_cannot_select_direction_or_expand_before_author_choice(self):
        basis={'seed':'一封父亲来信','audience':fixture_plan()['audience']}
        result=validate_output('story-planning',json.dumps({'plan_candidate':fixture_plan(False)}),planning_input=basis)
        self.assertFalse(result.record['acceptance_allowed'])
        with self.assertRaises(OutputError):
            validate_output('story-planning',json.dumps({'plan_candidate':fixture_plan()}),planning_input=basis)
        candidate=fixture_plan(); candidate['chosen_direction_id']=None
        with self.assertRaises(OutputError): validate_output('story-planning',json.dumps({'plan_candidate':candidate}),planning_input=basis)

    def test_outline_preserves_chosen_promise_audience_and_locked_constraints(self):
        content=fixture_plan()
        basis={'seed':'续列近期章纲','audience':content['audience'],'current_plan':content}
        validate_output('story-planning',json.dumps({'plan_candidate':content}),planning_input=basis)
        for path in ('audience','protected_constraints','promise'):
            candidate=copy.deepcopy(content)
            if path=='promise': candidate['directions'][0]['premise']='另一件事'
            else: candidate[path]='另一类读者' if path=='audience' else []
            with self.assertRaises(OutputError): validate_output('story-planning',json.dumps({'plan_candidate':candidate}),planning_input=basis)

    def test_skill_execution_remains_candidate_and_persists_proposal(self):
        with tempfile.TemporaryDirectory() as temp:
            registry=SkillRegistry(ROOT); runtime=SkillRuntime(Path(temp)/'runtime')
            versions=runtime.register(registry)
            key=next(item['key'] for item in versions if item['skill_id']=='story-planning')
            profile=runtime.authorize(registry,project_id='project',task_types=['story_planning'],models=['fixture-model'],
                skill_keys=[key],max_calls=1,max_input_tokens=20000,confirmed=True)
            context=registry.prepare('story_planning',{'seed':'父亲来信','audience':fixture_plan()['audience'],'author_constraints':[]})
            raw=json.dumps({'plan_candidate':fixture_plan(False)},ensure_ascii=False)
            adapter=SubscriptionTextAdapter(transport=httpx.MockTransport(lambda req:httpx.Response(200,
                headers={'content-type':'text/event-stream'},stream=StreamFixture(raw))))
            execution=SkillExecution(runtime,registry,SubscriptionPolicyFixture(),adapter,context,profile_id=profile,
                project_id='project',model='fixture-model',run_id='run-1',request_key='request-1',estimated_input=2048)
            async def run(): return [event async for event in execution.stream()]
            events=asyncio.run(run())
            self.assertTrue(events[-1]['experiment_eligible'])
            self.assertFalse(events[-1]['acceptance_allowed'])
            self.assertIsNone(events[-1]['proposal']['output']['plan_candidate']['chosen_direction_id'])


if __name__=='__main__': unittest.main()
