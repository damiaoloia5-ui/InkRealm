import unittest
from fastapi.testclient import TestClient
from engine.app import create_app
from tests import test_longform_batch as fixtures


class SourceProtectionTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.LongformBatchTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.client=TestClient(create_app(self.f.root,'fixture-session',12345),base_url='http://127.0.0.1:12345',
            headers={'Authorization':'Bearer fixture-session','Origin':'http://tauri.localhost'})
        self.addCleanup(self.client.close)
        self.base=f'/workspace/studio/projects/{self.f.project}'

    def test_exact_original_and_batch_accepted_version_are_distinct_readable_sources(self):
        batch=self.f.create();self.f.edit(batch,replacement='新稿🙂与原件分开保存。')
        for i in range(len(self.f.state(batch)['blocks'])):self.f.review(batch,i)
        receipt=self.f.service.accept(self.f.project,batch,self.f.accept_args(batch));version=receipt['outputs'][0]['version_id']
        path=f'{self.base}/documents/{self.f.article["id"]}/source'
        current=self.client.get(path).json()
        original=self.client.get(path,params={'version_id':self.f.article['version_id']}).json()
        chosen=self.client.get(path,params={'version_id':version})
        self.assertEqual(chosen.status_code,200,chosen.text)
        self.assertEqual(original['text'],self.f.text);self.assertEqual(chosen.json()['version_id'],version)
        self.assertTrue(chosen.json()['text'].startswith('新稿🙂'));self.assertNotEqual(original['source_hash'],chosen.json()['source_hash'])
        self.assertEqual(current,chosen.json())

    def test_foreign_unknown_and_unauthenticated_version_reads_are_rejected(self):
        other=self.f.lib.create_project('其他作品');doc=self.f.article['id'];version=self.f.article['version_id']
        path=f'{self.base}/documents/{doc}/source'
        self.assertEqual(self.client.get(path,params={'version_id':fixtures.uid()}).status_code,422)
        self.assertEqual(self.client.get(path,params={'version_id':'not-a-version'}).status_code,422)
        self.assertEqual(self.client.get(path,params={'version_id':version},headers={'Authorization':''}).status_code,401)
        self.assertEqual(self.client.get(f'/workspace/studio/projects/{other}/documents/{doc}/source',params={'version_id':version}).status_code,422)
