import copy
import json
import asyncio
from pathlib import Path
import tempfile
import subprocess
import sys
import unittest
from unittest.mock import patch
import uuid

from engine.library import Library, LibraryError, RevisionConflict
from engine.story_memory import MemoryStore
from engine.memory_extraction import MemoryExtractor, MemoryOutput
from engine.skill_registry import SkillRegistry, SkillError
from engine.skill_outputs import validate_output, OutputError
from engine.skill_execution import bind_output_scope
from engine.skill_execution import SkillExecution
from engine.skill_runtime import SkillRuntime
from engine.model_adapter import SubscriptionTextAdapter
from tests.test_skill_execution import SubscriptionPolicyFixture, StreamFixture
import httpx

ROOT=Path(__file__).resolve().parents[1]


class ExtractionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.lib=Library(Path(self.temp.name)/'library')
        self.project=self.lib.create_project('合成小说')
        self.branch=self.lib.list_projects()[0]['branch_id']
        self.chapter=self.lib.create_chapter(self.project,'第一章')
        self.text='甲以为父亲已经死了。\n甲从师父手中接过铜符。'
        self.version=self.lib.add_version(self.project,self.chapter,self.text.encode('utf-8'))
        self.accept_version(self.version)
        self.memory=MemoryStore(self.lib)
        self.hero={'id':'1'*32,'kind':'entity','entity_type':'character','name':'甲'}
        state=self.memory.state(self.project,self.branch)
        self.memory.apply_delta(self.project,self.branch,{'schema_version':'0.1.0','request_id':uuid.uuid4().hex,
            'base_revision':state['base_revision'],'expected_memory_revision':state['memory_revision'],
            'records':[self.hero]},author_confirmed=True)
        self.extractor=MemoryExtractor(self.lib)
        self.scope=self.prepare()

    def accept_version(self,version):
        state=self.lib.acceptance_state(self.project,version['chapter_id'])
        return self.lib.accept(self.project,version['chapter_id'],version['id'],base_revision=state['base_revision'],
            expected_current_version=state['current_version'],candidate_hash=version['content_hash'],
            review={'reviewer':'author','decision':'approved','reviewed_hash':version['content_hash']},
            request_id=uuid.uuid4().hex,author_confirmed=True)

    def prepare(self,**changes):
        return self.extractor.prepare(self.project,self.branch,self.chapter,self.version['id'],
                                      **{'existing_ids':[self.hero['id']],**changes})

    def evidence(self,start=0,end=10):
        return {'chapter_id':self.chapter,'version_id':self.version['id'],'text_hash':self.version['content_hash'],
                'start':start,'end':end,'exact_quote':self.text[start:end]}

    def assertion(self,**changes):
        return {'id':'2'*32,'kind':'assertion','story':{'axis':None,'start':None,'end':None,'label':'未定位时间'},
            'narrative':{'chapter':1,'scene':1},'evidence':self.evidence(),'subject_id':self.hero['id'],
            'predicate':'相信','value':'父亲死亡','object_id':None,'qualifiers':[],'polarity':'positive',
            'claim_mode':'belief','review_status':'proposed',**changes}

    def candidate(self,records=None,**changes):
        return {'memory_candidate':{'records':[self.assertion()] if records is None else records,'entity_sources':[],
                                    'unresolved':[],**changes}}

    def check(self,raw=None,scope=None):
        return validate_output('canon-propose',json.dumps(raw or self.candidate()),memory_scope=scope or self.scope)

    def test_valid_belief_remains_proposed_and_not_canonical(self):
        proposal=self.check().record
        self.assertFalse(proposal['acceptance_allowed'])
        self.assertEqual(proposal['output']['memory_candidate']['records'][0]['review_status'],'proposed')
        receipt=self.extractor.accept(self.scope,self.candidate(),selected_ids=['2'*32],author_confirmed=True)
        self.assertEqual(receipt['request_id'],self.scope.record['proposal_id'])
        record=self.memory.record(self.project,self.branch,'2'*32)['payload']
        self.assertEqual(record['claim_mode'],'belief')
        self.assertEqual(record['review_status'],'proposed')

    def test_objective_claim_needs_explicit_per_assertion_confirmation(self):
        raw=self.candidate([self.assertion(claim_mode='objective')])
        self.assertEqual(self.check(raw).record['memory_analysis']['high_impact'][0]['review_tags'],['objective_claim_pending_confirmation'])
        with self.assertRaises(LibraryError): self.extractor.accept(self.scope,raw,selected_ids=['2'*32])
        self.extractor.accept(self.scope,raw,selected_ids=['2'*32],confirm_assertion_ids=['2'*32],author_confirmed=True)
        self.assertEqual(self.memory.record(self.project,self.branch,'2'*32)['payload']['review_status'],'confirmed')

    def test_model_cannot_confirm_or_promote_inference(self):
        with self.assertRaises(OutputError): self.check(self.candidate([self.assertion(review_status='confirmed')]))
        for mode in ('inference','plan'):
            raw=self.candidate([self.assertion(claim_mode=mode)])
            self.check(raw)
            with self.assertRaises(LibraryError):
                self.extractor.accept(self.scope,raw,selected_ids=['2'*32],confirm_assertion_ids=['2'*32],author_confirmed=True)

    def test_selected_ranges_only_transmitted_and_local_read_is_targeted(self):
        far=self.lib.create_chapter(self.project,'远章')
        self.lib.add_version(self.project,far,b'irrelevant')
        with patch.object(self.lib,'read_blob',wraps=self.lib.read_blob) as read:
            scope=self.prepare(ranges=[{'start':0,'end':10}])
        self.assertEqual(read.call_count,1)
        inputs=scope.inputs()
        self.assertNotIn('source_text',inputs)
        self.assertEqual(inputs['ranges'][0]['text'],self.text[:10])
        self.assertNotIn('铜符',json.dumps(inputs,ensure_ascii=False))
        self.assertEqual(scope.record['source_text'],self.text)

    def test_quote_outside_scope_wrong_version_and_bad_narrative_rejected(self):
        scope=self.prepare(ranges=[{'start':0,'end':10}])
        for changes in ({'evidence':self.evidence(11,len(self.text))},
                        {'evidence':{**self.evidence(),'text_hash':'a'*64}},
                        {'evidence':{**self.evidence(),'exact_quote':'假的'}}, {'narrative':{'chapter':2,'scene':1}}):
            with self.assertRaises(OutputError): self.check(self.candidate([self.assertion(**changes)]),scope)

    def test_entity_requires_source_even_for_entity_only_acceptance(self):
        entity={'id':'3'*32,'kind':'entity','entity_type':'object','name':'铜符'}
        with self.assertRaises(OutputError): self.check(self.candidate([entity]))
        start=self.text.index('铜符')
        raw=self.candidate([entity],entity_sources=[{'entity_id':entity['id'],'evidence':self.evidence(start,start+2)}])
        self.check(raw)
        self.extractor.accept(self.scope,raw,selected_ids=[entity['id']],author_confirmed=True)
        self.assertEqual(self.memory.record(self.project,self.branch,entity['id'])['payload']['name'],'铜符')

    def test_unknown_reference_and_old_id_overwrite_rejected(self):
        with self.assertRaises(OutputError): self.check(self.candidate([self.assertion(subject_id='9'*32)]))
        with self.assertRaises(OutputError): self.check(self.candidate([self.hero]))

    def test_known_cannot_reference_belief(self):
        event={'id':'3'*32,'kind':'event','story':self.assertion()['story'],'narrative':{'chapter':1,'scene':1},
            'evidence':self.evidence(),'description':'听到消息','affected_entities':[self.hero['id']],
            'preconditions':[],'additions':['2'*32],'closures':[],'after_events':[]}
        knowledge={'id':'4'*32,'kind':'knowledge','story':self.assertion()['story'],'narrative':{'chapter':1,'scene':1},
            'evidence':self.evidence(),'character_id':self.hero['id'],'assertion_id':'2'*32,'mode':'known',
            'acquired_event':'3'*32,'transmission_source':None}
        with self.assertRaises(OutputError): self.check(self.candidate([self.assertion(),event,knowledge]))
        knowledge['mode']='believed'
        self.check(self.candidate([self.assertion(),event,knowledge]))

    def test_unresolved_and_missing_dependency_do_not_partially_apply(self):
        initial=self.memory.state(self.project,self.branch)
        with self.assertRaises(LibraryError):
            self.extractor.accept(self.scope,self.candidate(unresolved=['同名人物未确认']),selected_ids=['2'*32],author_confirmed=True)
        entity={'id':'3'*32,'kind':'entity','entity_type':'character','name':'父亲'}
        raw=self.candidate([entity,self.assertion(subject_id=entity['id'])],
            entity_sources=[{'entity_id':entity['id'],'evidence':self.evidence()}])
        with self.assertRaises(LibraryError): self.extractor.accept(self.scope,raw,selected_ids=['2'*32],author_confirmed=True)
        self.assertEqual(initial,self.memory.state(self.project,self.branch))

    def test_acceptance_lost_ack_retry_returns_same_receipt(self):
        first=self.extractor.accept(self.scope,self.candidate(),selected_ids=['2'*32],author_confirmed=True)
        self.assertEqual(first,self.extractor.accept(self.scope,self.candidate(),selected_ids=['2'*32],author_confirmed=True))
        with self.assertRaises(RevisionConflict):
            self.extractor.accept(self.scope,self.candidate([self.assertion(value='不同')]),selected_ids=['2'*32],author_confirmed=True)

    def test_changed_manuscript_or_memory_invalidates_scope(self):
        newer=self.lib.add_version(self.project,self.chapter,'新正文。'.encode('utf-8'))
        self.accept_version(newer)
        with self.assertRaises(RevisionConflict): self.extractor.recheck(self.scope)
        with self.assertRaises(RevisionConflict):
            self.extractor.accept(self.scope,self.candidate(),selected_ids=['2'*32],author_confirmed=True)

    def test_unaccepted_source_does_not_enter_memory(self):
        newer=self.lib.add_version(self.project,self.chapter,self.text.encode('utf-8'))
        scope=self.extractor.prepare(self.project,self.branch,self.chapter,newer['id'],existing_ids=[self.hero['id']])
        raw=self.candidate([self.assertion(evidence={**self.evidence(),'version_id':newer['id']})])
        self.check(raw,scope)
        with self.assertRaises(RevisionConflict): self.extractor.accept(scope,raw,selected_ids=['2'*32],author_confirmed=True)

    def test_extract_skill_scope_binding_and_empty_delta(self):
        registry=SkillRegistry(ROOT)
        context=registry.prepare('memory_extract',{'extraction_request':self.scope.inputs(),'author_constraints':[]})
        encoded=bind_output_scope(context,memory_scope=self.scope)
        self.assertIn('memory_scope',json.loads(encoded))
        self.assertEqual(self.check(self.candidate([])).record['memory_analysis']['high_impact'],[])
        with self.assertRaises(SkillError): bind_output_scope(context,memory_scope=self.prepare())

    def test_invalid_ranges_and_excessive_context_fail_without_truncation(self):
        for spans in ([],[{'start':False,'end':2}],[{'start':5,'end':10},{'start':0,'end':4}],
                      [{'start':0,'end':999}], [{'start':0,'end':2,'extra':True}]):
            with self.assertRaises(LibraryError): self.prepare(ranges=spans)
        huge=self.lib.add_version(self.project,self.chapter,('字'*30001).encode('utf-8'))
        with self.assertRaises(LibraryError): self.extractor.prepare(self.project,self.branch,self.chapter,huge['id'])

    def test_cli_prepare_check_accept_and_retry(self):
        request_file=Path(self.temp.name)/'request.json'
        def cli(command,request,*flags):
            request_file.write_text(json.dumps(request,ensure_ascii=False),encoding='utf-8')
            result=subprocess.run([sys.executable,'-m','engine.library_cli','--directory',str(Path(self.temp.name)/'library'),
                command,str(request_file),*flags],cwd=ROOT,capture_output=True)
            return result.returncode,json.loads(result.stdout)
        code,prepared=cli('extraction-prepare',{'project_id':self.project,'branch_id':self.branch,
            'chapter_id':self.chapter,'version_id':self.version['id'],'existing_ids':[self.hero['id']]})
        self.assertEqual(code,0,prepared)
        request={'scope':prepared['scope'],'output':self.candidate()}
        self.assertEqual(cli('extraction-check',request)[0],0)
        request['selected_ids']=['2'*32]
        self.assertEqual(cli('extraction-accept',request)[0],1)
        first=cli('extraction-accept',request,'--confirm-author')
        self.assertEqual(first[0],0,first)
        self.assertEqual(first,cli('extraction-accept',request,'--confirm-author'))
        self.assertEqual(cli('extraction-check',{'scope':{},'output':{}})[0],1)

    def test_malformed_selection_fails_with_domain_error(self):
        for ids in ([{}], 'bad', None, ['x','x']):
            with self.assertRaises(LibraryError): self.prepare(existing_ids=ids)
            with self.assertRaises(LibraryError):
                self.extractor.accept(self.scope,self.candidate(),selected_ids=ids,author_confirmed=True)
        for ids in ([{}],None,'bad',['2'*32,'2'*32]):
            with self.assertRaises(LibraryError):
                self.extractor.accept(self.scope,self.candidate(),selected_ids=['2'*32],confirm_assertion_ids=ids,author_confirmed=True)

    def test_extraction_role_end_to_end_keeps_local_source_out_of_request(self):
        scope=self.prepare(ranges=[{'start':0,'end':10}])
        registry=SkillRegistry(ROOT)
        runtime=SkillRuntime(Path(self.temp.name)/'runtime')
        versions=runtime.register(registry)
        key=next(row['key'] for row in versions if row['skill_id']=='canon-propose')
        profile=runtime.authorize(registry,project_id=self.project,task_types=['memory_extract'],models=['fixture-model'],
            skill_keys=[key],max_calls=1,max_input_tokens=10000,confirmed=True)
        context=registry.prepare('memory_extract',{'extraction_request':scope.inputs(),'author_constraints':[]})
        requests=[]
        def handler(request):
            requests.append(request.content.decode())
            return httpx.Response(200,headers={'content-type':'text/event-stream'},
                stream=StreamFixture(json.dumps(self.candidate(),ensure_ascii=False)))
        execution=SkillExecution(runtime,registry,SubscriptionPolicyFixture(),
            SubscriptionTextAdapter(transport=httpx.MockTransport(handler)),context,
            profile_id=profile,project_id=self.project,model='fixture-model',run_id='run-1',request_key='request-1',
            estimated_input=2048,memory_scope=scope)
        async def run(): return [event async for event in execution.stream()]
        events=asyncio.run(run())
        self.assertTrue(events[-1]['experiment_eligible'])
        self.assertFalse(events[-1]['acceptance_allowed'])
        self.assertNotIn('铜符',requests[0])
        self.assertEqual(events[-1]['proposal']['memory_analysis']['source_hash'],self.version['content_hash'])


if __name__=='__main__': unittest.main()
