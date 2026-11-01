import unittest
from engine.longform_selectors import LongformSelectors
from engine.library import LibraryError
from engine.skill_registry import canonical
from tests.test_research_intake import uid


class LongformSelectorTests(unittest.TestCase):
    def setUp(self):
        from tests.test_longform_execution import LongformExecutionTests
        self.f=LongformExecutionTests();self.f._setupAsyncioRunner()
        self.addCleanup(self.f._tearDownAsyncioRunner)
        self.addCleanup(lambda:self.assertTrue(self.f.doCleanups(),'longform fixture cleanup failed'))
        self.f.setUp()
        self.f.freeze();self.service=LongformSelectors(self.f.service)
        self.request={'query_id':self.f.query['id'],'memory_project_id':self.f.p,'policy':'author_audit',
            'entity_ids':[self.f.f.f.hero['id']],'character_id':None,'story_axis':'main','story_at':2,
            'narrative_scene':1,'budget':self.f.context['budget']}

    def test_selector_uses_exact_source_and_server_owned_current_revisions(self):
        f=self.f;options=self.service.options(f.p,f.key,f.query['id'],f.p)
        self.assertEqual(options['projects'],[{'id':f.p,'title':'撤回夹具'}])
        self.assertEqual(options['entities'],[{'id':f.f.f.hero['id'],'name':'甲','entity_type':'character'}])
        self.assertNotIn('PRIVATE-',canonical(options));self.assertNotIn('allowed_answers',canonical(options))
        prepared=self.service.prepare(f.p,f.key,self.request)
        original,_=f.service.prepare(f.p,f.key,f.request())
        self.assertEqual(prepared['scope_hash'],original['scope_hash'])
        self.assertEqual(prepared['request'],f.request());self.assertEqual(f.sent,[])

    def test_character_projection_does_not_add_author_entity_filters(self):
        f=self.f
        result=self.service.prepare(f.p,f.key,{**self.request,'policy':'character','entity_ids':[],'character_id':f.f.f.hero['id']})
        self.assertEqual(result['request']['context']['query']['entity_ids'],[])
        self.assertEqual(result['scope']['pack']['model_payload']['facts'],[])
        self.assertTrue(result['scope']['pack']['model_payload']['knowledge'])
        self.assertNotIn('exact_quote',canonical(result['scope']['pack']['model_payload']))

    def test_invalid_foreign_retired_and_mixed_selections_cannot_prepare(self):
        f=self.f
        for update in ({'entity_ids':[uid()]},{'policy':'character'},{'character_id':f.f.f.hero['id']},
                       {'entity_ids':[f.f.f.hero['id']]*2},{'memory_project_id':uid()},{'story_axis':'foreign'}):
            with self.subTest(update=update),self.assertRaises(LibraryError):self.service.prepare(f.p,f.key,{**self.request,**update})
        f.f.f.withdraw()
        with self.assertRaises(LibraryError):self.service.prepare(f.p,f.key,self.request)
