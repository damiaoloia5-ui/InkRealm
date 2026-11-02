import base64
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
from PIL import Image
from cryptography.hazmat.primitives.twofactor.totp import TOTP
from cryptography.hazmat.primitives.hashes import SHA1
from cloud.app import create_app
from cloud.settings import Settings
from engine.cloud_bridge import CloudBridge
from engine.cloud_content import content_router
from engine.secure_storage import DataProtector, register, unregister


class CloudContentTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.now=time.time()
        self.app=create_app(Settings(self.root/'cloud',os.urandom(32),'test'),clock=lambda:self.now)
        identity=self.app.state.identity
        identity.bootstrap_admin('editor@example.invalid','synthetic-content-password',['operations'])
        token=identity.login('editor@example.invalid','synthetic-content-password')['token']
        with self.app.state.store.transaction() as db:secret=db.execute('SELECT totp_secret FROM accounts').fetchone()[0]
        identity.verify_mfa(token,TOTP(secret,6,SHA1(),30).generate(self.now).decode())
        self.headers={'Authorization':'Bearer '+token};self.client=TestClient(self.app)
        output=io.BytesIO();Image.new('RGB',(100,100),'white').save(output,'PNG');self.image=base64.b64encode(output.getvalue()).decode()

    def tearDown(self):self.client.close();unregister(self.root);self.temp.cleanup()
    def stamp(self,offset=0):return datetime.fromtimestamp(self.now+offset,timezone.utc).isoformat()
    def notice(self,revision=1):return {'id':'welcome','revision':revision,'kind':'general','title':'欢迎写作','summary':'合成公告',
        'body_text':'<script>不会执行</script>','published_at':self.stamp(-10),'expires_at':self.stamp(600),'release_id':None,'important_correction':False}
    def group(self,revision=0):return {'expected_revision':revision,'name':'合成群入口','purpose':'仅供测试','state':'published',
        'expires_at':self.stamp(100),'verified_at':self.stamp(-1),'scanned_confirmed':True,'priority':0,'image_base64':self.image}

    def test_notice_draft_schedule_withdraw_expiry_conflict_and_history(self):
        payload={'expected_revision':0,'state':'draft','notice':self.notice()}
        self.assertEqual(self.client.put('/v1/admin/announcements/welcome',json=payload,headers=self.headers).status_code,200)
        self.assertEqual(self.client.get('/v1/public/announcements').json()['items'],[])
        payload.update(expected_revision=1,state='published');payload['notice']=self.notice(2)
        payload['notice']['published_at']=self.stamp(30)
        self.assertEqual(self.client.put('/v1/admin/announcements/welcome',json=payload,headers=self.headers).status_code,200)
        self.assertEqual(self.client.put('/v1/admin/announcements/welcome',json=payload,headers=self.headers).status_code,409)
        self.assertEqual(self.client.get('/v1/public/announcements').json()['items'],[])
        self.now+=40
        self.assertEqual(len(self.client.get('/v1/public/announcements').json()['items']),1)
        payload.update(expected_revision=2,state='withdrawn');payload['notice']=self.notice(3)
        self.assertEqual(self.client.put('/v1/admin/announcements/welcome',json=payload,headers=self.headers).status_code,200)
        self.assertEqual(self.client.get('/v1/public/announcements').json()['items'],[])
        self.assertEqual(len(self.client.get('/v1/admin/content/notice/welcome/history',headers=self.headers).json()['items']),2)

    def test_operations_cannot_manage_accounts_and_release_requires_record(self):
        self.assertEqual(self.client.get('/v1/admin/accounts',headers=self.headers).status_code,403)
        value=self.notice();value.update(kind='release',release_id='missing')
        self.assertEqual(self.client.put('/v1/admin/announcements/welcome',headers=self.headers,json={'expected_revision':0,'notice':value,'state':'published'}).status_code,409)
        self.assertEqual(self.client.put('/v1/admin/community/first',json=self.group()).status_code,401)

    def test_group_replacement_old_image_disabled_expiry_and_backup(self):
        first=self.client.put('/v1/admin/community/first',json=self.group(),headers=self.headers)
        self.assertEqual(first.status_code,200,first.text)
        fixed=self.client.get('/v1/public/community/fixed-code').content
        self.assertTrue(fixed.startswith(b'\x89PNG'))
        self.assertEqual(self.client.get('/v1/public/community/first/1/image').status_code,200)
        updated=self.group(1);updated['name']='新群码'
        self.assertEqual(self.client.put('/v1/admin/community/first',json=updated,headers=self.headers).status_code,200)
        self.assertEqual(self.client.get('/v1/public/community/first/1/image').status_code,404)
        self.assertEqual(self.client.get('/v1/public/community/fixed-code').content,fixed)
        second=self.group();second.update(priority=1,expires_at=self.stamp(200))
        self.client.put('/v1/admin/community/backup',json=second,headers=self.headers)
        self.now+=101
        self.assertEqual([x['id'] for x in self.client.get('/v1/public/community').json()['items']],['backup'])
        self.assertEqual(self.client.get('/v1/public/community/first/2/image').status_code,404)
        self.now+=100
        self.assertEqual(self.client.get('/v1/public/community').json()['state'],'refreshing')

    def test_group_requires_scan_and_rejects_active_payload_or_large_image(self):
        value=self.group();value['scanned_confirmed']=False
        self.assertEqual(self.client.put('/v1/admin/community/first',json=value,headers=self.headers).status_code,422)
        value=self.group();value['image_base64']=base64.b64encode(b'<svg onload="evil"/>').decode()
        self.assertEqual(self.client.put('/v1/admin/community/first',json=value,headers=self.headers).status_code,422)
        self.assertEqual(self.client.post('/v1/accounts/login',content=b'x'*65537).status_code,413)
        self.assertEqual(self.client.put('/v1/admin/community/first',content=b'x'*450001,headers=self.headers).status_code,413)

    def test_local_cache_encrypted_unread_correction_withdraw_and_offline(self):
        directory=self.root/'local';directory.mkdir();register(directory,DataProtector(os.urandom(32)))
        values=[self.notice()];network=[];offline=False
        def server(request):
            network.append(dict(request.headers))
            if offline:raise httpx.ConnectError('offline')
            return httpx.Response(200,json={'items':values,'server_time':self.now})
        bridge=CloudBridge(directory,origin='https://example.invalid',transport=httpx.MockTransport(server))
        app=FastAPI();app.include_router(content_router(bridge));client=TestClient(app)
        self.assertEqual(client.get('/notices').json()['items'],[]);self.assertEqual(network,[])
        self.assertFalse(client.post('/notices/refresh').json()['items'][0]['read'])
        client.post('/notices/read',json={'notice_id':'welcome'})
        values[0]['revision']=2
        self.assertTrue(client.post('/notices/refresh').json()['items'][0]['read'])
        values[0]['important_correction']=True
        self.assertFalse(client.post('/notices/refresh').json()['items'][0]['read'])
        offline=True
        self.assertTrue(client.post('/notices/refresh').json()['offline'])
        self.assertNotIn('欢迎写作'.encode(),(directory/'notices.enc').read_bytes())
        self.assertTrue(all('authorization' not in h for h in network))
        offline=False;values.clear()
        self.assertEqual(client.post('/notices/refresh').json()['items'],[])
        client.close()
