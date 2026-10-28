import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

from engine.library import Library, LibraryError, RevisionConflict
from engine.story_memory import MemoryStore
from engine.context_builder import ContextBuilder, ContextBlocked, estimate_tokens


def uid(): return uuid.uuid4().hex


class ContextTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.lib=Library(Path(self.temp.name)/'library')
        self.project=self.lib.create_project('合成上下文')
        self.branch=self.lib.list_projects()[0]['branch_id']
        self.chapter=self.lib.create_chapter(self.project,'第一章')
        self.text='甲拿到一枚铜符。铜符只能使用一次。幕后身份是皇帝。'
        self.version=self.lib.add_version(self.project,self.chapter,self.text.encode())
        self.accept(self.version)
        self.memory=MemoryStore(self.lib)
        self.builder=ContextBuilder(self.lib)
        self.hero={'id':uid(),'kind':'entity','entity_type':'character','name':'甲'}
        self.item={'id':uid(),'kind':'entity','entity_type':'object','name':'铜符'}
        self.apply([self.hero,self.item])

    def accept(self,version):
        state=self.lib.acceptance_state(self.project,version['chapter_id'])
        self.lib.accept(self.project,version['chapter_id'],version['id'],base_revision=state['base_revision'],
            expected_current_version=state['current_version'],candidate_hash=version['content_hash'],
            request_id=uid(),author_confirmed=True,
            review={'reviewer':'author','decision':'approved','reviewed_hash':version['content_hash']})

    def apply(self,records):
        state=self.memory.state(self.project,self.branch)
        self.memory.apply_delta(self.project,self.branch,{'schema_version':'0.1.0','request_id':uid(),
            'base_revision':state['base_revision'],'expected_memory_revision':state['memory_revision'],'records':records},author_confirmed=True)

    def sourced(self,**changes):
        return {'id':uid(),'story':{'axis':'main','start':1,'end':None,'label':'首日'},
            'narrative':{'chapter':1,'scene':1},'evidence':{'chapter_id':self.chapter,'version_id':self.version['id'],
                'text_hash':self.version['content_hash'],'start':0,'end':len(self.text),'exact_quote':self.text},**changes}

    def assertion(self,**changes):
        return self.sourced(kind='assertion',subject_id=self.item['id'],predicate='次数',value='仅一次',object_id=None,
            qualifiers=[],polarity='positive',claim_mode='objective',review_status='confirmed',**changes)

    def knowledge(self,assertion,mode='known',start=1,scene=1):
        event=self.sourced(kind='event',description='得知使用限制',affected_entities=[self.hero['id']],
            preconditions=[],additions=[],closures=[],after_events=[])
        record=self.sourced(kind='knowledge',character_id=self.hero['id'],assertion_id=assertion['id'],mode=mode,
            acquired_event=event['id'],transmission_source=None)
        for value in (event,record):
            value['story']['start']=start
            value['narrative']['scene']=scene
        self.apply([event,record])
        return record

    def request(self,**changes):
        state=self.memory.state(self.project,self.branch)
        result={'query':{'memory_revision':state['memory_revision'],'base_revision':state['base_revision'],
            'story_axis':'main','story_at':20,'narrative':{'chapter':1,'scene':1},'policy':'author_audit',
            'character_id':None,'entity_ids':[self.hero['id']]},
            'scene':{'goal':'甲使用铜符救人','entity_ids':[self.hero['id'],self.item['id']],'actions':['使用铜符']},
            'author_constraints':[],'required_record_ids':[],'rules':[],'optional_excerpts':[],
            'budget':{'window_tokens':32000,'input_tokens':24000,'output_tokens':6000,'overhead_tokens':1000,'safety_tokens':1000}}
        result.update(changes)
        return result

    def character(self):
        request=self.request()
        request['query'].update(policy='character',character_id=self.hero['id'],entity_ids=[])
        return request

    def build(self,request=None): return self.builder.build(self.project,self.branch,request or self.request())

    def rule(self,assertion,**changes):
        return {'id':uid(),'assertion_id':assertion['id'],'when_entities':[self.item['id']],
            'when_actions':['使用铜符'],**changes}

    def test_scene_dependency_recalls_constraint_and_source_manifest(self):
        fact=self.assertion(); self.apply([fact])
        pack=self.build()
        self.assertEqual(pack.model_payload['facts'][0]['id'],fact['id'])
        self.assertEqual(pack.record['source_manifest'][0]['source']['text_hash'],self.version['content_hash'])
        self.assertEqual(pack.record['budget']['token_count_quality'],'estimated')
        self.assertFalse(pack.record['generation_ready'])
        with self.assertRaises(ContextBlocked): pack.require_dispatch()
        self.assertTrue(self.builder.recheck(pack))
        snapshot=pack.record; snapshot['model_payload']['facts']=[]
        self.assertEqual(len(pack.model_payload['facts']),1)

    def test_character_projection_has_no_author_quote_or_secret(self):
        fact=self.assertion(); self.apply([fact]); self.knowledge(fact)
        pack=self.build(self.character())
        text=json.dumps(pack.model_payload,ensure_ascii=False)
        self.assertIn('仅一次',text)
        self.assertNotIn('幕后',text)
        self.assertNotIn('皇帝',text)
        self.assertNotIn('exact_quote',text)
        self.assertEqual(pack.model_payload['facts'],[])
        self.assertIn('皇帝',json.dumps(pack.record['source_manifest'],ensure_ascii=False))
        self.assertEqual(pack.record['source_manifest_visibility'],'author_only')

    def test_future_story_and_future_narrative_knowledge_excluded(self):
        fact=self.assertion(); self.apply([fact])
        self.knowledge(fact,start=30)
        self.knowledge(fact,start=1,scene=2)
        self.assertEqual(self.build(self.character()).model_payload['knowledge'],[])

    def test_belief_keeps_mode_and_never_becomes_fact(self):
        fact=self.assertion(); fact.update(claim_mode='belief',value='父亲死亡')
        self.apply([fact]); self.knowledge(fact,mode='believed')
        pack=self.build(self.character())
        self.assertEqual(pack.model_payload['knowledge'][0]['mode'],'believed')
        self.assertEqual(pack.model_payload['facts'],[])

    def test_character_raw_excerpt_forbidden(self):
        request=self.character()
        request['optional_excerpts']=[{'id':uid(),'evidence':self.sourced()['evidence']}]
        with self.assertRaises(LibraryError): self.build(request)

    def test_triggered_rule_expands_author_query_without_guessing_semantics(self):
        fact=self.assertion(); self.apply([fact])
        request=self.request(rules=[self.rule(fact)])
        request['scene']['entity_ids']=[self.hero['id']]
        request['rules'][0]['when_entities']=[]
        pack=self.build(request)
        self.assertEqual(pack.model_payload['triggered_rules'][0]['record_ids'],[fact['id']])
        request['scene']['actions']=['另一动作']
        pack=self.build(request)
        self.assertEqual(pack.model_payload['facts'],[])
        self.assertEqual(pack.record['untriggered_rule_ids'],[request['rules'][0]['id']])

    def test_triggered_rule_cannot_leak_unknown_character_fact(self):
        fact=self.assertion(); self.apply([fact])
        request=self.character(); request['rules']=[self.rule(fact)]
        with self.assertRaises(ContextBlocked) as cm: self.build(request)
        self.assertEqual(cm.exception.reason,'rule_source_unavailable')
        knowledge=self.knowledge(fact)
        request=self.character(); request['rules']=[self.rule(fact)]
        pack=self.build(request)
        self.assertEqual(pack.model_payload['triggered_rules'][0]['record_ids'],[knowledge['id']])
        self.assertNotIn('皇帝',json.dumps(pack.model_payload,ensure_ascii=False))

    def test_required_budget_failure_keeps_constraints_whole(self):
        fact=self.assertion(); self.apply([fact])
        request=self.request(); request['budget']['input_tokens']=50
        with self.assertRaises(ContextBlocked) as cm: self.build(request)
        self.assertEqual(cm.exception.reason,'required_budget_exceeded')
        self.assertEqual(cm.exception.details['dropped_required_records'],[])

    def test_output_overhead_safety_are_reserved_and_boolean_rejected(self):
        for changes in ({'window_tokens':24000},{'safety_tokens':0},{'input_tokens':True}):
            request=self.request(); request['budget'].update(changes)
            with self.assertRaises(LibraryError): self.build(request)

    def test_optional_excerpt_is_whole_or_omitted_with_reason(self):
        request=self.request()
        cost=estimate_tokens(self.build(request).model_payload)
        request['budget']['input_tokens']=cost
        excerpt={'id':uid(),'evidence':self.sourced()['evidence']}
        request['optional_excerpts']=[excerpt]
        pack=self.build(request)
        self.assertEqual(pack.model_payload['optional_excerpts'],[])
        self.assertEqual(pack.record['omitted'],[{'id':excerpt['id'],'reason':'optional_budget_exceeded'}])
        request['budget']['input_tokens']=24000
        pack=self.build(request)
        self.assertEqual(pack.model_payload['optional_excerpts'],[excerpt])
        request['optional_excerpts'][0]['evidence']['exact_quote']='伪造片段'
        with self.assertRaises(LibraryError): self.build(request)

    def test_unknown_and_missing_required_are_not_false(self):
        self.assertEqual(self.build().model_payload['absence_means'],'unknown_not_false')
        request=self.request(required_record_ids=[uid()])
        with self.assertRaises(ContextBlocked) as cm: self.build(request)
        self.assertEqual(cm.exception.reason,'required_memory_unavailable')

    def test_unknown_time_blocks_instead_of_discarding_constraint(self):
        fact=self.assertion(); fact['story'].update(axis=None,start=None)
        self.apply([fact])
        with self.assertRaises(ContextBlocked) as cm: self.build()
        self.assertEqual(cm.exception.reason,'unresolved_memory')

    def test_consumed_state_remains_required_and_closed_rule_is_not_revived(self):
        initial=self.assertion(); self.apply([initial])
        consumed=self.assertion(); consumed.update(value='已耗尽')
        consumed['story']['start']=10
        event=self.sourced(kind='event',description='使用铜符',affected_entities=[self.item['id']],
            preconditions=[],additions=[consumed['id']],closures=[initial['id']],after_events=[])
        event['story']['start']=10
        self.apply([consumed,event])
        pack=self.build()
        self.assertEqual([item['value'] for item in pack.model_payload['facts']],['已耗尽'])
        request=self.request(rules=[self.rule(initial)])
        with self.assertRaises(ContextBlocked) as cm: self.build(request)
        self.assertEqual(cm.exception.reason,'rule_source_unavailable')

    def test_estimator_reports_utf8_size_not_character_count(self):
        payload={'text':'甲😀'}
        from engine.skill_registry import canonical
        self.assertEqual(estimate_tokens(payload),len(canonical(payload).encode('utf-8')))
        self.assertGreater(estimate_tokens(payload),len(canonical(payload)))

    def test_stale_source_and_old_pack_rejected(self):
        fact=self.assertion(); self.apply([fact]); pack=self.build()
        newer=self.lib.add_version(self.project,self.chapter,'新正文'.encode())
        self.accept(newer)
        with self.assertRaises(RevisionConflict): self.builder.recheck(pack)
        with self.assertRaises(ContextBlocked): self.build()

    def test_memory_change_mid_build_rejected(self):
        original=self.memory.query
        def change(*args):
            result=original(*args)
            self.apply([{'id':uid(),'kind':'entity','entity_type':'other','name':'新实体'}])
            return result
        with patch.object(self.builder.memory,'query',side_effect=change):
            with self.assertRaises(RevisionConflict): self.build()

    def test_other_project_rule_cannot_cross_boundary(self):
        other=self.lib.create_project('另一本书')
        request=self.request(rules=[self.rule({'id':uid()})])
        with self.assertRaises(LibraryError): self.build(request)
        with self.assertRaises(LibraryError): self.builder.build(other,self.branch,self.request())

    def test_irrelevant_prose_not_read_and_repeat_is_deterministic(self):
        far=self.lib.create_chapter(self.project,'无关章节')
        self.lib.add_version(self.project,far,b'not relevant')
        fact=self.assertion(); self.apply([fact])
        with patch.object(self.lib,'read_blob',wraps=self.lib.read_blob) as read:
            pack=self.build()
        self.assertEqual(read.call_count,1)
        self.assertEqual(read.call_args.args,(self.project,self.version['content_hash']))
        self.assertEqual(pack.encoded,self.build().encoded)

    def test_cli_build_receipt_and_budget_error(self):
        from engine.library_cli import context_command
        from argparse import Namespace
        request_file=Path(self.temp.name)/'context.json'
        request_file.write_text(json.dumps(self.request()),encoding='utf-8')
        args=Namespace(file=request_file,project=self.project,branch=self.branch)
        record=context_command(self.builder,args)
        self.assertEqual(record['assembly_status'],'complete')
        request=self.request(); request['budget']['input_tokens']=1
        request_file.write_text(json.dumps(request),encoding='utf-8')
        result=subprocess.run([sys.executable,'-m','engine.library_cli','--directory',str(Path(self.temp.name)/'library'),
            'context-build',self.project,self.branch,str(request_file)],capture_output=True)
        self.assertEqual(result.returncode,1,result.stderr)
        self.assertEqual(json.loads(result.stdout)['reason'],'required_budget_exceeded')


if __name__=='__main__': unittest.main()
