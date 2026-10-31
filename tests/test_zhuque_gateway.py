import asyncio
import base64
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid

import httpx
from fastapi.testclient import TestClient

from engine.app import create_app
from engine.credential_vault import CredentialVault
from engine.documents import DocumentStore
from engine.library import Library, LibraryError, RevisionConflict
from engine.skill_registry import digest
from engine.skill_runtime import SkillRuntime
from engine.workspace_backup import create_workspace_backup, restore_workspace_backup
from engine.zhuque_gateway import ZhuqueGateway
from engine.zhuque_provider import ZhuqueProvider, gateway_origin, public_gateway, validate_result, ROUTE
from tests.test_connections import FixtureProtection

KEY='fixture-zhuque-secret-not-real'
ORIGIN='https://synthetic-gateway.example'
def uid():return uuid.uuid4().hex
def response(text):return json.dumps({'status':'success','labels_ratio':{'0':0.7,'1':0,'2':0.3},
    'segment_labels':[{'text':text,'label':2,'conf':0.8,'order':1,'position':[0,len(text)]}]},ensure_ascii=False).encode()


class ZhuqueGatewayTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.lib=Library(self.root/'formal-library');self.project=self.lib.create_project('网关测试')
        self.text='甲把信放在桌上。\n乙😀没有拆开。'
        self.doc=DocumentStore(self.lib).import_article(self.project,document_id=uid(),title='固定原稿',data=self.text.encode(),filename='原稿.txt')
        self.runtime=SkillRuntime(self.root/'formal-runtime');self.protection=FixtureProtection()
        self.vault=CredentialVault(self.root/'detection-credentials',protector=self.protection)
        self.sent=[];self.now=[1000.0]
        self.handler=lambda req:httpx.Response(200,content=response(json.loads(req.content)['text']))
        async def send(req):
            self.sent.append(req);result=self.handler(req)
            return await result if asyncio.iscoroutine(result) else result
        self.provider=ZhuqueProvider(transport=httpx.MockTransport(send),resolver=lambda origin:None)
        self.service=ZhuqueGateway(self.lib,self.runtime,self.root,vault=self.vault,provider=self.provider,clock=lambda:self.now[0])
        self.config={'request_id':uid(),'expected_revision':0,'origin':ORIGIN,'api_key':KEY,'max_calls':3,'confirmed':True}
        self.service.configure(self.project,self.config)

    def plan(self,**changes):
        connection=self.service.status(self.project)['connection']
        return self.service.prepare(self.project,{'request_id':uid(),'connection_id':connection['id'],'connection_revision':connection['revision'],
            'document_id':self.doc['id'],'version_id':self.doc['version_id'],'start':0,'end':len(self.text),'confirmed':True,**changes})

    def send(self,plan=None):
        plan=plan or self.plan()
        return asyncio.run(self.service.send(self.project,{'plan_id':plan['group_id'],'confirmed_upload_and_cost':True}))

    def archive(self,job):return self.service.archive(self.project,job['id'],{'report_hash':job['report_hash'],'confirmed':True})

    def test_fixed_submission_raw_evidence_independent_metrics_and_idempotent_archiving(self):
        plan=self.plan();self.assertEqual(self.sent,[])
        job=self.send(plan);self.assertEqual(job['state'],'received')
        self.assertEqual(str(self.sent[0].url),ORIGIN+ROUTE)
        self.assertEqual(json.loads(self.sent[0].content),{'text':self.text,'is_merge':True})
        self.assertEqual(self.sent[0].headers['authorization'],'Bearer '+KEY)
        self.assertEqual(self.send(plan),job);self.assertEqual(len(self.sent),1)
        preview=self.service.preview(self.project,job['id']);self.assertEqual(base64.b64decode(preview['raw_base64']),response(self.text))
        self.assertEqual(self.service.reports.list(self.project)['items'],[])
        with self.assertRaises(LibraryError):self.service.archive(self.project,job['id'],{'report_hash':'0'*64,'confirmed':True})
        result=self.archive(job);self.assertEqual(result,self.archive(job))
        reports=self.service.reports.list(self.project)['items'];self.assertEqual(len(reports),2)
        values={r['payload']['mapping']['metric']:r['current_result']['field_value'] for r in reports}
        self.assertEqual(values,{'ai':0,'suspected':0.3})
        for report in reports:
            self.assertEqual(self.lib.read_blob(self.project,report['report_hash']),response(self.text))
            self.assertEqual(report['payload']['evidence']['origin'],'api_response')
            self.assertFalse(report['current_result']['service_verified'])
        ledger=self.service.attempts.get(self.project,plan['group_id'])
        self.assertEqual(ledger['counts']['completed'],1);self.assertEqual(ledger['counts']['not_met'],1)
        self.assertEqual(ledger['unknown_cost_attempts'],1)
        self.assertEqual(DocumentStore(self.lib).read_article(self.project,self.doc['id']),self.text.encode())
        with self.runtime._transaction() as db:
            self.assertNotIn(KEY,' '.join(row['detail'] for row in db.execute('SELECT detail FROM lifecycle_events')))
        self.assertNotIn(KEY,json.dumps(self.service.status(self.project)))
        self.assertNotIn(KEY.encode(),self.vault.path.read_bytes())

    def test_partial_submission_never_becomes_full_document_zero(self):
        job=self.send(self.plan(start=1,end=5));self.archive(job)
        reports=self.service.reports.list(self.project)['items']
        self.assertTrue(all(r['payload']['mapping']['scope']=='segments' for r in reports))
        self.assertTrue(all(r['current_result']['goal_result']!='met' for r in reports))
        self.assertEqual(json.loads(self.sent[0].content)['text'],self.text[1:5])

    def test_consent_source_connection_and_public_endpoint_guards(self):
        for origin in ('http://example.com','https://127.0.0.1','https://localhost','https://x.local',
                       'https://user:secret@example.com','https://example.com/path','https://example.com?a=secret','https://example.com:bad'):
            with self.subTest(origin=origin),self.assertRaises(LibraryError):gateway_origin(origin)
        with patch('engine.zhuque_provider.socket.getaddrinfo',return_value=[(2,1,6,'',('127.0.0.1',443))]):
            with self.assertRaises(LibraryError):public_gateway(ORIGIN)
        with self.assertRaises(LibraryError):self.plan(confirmed=False)
        with self.assertRaises(LibraryError):self.plan(end=20001)
        plan=self.plan()
        with self.assertRaises(LibraryError):asyncio.run(self.service.send(self.project,{'plan_id':plan['group_id']}))
        with self.assertRaises(LibraryError):asyncio.run(self.service.send(self.lib.create_project('其他作品'),{'plan_id':plan['group_id'],'confirmed_upload_and_cost':True}))
        self.service.configure(self.project,{**self.config,'request_id':uid(),'expected_revision':1})
        with self.assertRaises(RevisionConflict):self.send(plan)
        self.assertEqual(self.sent,[])

    def test_concurrent_consumers_and_budget_only_send_once(self):
        plan=self.plan()
        async def concurrent():
            request={'plan_id':plan['group_id'],'confirmed_upload_and_cost':True}
            return await asyncio.gather(self.service.send(self.project,request),self.service.send(self.project,request))
        jobs=asyncio.run(concurrent());self.assertEqual(len(self.sent),1);self.assertEqual(jobs[0]['id'],jobs[1]['id'])
        self.service.configure(self.project,{**self.config,'request_id':uid(),'expected_revision':1,'max_calls':1})
        self.send()
        with self.assertRaises(LibraryError):self.send()
        self.assertEqual(len(self.sent),2)

    def test_unknown_result_blocks_new_upload_and_does_not_replay_after_acknowledgement(self):
        def disconnected(_):raise httpx.ReadError('synthetic network interruption')
        self.handler=disconnected;plan=self.plan();job=self.send(plan)
        self.assertEqual(job['state'],'unknown');self.assertEqual(self.service.status(self.project)['pending_global'],1)
        with self.assertRaises(LibraryError):self.service.disconnect(self.project,True)
        with self.assertRaises(LibraryError):self.service.configure(self.project,{**self.config,'request_id':uid(),'expected_revision':1})
        self.service.acknowledge_unknown(self.project,job['id'],True)
        self.assertEqual(self.send(plan)['state'],'unknown_acknowledged');self.assertEqual(len(self.sent),1)
        self.assertEqual(self.service.attempts.get(self.project,plan['group_id'])['counts']['unknown'],1)

    def test_permission_error_pauses_and_redirect_never_sends_key_to_other_host(self):
        self.handler=lambda _:httpx.Response(302,headers={'location':'https://other.example/'})
        self.assertEqual(self.send()['state'],'failed');self.assertEqual(len(self.sent),1)
        self.handler=lambda _:httpx.Response(403,json={'error':KEY})
        job=self.send();self.assertEqual(job['state'],'failed')
        status=self.service.status(self.project);self.assertTrue(status['connection']['paused']);self.assertNotIn(KEY,json.dumps(status))
        with self.assertRaises(LibraryError):self.plan()
        self.assertEqual(self.service.attempts.get(self.project,job['plan_id'])['counts']['failed'],1)

    def test_malformed_or_wrong_coverage_report_is_preserved_but_not_a_zero_result(self):
        raw=b'{"status":"success","labels_ratio":{"0":1,"1":0,"2":0},"segment_labels":[]}'
        self.handler=lambda _:httpx.Response(200,content=raw)
        job=self.send();self.assertEqual(job['state'],'unverified_report');self.assertNotIn('values',job)
        result=self.archive(job);self.assertEqual(result['state'],'unverified_archived')
        record=self.service.reports.get(self.project,result['report_ids'][0])
        self.assertEqual(self.lib.read_blob(self.project,record['report_hash']),raw)
        self.assertEqual(record['current_result']['goal_result'],'not_evaluated')
        for invalid in (b'{"status":"success","labels_ratio":{"0":1,"1":0,"1":1,"2":0}}',
                        response('wrong original'),b'{"status":"success","labels_ratio":{"0":1,"1":NaN,"2":0}}'):
            with self.assertRaises(ValueError):validate_result(invalid,self.text)

    def test_archive_failure_resumes_without_duplicate_reports_or_network(self):
        job=self.send();original=self.service.reports.save;count=[0]
        def fail_second(*args):
            count[0]+=1
            if count[0]==2:raise LibraryError('synthetic write interruption')
            return original(*args)
        with patch.object(self.service.reports,'save',side_effect=fail_second),self.assertRaises(LibraryError):self.archive(job)
        self.assertEqual(len(self.service.reports.list(self.project)['items']),1)
        self.archive(job);self.assertEqual(len(self.service.reports.list(self.project)['items']),2);self.assertEqual(len(self.sent),1)

    def test_backup_inflight_rejected_restore_preserves_report_without_credentials(self):
        busy_destination=tempfile.TemporaryDirectory();self.addCleanup(busy_destination.cleanup)
        def handler(req):
            with self.assertRaises(LibraryError):create_workspace_backup(self.root,Path(busy_destination.name)/'busy')
            return httpx.Response(200,content=response(json.loads(req.content)['text']))
        self.handler=handler;job=self.send()
        with tempfile.TemporaryDirectory() as destination:
            target=Path(destination);create_workspace_backup(self.root,target/'backup')
            restore_workspace_backup(target/'backup',target/'restored')
            restored=target/'restored';self.assertFalse((restored/'detection-credentials').exists())
            service=ZhuqueGateway(Library(restored/'formal-library'),SkillRuntime(restored/'formal-runtime'),restored,
                vault=CredentialVault(restored/'detection-credentials',protector=FixtureProtection()))
            self.assertFalse(service.status(self.project)['connection']['configured'])
            self.assertEqual(service.preview(self.project,job['id'])['report_hash'],job['report_hash'])
            self.assertEqual(service.archive(self.project,job['id'],{'report_hash':job['report_hash'],'confirmed':True})['state'],'archived')

    def test_late_response_cannot_overwrite_acknowledged_unknown_outcome(self):
        plan=self.plan();job_id=digest(plan['group_id']+'-dispatch')[:32]
        def handler(req):
            self.now[0]+=100;self.service.acknowledge_unknown(self.project,job_id,True)
            return httpx.Response(200,content=response(json.loads(req.content)['text']))
        self.handler=handler;job=self.send(plan);self.assertEqual(job['state'],'late_report')
        self.archive(job)
        self.assertEqual(self.service.attempts.get(self.project,plan['group_id'])['counts']['unknown'],1)
        self.assertTrue(all(r['payload']['mapping'] is None for r in self.service.reports.list(self.project)['items']))

    def test_http_session_boundary_and_credentials_are_not_echoed(self):
        with patch('engine.zhuque_api.ZhuqueGateway',return_value=self.service):
            app=create_app(self.root,'local-fixture',53521)
            with TestClient(app,base_url='http://127.0.0.1:53521') as client:
                base=f'/workspace/studio/projects/{self.project}/detection/gateway'
                self.assertEqual(client.get(base).status_code,401)
                client.headers['Authorization']='Bearer local-fixture'
                self.assertEqual(client.get(base).status_code,200)
                for changes in ({'api_key':KEY+'\n'},{'origin':'https://'+KEY+'@example.com'},{'api_key':KEY*200}):
                    result=client.post(base+'/connection',json={**self.config,**changes})
                    self.assertEqual(result.status_code,422);self.assertNotIn(KEY,result.text)
