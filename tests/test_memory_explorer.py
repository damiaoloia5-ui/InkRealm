import json
import unittest
from tests import test_story_memory as fixtures
from engine.memory_explorer import MemoryExplorer
from engine.library import LibraryError


class ExplorerTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.MemoryTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.service=MemoryExplorer(self.f.lib)
        self.fact=self.f.assertion(subject_id=self.f.hero['id'],object_id=self.f.father['id'],predicate='信任',value='父亲',claim_mode='objective')
        self.event=self.f.event(description='铜符的交接')
        self.f.apply([self.fact,self.event])

    def request(self,**changes):
        return {'focus_id':self.f.hero['id'],'query':self.f.query_args(entity_ids=[self.f.hero['id']]),**changes}

    def read(self,**changes):
        return self.service.explore(self.f.p,self.f.branch,self.request(**changes))

    def test_relationship_event_source_and_readonly_state(self):
        before=self.service.gate.state(self.f.p,self.f.branch); result=self.read()
        self.assertEqual(result['relations'][0]['status'],'objective:confirmed')
        self.assertEqual(result['timeline'][0]['label'],'铜符的交接')
        self.assertEqual(result['timeline'][0]['evidence']['exact_quote'],self.f.text[1:9])
        self.assertEqual(before,self.service.gate.state(self.f.p,self.f.branch))
        self.assertFalse(result['generation_ready']);self.assertFalse(result['historical'])

    def test_character_projection_does_not_leak_names_truth_or_sources(self):
        belief=self.f.assertion(value='死亡'); truth=self.f.assertion(value='绝密还活着',claim_mode='objective')
        knowledge=self.f.knowledge(belief,self.event)
        self.f.apply([belief,truth,knowledge])
        query=self.f.query_args(policy='character',character_id=self.f.hero['id'])
        result=self.read(query=query); encoded=json.dumps(result,ensure_ascii=False)
        for forbidden in ('绝密还活着','父亲','铜符的交接','exact_quote','claim_mode'):
            self.assertNotIn(forbidden,encoded)
        self.assertEqual(result['relations'][0]['status'],'believed')
        self.assertEqual(result['timeline'][0]['label'],'生死：死亡')
        with self.assertRaises(LibraryError):self.read(query=query,hops=2)

    def test_time_and_narrative_limits_and_unknown_time(self):
        unknown=self.f.event(story=self.f.story(start=None,axis=None),description='未定时间')
        future=self.f.event(story=self.f.story(start=30),description='未来事件')
        later=self.f.event(narrative={'chapter':1,'scene':2},description='后场揭示')
        self.f.apply([unknown,future,later])
        result=self.read();self.assertEqual([r['id'] for r in result['timeline']],[self.event['id']])
        self.assertIn(unknown['id'],[r['id'] for r in result['unresolved']])

    def test_second_hop_and_graph_limit_preserve_paginated_list(self):
        second=self.f.assertion(subject_id=self.f.father['id'],object_id=self.f.item['id'],predicate='持有')
        self.f.apply([second]);self.assertEqual(len(self.read()['relations']),1)
        self.assertEqual(len(self.read(hops=2)['relations']),2)
        entities=[dict(id=fixtures.uid(),kind='entity',entity_type='character',name=f'人物{i}') for i in range(110)]
        facts=[self.f.assertion(subject_id=self.f.hero['id'],object_id=r['id']) for r in entities]
        self.f.apply(entities+facts)
        result=self.read();page=self.read(relation_offset=100)
        self.assertEqual(result['relation_total'],111);self.assertEqual(len(result['nodes']),40)
        self.assertEqual(len(result['relations']),100);self.assertEqual(len(page['relations']),11)
        self.assertFalse({r['id'] for r in result['relations']} & {r['id'] for r in page['relations']})
        self.assertGreater(self.read(hops=2)['omitted_expansions'],0)
        self.assertEqual(len(self.service.options(self.f.p,self.f.branch)['items']),100)
        self.assertEqual(len(self.service.options(self.f.p,self.f.branch,offset=100)['items']),13)

    def test_same_named_people_remain_separate_nodes(self):
        other={**self.f.father,'id':fixtures.uid()}
        fact=self.f.assertion(subject_id=self.f.hero['id'],object_id=other['id'])
        self.f.apply([other,fact]);result=self.read()
        people=[node for node in result['nodes'] if node['id'] in (other['id'],self.f.father['id'])]
        self.assertEqual(len(people),2)
        self.assertEqual(len({node['label'] for node in people}),2)
        self.assertTrue(all('同名' in node['label'] for node in people))

    def test_old_source_removed_from_current_but_historical_readable(self):
        old=self.request(); changed=self.f.lib.add_version(self.f.p,self.f.chapter,'完全改写的正文。'.encode())
        self.f.accept(changed)
        result=self.read();self.assertEqual(result['relations'],[]);self.assertEqual(result['timeline'],[])
        self.assertTrue(result['unresolved']); self.assertIsNotNone(result['snapshot']['dirty_from'])
        past=self.service.explore(self.f.p,self.f.branch,old)
        self.assertTrue(past['historical']);self.assertEqual(len(past['relations']),1)

    def test_retirement_and_historical_revision(self):
        from tests.test_memory_retirement import RetirementTests
        f=RetirementTests();f.setUp();self.addCleanup(f.doCleanups)
        service=MemoryExplorer(f.lib)
        request={'focus_id':f.hero['id'],'query':{'memory_revision':1,'base_revision':1,'story_axis':'main','story_at':2,
            'narrative':{'chapter':1,'scene':1},'policy':'author_audit','character_id':None,'entity_ids':[f.hero['id']]}}
        f.withdraw();self.assertEqual(len(service.explore(f.p,f.b,request)['relations']),1)
        request['query']['memory_revision']=2
        self.assertEqual(service.explore(f.p,f.b,request)['relations'],[])

    def test_closed_relation_not_rendered_as_current(self):
        self.f.apply([self.f.event(closures=[self.fact['id']],story=self.f.story(start=10))])
        self.assertEqual(self.read()['relations'],[])
        self.assertEqual(len(self.read(query=self.f.query_args(entity_ids=[self.f.hero['id']],story_at=5))['relations']),1)

    def test_scoping_options_and_http(self):
        with self.assertRaises(LibraryError):self.read(focus_id=self.f.father['id'])
        with self.assertRaises(LibraryError):self.service.explore(fixtures.uid(),self.f.branch,self.request())
        with self.assertRaises(ValueError):self.read(relation_offset=-1)
        self.assertEqual(self.service.options(self.f.p,self.f.branch,search='铜符')['items'][0]['id'],self.f.item['id'])
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from engine.studio_api import studio_router
        app=FastAPI();app.include_router(studio_router(self.f.root,lambda:self.f.lib,None))
        with TestClient(app) as client:
            base='/studio/projects/'+self.f.p
            self.assertEqual(client.get(base+'/memory-explorer-options').json()['total'],3)
            result=client.post(base+'/memory-explorer',json=self.request())
            self.assertEqual(result.status_code,200,result.text);self.assertEqual(result.json()['relation_total'],1)
