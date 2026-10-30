import asyncio
from pathlib import Path
import unittest
import httpx

from engine.research_cases import ResearchCases
from engine.research_contract import ResearchInput
from engine.skill_registry import SkillRegistry,canonical
from engine.skill_outputs import validate_output,OutputError
from engine.model_adapter import SubscriptionTextAdapter
from engine.library import LibraryError
from tests import test_research_intake as fixtures
from tests import test_longform_evaluation as evaluation_fixtures
from tests.test_skill_execution import SubscriptionPolicyFixture,StreamFixture

ROOT=Path(__file__).resolve().parents[1]
BUDGET={'window_tokens':200000,'input_tokens':150000,'output_tokens':10000,'overhead_tokens':1000,'safety_tokens':1000}


class ResearchCaseTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.ResearchIntakeTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.p=self.f.p;self.key=self.f.capture(remote_processing_allowed=True);self.registry=SkillRegistry(ROOT)
        self.service=ResearchCases(self.f.lib,self.registry,self.f.runtime);rows=self.f.runtime.register(self.registry)
        self.profile=self.f.runtime.authorize(self.registry,project_id=self.p,task_types=['corpus_research'],models=['fixture-model'],
            skill_keys=[r['key'] for r in rows if r['skill_id']=='corpus-research'],max_calls=8,max_input_tokens=1000000,confirmed=True)
        self.policy=SubscriptionPolicyFixture();self.task={'snapshot_id':self.key,'question':'观察片段中的措辞','ranges':[{'chapter_id':'a','start':2,'end':7}]}

    def prepare(self,**changes):return self.service.prepare(self.p,task={**self.task,**changes},model='fixture-model',budget=BUDGET)

    def output(self):
        source=self.f.service.chapter(self.p,self.key,'a')
        return {'snapshot_id':self.key,'coverage':'selected_excerpts_only','cases':[{'id':'case-a','observation':'保留了空格与表情符号',
            'interpretation':'可能是格式特点，不能由此判断阅读效果','mechanism':'保留原始呈现供核对','applicable_context':['原文对照'],
            'genre_scope':['当前合成样例'],'counterexample':'不能作为所有小说的排版规则','unknowns':['缺少实际阅读反馈'],
            'evidence':[{'chapter_id':'a','chapter_hash':source['text_sha256'],'start':2,'end':7,'exact_quote':'原始空格🙂'}]}]}

    def execute(self,raw=None,scope=None):
        adapter=SubscriptionTextAdapter(transport=httpx.MockTransport(lambda req:httpx.Response(200,headers={'content-type':'text/event-stream'},stream=StreamFixture(canonical(raw or self.output())))))
        execution=self.service.execution(scope or self.prepare(),self.f.runtime,self.policy,adapter,profile_id=self.profile,request_key=fixtures.uid())
        async def run():return [e async for e in execution.stream()]
        events=asyncio.run(run());return execution.call['id'],events

    def accept(self,call,**kw):return {'request_id':fixtures.uid(),'call_id':call,'selected_ids':['case-a'],'review_note':'合成测试的作者核对','confirmed':True,**kw}

    def test_selected_excerpt_only_and_stable_hash_scope(self):
        scope=self.prepare();self.assertEqual(scope.encoded,self.prepare().encoded)
        basis=scope.record['inputs'];self.assertEqual(basis['excerpts'][0]['text'],'原始空格🙂')
        self.assertNotIn('第二段',canonical(basis));self.assertNotIn('后文条件',canonical(basis))
        with self.assertRaises(LibraryError):self.prepare(ranges=[{'chapter_id':'missing','start':0,'end':2}])
        with self.assertRaises(ValueError):ResearchInput.model_validate({k:v for k,v in {**basis,'excerpts':basis['excerpts']*2}.items() if k!='author_constraints'})

    def test_permission_and_scope_revocation_prevent_dispatch(self):
        no_remote=self.f.capture()
        with self.assertRaises(LibraryError):self.prepare(snapshot_id=no_remote)
        scope=self.prepare();self.f.service.withdraw(self.p,self.key,{'request_id':fixtures.uid(),'reason':'合成撤回','confirmed':True})
        with self.assertRaises(LibraryError):self.execute(scope=scope)
        self.assertEqual(self.policy.sends,0)

    def test_wrong_hash_quote_outside_range_and_full_book_claim_rejected(self):
        basis={k:v for k,v in self.prepare().record['inputs'].items() if k!='author_constraints'}
        for change in ({'chapter_hash':'f'*64},{'exact_quote':'胡编原文'},{'start':1},{'end':8}):
            output=self.output();output['cases'][0]['evidence'][0].update(change)
            with self.assertRaises(OutputError):validate_output('corpus-research',canonical(output),research_input=basis)
        output=self.output();output['coverage']='whole_book'
        with self.assertRaises(OutputError):validate_output('corpus-research',canonical(output),research_input=basis)
        output=self.output();output['cases']*=2
        with self.assertRaises(OutputError):validate_output('corpus-research',canonical(output),research_input=basis)

    def test_model_stream_and_author_release_do_not_write_story_facts(self):
        call,events=self.execute();self.assertEqual(events[-1]['type'],'completed',events)
        req=self.accept(call);release=self.service.accept(self.p,req)['id']
        self.assertEqual(self.service.accept(self.p,req),{'id':release})
        value=self.service.read(self.p,release);self.assertTrue(value['active'])
        self.assertEqual(value['semantic_status'],'author_reviewed_not_effect_validated')
        context=self.service.context(self.p,release,['case-a']);self.assertEqual(context['kind'],'external_observations_not_story_facts')
        with self.f.lib.connection() as db:self.assertEqual(db.execute('SELECT count(*) FROM chapters').fetchone()[0],0)
        with self.assertRaises(LibraryError):self.service.context(self.f.other,release,['case-a'])
        with self.assertRaises(LibraryError):self.service.context(self.p,release,['missing'])
        self.assertEqual(self.service.list(self.p)['total'],1)

    def test_failed_output_retained_but_not_publishable(self):
        raw=self.output();raw['cases'][0]['evidence'][0]['exact_quote']='不匹配';call,events=self.execute(raw)
        self.assertEqual(events[-1]['type'],'failed')
        with self.assertRaises(LibraryError):self.service.accept(self.p,self.accept(call))
        self.assertIn('output_rejected',[e['kind'] for e in self.f.runtime.execution_record(call)['events']])

    def test_release_and_source_withdrawals_keep_history_stop_new_context(self):
        call,_=self.execute();first=self.service.accept(self.p,self.accept(call))['id'];second=self.service.accept(self.p,self.accept(call))['id']
        req={'request_id':fixtures.uid(),'reason':'合成撤回','confirmed':True};self.service.withdraw(self.p,first,req)
        self.assertFalse(self.service.read(self.p,first)['active'])
        with self.assertRaises(LibraryError):self.service.context(self.p,first,['case-a'])
        self.assertEqual(self.service.withdraw(self.p,first,req),{'id':first,'withdrawn':True})
        self.f.service.withdraw(self.p,self.key,req)
        self.assertFalse(self.service.read(self.p,second)['active']);self.assertEqual(len(self.service.read(self.p,second)['cases']),1)

    def test_holdout_and_research_reservations_are_bidirectional(self):
        # Existing frozen evaluation data blocks a research preparation even after a new permission snapshot.
        f=evaluation_fixtures.LongformEvaluationTests();f.setUp();self.addCleanup(f.doCleanups);f.freeze()
        other=f.f.capture(remote_processing_allowed=True)
        with self.assertRaises(LibraryError):ResearchCases(f.f.lib,self.registry,f.f.runtime).prepare(f.p,task={**self.task,'snapshot_id':other},model='fixture-model',budget=BUDGET)
        self.execute()
        with self.assertRaises(LibraryError):self.f.service.require_analysis(self.p,self.key,purpose='longform_evaluation')
        with self.f.f.database() as db:db.execute("UPDATE books SET remote_id='changed-identity'")
        changed=self.f.capture(remote_processing_allowed=True)
        with self.assertRaises(LibraryError):self.f.service.require_analysis(self.p,changed,purpose='longform_evaluation')

    def test_accept_confirmation_ownership_and_stopped_experiment(self):
        call,_=self.execute()
        with self.assertRaises(LibraryError):self.service.accept(self.p,self.accept(call,confirmed=False))
        with self.assertRaises(LibraryError):self.service.accept(self.f.other,self.accept(call))
        with self.assertRaises(LibraryError):self.service.accept(self.p,self.accept(call,selected_ids=['case-a','case-a']))
        self.f.runtime.stop_experiment(self.profile)
        with self.assertRaises(LibraryError):self.service.accept(self.p,self.accept(call))


if __name__=='__main__':unittest.main()
