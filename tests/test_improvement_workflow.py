import json
import os
from pathlib import Path
import tempfile
import unittest
import uuid
from unittest.mock import patch
import httpx
from fastapi.testclient import TestClient
from cryptography.hazmat.primitives.twofactor.totp import TOTP
from cryptography.hazmat.primitives.hashes import SHA1
from cloud.app import create_app
from cloud.settings import Settings
from cloud.improvement import stage_rules, require_approval
from cloud.privacy import put
from engine.cloud_bridge import CloudBridge
from engine.rule_updates import RuleClient, advice_for
from engine.rule_protocol import RuleBundle, verify_rules
from engine.update_protocol import canonical, verify_policy, UpdateError
from engine.secure_storage import DataProtector, register, unregister
from tests.test_portable_update import UpdateFixture, envelope


class ImprovementTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.f=UpdateFixture(self.root/'portable')
        self.patch=patch('engine.update_trust.ROOT_KEYS',self.f.roots);self.patch.start()
        self.app=create_app(Settings(self.root/'cloud',os.urandom(32),'test'),clock=lambda:self.f.now)
        self.store=self.app.state.store;self.client=TestClient(self.app)
        (self.store.root/'releases').mkdir();(self.store.root/'releases/trust.json').write_bytes(canonical(self.f.policy))
        self.author=self.admin('author');self.reviewer=self.admin('reviewer');self.publisher=self.admin('publisher',roles=['publisher'])

    def tearDown(self):self.client.close();self.patch.stop();unregister(self.root);self.temp.cleanup()

    def admin(self,name,roles=None):
        identity=self.app.state.identity;email=name+'@example.invalid';password='synthetic-improvement-password'
        identity.register(email,password)
        with self.store.transaction() as db:
            action=db.execute('SELECT token FROM outbox WHERE recipient=?',(email,)).fetchone()[0]
        identity.consume_action(action,'verify')
        # Synthetic fixture setup; production role changes only use the protected admin route.
        with self.store.transaction() as db:
            db.execute('UPDATE accounts SET roles=?,totp_secret=? WHERE email=?',(json.dumps(roles or ['quality']),os.urandom(20),email))
        token=identity.login(email,password)['token']
        with self.store.transaction() as db:secret=db.execute('SELECT totp_secret FROM accounts WHERE email=?',(email,)).fetchone()[0]
        identity.verify_mfa(token,TOTP(secret,6,SHA1(),30).generate(self.f.now).decode())
        return {'Authorization':'Bearer '+token}

    def case(self,split,group):
        value={'id':uuid.uuid4().hex,'split':split,'origin':'synthetic','feature_id':'book_title','genre':'悬疑',
               'synthetic_group':group,'input_text':'合成档案馆故事','rubric':'不得出现具体数量，应有有据矛盾'}
        result=self.client.post('/v1/admin/evaluation-cases',headers=self.reviewer,json=value)
        self.assertEqual(result.status_code,200,result.text);return value

    def candidate(self,collision=False):
        development=self.case('development','same' if collision else 'dev')
        self.held=[self.case('holdout','same' if collision else 'one'),self.case('holdout','two')]
        self.issue={'id':uuid.uuid4().hex,'summary':'合成测试：改善书名冲突表达','feature_id':'book_title','genre':'悬疑',
                    'source_ids':[],'rule_ids':['title_conflict_review','urban_opening_focus'],
                    'development_case_ids':[development['id']],'holdout_case_ids':[c['id'] for c in self.held]}
        result=self.client.post('/v1/admin/improvements',headers=self.author,json=self.issue)
        return result

    def evaluation(self):
        self.assertEqual(self.candidate().status_code,200)
        self.result={'id':uuid.uuid4().hex,'improvement_id':self.issue['id'],
            'comparisons':[{'case_id':c['id'],'before_text':'三个失踪者','after_text':'档案里死去的人竟是我','before_pass':False,'after_pass':True,'reason':'合成评分：删除具体数量，呈现存在冲突'} for c in self.held],
            'independent_review_confirmed':True,'decision':'approve','limitations':'仅合成流程演练，不是真实文学效果证据'}
        return self.result

    def signed(self):
        payload=self.evaluation();response=self.client.post('/v1/admin/evaluations',headers=self.reviewer,json=payload)
        self.assertEqual(response.status_code,200,response.text)
        value={'protocol':'inkrealm-writing-rules-1','id':'synthetic-rules','sequence':1,'version':'1.1.0','engine_protocol':1,
            'published_at':self.f.now-1,'expires_at':self.f.now+4000,'improvement_id':self.issue['id'],'evaluation_id':payload['id'],
            'rule_ids':self.issue['rule_ids'],'notes':'合成试用演练，仅用于自动化测试'}
        signed=envelope(value,self.f.key,'release');stage_rules(self.store,signed,self.f.now)
        return signed

    def publish(self):
        return self.client.put('/v1/admin/rules/synthetic-rules',headers=self.publisher,json={'expected_revision':1,'state':'published','public_notes_reviewed':True})

    def test_groups_immutable_cases_and_independent_review(self):
        self.assertEqual(self.candidate(collision=True).status_code,409)
        case=self.held[0];case['input_text']='changed'
        self.assertEqual(self.client.post('/v1/admin/evaluation-cases',headers=self.reviewer,json=case).status_code,409)
        payload=self.evaluation()
        self.assertEqual(self.client.post('/v1/admin/evaluations',headers=self.author,json=payload).status_code,409)
        bad=json.loads(json.dumps(payload));bad['comparisons'][0].update(before_pass=True,after_pass=False)
        self.assertEqual(self.client.post('/v1/admin/evaluations',headers=self.reviewer,json=bad).status_code,409)
        bad['decision']='reject'
        self.assertEqual(self.client.post('/v1/admin/evaluations',headers=self.reviewer,json=bad).status_code,200)
        with self.store.transaction() as db:
            with self.assertRaises(Exception):require_approval(db,{'improvement_id':self.issue['id'],'evaluation_id':bad['id']},'test')

    def test_approved_signed_publish_pause_and_synthetic_production_gate(self):
        signed=self.signed()
        self.assertIsNone(self.client.get('/v1/public/rules/latest').json()['release'])
        self.assertEqual(self.publish().status_code,200)
        self.assertEqual(self.client.get('/v1/public/rules/latest').json()['release'],signed)
        with self.store.transaction() as db:
            with self.assertRaises(Exception):require_approval(db,signed['signed'],'production')
        self.assertEqual(self.client.put('/v1/admin/rules/synthetic-rules',headers=self.author,json={'expected_revision':2,'state':'paused','public_notes_reviewed':True}).status_code,403)
        self.assertEqual(self.client.put('/v1/admin/rules/synthetic-rules',headers=self.publisher,json={'expected_revision':2,'state':'paused','public_notes_reviewed':True}).status_code,200)
        self.assertIsNone(self.client.get('/v1/public/rules/latest').json()['release'])

    def local(self):
        directory=self.root/'local';directory.mkdir();register(directory,DataProtector(os.urandom(32)));self.requests=[]
        def transport(request):
            self.requests.append(request)
            response=self.client.request(request.method,request.url.path,headers={'host':'testserver'})
            return httpx.Response(response.status_code,json=response.json())
        bridge=CloudBridge(directory,origin='https://example.invalid',transport=httpx.MockTransport(transport))
        return RuleClient(bridge,roots=self.f.roots,clock=lambda:self.f.now)

    def test_trial_explicit_genre_scope_encryption_offline_and_withdrawal(self):
        self.signed();self.publish();local=self.local()
        self.assertIsNone(local.current());local.check();self.assertIsNone(local.current())
        local.enable(True);self.assertEqual(local.current().version,'1.1.0')
        self.assertEqual(advice_for(local.bridge.directory,'draft','日常',1)[1],[])
        self.assertEqual(len(advice_for(local.bridge.directory,'draft','都市高武',1)[1]),1)
        self.assertEqual(advice_for(local.bridge.directory,'draft','都市高武',2)[1],[])
        self.assertEqual(len(advice_for(local.bridge.directory,'title','悬疑',1)[1]),1)
        self.assertNotIn(b'title_conflict_review',(local.bridge.directory/'rule-trial.enc').read_bytes())
        self.assertTrue(all('authorization' not in r.headers for r in self.requests))
        self.client.put('/v1/admin/rules/synthetic-rules',headers=self.publisher,json={'expected_revision':2,'state':'withdrawn','public_notes_reviewed':True})
        local.check();self.assertIsNone(local.current());self.assertFalse(local.status()['enabled'])

    def test_unknown_rules_tampering_revocation_and_clock_fail_closed(self):
        signed=self.signed();self.publish();policy=verify_policy(self.f.policy,self.f.roots,self.f.now)
        with self.assertRaises(ValueError):RuleBundle.model_validate(signed['signed']|{'rule_ids':['run_command']})
        with self.assertRaises(UpdateError):verify_rules(signed|{'signed':signed['signed']|{'notes':'changed'}},policy,self.f.now)
        local=self.local();local.enable(True);self.f.now-=100
        self.assertIsNone(local.current());self.f.now+=100
        revoked=dict(self.f.policy['signed']);revoked.update(sequence=2,revoked=['release'])
        (self.store.root/'releases/trust.json').write_bytes(canonical(envelope(revoked,self.f.root_key,'offline')))
        local.check();self.assertIsNone(local.current())

    def test_delete_sample_invalidates_derived_candidate_and_public_release(self):
        signed=self.signed();self.publish();source=uuid.uuid4().hex
        with self.store.transaction() as db:
            put(db,'sample',source,'a'*32,{'purpose':'internal_evaluation_only'},self.f.now)
            for kind,id in [('improvement',self.issue['id']),('evaluation_run',self.result['id'])]:
                row=db.execute('SELECT payload FROM documents WHERE kind=? AND id=?',(kind,id)).fetchone();value=json.loads(row[0]);value['source_ids']=[source]
                db.execute('UPDATE documents SET payload=? WHERE kind=? AND id=?',(json.dumps(value),kind,id))
        from cloud.erasure import write_data_record,purge_data
        record=write_data_record(self.store,'a'*32,[{'kind':'sample','id':source}],self.f.now)
        with self.store.transaction() as db:purge_data(db,record)
        self.assertIsNone(self.client.get('/v1/public/rules/latest').json()['release'])


if __name__=='__main__':unittest.main()
