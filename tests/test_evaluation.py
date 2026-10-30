import tempfile
from pathlib import Path
import unittest
import uuid

from engine.evaluation import EvaluationStore
from engine.library import Library, LibraryError, RevisionConflict
from engine.skill_registry import SkillRegistry
from engine.skill_runtime import SkillRuntime

def uid(): return uuid.uuid4().hex


class EvaluationTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        root=Path(temp.name);self.root=root;self.lib=Library(root/'formal-library')
        self.project=self.lib.create_project('评估作品');self.runtime=SkillRuntime(root/'formal-runtime')
        registry=SkillRegistry(Path(__file__).resolve().parents[1]);rows=self.runtime.register(registry)
        key=next(r['key'] for r in rows if r['skill_id']=='character-voice')
        profile=self.runtime.authorize(registry,project_id=self.project,task_types=['scene_design'],
            models=['fixture-model'],skill_keys=[key],max_calls=10,max_input_tokens=10000,confirmed=True)
        self.samples=[];self.candidates={}
        for i,split in enumerate(('development','holdout')):
            chapter=self.lib.create_chapter(self.project,split)
            original=self.lib.add_version(self.project,chapter,f'原文{i}。'.encode(),status='original')
            candidate=self.lib.add_version(self.project,chapter,f'候选{i}。'.encode(),parent_id=original['id'])
            with self.lib.connection() as db:
                document=db.execute('SELECT document_id FROM chapters WHERE id=?',(chapter,)).fetchone()[0]
            sample={'id':uid(),'document_id':document,'version_id':original['id'],'scene_key':split,'split':split}
            self.samples.append(sample);self.candidates[sample['id']]=candidate['id']
        self.request={'request_id':uid(),'title':'合成盲评','experiment_id':profile,'model':'fixture-model',
            'task_type':'scene_design','samples':self.samples,'minimum_holdout_reviews':1,
            'minimum_win_rate':0.5,'confirmed':True}
        self.store=EvaluationStore(self.lib,self.runtime)

    def create(self, **changes):
        req={**self.request,**changes}
        result=self.store.create(self.project,req)
        self.assertEqual(result,self.store.create(self.project,req))
        return result['id']

    def outcome(self, study, index=1, **changes):
        sample=self.samples[index]
        req={'request_id':uid(),'sample_id':sample['id'],'attempt':0,'status':'completed',
            'candidate_version_id':self.candidates[sample['id']],'actual_cost_minor':10,'note':'合成记录','confirmed':True,**changes}
        result=self.store.record_outcome(self.project,study,req)
        self.assertEqual(result,self.store.record_outcome(self.project,study,req))
        return result['id']

    def review(self, study, outcome, **changes):
        pair=self.store.pair(self.project,study,outcome)
        candidate=next(k for k,v in pair['texts'].items() if v.startswith('候选'))
        req={'request_id':uid(),'outcome_id':outcome,'pair_hash':pair['pair_hash'],'choice':candidate,
            'reviewer':'合成读者','reason':'仅验证流程','factual_regression':False,'voice_regression':False,
            'author_edit_seconds':30,'confirmed':True,**changes}
        result=self.store.review(self.project,study,req)
        self.assertEqual(result,self.store.review(self.project,study,req))

    def test_frozen_pair_restart_and_no_default_promotion(self):
        study=self.create();outcome=self.outcome(study)
        pair=self.store.pair(self.project,study,outcome)
        self.assertEqual(set(pair),{'outcome_id','texts','pair_hash'})
        restart=EvaluationStore(self.lib,SkillRuntime(self.runtime.directory))
        self.assertEqual(restart.pair(self.project,study,outcome),pair)
        self.review(study,outcome)
        report=restart.report(self.project,study)
        self.assertEqual(report['evaluation_status'],'passed')
        self.assertFalse(report['default_release_allowed'])
        self.assertTrue(all(r['activation']!='default' for r in self.runtime.versions()))

    def test_failed_attempt_remains_in_fixed_denominator(self):
        study=self.create(attempts_per_sample=2)
        self.outcome(study,status='failed',candidate_version_id=None,actual_cost_minor=None)
        completed=self.outcome(study,attempt=1);self.review(study,completed)
        report=self.store.report(self.project,study);hold=report['counts']['holdout']
        self.assertEqual((hold['planned'],hold['failed'],hold['wins'],hold['win_rate']),(2,1,1,0.5))
        self.assertEqual(report['known_cost_minor'],10)
        self.assertEqual(report['unknown_cost_attempts'],3)

    def test_original_or_neither_can_win_and_regressions_fail(self):
        for choice in ('tie','neither'):
            study=self.create(request_id=uid());outcome=self.outcome(study);self.review(study,outcome,choice=choice)
            self.assertEqual(self.store.report(self.project,study)['evaluation_status'],'failed')
        study=self.create(request_id=uid());outcome=self.outcome(study);self.review(study,outcome,factual_regression=True)
        self.assertEqual(self.store.report(self.project,study)['evaluation_status'],'failed')

    def test_pending_or_missing_review_is_inconclusive(self):
        study=self.create()
        self.assertEqual(self.store.report(self.project,study)['evaluation_status'],'inconclusive')
        self.outcome(study)
        self.assertEqual(self.store.report(self.project,study)['evaluation_status'],'inconclusive')

    def test_duplicate_sample_cross_split_and_budget_rejected(self):
        duplicate=[self.samples[0],{**self.samples[0],'id':uid(),'scene_key':'different','split':'holdout'}]
        with self.assertRaises(ValueError):self.create(samples=duplicate)
        with self.assertRaises(ValueError):self.create(minimum_holdout_reviews=2)
        with self.assertRaises(LibraryError):self.create(model='other-model')
        with self.assertRaises(LibraryError):self.create(confirmed=False)

    def test_owner_scope_changed_retry_and_replacement_rejected(self):
        study=self.create();outcome=self.outcome(study)
        with self.assertRaises(RevisionConflict):self.create(title='changed')
        with self.assertRaises(RevisionConflict):self.outcome(study)
        other=self.lib.create_project('其他')
        with self.assertRaises(LibraryError):self.store.report(other,study)
        self.assertEqual(self.store.list(other),[])
        with self.assertRaises(RevisionConflict):self.review(study,outcome,pair_hash='a'*64)
        self.review(study,outcome)
        with self.assertRaises(RevisionConflict):self.review(study,outcome)

    def test_failure_has_no_pair_and_completion_needs_candidate(self):
        study=self.create();outcome=self.outcome(study,status='cancelled',candidate_version_id=None)
        with self.assertRaises(LibraryError):self.store.pair(self.project,study,outcome)
        with self.assertRaises(ValueError):self.outcome(study,index=0,candidate_version_id=None)

    def test_routes_require_session_and_preserve_pair_privacy(self):
        from fastapi.testclient import TestClient
        from engine.app import create_app
        with TestClient(create_app(self.root,'fixture-session',12345),base_url='http://127.0.0.1:12345',
                headers={'Authorization':'Bearer fixture-session','Origin':'http://tauri.localhost'}) as client:
            base='/workspace/studio/projects/'+self.project+'/evaluations'
            made=client.post(base,json=self.request)
            self.assertEqual(made.status_code,200,made.text)
            study=made.json()['id'];outcome=self.outcome(study)
            pair=client.get(base+'/'+study+'/pairs/'+outcome)
            self.assertEqual(pair.status_code,200,pair.text)
            self.assertNotIn('candidate_side',pair.text)
            self.assertNotIn('version_id',pair.text)
            self.assertEqual(len(client.get(base).json()),1)
            self.assertEqual(client.get(base+'/'+study).json()['evaluation_status'],'inconclusive')
            self.assertEqual(client.get(base,headers={'Authorization':''}).status_code,401)

    def test_attribution_requires_actual_saved_workflow_and_matching_task(self):
        from tests.test_refinement_workflow import RefinementTests
        fixture=RefinementTests();fixture.setUp();self.addCleanup(fixture.doCleanups)
        other=fixture.docs.import_article(fixture.project,document_id=uid(),title='开发',data='独立开发文本。'.encode(),filename='dev.txt')
        samples=[{'id':uid(),'document_id':other['id'],'version_id':other['version_id'],'scene_key':'dev','split':'development'},
            {'id':uid(),'document_id':fixture.article['id'],'version_id':fixture.article['version_id'],'scene_key':'holdout','split':'holdout'}]
        store=EvaluationStore(fixture.lib,fixture.runtime)
        request={**self.request,'request_id':uid(),'experiment_id':fixture.profile,'task_type':'article_local_revision','samples':samples}
        study=store.create(fixture.project,request)['id']
        wrong=store.create(fixture.project,{**request,'request_id':uid(),'task_type':'article_review'})['id']
        call=fixture.revision();candidate=uid()
        fixture.service.save(fixture.project,call,candidate_id=candidate,selected_patches=[0])
        payload={'request_id':uid(),'sample_id':samples[1]['id'],'attempt':0,'status':'completed','candidate_version_id':candidate,'actual_cost_minor':None,'note':'合成运行','confirmed':True}
        for target in (study,wrong):store.record_outcome(fixture.project,target,payload)
        self.assertEqual(store.report(fixture.project,study)['attribution'][payload['request_id']]['status'],'matched_local_record')
        self.assertEqual(store.report(fixture.project,wrong)['attribution'][payload['request_id']]['status'],'unverified')

    def test_binding_precedes_dispatch_and_cannot_reassign_or_forge_completion(self):
        from tests.test_refinement_workflow import RefinementTests
        from engine.model_adapter import SubscriptionTextAdapter
        fixture=RefinementTests();fixture.setUp();self.addCleanup(fixture.doCleanups)
        other=fixture.docs.import_article(fixture.project,document_id=uid(),title='开发',data='另一个独立样本。'.encode(),filename='dev.txt')
        samples=[{'id':uid(),'document_id':other['id'],'version_id':other['version_id'],'scene_key':'dev','split':'development'},
            {'id':uid(),'document_id':fixture.article['id'],'version_id':fixture.article['version_id'],'scene_key':'hold','split':'holdout'}]
        store=EvaluationStore(fixture.lib,fixture.runtime)
        request={**self.request,'request_id':uid(),'experiment_id':fixture.profile,'task_type':'article_review','samples':samples}
        study=store.create(fixture.project,request)['id']
        scope=fixture.prepare()
        execution=fixture.service.execution(scope,fixture.runtime,fixture.policy,SubscriptionTextAdapter(),profile_id=fixture.profile,request_key=uid())
        binding={'study_id':study,'sample_id':samples[1]['id'],'attempt':0}
        first=store.bind_generation(fixture.project,binding,execution.call['id'],scope.record)
        self.assertEqual(first,store.bind_generation(fixture.project,binding,execution.call['id'],scope.record))
        self.assertEqual(len(store.report(fixture.project,study)['generation_bindings']),1)
        with self.assertRaises(RevisionConflict):store.bind_generation(fixture.project,binding,uid(),scope.record)
        other_study=store.create(fixture.project,{**request,'request_id':uid()})['id']
        with self.assertRaises(LibraryError):store.bind_generation(fixture.project,{**binding,'study_id':other_study},execution.call['id'],scope.record)
        result={'request_id':uid(),'sample_id':samples[1]['id'],'attempt':0,'status':'failed','note':'合成失败','confirmed':True}
        with self.assertRaises(LibraryError):store.record_outcome(fixture.project,study,result)
        fixture.runtime.finish(execution.call['id'],'cancelled_before_dispatch')
        store.record_outcome(fixture.project,study,{**result,'status':'cancelled'})
        self.assertEqual(store.report(fixture.project,study)['counts']['holdout']['cancelled'],1)
        usage=store.report(fixture.project,study)['configuration_usage']
        self.assertEqual(usage['calls'],1)
        self.assertEqual(usage['unknown_input_calls'],0)
        self.assertEqual(usage['known_input_tokens'],0)
