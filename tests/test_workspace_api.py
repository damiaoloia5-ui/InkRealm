import copy
from pathlib import Path
import tempfile
import unittest
import uuid

from fastapi.testclient import TestClient
from engine.app import create_app
from tests.test_plans import fixture_plan


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.client=TestClient(create_app(self.root,'fixture-session',12345),base_url='http://127.0.0.1:12345',
            headers={'Authorization':'Bearer fixture-session','Origin':'http://tauri.localhost'})
        self.addCleanup(self.client.close)

    def initialize(self):
        self.assertEqual(self.client.post('/workspace/initialize',json={'migrate':False}).status_code,200)
        result=self.client.post('/workspace/projects',json={'request_id':uuid.uuid4().hex,'title':'规划书'}).json()
        return f"/workspace/projects/{result['id']}/branches/{result['branch_id']}",result

    def save(self,base):
        body={'version_id':uuid.uuid4().hex,'parent_id':None,'expected_plan_revision':0,
              'expected_manuscript_revision':0,'content':fixture_plan()}
        result=self.client.post(base+'/plans',json=body)
        self.assertEqual(result.status_code,200,result.text)
        return body,result.json()

    def test_explicit_initialize_preserves_prototype_and_is_repeatable(self):
        book=self.client.post('/books',json={'title':'原型稿件'}).json()['id']
        self.client.put(f'/books/{book}/draft',json={'base_revision':0,'content':'原件不能丢'})
        self.assertEqual(self.client.get('/workspace/status').json()['state'],'not_initialized')
        self.assertFalse((self.root/'formal-library').exists())
        self.assertEqual(self.client.get('/workspace/projects').status_code,409)
        self.initialize()
        self.assertEqual(self.client.post('/workspace/initialize',json={'migrate':False}).status_code,200)
        self.assertEqual(self.client.get(f'/books/{book}/draft').json()['content'],'原件不能丢')
        self.assertEqual(self.client.get('/workspace/status').json()['state'],'ready')

    def test_project_lost_ack_is_idempotent(self):
        _,project=self.initialize()
        same=self.client.post('/workspace/projects',json={'request_id':project['id'],'title':'规划书'})
        self.assertEqual(same.json(),project)
        self.assertEqual(len(self.client.get('/workspace/projects').json()),1)
        self.assertEqual(self.client.post('/workspace/projects',json={'request_id':project['id'],'title':'另一标题'}).status_code,409)

    def test_saved_candidate_selection_version_history_and_retry(self):
        base,_=self.initialize(); body,version=self.save(base)
        self.assertEqual(self.client.post(base+'/plans',json=body).json(),version)
        self.assertIsNone(self.client.get(base+'/plans').json()['state']['version_id'])
        selected={'version_id':version['id'],'expected_plan_revision':0,'expected_current_version':None,
            'expected_manuscript_revision':0,'request_id':uuid.uuid4().hex,'author_confirmed':False}
        self.assertEqual(self.client.post(base+'/plan-selection',json=selected).status_code,422)
        selected['author_confirmed']=True
        receipt=self.client.post(base+'/plan-selection',json=selected)
        self.assertEqual(receipt.status_code,200,receipt.text)
        self.assertEqual(self.client.post(base+'/plan-selection',json=selected).json(),receipt.json())
        state=self.client.get(base+'/plans').json()
        self.assertEqual(state['state']['selected'],version)
        self.assertEqual(self.client.get(base+'/plans/'+version['id']).json(),version)
        self.assertEqual(len(state['versions']),1)

    def test_local_auth_boundaries_cover_new_routes(self):
        for headers in ({'Authorization':''},{'Origin':'https://evil.invalid'},{'Host':'evil.invalid'}):
            result=self.client.post('/workspace/initialize',json={'migrate':False},headers=headers)
            self.assertIn(result.status_code,(401,403))
        self.assertFalse((self.root/'formal-library').exists())

    def test_extra_fields_and_coerced_confirmation_rejected(self):
        base,_=self.initialize(); body,version=self.save(base)
        for extra in ({'created_by':'model'},{'source_run_id':uuid.uuid4().hex},{'path':'C:/outside'}):
            self.assertEqual(self.client.post(base+'/plans',json={**body,**extra}).status_code,422)
        selection={'version_id':version['id'],'expected_plan_revision':False,'expected_current_version':None,
            'expected_manuscript_revision':0,'request_id':uuid.uuid4().hex,'author_confirmed':'true'}
        self.assertEqual(self.client.post(base+'/plan-selection',json=selection).status_code,422)

    def test_stale_plan_and_cross_project_version_denied(self):
        base,_=self.initialize(); body,version=self.save(base)
        selected={'version_id':version['id'],'expected_plan_revision':0,'expected_current_version':None,
            'expected_manuscript_revision':0,'request_id':uuid.uuid4().hex,'author_confirmed':True}
        self.client.post(base+'/plan-selection',json=selected)
        changed=copy.deepcopy(body); changed['version_id']=uuid.uuid4().hex
        self.assertEqual(self.client.post(base+'/plans',json=changed).status_code,409)
        other,_=self.initialize()
        self.assertEqual(self.client.get(other+'/plans/'+version['id']).status_code,422)


if __name__=='__main__': unittest.main()
