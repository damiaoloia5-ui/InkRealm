import base64
import copy
import json
import unittest

from engine.detection_evidence import digest
from engine.library import LibraryError
from tests import test_detection_store as fixtures


class ComparisonTests(unittest.TestCase):
    setUp = fixtures.DetectionStoreTests.setUp

    def save(self, metric='ai', value=0, **mapping_changes):
        req = copy.deepcopy(self.req)
        raw = json.dumps({metric:value}).encode()
        req['report_base64'] = base64.b64encode(raw).decode()
        req['mapping'].update(metric=metric, field_path=[metric], raw_report_hash=digest(raw))
        req['mapping'].update(mapping_changes)
        if req['mapping']['scope'] == 'segments':
            span = req['mapping']['spans'][0]
            req['submission_text'] = req['submission_text'][span['start']:span['end']]
            req['mapping']['submission_hash'] = digest(req['submission_text'].encode())
        prepared = self.store.prepare(self.project, req)
        return self.store.save(self.project, {'request_id':fixtures.uid(), 'report':req,
            'author_confirmed':True, 'preview_hash':prepared['preview_hash']})['id']

    def compare(self, ids, metrics=('ai','suspected'), goal='exact_numeric_zero'):
        return self.store.compare(self.project, {'report_ids':ids,
            'goals':[{'metric':m,'goal':goal} for m in metrics]})

    def test_ai_zero_does_not_hide_suspected_nonzero_or_missing_metric(self):
        ai = self.save(); suspected = self.save('suspected', 15)
        group = self.compare([ai,suspected])['groups'][0]
        self.assertEqual([g['goal_result'] for g in group['goals']], ['met','not_met'])
        self.assertEqual(group['selected_reports_result'], 'not_met')
        self.assertEqual(group['goals'][1]['values'][0]['value'], 15)
        self.assertEqual(self.compare([ai])['groups'][0]['selected_reports_result'],'indeterminate')

    def test_overlapping_segments_union_is_not_full_document_result(self):
        a = self.save(scope='segments',spans=[{'start':0,'end':2}])
        b = self.save(scope='segments',spans=[{'start':1,'end':4}])
        goal = self.compare([a,b],('ai',))['groups'][0]['goals'][0]
        self.assertEqual(goal['coverage'],1)
        self.assertEqual(goal['covered_spans'],[[0,4]])
        self.assertEqual(goal['covered_characters'],4)
        self.assertEqual(goal['goal_result'],'indeterminate')
        self.assertEqual(goal['whole_report_count'],0)

    def test_endpoints_and_document_identity_do_not_merge(self):
        a = self.save(); b = self.save('suspected',0,endpoint='different')
        result = self.compare([a,b])
        self.assertEqual(len(result['groups']),2)
        self.assertTrue(all(g['selected_reports_result']=='indeterminate' for g in result['groups']))
        _, self.req, _ = fixtures.fixture(self.lib,self.project)
        c = self.save()
        self.assertEqual(len(self.compare([a,c],('ai',))['groups']),2)

    def test_no_best_score_selection_and_no_goal_conversion(self):
        a = self.save(); b = self.save(value=3)
        group = self.compare([a,b],('ai',))['groups'][0]
        self.assertEqual(group['selected_reports_result'],'not_met')
        self.assertEqual(len(group['goals'][0]['values']),2)
        displayed = self.save(value='0%',goal='reported_zero')
        self.assertEqual(self.compare([displayed],('ai',))['groups'][0]['selected_reports_result'],'indeterminate')
        self.assertEqual(self.compare([displayed],('ai',),'reported_zero')['groups'][0]['selected_reports_result'],'met')

    def test_unverified_and_human_fields_cannot_fill_ai_goal(self):
        a = self.save(interpretation='unverified'); b = self.save('human',100)
        group = self.compare([a,b],('ai',))['groups'][0]
        self.assertEqual(group['selected_reports_result'],'indeterminate')
        self.assertEqual(group['goals'][0]['coverage'],0)
        self.assertEqual(group['goals'][0]['unknown_ids'],[a])

    def test_unknown_version_and_cross_project_rejected_and_reads_do_not_mutate(self):
        a = self.save()
        before = self.store.list(self.project)
        result = self.compare([a],('ai',))
        self.assertFalse(result['persisted']); self.assertFalse(result['service_verified'])
        self.assertEqual(before,self.store.list(self.project))
        other = self.lib.create_project('其他作品')
        with self.assertRaises(LibraryError):
            self.store.compare(other, {'report_ids':[a],'goals':[{'metric':'ai','goal':'exact_numeric_zero'}]})
        with self.assertRaises(LibraryError): self.compare([fixtures.uid()])
        with self.assertRaises(ValueError): self.compare([a,a])
        with self.assertRaises(ValueError): self.compare([a],('human',))
        with self.assertRaises(ValueError): self.compare([a],('ai','ai'))

    def test_unbound_report_listed_separately(self):
        req = {'filename':'old.json','format':'json','report_base64':base64.b64encode(b'{"legacy":true}').decode()}
        p = self.store.prepare(self.project,req)
        receipt = self.store.save(self.project,{'request_id':fixtures.uid(),'report':req,'author_confirmed':True,'preview_hash':p['preview_hash']})
        result = self.compare([receipt['id']])
        self.assertEqual(result['groups'],[])
        self.assertEqual(result['unlinked_ids'],[receipt['id']])
