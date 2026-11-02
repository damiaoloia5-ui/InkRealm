import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import httpx
from fastapi.testclient import TestClient
from cryptography.hazmat.primitives.twofactor.totp import TOTP
from cryptography.hazmat.primitives.hashes import SHA1
from cloud.app import create_app
from cloud.settings import Settings
from cloud.releases import stage_release
from engine.cloud_bridge import CloudBridge
from engine.update_service import UpdateService
from engine.secure_storage import DataProtector,register,unregister
from engine.update_protocol import UpdateError,canonical
from tests.test_portable_update import UpdateFixture,envelope


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        version=patch('engine.update_service.APP_VERSION','0.2.0');version.start();self.addCleanup(version.stop)
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.fixture=UpdateFixture(self.root/'portable')
        self.roots=patch('engine.update_trust.ROOT_KEYS',self.fixture.roots);self.roots.start()
        self.app=create_app(Settings(self.root/'cloud',os.urandom(32),'test'),clock=lambda:self.fixture.now)
        self.client=TestClient(self.app);store=self.app.state.store
        (store.root/'releases').mkdir();(store.root/'releases/trust.json').write_bytes(canonical(self.fixture.policy))
        manifest=self.root/'signed.json';manifest.write_bytes(canonical(self.fixture.manifest))
        stage_release(store,self.fixture.archive,manifest,self.fixture.now)
        identity=self.app.state.identity;identity.bootstrap_admin('publisher@example.invalid','synthetic-release-password',['publisher'])
        token=identity.login('publisher@example.invalid','synthetic-release-password')['token']
        with store.transaction() as db:secret=db.execute('SELECT totp_secret FROM accounts').fetchone()[0]
        identity.verify_mfa(token,TOTP(secret,6,SHA1(),30).generate(self.fixture.now).decode())
        self.headers={'Authorization':'Bearer '+token}

    def tearDown(self):self.client.close();self.roots.stop();unregister(self.root);self.temp.cleanup()
    def publish(self):return self.client.put('/v1/admin/releases/test-release',headers=self.headers,json={'expected_revision':1,'state':'published','reviewed':True,'evidence':'synthetic test report only'})

    def test_draft_review_pause_withdraw_and_role_boundaries(self):
        self.assertIsNone(self.client.get('/v1/public/releases').json()['release'])
        self.assertEqual(self.client.get('/v1/public/releases/test-release/artifact').status_code,404)
        bad=self.client.put('/v1/admin/releases/test-release',headers=self.headers,json={'expected_revision':1,'state':'published','reviewed':False,'evidence':'none'})
        self.assertEqual(bad.status_code,422)
        self.assertEqual(self.publish().status_code,200)
        self.assertEqual(self.client.get('/v1/public/releases/test-release/artifact').content,self.fixture.archive.read_bytes())
        self.assertEqual(self.client.get('/v1/admin/accounts',headers=self.headers).status_code,403)
        self.assertEqual(self.publish().status_code,409)
        self.assertEqual(self.client.put('/v1/admin/releases/test-release',headers=self.headers,json={'expected_revision':2,'state':'withdrawn','reviewed':False,'evidence':'synthetic withdrawal'}).status_code,200)
        self.assertEqual(self.client.get('/v1/public/releases/test-release').status_code,404)
        self.assertEqual(self.client.put('/v1/admin/releases/test-release',headers=self.headers,json={'expected_revision':3,'state':'published','reviewed':True,'evidence':'cannot resurrect'}).status_code,409)

    def test_revoked_key_blocks_distribution_even_when_published(self):
        self.publish()
        policy=dict(self.fixture.policy['signed']);policy['revoked']=['release'];policy['sequence']=2
        (self.app.state.store.root/'releases/trust.json').write_bytes(canonical(envelope(policy,self.fixture.root_key,'offline')))
        self.assertIsNone(self.client.get('/v1/public/releases').json()['release'])
        self.assertEqual(self.client.get('/v1/public/releases/test-release/artifact').status_code,503)

    def service(self,gate=lambda:True):
        directory=self.root/'local';directory.mkdir(exist_ok=True);register(directory,DataProtector(os.urandom(32)))
        calls=[]
        def transport(request):
            calls.append(request)
            result=self.client.request(request.method,str(request.url).replace('https://example.invalid',''),headers={key:value for key,value in request.headers.items() if key.lower()!='host'})
            return httpx.Response(result.status_code,content=result.content,headers=result.headers)
        bridge=CloudBridge(directory,origin='https://example.invalid',transport=httpx.MockTransport(transport))
        return UpdateService(bridge,root=self.fixture.root,roots=self.fixture.roots,gate=gate),calls

    def test_client_check_download_gate_and_no_identity_upload(self):
        self.publish();service,calls=self.service(gate=lambda:False)
        self.assertEqual(service.status()['state'],'idle');self.assertEqual(calls,[])
        result=service.check();self.assertEqual(result['release']['version'],'0.3.0')
        service._download(service._read())
        self.assertEqual(service.status()['state'],'prepared',service.error)
        with self.assertRaises(UpdateError):service.authorize_install()
        service.gate=lambda:True
        self.assertEqual(len(service.authorize_install()['ticket']),64)
        self.assertTrue(all('authorization' not in request.headers for request in calls))
        self.assertNotIn(b'auto_check',(service.bridge.directory/'updates.enc').read_bytes())

    def test_recheck_withdrawn_release_discards_only_uninstalled_download(self):
        self.publish();service,_calls=self.service();service.check();service._download(service._read())
        self.client.put('/v1/admin/releases/test-release',headers=self.headers,json={'expected_revision':2,'state':'paused','reviewed':False,'evidence':'synthetic incident'})
        self.assertEqual(service.check()['state'],'idle')
        self.assertIsNone(service.status()['release'])
        for name,raw in self.fixture.old.items():self.assertEqual((self.fixture.root/name).read_bytes(),raw)

    def test_interrupted_download_never_becomes_installable(self):
        self.publish();service,_calls=self.service();service.check()
        original=service.bridge.transport
        class BrokenStream(httpx.SyncByteStream):
            def __iter__(self):
                yield b'partial'
                raise httpx.ReadTimeout('synthetic interruption')
        def transport(request):
            if request.url.path.endswith('/artifact'):return httpx.Response(200,stream=BrokenStream())
            return original.handle_request(request)
        service.bridge.transport=httpx.MockTransport(transport)
        service._download(service._read())
        self.assertFalse(service.running);self.assertTrue(service.error)
        self.assertEqual(service.status()['state'],'idle')
        with self.assertRaises(UpdateError):service.authorize_install()
        for name,raw in self.fixture.old.items():self.assertEqual((self.fixture.root/name).read_bytes(),raw)

    def test_key_revocation_between_download_and_install_denies_ticket(self):
        self.publish();service,_calls=self.service();service.check();service._download(service._read())
        policy=dict(self.fixture.policy['signed']);policy.update(sequence=2,revoked=['release'])
        (self.app.state.store.root/'releases/trust.json').write_bytes(canonical(envelope(policy,self.fixture.root_key,'offline')))
        with self.assertRaises(Exception):service.authorize_install()
        self.assertFalse((self.fixture.updater.area/'restart-ticket.json').exists())
