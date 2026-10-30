import copy
import json
import unittest

from pydantic import ValidationError
from engine.library import LibraryError
from engine.plan_contract import PlanContent, PlanOutput
from engine.plan_impact import compare_plans
from engine.skill_registry import canonical, digest
from tests import test_plans
from tests.test_plans import fixture_plan


def long_plan():
    plan=fixture_plan()
    plan['arcs'].append({**plan['arcs'][0],'id':'arc-b','title':'远期重逢'})
    first=plan['chapters'][0]
    plan['chapters'] += [
        {**first,'id':'chapter-b','position':2,'title':'无关的支线'},
        {**first,'id':'chapter-c','position':501,'arc_id':'arc-b','title':'旧信重现'},
        {**first,'id':'chapter-d','position':502,'arc_id':'arc-b','title':'追查旧信','depends_on':['chapter-c']},
    ]
    plan['longform']={'volumes':[
        {'id':'volume-a','title':'旧宅','narrative':'查明来信由谁寄出。','first_position':1,'last_position':100,'arc_ids':['arc-a']},
        {'id':'volume-b','title':'归途','narrative':'远期总纲：父亲归来。','first_position':101,'last_position':1000,'arc_ids':['arc-b']},
    ],'subplots':[{'id':'subplot-a','title':'寄信人','throughline':'先隐藏身份，后追查笔迹。',
        'triggers':[{'chapter_id':'chapter-c','condition':'甲再次见到信上的笔迹。','consequence':'未来身份揭示。','setup_chapter_ids':['chapter-a']}]}]}
    return plan


