import copy
import unittest
from unittest.mock import patch
from fastapi import FastAPI
from fastapi.testclient import TestClient
from engine.knowledge_reuse import KnowledgeReuse
from engine.research_contract import ResearchChoice, ResearchContext
from engine.research_cases import ResearchCases
from engine.library import LibraryError
from engine.scene_runner import SceneRunner
from engine.studio_auxiliary import StudioAuxiliary
from engine.story_workshop import StoryWorkshop
from engine.workshop_contract import WorkshopTask
from engine.skill_registry import canonical
from engine.studio_api import studio_router
from tests import test_research_cases as case_fixtures
from tests.test_research_cases import BUDGET
from tests.test_scene_runner import select_plan
from tests.test_research_intake import uid


class KnowledgeReuseTests(unittest.TestCase):
    def setUp(self):
        self.f = case_fixtures.ResearchCaseTests(); self.f.setUp(); self.addCleanup(self.f.doCleanups)
        self.service = KnowledgeReuse(self.f.service)
        self.project = self.f.p

    def accepted(self, check_candidate=False):
        output = self.f.output()
        output['cases'][0].update(id='map-path', mechanism='用地图路线中的障碍推进目标', observation='原文观察。'*200, interpretation='解释仍需验证。'*200)
        call, _ = self.f.execute(output)
        if check_candidate:self.assertEqual(self.service.search(self.project,{})['items'],[])
        release = self.f.service.accept(self.project,self.f.accept(call,selected_ids=['map-path']))['id']
        return release, call

    def choice(self, release, mode='mechanism'):
        return {'release_id':release,'case_ids':['map-path'],'selection_reason':'借鉴空间障碍的作用','detail_level':mode}

    def test_candidates_not_searchable_and_local_lookup_preview_never_dispatch(self):
        release,_ = self.accepted(check_candidate=True)
        with patch.object(self.f.service,'execution',side_effect=AssertionError('unexpected model call')):
            found=self.service.search(self.project,{'query':'地图 目标','topic':'map'})
            self.assertEqual(found['model_calls'],0)
            self.assertEqual(found['items'][0]['release_id'],release)
            self.assertEqual(self.service.search(self.project,{'topic':'dialogue'})['items'],[])
            self.assertEqual(self.service.search(self.f.f.other,{})['items'],[])
            first=self.service.preview(self.project,self.choice(release))
            self.assertEqual(first,self.service.preview(self.project,self.choice(release)))
            self.assertLess(first['characters'],first['full_characters'])
            self.assertEqual(first['model_calls'],0)

    def test_compact_keeps_conditions_unknowns_locators_and_does_not_edit_release(self):
        release,_ = self.accepted(); before=self.f.service.read(self.project,release)
        compact=self.f.service.context(self.project,release,['map-path'],detail_level='mechanism')
        full=self.f.service.context(self.project,release,['map-path'])
        case=compact['cases'][0]
        self.assertNotIn('observation',case); self.assertNotIn('interpretation',case);self.assertNotIn('evidence',case)
        self.assertNotIn('exact_quote',canonical(compact))
        for key in ('mechanism','applicable_context','genre_scope','counterexample','unknowns'):
            self.assertEqual(case[key],full['cases'][0][key])
        self.assertEqual(case['evidence_refs'][0]['chapter_hash'],full['cases'][0]['evidence'][0]['chapter_hash'])
        ResearchContext.model_validate(compact|{'selection_reason':'参考方法'})
        ResearchContext.model_validate(full|{'selection_reason':'回读依据'})
        self.assertEqual(before,self.f.service.read(self.project,release))
        with self.assertRaises(ValueError):ResearchContext.model_validate(compact|{'representation':None,'selection_reason':'错误类型'})

    def test_legacy_choice_and_full_context_serialization_unchanged(self):
        release,_=self.accepted(); old=self.choice(release);old.pop('detail_level')
        self.assertEqual(ResearchChoice.model_validate(old).model_dump(),old)
        self.assertEqual(ResearchChoice.model_validate(old|{'detail_level':'full'}).model_dump(),old)
        full=self.f.service.context(self.project,release,['map-path'])|{'selection_reason':'原格式'}
        self.assertEqual(ResearchContext.model_validate(full).model_dump(),full)

    def test_withdrawal_and_source_change_invalidate_lookup_and_preview(self):
        release,_=self.accepted()
        with self.f.f.f.database() as db:db.execute('UPDATE chapters SET paragraphs=? WHERE chapter_id=?',('["新正文"]','a'))
        self.f.f.capture(remote_processing_allowed=True)
        self.assertEqual(self.service.search(self.project,{})['items'],[])
        with self.assertRaises(LibraryError):self.service.preview(self.project,self.choice(release))

    def test_release_withdrawal_and_other_project_cannot_reuse(self):
        release,_=self.accepted()
        with self.assertRaises(LibraryError):self.service.preview(self.f.f.other,self.choice(release))
        self.f.service.withdraw(self.project,release,{'request_id':uid(),'reason':'停用测试','confirmed':True})
        self.assertEqual(self.service.search(self.project,{})['items'],[])
        with self.assertRaises(LibraryError):self.service.preview(self.project,self.choice(release))

    def test_pagination_is_bounded_and_continues_past_unusable_candidates(self):
        release,_=self.accepted()
        with self.f.f.runtime._transaction() as db:
            source=self.f.service._release(db,self.project,release)
            for index in range(15):
                copy_release=copy.deepcopy(source)
                copy_release['cases'][0]['id']='map-'+str(index)
                from engine.skill_registry import digest
                copy_release['content_hash']=digest(canonical(copy_release['cases']))
                self.f.f.runtime._event(db,'research_case_release',uid(),copy_release)
        page=self.service.search(self.project,{'limit':8})
        self.assertEqual(len(page['items']),8);self.assertIsNotNone(page['next_offset'])
        following=self.service.search(self.project,{'offset':page['next_offset'],'limit':8})
        self.assertEqual(len(following['items']),8)
        self.assertFalse({i['release_id'] for i in page['items']} & {i['release_id'] for i in following['items']})
        with patch.object(self.f.service,'read',wraps=self.f.service.read) as read:
            self.service.search(self.project,{})
            self.assertLessEqual(read.call_count,12)
        with self.assertRaises(ValueError):self.service.search(self.project,{'topic':'invalid'})
        with self.assertRaises(ValueError):self.service.search(self.project,{'offset':-1})
        with self.assertRaises(LibraryError):self.service.search(self.project,{'query':'!!!'})
        self.assertEqual(self.service.search(self.project,{'query':"' OR 1=1 --"})['items'],[])

    def test_compact_context_reaches_draft_planning_and_workshop(self):
        release,_=self.accepted(); choice=self.choice(release)
        lib=self.f.f.lib; rt=self.f.f.runtime; registry=self.f.registry
        branch=next(p['branch_id'] for p in lib.list_projects() if p['id']==self.project)
        raw=select_plan(lib,self.project,branch)
        runner=SceneRunner(lib,registry,rt)
        compact=runner.prepare(self.project,branch,raw|{'research':choice},model='fixture-model')
        full=runner.prepare(self.project,branch,raw|{'research':self.choice(release,'full')},model='fixture-model')
        self.assertLess(compact.record['budget']['estimated_input_tokens'],full.record['budget']['estimated_input_tokens'])
        self.assertEqual(compact.record['skill_context']['inputs']['context_material']['external_research']['representation'],'mechanism_v1')
        aux=StudioAuxiliary(lib,registry,rt).prepare(self.project,branch,stage='planning',model='fixture-model',budget=BUDGET,seed='安排空间冲突',audience='测试',research_choice=choice)
        self.assertIn('mechanism_v1',aux.encoded)
        task=WorkshopTask(goal='安排空间冲突',audience='测试',research_choice=choice).model_dump()
        basis=StoryWorkshop(lib,registry,rt).basis(self.project,task)
        self.assertIn('mechanism_v1',canonical(basis))
        self.f.service.withdraw(self.project,release,{'request_id':uid(),'reason':'使用前停用','confirmed':True})
        with self.assertRaises(LibraryError):runner.recheck(compact)

    def test_http_search_preview_and_payload_validation(self):
        release,_=self.accepted(); app=FastAPI()
        app.include_router(studio_router(self.f.f.root,lambda:self.f.f.lib,None))
        with TestClient(app) as client:
            base=f'/studio/projects/{self.project}/knowledge'
            self.assertEqual(client.post(base+'/search',json={'topic':'map'}).json()['items'][0]['release_id'],release)
            response=client.post(base+'/preview',json=self.choice(release))
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(response.json()['model_calls'],0)
            self.assertEqual(client.post(base+'/search',json={'limit':100}).status_code,422)
