import asyncio
import copy
import unittest
import httpx

from engine.evaluation import EvaluationStore
from engine.library import LibraryError
from engine.plans import PlanStore
from engine.scene_candidates import SceneCandidates
from engine.scene_runner import SceneRunner
from engine.skill_publication import SkillPublication
from engine.skill_registry import SkillRegistry, SkillError, canonical
from engine.skill_runtime import SkillRuntime
from engine.model_adapter import SubscriptionTextAdapter
from tests import test_scene_runner as fixture
from tests.test_scene_draft import candidate
from tests.test_plans import fixture_plan
from tests.test_memory_retirement import uid
from tests.test_skill_execution import SubscriptionPolicyFixture, StreamFixture


class SceneEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.PublishedSceneRunnerTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.lib,self.p,self.b=self.f.lib,self.f.p,self.f.b
        chapter=self.lib.create_chapter(self.p,'第二场');version=self.lib.add_version(self.p,chapter,'乙把铁剑压在信纸上。'.encode())
        state=self.lib.acceptance_state(self.p,chapter)
        self.lib.accept(self.p,chapter,version['id'],base_revision=state['base_revision'],expected_current_version=None,
            candidate_hash=version['content_hash'],review={'reviewer':'author','decision':'approved','reviewed_hash':version['content_hash']},request_id=uid(),author_confirmed=True)
        self.f.f.reviewed()
        scope=self.f.f.review.prepare(self.p,self.b,epoch=self.f.f.epoch(),chapter_id=chapter,start=0,end=len('乙把铁剑压在信纸上。'))['scope']
        self.f.f.review.submit(self.p,self.b,{'request_id':uid(),'scope':scope,'supersedes':None,'memory_review':'checked',
            'continuity_review':'checked','note':'合成第二章，核对无新增记忆','unresolved':[],'resolution_note':None},author_confirmed=True)
        self.f.f.publish()
        plans=PlanStore(self.lib);state=plans.state(self.p,self.b);content=fixture_plan()
        content['chapters'].append({**copy.deepcopy(content['chapters'][0]),'id':'chapter-b','position':2,'title':'第二场','depends_on':['chapter-a']})
        version_plan=plans.save(self.p,self.b,version_id=uid(),parent_id=state['version_id'],expected_plan_revision=state['revision'],expected_manuscript_revision=state['manuscript_revision'],content=content)
        plans.select(self.p,self.b,version_id=version_plan['id'],expected_plan_revision=state['revision'],expected_current_version=state['version_id'],expected_manuscript_revision=state['manuscript_revision'],request_id=uid(),author_confirmed=True)
        self.raw=copy.deepcopy(self.f.raw);self.raw.update(version_id=version_plan['id'],expected_plan_revision=state['revision']+1)
        memory=self.f.f.f.memory.state(self.p,self.b);self.raw['context_request']['query'].update(base_revision=memory['base_revision'],memory_revision=memory['memory_revision'])
        self.registry=SkillRegistry(fixture.ROOT);self.rt=SkillRuntime(self.lib.directory.parent/'scene-runtime');self.runner=SceneRunner(self.lib,self.registry,self.rt)
        versions=self.rt.register(self.registry);self.key=next(v['key'] for v in versions if v['skill_id']=='scene-draft')
        self.profile=self.rt.authorize(self.registry,project_id=self.p,task_types=['scene_draft'],models=['fixture-model'],skill_keys=[self.key],max_calls=8,max_input_tokens=1000000,confirmed=True)
        self.policy=SubscriptionPolicyFixture();self.store=EvaluationStore(self.lib,self.rt);self.publication=SkillPublication(self.lib,self.rt,self.registry)
        with self.lib.connection() as db:
            rows=db.execute('SELECT c.id,c.document_id,h.version_id FROM chapters c JOIN chapter_heads h ON h.project_id=c.project_id AND h.chapter_id=c.id WHERE c.project_id=? ORDER BY c.position',(self.p,)).fetchall()
        self.chapters=[dict(r) for r in rows]
        self.samples=[{'id':uid(),'document_id':r['document_id'],'version_id':r['version_id'],'scene_key':str(i),'split':'development' if i==0 else 'holdout'} for i,r in enumerate(rows)]
        self.plan={'request_id':uid(),'title':'完整初稿的合成对照','experiment_id':self.profile,'model':'fixture-model','task_type':'scene_draft',
            'samples':self.samples,'minimum_holdout_reviews':1,'minimum_win_rate':.5,'confirmed':True}
        self.study=self.store.create(self.p,self.plan)['id'];self.calls=[]

    def run_sample(self,index,bind=True):
        raw=copy.deepcopy(self.raw);raw['chapter_node_id']='chapter-a' if index==0 else 'chapter-b';raw['context_request']['query']['narrative']['chapter']=index+1
        scope=self.runner.prepare(self.p,self.b,raw,model='fixture-model')
        output=candidate(scope.record['skill_context']['inputs'])
        adapter=SubscriptionTextAdapter(transport=httpx.MockTransport(lambda request:httpx.Response(200,headers={'content-type':'text/event-stream'},stream=StreamFixture(canonical(output)))))
        execution=self.runner.execution(scope,self.rt,self.policy,adapter,profile_id=self.profile,run_id=uid(),request_key=uid())
        binding={'study_id':self.study,'sample_id':self.samples[index]['id'],'attempt':0}
        if bind:self.store.bind_generation(self.p,binding,execution.call['id'],scope.record)
        async def run():return [e async for e in execution.stream()]
        result=asyncio.run(run());self.assertEqual(result[-1]['type'],'completed',result)
        saved=SceneCandidates(self.lib,self.registry,self.rt).save(self.p,self.chapters[index]['id'],execution.call['id'],version_id=uid())
        self.calls.append((scope,execution,saved));return saved

    def complete(self,bind=True,regression=False):
        for index in range(2):
            saved=self.run_sample(index,bind)
            outcome=self.store.record_outcome(self.p,self.study,{'request_id':uid(),'sample_id':self.samples[index]['id'],'attempt':0,'status':'completed',
                'candidate_version_id':saved['version_id'],'note':'合成对照','confirmed':True})['id']
            pair=self.store.pair(self.p,self.study,outcome);text=self.lib.read_blob(self.p,saved['content_hash']).decode()
            side=next(side for side,value in pair['texts'].items() if value==text)
            self.store.review(self.p,self.study,{'request_id':uid(),'outcome_id':outcome,'pair_hash':pair['pair_hash'],'choice':side,'reviewer':'合成读者',
                'reason':'仅验证流程','factual_regression':regression,'voice_regression':False,'author_edit_seconds':1,'confirmed':True})

    def publish(self):
        return self.publication.decide(self.p,self.study,{'request_id':uid(),'decision':'publish_default','reviewer':'作者','note':'合成流程','confirmed':True})

    def test_full_scene_publication_is_bound_to_plan_and_revocable(self):
        self.complete();status=self.publication.status(self.p,self.study);self.assertTrue(status['eligible'],status['reasons'])
        release=self.publish();self.assertEqual(release['check']['scope']['plan_version_ids'],[self.raw['version_id']])
        profile=self.rt.authorize(self.registry,project_id=self.p,task_types=['scene_draft'],models=['fixture-model'],skill_keys=[self.key],max_calls=3,max_input_tokens=500000,confirmed=True,release_id=release['release_id'])
        context=self.calls[0][1].context
        call=self.rt.reserve(self.registry,context,profile_id=profile,project_id=self.p,model='fixture-model',run_id=uid(),request_key=uid(),estimated_input=30000)
        forged=self.registry.prepare('scene_draft',{**context.record['inputs'],'plan_version_id':uid()})
        with self.assertRaises(SkillError):self.rt.reserve(self.registry,forged,profile_id=profile,project_id=self.p,model='fixture-model',run_id=uid(),request_key=uid(),estimated_input=30000)
        self.publication.withdraw(self.p,release['release_id'],{'request_id':uid(),'reviewer':'作者','note':'撤回测试','confirmed':True})
        with self.assertRaises(SkillError):self.rt.dispatch(self.registry,context,call['id'])

    def test_historical_unbound_scene_does_not_publish(self):
        self.complete(bind=False)
        self.assertEqual(self.store.report(self.p,self.study)['evaluation_status'],'passed')
        self.assertFalse(self.publication.status(self.p,self.study)['eligible'])
        with self.assertRaises(LibraryError):self.publish()

    def test_regression_blocks_scene_default(self):
        self.complete(regression=True)
        with self.assertRaises(LibraryError):self.publish()

    def test_wrong_chapter_binding_and_candidate_are_rejected(self):
        saved=self.run_sample(0);scope,execution,_=self.calls[0]
        with self.assertRaises(LibraryError):self.store.bind_generation(self.p,{'study_id':self.study,'sample_id':self.samples[1]['id'],'attempt':0},execution.call['id'],scope.record)
        with self.assertRaises(LibraryError):self.store.record_outcome(self.p,self.study,{'request_id':uid(),'sample_id':self.samples[1]['id'],'attempt':0,'status':'completed',
            'candidate_version_id':saved['version_id'],'note':'错误章节','confirmed':True})

    def test_changed_original_blocks_new_binding_but_old_plan_retry_is_stable(self):
        chapter=self.chapters[0];version=self.lib.add_version(self.p,chapter['id'],'修改后的原稿。'.encode())
        state=self.lib.acceptance_state(self.p,chapter['id'])
        self.lib.accept(self.p,chapter['id'],version['id'],base_revision=state['base_revision'],expected_current_version=state['current_version'],
            candidate_hash=version['content_hash'],review={'reviewer':'author','decision':'approved','reviewed_hash':version['content_hash']},request_id=uid(),author_confirmed=True)
        self.assertEqual(self.store.create(self.p,self.plan),{'id':self.study})
        with self.assertRaises(LibraryError):self.store.create(self.p,{**self.plan,'request_id':uid()})
        with self.rt._transaction() as db:study,_=self.store._study(db,self.p,self.study)
        with self.assertRaises(LibraryError):self.store._scene_source(study,self.samples[0],{'kind':'scene_draft_run_v1','project_id':self.p,'plan_reference':{'chapter':{'position':1}}},current=True)

    def test_manual_edit_cannot_replace_bound_initial_output(self):
        self.run_sample(0)
        edited=self.lib.add_version(self.p,self.chapters[0]['id'],'人工改得更好的文本。'.encode())
        with self.assertRaises(LibraryError):self.store.record_outcome(self.p,self.study,{'request_id':uid(),'sample_id':self.samples[0]['id'],
            'attempt':0,'status':'completed','candidate_version_id':edited['id'],'note':'不能替换初稿','confirmed':True})

    def test_mixed_plan_versions_do_not_share_a_default_release(self):
        original=self.run_sample
        def changed(index,bind=True):
            if index==1:
                plans=PlanStore(self.lib);state=plans.state(self.p,self.b);content=copy.deepcopy(state['selected']['content'])
                content['chapters'][1]['title']='另一份规划的第二场'
                version=plans.save(self.p,self.b,version_id=uid(),parent_id=state['version_id'],expected_plan_revision=state['revision'],expected_manuscript_revision=state['manuscript_revision'],content=content)
                plans.select(self.p,self.b,version_id=version['id'],expected_plan_revision=state['revision'],expected_current_version=state['version_id'],expected_manuscript_revision=state['manuscript_revision'],request_id=uid(),author_confirmed=True)
                self.raw.update(version_id=version['id'],expected_plan_revision=state['revision']+1)
            return original(index,bind)
        self.run_sample=changed;self.complete()
        self.assertTrue(any('混合规划' in reason for reason in self.publication.status(self.p,self.study)['reasons']))
        with self.assertRaises(LibraryError):self.publish()