class LongformPlanTests(unittest.TestCase):
    def setUp(self):
        self.f=test_plans.PlanTests();self.f.setUp();self.addCleanup(self.f.doCleanups)

    def test_legacy_bytes_and_nested_model_payload_remain_identical(self):
        raw=fixture_plan()
        self.assertEqual(canonical(raw),canonical(PlanContent.model_validate(raw).model_dump()))
        self.assertEqual(raw,PlanOutput.model_validate({'plan_candidate':raw}).model_dump()['plan_candidate'])
        version=self.f.save(raw)
        with self.f.lib.connection() as db:
            row=db.execute('SELECT payload,content_hash FROM plan_versions WHERE id=?',(version['id'],)).fetchone()
            self.assertEqual(row['payload'],canonical(raw));self.assertEqual(row['content_hash'],digest(canonical(raw)))
        self.assertEqual(self.f.store.version(self.f.project,self.f.branch,version['id'])['content'],raw)

    def test_two_volumes_and_distant_trigger_save_read_without_becoming_canon(self):
        p=long_plan();v=self.f.save(p);self.f.select(v['id'])
        read=self.f.store.version(self.f.project,self.f.branch,v['id'])
        self.assertEqual(read['content'],p);self.assertIn('第 501 章触发',read['narrative_view'])
        self.assertFalse(read['is_canon'])
        ref=self.f.reference(v)
        self.assertEqual(ref['longform']['triggers'],[])
        self.assertNotIn('未来身份揭示',json.dumps(ref,ensure_ascii=False))
        later=self.f.store.generation_reference(self.f.project,self.f.branch,version_id=v['id'],expected_plan_revision=1,chapter_node_id='chapter-c')
        self.assertEqual(later['longform']['volume']['id'],'volume-b')
        self.assertEqual(later['longform']['triggers'][0]['setup_chapter_ids'],['chapter-a'])
        self.assertTrue(self.f.store.recheck_reference(later))

    def test_invalid_volume_ranges_and_membership_are_rejected(self):
        for mutate in (
            lambda p:p['longform']['volumes'][1].update(first_position=100),
            lambda p:p['longform']['volumes'][0].update(last_position=0),
            lambda p:p['longform']['volumes'][0].update(arc_ids=['arc-b']),
            lambda p:p['longform']['volumes'][0].update(arc_ids=['missing']),
            lambda p:p['longform']['volumes'][1].update(arc_ids=['arc-a']),
            lambda p:p['longform']['volumes'][0].update(id='chapter-a'),
        ):
            p=long_plan();mutate(p)
            with self.assertRaises(LibraryError):self.f.save(p)
        self.assertEqual(self.f.store.versions(self.f.project,self.f.branch),[])

    def test_missing_future_duplicate_and_cycle_trigger_references_rejected(self):
        for changes in ({'chapter_id':'missing'},{'setup_chapter_ids':['chapter-d']},
                {'setup_chapter_ids':['chapter-c']},{'setup_chapter_ids':['chapter-a','chapter-a']}):
            p=long_plan();p['longform']['subplots'][0]['triggers'][0].update(changes)
            with self.assertRaises(ValidationError):PlanContent.model_validate(p)
        p=long_plan();p['longform']['subplots'][0]['triggers']*=2
        with self.assertRaises(ValidationError):PlanContent.model_validate(p)

    def test_transitive_impact_follows_declared_setup_and_preserves_unrelated_nodes(self):
        p=long_plan();before=self.f.save(p);p['chapters'][0]['narrative']='甲把原信藏在门后。'
        after=self.f.save(p,parent_id=before['id'])
        result=self.f.store.impact(self.f.project,self.f.branch,after['id'],before['id'])
        self.assertEqual([n['id'] for n in result['direct']],['chapter-a'])
        self.assertEqual({n['id'] for n in result['dependent']},{'chapter-c','chapter-d'})
        self.assertGreater(result['unaffected_count'],0)
        self.assertIsNone(self.f.store.state(self.f.project,self.f.branch)['version_id'])
        with self.assertRaises(LibraryError):self.f.store.impact('f'*32,self.f.branch,after['id'],before['id'])

    def test_changed_and_removed_dependency_uses_union_of_both_graphs(self):
        p=long_plan();q=copy.deepcopy(p)
        q['chapters'].pop(0);q['longform']['subplots'][0]['triggers'][0]['setup_chapter_ids']=[]
        result=compare_plans(p,q)
        self.assertTrue(next(n for n in result['direct'] if n['id']=='chapter-a')['removed'])
        self.assertEqual({n['id'] for n in result['dependent']},{'chapter-c','chapter-d'})
        q=copy.deepcopy(p);q['protected_constraints'].append('新增全书约束。')
        result=compare_plans(p,q)
        self.assertTrue(result['global_constraints_changed']);self.assertEqual(result['unaffected_count'],0)

    def test_thousand_chapter_fixture_keeps_generation_reference_bounded(self):
        p=fixture_plan();base=p['chapters'][0]
        p['chapters']=[{**base,'id':f'chapter-{i}','position':i,'depends_on':[f'chapter-{i-1}'] if i>1 else []} for i in range(1,1501)]
        p['longform']={'volumes':[{'id':'volume-all','title':'长篇','narrative':'远期总纲。','first_position':1,'last_position':1500,'arc_ids':['arc-a']}],'subplots':[]}
        v=self.f.save(p);self.f.select(v['id'])
        ref=self.f.store.generation_reference(self.f.project,self.f.branch,version_id=v['id'],expected_plan_revision=1,chapter_node_id='chapter-1499')
        self.assertLess(len(canonical(ref)),3000)
        q=copy.deepcopy(p);q['chapters'][0]['narrative']='第一章铺垫改动。'
        result=compare_plans(p,q)
        self.assertEqual(len(result['dependent']),1499)
        self.assertEqual(len(self.f.store.version(self.f.project,self.f.branch,v['id'])['content']['chapters']),1500)

    def test_structural_reference_cannot_be_modified_by_text_patch(self):
        v=self.f.save(long_plan())
        with self.assertRaises(LibraryError):self.f.store.revise(self.f.project,self.f.branch,parent_id=v['id'],version_id='a'*32,
            expected_plan_revision=0,expected_manuscript_revision=0,
            replacements=[{'path':['longform','volumes',0,'arc_ids',0],'old':'arc-a','text':'arc-b'}])

    def test_api_impact_is_authenticated_and_uses_fixed_versions(self):
        import uuid
        from tests.test_workspace_api import WorkspaceTests
        fixture=WorkspaceTests();fixture.setUp();self.addCleanup(fixture.doCleanups)
        base,_=fixture.initialize()
        body={'version_id':uuid.uuid4().hex,'parent_id':None,'expected_plan_revision':0,
            'expected_manuscript_revision':0,'content':long_plan()}
        saved=fixture.client.post(base+'/plans',json=body)
        self.assertEqual(saved.status_code,200,saved.text)
        first=saved.json()['id'];body['version_id']=uuid.uuid4().hex;body['parent_id']=first
        body['content']['chapters'][0]['narrative']='甲藏信。'
        second=fixture.client.post(base+'/plans',json=body)
        self.assertEqual(second.status_code,200,second.text)
        url=base+'/plans/'+second.json()['id']+'/impact?baseline_id='+first
        response=fixture.client.get(url)
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(len(response.json()['dependent']),2)
        self.assertEqual(fixture.client.get(url,headers={'Authorization':''}).status_code,401)
        other,_=fixture.initialize()
        self.assertEqual(fixture.client.get(url.replace(base,other)).status_code,422)
