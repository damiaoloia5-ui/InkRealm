import copy
import unittest
from unittest.mock import patch

from engine.library import LibraryError, RevisionConflict
from engine.memory_impact import MemoryImpact, dependency_closure
from tests import test_memory_retirement as fixtures


class ImpactTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.RetirementTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.service=MemoryImpact(self.f.lib)

    def preview(self,**request):return self.service.preview(self.f.p,self.f.b,request)

    def source(self,**changes):
        return {'chapter_id':self.f.c,'version_id':self.f.v['id'],'ranges':[{'start':0,'end':1,'exact_quote':'甲'}],**changes}

    def test_source_range_and_dependency_roots_have_exact_closure(self):
        root=self.preview(roots=[self.f.fact['id']]);source=self.preview(**self.source())
        expected={self.f.fact['id'],self.f.event['id'],self.f.knowledge['id']}
        self.assertEqual({r['record_id'] for r in root['affected']},expected)
        self.assertEqual(set(source['roots']),expected)
        self.assertEqual(root['counts']['outside_recorded_dependencies'],1)
        self.assertEqual(root['counts']['dependent'],2)
        self.assertTrue(source['source']['is_current']);self.assertTrue(self.service.recheck(root))
        self.assertFalse(root['prose_changed']);self.assertFalse(root['semantic_impact_verified'])

    def test_unmatched_range_and_insertion_boundary_are_honest(self):
        empty=self.preview(**self.source(ranges=[{'start':2,'end':4,'exact_quote':'铜符'}]))
        self.assertEqual(empty['affected'],[]);self.assertTrue(empty['limitations'])
        insertion=self.preview(**self.source(ranges=[{'start':1,'end':1,'exact_quote':''}]))
        self.assertEqual(len(insertion['roots']),3)

    def test_unknown_or_foreign_sources_and_quotes_rejected(self):
        for request in ({'roots':[fixtures.uid()]},{'roots':[self.f.fact['id']]*2},self.source(version_id=fixtures.uid()),
            self.source(ranges=[{'start':0,'end':1,'exact_quote':'错'}])):
            with self.assertRaises((LibraryError,ValueError)):self.preview(**request)
        with self.assertRaises(LibraryError):self.service.preview(fixtures.uid(),self.f.b,{'roots':[self.f.fact['id']]})

    def test_new_memory_invalidates_report_and_retired_records_are_excluded(self):
        old=self.preview(roots=[self.f.fact['id']]);self.f.apply([{'id':fixtures.uid(),'kind':'entity','entity_type':'place','name':'新地点'}])
        with self.assertRaises(RevisionConflict):self.service.recheck(old)
        self.f.withdraw()
        self.assertEqual(self.preview(**self.source())['affected'],[])
        with self.assertRaises(LibraryError):self.preview(roots=[self.f.fact['id']])

    def test_preview_cannot_clear_dirty_or_overwrite_formal_versions(self):
        before=self.f.lib.read_version(self.f.p,self.f.c,self.f.v['id'])
        gate=self.service.gate.state(self.f.p,self.f.b)
        self.preview(**self.source())
        self.assertEqual(gate,self.service.gate.state(self.f.p,self.f.b))
        self.assertEqual(before,self.f.lib.read_version(self.f.p,self.f.c,self.f.v['id']))

    def test_historical_source_is_explicit_and_excess_impact_is_not_truncated(self):
        original=self.preview(**self.source())
        changed=self.f.lib.add_version(self.f.p,self.f.c,'甲没有铜符。'.encode(),parent_id=self.f.v['id'])
        self.f.lib.accept(self.f.p,self.f.c,changed['id'],base_revision=1,expected_current_version=self.f.v['id'],
            candidate_hash=changed['content_hash'],review={'decision':'approved','reviewer':'author','reviewed_hash':changed['content_hash']},
            request_id=fixtures.uid(),author_confirmed=True)
        with self.assertRaises(RevisionConflict):self.service.recheck(original)
        self.assertFalse(self.preview(**self.source())['source']['is_current'])
        with patch('engine.memory_impact.dependency_closure',return_value={str(i):None for i in range(4097)}):
            with self.assertRaises(LibraryError):self.preview(roots=[self.f.fact['id']])

    def test_effect_propagation_includes_event_products_and_closures(self):
        fact=copy.deepcopy(self.f.fact);fact['id']=fixtures.uid()
        event=copy.deepcopy(self.f.event);event['additions']=[fact['id']]
        knowledge=copy.deepcopy(self.f.knowledge);knowledge['assertion_id']=fact['id']
        records={r['id']:r for r in (self.f.hero,self.f.fact,fact,event,knowledge)}
        affected=dependency_closure(records,[event['id']])
        self.assertIn(fact['id'],affected);self.assertIn(knowledge['id'],affected)
        self.assertNotIn(self.f.hero['id'],affected)
        event['additions']=[];event['closures']=[fact['id']]
        self.assertIn(fact['id'],dependency_closure(records,[event['id']]))

    def test_large_dependency_chain_is_iterative_and_excludes_controls(self):
        records={}
        for i in range(12000):
            key=f'{i:032x}';records[key]={'id':key,'kind':'event','affected_entities':[],
                'preconditions':[],'additions':[],'closures':[],'after_events':[f'{i-1:032x}'] if i else []}
        controls={f'{i:032x}':{'id':f'{i:032x}','kind':'entity','name':'对照'} for i in range(12000,13000)}
        records.update(controls);affected=dependency_closure(records,[f'{0:032x}'])
        self.assertEqual(len(affected),12000);self.assertFalse(set(controls)&set(affected))

    def test_paginated_search_and_http_route(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from engine.studio_api import studio_router
        rows=self.service.options(self.f.p,self.f.b,query='持有')['items']
        self.assertEqual([r['id'] for r in rows],[self.f.fact['id']])
        self.assertEqual(self.service.options(self.f.p,self.f.b,offset=100)['items'],[])
        app=FastAPI();app.include_router(studio_router(self.f.root,lambda:self.f.lib,None))
        with TestClient(app) as client:
            base='/studio/projects/'+self.f.p
            self.assertEqual(client.get(base+'/memory-impact-options').json()['total'],4)
            result=client.post(base+'/memory-impact',json={'roots':[self.f.fact['id']]})
            self.assertEqual(result.status_code,200,result.text);self.assertTrue(result.json()['gate_unchanged'])
