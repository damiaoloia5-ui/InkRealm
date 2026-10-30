import base64
import hashlib
import unittest
import uuid

from engine.detection_attempts import DetectionAttempts
from engine.evaluation_detection import EvaluationDetection
from engine.library import LibraryError, RevisionConflict


def uid(): return uuid.uuid4().hex
def sha(raw): return hashlib.sha256(raw).hexdigest()


class EvaluationDetectionTests(unittest.TestCase):
    def setUp(self):
        from tests.test_evaluation import EvaluationTests
        self.f=EvaluationTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        f=self.f;self.study=f.create();self.outcome=f.outcome(self.study)
        self.service=EvaluationDetection(f.lib,f.runtime);self.ledger=DetectionAttempts(f.lib)
        self.sample=f.samples[1]
        self.original=self.group(self.sample['version_id'])
        self.candidate=self.group(f.candidates[self.sample['id']])
        self.request={'request_id':uid(),'outcome_id':self.outcome,'original_group_id':self.original,
            'candidate_group_id':self.candidate,'note':'合成事前检测配对','confirmed':True}

    def group(self,version,**changes):
        source=self.ledger.reports.source(self.f.project,self.sample['document_id'],version)
        return self.ledger.create(self.f.project,{'request_id':uid(),'document_id':self.sample['document_id'],'version_id':version,
            'provider':'fixture','endpoint':'fixture-endpoint','provider_version':'unknown',
            'goals':[{'metric':'ai','goal':'exact_numeric_zero','field_path':['ai'],'unit':'percent'}],
            'scope':'full_document','spans':[{'start':0,'end':len(source['text'])}],'max_attempts':2,'author_confirmed':True,**changes})['id']

    def bind(self):
        result=self.service.bind(self.f.project,self.study,self.request)
        self.assertEqual(result,self.service.bind(self.f.project,self.study,self.request))
        return result

    def start(self,group):
        return self.ledger.start(self.f.project,group,{'request_id':uid(),'author_confirmed':True})['id']

    def finish(self,group,attempt,**changes):
        return self.ledger.finish(self.f.project,group,attempt,{'request_id':uid(),'status':'failed','actual_cost_minor':None,
            'note':'合成尝试','author_confirmed':True,**changes})

    def report(self,group,value=0):
        import json
        plan=self.ledger.get(self.f.project,group)['group']['payload']
        text=self.ledger.reports.source(self.f.project,plan['document_id'],plan['version_id'])['text']
        raw=json.dumps({'ai':value}).encode()
        report={'document_id':plan['document_id'],'version_id':plan['version_id'],'filename':'synthetic.json','format':'json',
            'report_base64':base64.b64encode(raw).decode(),'submission_text':text,
            'mapping':{'schema_version':'0.2.0','document_version':plan['version_id'],'source_hash':sha(text.encode()),
                'submission_hash':sha(text.encode()),'raw_report_hash':sha(raw),'preprocessing':'none','interpretation':'author_confirmed',
                **{k:plan[k] for k in ('provider','endpoint','provider_version','scope','spans')},**plan['goals'][0]}}
        return self.ledger.reports.save(self.f.project,{'request_id':uid(),'report':report,'author_confirmed':True,
            'preview_hash':self.ledger.reports.prepare(self.f.project,report)['preview_hash']})['id']

    def test_all_attempts_costs_and_version_specific_values_preserved(self):
        self.bind();f=self.f
        a=self.start(self.original);self.finish(self.original,a,status='failed')
        b=self.start(self.original);report=self.report(self.original,12)
        self.finish(self.original,b,status='completed',report_ids=[report],actual_cost_minor=10)
        c=self.start(self.candidate);report=self.report(self.candidate,0)
        self.finish(self.candidate,c,status='completed',report_ids=[report],actual_cost_minor=20)
        result=self.service.report(f.project,self.study);arms=result['pairs'][0]['arms']
        self.assertEqual(arms['original']['total_attempts'],2)
        self.assertEqual(arms['original']['counts']['failed'],1)
        self.assertEqual(arms['original']['unknown_cost_attempts'],1)
        self.assertEqual(arms['candidate']['known_cost_minor'],20)
        self.assertEqual(arms['candidate']['attempts'][0]['reports'][0]['value'],0)
        self.assertEqual(arms['original']['attempts'][1]['reports'][0]['value'],12)
        self.assertFalse(result['affects_reading_verdict']);self.assertFalse(result['service_verified'])
        self.assertEqual(f.store.report(f.project,self.study)['evaluation_status'],'inconclusive')
        self.assertEqual(self.service.options(f.project,self.study),[])

    def test_started_groups_cannot_be_selected_after_results(self):
        self.start(self.original)
        with self.assertRaises(LibraryError):self.bind()
        self.assertEqual(self.service.report(self.f.project,self.study)['pairs'],[])

    def test_mismatched_service_metric_budget_and_partial_scope_rejected(self):
        for changes in ({'endpoint':'other'},{'max_attempts':3},{'max_cost_minor':5},{'currency':'USD'},
                {'goals':[{'metric':'suspected','goal':'exact_numeric_zero','field_path':['suspected'],'unit':'percent'}]},
                {'scope':'segments','spans':[{'start':0,'end':1}]}):
            group=self.group(self.f.candidates[self.sample['id']],**changes)
            with self.assertRaises(LibraryError):self.service.bind(self.f.project,self.study,{**self.request,'candidate_group_id':group})

    def test_cross_version_swapping_duplicate_pair_and_missing_confirmation_rejected(self):
        f=self.f
        for changes in ({'confirmed':False},{'original_group_id':self.candidate,'candidate_group_id':self.original},
                {'outcome_id':uid()},{'candidate_group_id':self.original}):
            with self.assertRaises(LibraryError):self.service.bind(f.project,self.study,{**self.request,**changes})
        self.bind()
        with self.assertRaises(RevisionConflict):self.service.bind(f.project,self.study,{**self.request,'request_id':uid()})
        with self.assertRaises(LibraryError):self.service.report('foreign',self.study)
        replacement=self.group(f.candidates[self.sample['id']])
        with self.assertRaises(RevisionConflict):self.service.bind(f.project,self.study,{**self.request,'request_id':uid(),'candidate_group_id':replacement})

    def test_authenticated_api_preserves_binding_retry(self):
        from fastapi.testclient import TestClient
        from engine.app import create_app
        f=self.f
        with TestClient(create_app(f.root,'fixture-session',49123),base_url='http://127.0.0.1:49123',
                headers={'Authorization':'Bearer fixture-session','Origin':'http://tauri.localhost'}) as client:
            url='/workspace/studio/projects/'+f.project+'/evaluations/'+self.study+'/detection-pairs'
            self.assertEqual(len(client.get(url+'/options').json()),2)
            made=client.post(url,json=self.request);self.assertEqual(made.status_code,200,made.text)
            self.assertEqual(made.json(),client.post(url,json=self.request).json())
            self.assertEqual(len(client.get(url).json()['pairs']),1)
            self.assertEqual(client.get(url,headers={'Authorization':''}).status_code,401)
