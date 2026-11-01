import os
from pathlib import Path
import tempfile
import unittest
from fastapi.testclient import TestClient
from cloud.app import create_app
from cloud.settings import Settings
from cryptography.hazmat.primitives.twofactor.totp import TOTP
from cryptography.hazmat.primitives.hashes import SHA1


PASSWORD='synthetic-http-password-2026'


class CloudAPITests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.config=Settings(Path(self.temp.name)/'cloud',os.urandom(32),'test')
        self.app=create_app(self.config,clock=lambda:1793577600)
        self.client=TestClient(self.app)

    def tearDown(self):self.client.close();self.temp.cleanup()

    def signup(self,email):
        self.assertEqual(self.client.post('/v1/accounts/register',json=dict(email=email,password=PASSWORD)).status_code,202)
        with self.app.state.store.transaction() as db:
            token=db.execute('SELECT token FROM outbox WHERE recipient=?',(email,)).fetchone()[0]
        self.assertEqual(self.client.post('/v1/accounts/verify',json={'token':token}).status_code,200)
        result=self.client.post('/v1/accounts/login',json=dict(email=email,password=PASSWORD))
        self.assertEqual(result.status_code,200)
        return {'Authorization':'Bearer '+result.json()['token']}

    def test_health_and_validation_do_not_expose_secrets(self):
        response=self.client.get('/health')
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.headers['cache-control'],'no-store')
        response=self.client.post('/v1/accounts/login',json=dict(email='invalid',password=PASSWORD,extra='PRIVATE_SENTINEL'))
        self.assertEqual(response.status_code,422)
        self.assertNotIn(PASSWORD,response.text)
        self.assertNotIn('PRIVATE_SENTINEL',response.text)

    def test_body_origin_and_host_limits(self):
        self.assertEqual(self.client.post('/v1/accounts/login',content=b'x'*65537).status_code,413)
        self.assertEqual(self.client.get('/health',headers={'Origin':'https://evil.invalid'}).status_code,403)
        self.assertEqual(self.client.get('/health',headers={'Host':'evil.invalid'}).status_code,400)

    def test_sessions_isolated_and_revoke_self(self):
        a=self.signup('a@example.invalid');b=self.signup('b@example.invalid')
        aid=self.client.get('/v1/me/sessions',headers=a).json()['items'][0]['id']
        self.client.delete('/v1/me/sessions/'+aid,headers=b)
        self.assertEqual(self.client.get('/v1/me',headers=a).status_code,200)
        self.client.delete('/v1/me/sessions/'+aid,headers=a)
        self.assertNotEqual(self.client.get('/v1/me',headers=a).status_code,200)
        self.assertEqual(self.client.get('/v1/me',headers=b).status_code,200)

    def test_password_change_requires_current_password_and_revokes_session(self):
        headers=self.signup('writer@example.invalid')
        response=self.client.post('/v1/accounts/password/change',headers=headers,
            json={'old_password':'wrong-password-2026','new_password':'new-password-2026'})
        self.assertEqual(response.status_code,400)
        response=self.client.post('/v1/accounts/password/change',headers=headers,
            json={'old_password':PASSWORD,'new_password':'new-password-2026'})
        self.assertEqual(response.status_code,200)
        self.assertNotEqual(self.client.get('/v1/me',headers=headers).status_code,200)

    def test_admin_endpoint_requires_actual_mfa_and_permission(self):
        identity=self.app.state.identity
        identity.bootstrap_admin('admin@example.invalid',PASSWORD,['administrator'])
        login=self.client.post('/v1/accounts/login',json=dict(email='admin@example.invalid',password=PASSWORD)).json()
        headers={'Authorization':'Bearer '+login['token']}
        self.assertTrue(login['requires_mfa'])
        self.assertEqual(self.client.get('/v1/admin/audit',headers=headers).status_code,403)
        with self.app.state.store.transaction() as db:
            secret=db.execute('SELECT totp_secret FROM accounts').fetchone()[0]
        code=TOTP(secret,6,SHA1(),30).generate(1793577600).decode()
        self.assertEqual(self.client.post('/v1/me/mfa',headers=headers,json={'code':code}).status_code,200)
        response=self.client.get('/v1/admin/audit',headers=headers)
        self.assertEqual(response.status_code,200)
        self.assertNotIn(login['token'],response.text)
        ordinary=self.signup('ordinary@example.invalid')
        self.assertEqual(self.client.get('/v1/admin/audit',headers=ordinary).status_code,403)

    def test_roles_enrollment_and_last_administrator_protection(self):
        admin=self.app.state.identity
        admin.bootstrap_admin('admin@example.invalid',PASSWORD,['administrator'])
        login=admin.login('admin@example.invalid',PASSWORD)
        headers={'Authorization':'Bearer '+login['token']}
        with self.app.state.store.transaction() as db:
            row=db.execute('SELECT * FROM accounts').fetchone()
            aid=row['id'];secret=row['totp_secret']
        admin.verify_mfa(login['token'],TOTP(secret,6,SHA1(),30).generate(1793577600).decode())
        self.assertEqual(self.client.put('/v1/admin/accounts/'+aid+'/roles',headers=headers,json={'roles':[]}).status_code,409)
        member=self.signup('member@example.invalid')
        uid=self.client.get('/v1/me',headers=member).json()['id']
        self.assertEqual(self.client.put('/v1/admin/accounts/'+uid+'/roles',headers=headers,json={'roles':['operations']}).status_code,200)
        self.assertNotEqual(self.client.get('/v1/me',headers=member).status_code,200)
        renewed=self.client.post('/v1/accounts/login',json=dict(email='member@example.invalid',password=PASSWORD)).json()
        member={'Authorization':'Bearer '+renewed['token']}
        first=self.client.post('/v1/me/mfa/enroll',headers=member,json={'password':PASSWORD})
        second=self.client.post('/v1/me/mfa/enroll',headers=member,json={'password':PASSWORD})
        self.assertEqual(first.status_code,200)
        self.assertEqual(first.json(),second.json())
        self.assertEqual(self.client.get('/v1/admin/audit',headers=member).status_code,403)
