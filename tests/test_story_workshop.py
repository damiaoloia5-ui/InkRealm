import asyncio
import copy
import tempfile
import unittest
from pathlib import Path
import httpx
from engine.library import Library, LibraryError
from engine.skill_registry import SkillRegistry, canonical
from engine.skill_runtime import SkillRuntime
from engine.model_adapter import SubscriptionTextAdapter
from engine.story_workshop import StoryWorkshop
from engine.workshop_contract import StoryUnit, WorkshopTask, validate_workshop
from engine.plans import PlanStore
from tests.test_scene_runner import uid, BUDGET
from tests.test_skill_execution import SubscriptionPolicyFixture, StreamFixture

ROOT=Path(__file__).resolve().parents[1]


def unit():
    text_fields=['title','entry','participation','refusal','goal','setting','information','relationship','cost','success','failure','exit','mainline','carry_in','carry_out','pacing']
    value={k:'作者安排：'+k for k in text_fields}
    value.update(id='quiet-visit',kind='relationship',rules=[],choices=['先询问对方是否愿意见面'],action_sequence=['归还借物，再询问旧事'],
        assumptions=[],unresolved=[],expected_changes=[{'id':'trust','entity_ids':[],'condition':'对方接受道歉','possible_result':'关系缓和','downstream':'仍须兑现承诺'}],
        story_time={'axis':None,'start':None,'end':None,'label':'翌日，绝对日期未知'})
    return StoryUnit.model_validate(value).model_dump()


class WorkshopTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        root=Path(self.temp.name); self.lib=Library(root/'formal-library'); self.project=self.lib.create_project('工坊测试')
        self.branch=self.lib.list_projects()[0]['branch_id']; self.registry=SkillRegistry(ROOT); self.runtime=SkillRuntime(root/'formal-runtime')
        self.rows=self.runtime.register(self.registry); self.service=StoryWorkshop(self.lib,self.registry,self.runtime)
        self.task=WorkshopTask(goal='休整时修复关系',audience='关系向读者').model_dump()

    def candidate(self, task=None, candidate=None):
        task=task or self.task; basis=self.service.basis(self.project,task)
        output={'basis_hash':basis['basis_hash'],'candidates':[candidate or unit()],'differences':[],'impacts':[],'warnings':[],'no_solution':''}
        request={'request_id':uid(),'task':task,'basis_hash':basis['basis_hash'],'output':output,'note':'作者手写方案'}
        return self.service.save(self.project,request)

    def test_manual_adoption_atomic_retry_and_no_canon(self):
        value=self.candidate(); self.assertEqual(self.service.read(self.project,value['id']),value)
        preview=self.service.adoption_preview(self.project,value['id'],'quiet-visit'); self.assertEqual(preview['blockers'],[])
        request={'request_id':uid(),'unit_id':'quiet-visit','preview_hash':preview['preview_hash'],'review_note':'核对后采用','confirmed':True}
        result=self.service.adopt(self.project,value['id'],request)
        self.assertEqual(self.service.adopt(self.project,value['id'],request),result)
        with self.assertRaises(LibraryError):self.service.adopt(self.project,value['id'],request|{'review_note':'不同请求'})
        plan=PlanStore(self.lib).state(self.project,self.branch)['selected']['content']
        self.assertEqual(len(plan['story_units']),1); self.assertEqual(len(plan['chapters']),1)
        self.assertEqual(self.lib.list_chapters(self.project),[])
        with self.lib.connection() as db:self.assertEqual(db.execute('SELECT count(*) FROM memory_records').fetchone()[0],0)
        self.assertIn('未发生',self.service.export(self.project,value['id'])['markdown'])
        self.assertTrue(self.service.adoption_preview(self.project,value['id'],'quiet-visit')['blockers'])

    def test_variant_preserves_locks_and_other_fields(self):
        saved=self.candidate(); task=self.task|{'operation':'variant','parent_id':saved['id'],'unit_id':'quiet-visit','candidate_count':1,'editable_fields':['cost'],'locked_fields':['success']}
        original=unit(); changed=original|{'cost':'需要承认错误'}; self.candidate(task,changed)
        for field in ('success','goal','id'):
            with self.assertRaises(ValueError):self.candidate(task,changed|{field:'invalid'})
        basis=self.service.basis(self.project,task)
        no_solution={'basis_hash':basis['basis_hash'],'candidates':[],'differences':[],'impacts':[],'warnings':[],'no_solution':'指定代价与锁定结局冲突'}
        validate_workshop(no_solution,basis['inputs'])

    def test_missing_context_and_unresolved_cannot_adopt(self):
        saved=self.candidate(self.task|{'mode':'continue'})
        preview=self.service.adoption_preview(self.project,saved['id'],'quiet-visit')
        self.assertTrue(preview['blockers'])
        with self.assertRaises(LibraryError):self.service.adopt(self.project,saved['id'],{'request_id':uid(),'unit_id':'quiet-visit','preview_hash':preview['preview_hash'],'review_note':'仍不能绕过','confirmed':True})
        other=self.lib.create_project('另一本')
        with self.assertRaises(LibraryError):self.service.read(other,saved['id'])
        with self.assertRaises(ValueError):self.candidate(candidate=unit()|{'assumptions':['凭空加一个新秘密']})

    def test_duplicate_candidates_and_review_rewrite_rejected(self):
        basis=self.service.basis(self.project,self.task)
        output={'basis_hash':basis['basis_hash'],'candidates':[unit(),unit()|{'id':'renamed','title':'只换标题'}],'differences':[],'impacts':[],'warnings':[],'no_solution':''}
        with self.assertRaises(ValueError):validate_workshop(output,basis['inputs'])
        saved=self.candidate(); task=self.task|{'operation':'review','parent_id':saved['id'],'unit_id':'quiet-visit','candidate_count':1}
        with self.assertRaises(ValueError):self.candidate(task,unit()|{'failure':'擅自改成必定成功'})

    def test_provider_result_saved_with_provenance(self):
        profile=self.runtime.authorize(self.registry,project_id=self.project,task_types=['story_workshop'],models=['fixture-model'],
            skill_keys=[r['key'] for r in self.rows if r['skill_id']=='story-workshop'],max_calls=2,max_input_tokens=500000,confirmed=True)
        scope=self.service.prepare(self.project,task=self.task,model='fixture-model',budget=BUDGET)
        output={'basis_hash':scope.record['basis']['basis_hash'],'candidates':[unit()],'differences':[],'impacts':[],'warnings':[],'no_solution':''}
        adapter=SubscriptionTextAdapter(transport=httpx.MockTransport(lambda request:httpx.Response(200,headers={'content-type':'text/event-stream'},stream=StreamFixture(canonical(output)))))
        call=self.service.execution(scope,self.runtime,SubscriptionPolicyFixture(),adapter,profile_id=profile,request_key=uid())
        async def run():return [e async for e in call.stream()]
        events=asyncio.run(run()); self.assertEqual(events[-1]['type'],'completed',events)
        value=self.service.save(self.project,{'request_id':uid(),'task':self.task,'basis_hash':output['basis_hash'],'output':output,'call_id':call.call['id'],'note':'模型结果作者复核'})
        self.assertEqual(value['origin'],'model')
        self.runtime.stop_experiment(profile)
        with self.assertRaises(LibraryError):self.service.result(self.project,call.call['id'])

    def test_api_and_backup_retain_candidates(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from engine.studio_api import studio_router
        from engine.workspace_backup import create_workspace_backup, restore_workspace_backup
        value=self.candidate(); app=FastAPI(); app.include_router(studio_router(Path(self.temp.name),lambda:self.lib,None))
        with TestClient(app) as client:
            base=f'/studio/projects/{self.project}'
            self.assertEqual(client.get(base+'/workshop').json()['items'][0]['id'],value['id'])
            response=client.post(base+'/runs/prepare',json={'stage':'workshop','workshop_task':self.task,'model':'fixture-model','budget':BUDGET})
            self.assertEqual(response.status_code,200,response.text)
        target=tempfile.TemporaryDirectory();self.addCleanup(target.cleanup); root=Path(target.name)
        create_workspace_backup(Path(self.temp.name),root/'backup');restore_workspace_backup(root/'backup',root/'restored')
        restored=StoryWorkshop(Library(root/'restored/formal-library'),self.registry,SkillRuntime(root/'restored/formal-runtime'))
        self.assertEqual(restored.read(self.project,value['id']),value)

    def test_adoption_rolls_back_if_selection_fails(self):
        from unittest.mock import patch
        value=self.candidate();preview=self.service.adoption_preview(self.project,value['id'],'quiet-visit')
        with patch.object(self.service.plans,'select',side_effect=LibraryError('controlled conflict')):
            with self.assertRaises(LibraryError):self.service.adopt(self.project,value['id'],{'request_id':uid(),'unit_id':'quiet-visit','preview_hash':preview['preview_hash'],'review_note':'检查事务','confirmed':True})
        self.assertEqual(PlanStore(self.lib).versions(self.project,self.branch),[])
