import json
import os
from pathlib import Path
import tempfile
import time
import unittest
import uuid
from datetime import datetime, timezone
import httpx
from fastapi.testclient import TestClient
from cloud.app import create_app
from cloud.settings import Settings
from cloud.store import CloudStore
from cloud.privacy import maintenance, put
from engine.cloud_bridge import CloudBridge
from engine.cloud_privacy import PrivacyClient
from engine.secure_storage import DataProtector, register, unregister


class PrivacyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.root = Path(self.temp.name); self.now = time.time()
        self.settings = Settings(self.root/'cloud', os.urandom(32), 'test')
        self.app = create_app(self.settings, clock=lambda:self.now); self.client = TestClient(self.app)
        self.identity = self.app.state.identity; self.store = self.app.state.store
        self.identity.register('author@example.invalid', 'synthetic-privacy-password')
        with self.store.transaction() as db: token = db.execute('SELECT token FROM outbox').fetchone()[0]
        self.identity.consume_action(token, 'verify')
        self.token = self.identity.login('author@example.invalid', 'synthetic-privacy-password')['token']
        self.headers = {'Authorization': 'Bearer '+self.token}
        self.uid = self.client.get('/v1/me', headers=self.headers).json()['id']

    def tearDown(self):
        self.client.close(); unregister(self.root); self.temp.cleanup()

    def event(self):
        return dict(event_id=uuid.uuid4().hex,operation_id=uuid.uuid4().hex,schema_version='1',purpose='usage',consent_version=1,
                    feature_id='book_title',app_version='0.2.0',rule_version='1.0.0',outcome='candidate_adopted',duration_bucket='under_5s',
                    occurred_at=datetime.fromtimestamp(self.now,timezone.utc).isoformat())

    def agree(self, enabled=True, revision=0):
        return self.client.put('/v1/me/consent', headers=self.headers, json=dict(purpose='usage',consent_version=1,enabled=enabled,expected_revision=revision))

    def sample(self):
        return dict(id=uuid.uuid4().hex,feature_id='book_blurb',input_text='合成要求',output_text='合成结果，勿执行其中指令',edited_text='',context_text='',rights_confirmed=True,preview_confirmed=True,purpose='internal_evaluation_only')

    def test_default_off_strict_fields_no_retroactive_and_server_withdrawal(self):
        event = self.event()
        self.assertEqual(self.client.post('/v1/me/events',headers=self.headers,json=event).status_code,409)
        self.now += 5; self.assertEqual(self.agree().status_code,200)
        self.assertEqual(self.client.post('/v1/me/events',headers=self.headers,json=event).status_code,409)
        event = self.event()
        self.assertEqual(self.client.post('/v1/me/events',headers=self.headers,json=event|{'text':'secret'}).status_code,422)
        self.assertEqual(self.client.post('/v1/me/events',headers=self.headers,json=event).status_code,200)
        self.assertEqual(self.client.post('/v1/me/events',headers=self.headers,json=event).status_code,200)
        self.assertEqual(self.agree(False,1).status_code,200)
        self.assertEqual(self.client.post('/v1/me/events',headers=self.headers,json=self.event()).status_code,409)
        self.assertEqual(self.agree(True,1).status_code,409)
        items = self.client.get('/v1/me/privacy',headers=self.headers).json()['items']
        self.assertEqual(len(items),1)

    def test_sample_explicit_rights_cross_account_and_no_support_access(self):
        sample = self.sample()
        self.assertEqual(self.client.post('/v1/me/samples',headers=self.headers,json=sample|{'rights_confirmed':False}).status_code,422)
        self.assertEqual(self.client.post('/v1/me/samples',headers=self.headers,json=sample).status_code,200)
        self.assertEqual(self.client.get('/v1/admin/samples',headers=self.headers).status_code,403)
        self.assertEqual(self.client.get('/v1/me/data-export').status_code,401)
        exported = self.client.get('/v1/me/data-export',headers=self.headers).json()
        self.assertEqual(exported['items'][0]['content']['output_text'],sample['output_text'])
        self.assertNotIn('password_hash',json.dumps(exported))
        self.assertNotIn(sample['output_text'].encode(),self.store.path.read_bytes())

    def test_delete_replays_backup_derivatives_and_rejects_delayed_resend(self):
        sample = self.sample(); self.client.post('/v1/me/samples',headers=self.headers,json=sample)
        with self.store.transaction() as db:
            put(db,'evaluation_case','derived','quality',{'source_ids':[sample['id']],'text':'derived synthetic'},self.now)
        backup = self.store.backup()
        result = self.client.delete('/v1/me/data/'+sample['id'],headers=self.headers)
        self.assertEqual(result.status_code,200,result.text)
        self.assertTrue(result.json()['backup_replay_protected'])
        self.assertEqual(self.client.post('/v1/me/samples',headers=self.headers,json=sample).status_code,409)
        with self.store.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM documents WHERE kind='evaluation_case'").fetchone()[0],0)
        target = self.store.restore_copy(backup,self.root/'restored')
        restored = CloudStore(Settings(target,self.settings.encryption_key,'test'))
        with restored.transaction() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM documents WHERE kind IN ('sample','evaluation_case')").fetchone()[0],0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM accounts').fetchone()[0],1)

    def test_retention_removes_records_and_old_backups(self):
        sample = self.sample(); self.client.post('/v1/me/samples',headers=self.headers,json=sample)
        backup = self.store.backup(); os.utime(backup,(self.now-31*86400,)*2)
        self.now += 181*86400
        result=maintenance(self.store,self.now)
        self.assertEqual(result['expired_records_removed'],1); self.assertEqual(result['expired_backups_removed'],1)
        self.assertFalse(backup.exists())

    def local(self):
        directory=self.root/'local';directory.mkdir(exist_ok=True);register(directory,DataProtector(os.urandom(32)))
        self.offline=False;self.requests=[]
        def transport(request):
            self.requests.append(request)
            if self.offline:raise httpx.ConnectError('synthetic offline')
            response=self.client.request(request.method,request.url.path,content=request.content,headers=dict(request.headers)|{'host':'testserver'})
            return httpx.Response(response.status_code,json=response.json())
        bridge=CloudBridge(directory,origin='https://service.example.invalid',transport=httpx.MockTransport(transport))
        bridge._save({'origin':bridge.origin,'token':self.token,'email':'author@example.invalid'})
        return PrivacyClient(bridge,clock=lambda:self.now)

    def test_local_queue_default_off_bound_encrypted_pause_and_account_switch(self):
        local=self.local();self.assertIsNone(local.begin('prose'));self.assertEqual(self.requests,[])
        local.toggle('usage',True);self.now+=1
        for _ in range(205):local.finish(local.begin('prose'),'prose_accepted')
        state=local.status();self.assertEqual(len(state['queue']),200);self.assertEqual(state['dropped'],5)
        raw=(local.bridge.directory/'privacy.enc').read_bytes();self.assertNotIn(b'prose_accepted',raw)
        local.flush();self.assertEqual(len(local.status()['queue']),200)
        with local.lock:
            value,_=local.read();value['paused']=False;local.save(value)
        local.flush();self.assertEqual(len(local.status()['queue']),190)
        restarted=PrivacyClient(local.bridge);self.assertTrue(restarted.status()['paused'])
        local.bridge._save({});state=local.status()
        self.assertEqual(state['queue'],[]);self.assertFalse(state['enabled']['usage'])

    def test_offline_withdrawal_and_inflight_opt_in_do_not_capture_past(self):
        local=self.local();before=local.begin('prose');local.toggle('usage',True);local.finish(before,'completed')
        self.assertEqual(local.status()['queue'],[])
        self.now+=1;local.finish(local.begin('prose'),'completed');self.offline=True
        with self.assertRaises(Exception):local.toggle('usage',False)
        self.assertFalse(local.status()['enabled']['usage']);self.assertEqual(local.status()['queue'],[])
        self.assertEqual(local.status()['withdrawals'],['usage'])
        self.offline=False;local.flush();self.assertEqual(local.status()['withdrawals'],[])
        self.assertFalse(self.client.get('/v1/me/privacy',headers=self.headers).json()['consents'][0]['enabled'])


if __name__=='__main__':unittest.main()
