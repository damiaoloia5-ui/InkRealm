import json
from pathlib import Path
import unittest

from engine.refinement_router import refinement_task_type, meaning_signals
from engine.skill_registry import SkillRegistry, SkillError
from engine.skill_prompt import build_skill_request
from engine.skill_outputs import SourceText, OutputError, validate_output
from engine.skill_execution import bind_output_scope

ROOT=Path(__file__).resolve().parents[1]


class ArticleSkillTests(unittest.TestCase):
    def setUp(self):
        self.registry=SkillRegistry(ROOT)
        self.before=SourceText('before','v1','如果成本不超过10万元，她认为这个方案可能有效。')
        self.after=SourceText('after','v2','成本超过20万元。这个方案必然有效。')

    def test_explicit_genre_routing_never_guesses(self):
        for genre in ('essay','commentary','exposition'):
            self.assertEqual(refinement_task_type(genre,'review'),'article_review')
            self.assertEqual(refinement_task_type(genre,'revision'),'article_local_revision')
        self.assertEqual(refinement_task_type('novel','review'),'review')
        self.assertEqual(refinement_task_type('novel','revision'),'local_revision')
        for genre in ('novel','essay','commentary','exposition'):
            self.assertEqual(refinement_task_type(genre,'meaning_review'),'meaning_review')
        with self.assertRaises(SkillError): refinement_task_type('auto','review')
        with self.assertRaises(SkillError): refinement_task_type('essay','accept')

    def test_new_packages_remain_candidate_without_tools(self):
        for task, expected in (('article_review','article-review'),('article_local_revision','article-local-revision'),
                               ('meaning_review','meaning-preservation-review')):
            skill=self.registry.select(task)[0]
            self.assertEqual(skill.spec['id'],expected)
            self.assertEqual(skill.spec['allowed_tools'],[])
            self.assertFalse(skill.record()['dispatch_allowed'])
            self.assertEqual(skill.record()['evaluation_status'],'not_run')

    def test_article_and_meaning_request_shapes(self):
        for task in ('article_review','article_local_revision','meaning_review'):
            spec=self.registry.select(task)[0].spec
            inputs={key:[] if key=='author_constraints' else 'fixture' for key in spec['required_inputs']}
            inputs['text_type']='commentary'
            context=self.registry.prepare(task,inputs)
            body=build_skill_request(self.registry,context,'fixture-model').body
            self.assertFalse(body['store'])
            self.assertIn('JSON',body['instructions'])
            with self.assertRaises(SkillError): self.registry.require_dispatch(context)
            inputs['text_type']='novel' if task!='meaning_review' else 'unsupported'
            with self.assertRaises(SkillError):
                build_skill_request(self.registry,self.registry.prepare(task,inputs),'fixture-model')

    def test_deterministic_signals_include_negation_condition_quantity_attribution(self):
        signals=meaning_signals(self.before.text,self.after.text)
        self.assertEqual(signals['semantic_equivalence'],'not_verified')
        self.assertTrue(signals['review_required'])
        categories={item['category'] for item in signals['signals']}
        self.assertTrue({'number_or_unit','negation','condition_or_strength','attribution_cue'}.issubset(categories))

    def test_no_cue_difference_is_not_semantic_proof(self):
        result=meaning_signals('她相信父亲。','她怀疑父亲。')
        self.assertEqual(result['signals'],[])
        self.assertTrue(result['review_required'])
        self.assertEqual(result['semantic_equivalence'],'not_verified')
        self.assertFalse(meaning_signals('相同','相同')['changed_text'])
        with self.assertRaises(SkillError): meaning_signals('x'*500001,'x')

    def meaning(self, **changes):
        review={'before_hash':self.before.sha256,'after_hash':self.after.sha256,'risks':[],
                'overall':'not_verified','limitations':['模型不能证明语义等价'],**changes}
        return validate_output('meaning-preservation-review',json.dumps({'meaning_review':review}),
                               source=self.before,comparison_source=self.after)

    def test_empty_model_risks_do_not_remove_program_signals(self):
        result=self.meaning().record
        self.assertGreater(len(result['deterministic_signals']['signals']),0)
        self.assertFalse(result['acceptance_allowed'])
        self.assertEqual(result['comparison_hash'],self.after.sha256)
        with self.assertRaises(OutputError): self.meaning(overall='passed')
        with self.assertRaises(OutputError): self.meaning(after_hash='a'*64)

    def evidence(self,source):
        return {'source_id':source.source_id,'source_hash':source.sha256,
                'codepoint_span':{'start':0,'end':len(source.text)},'exact_quote':source.text}

    def test_meaning_risks_require_correct_before_and_after_evidence(self):
        risk={'category':'quantity','before':self.evidence(self.before),'after':self.evidence(self.after),
              'explanation':'数量和条件变化','severity':'high'}
        self.assertEqual(len(self.meaning(risks=[risk]).record['output']['meaning_review']['risks']),1)
        with self.assertRaises(OutputError): self.meaning(risks=[{**risk,'before':None,'after':None}])
        with self.assertRaises(OutputError): self.meaning(risks=[{**risk,'before':self.evidence(self.after)}])
        with self.assertRaises(OutputError): self.meaning(risks=[{**risk,'after':{**self.evidence(self.after),'exact_quote':'捏造'}}])

    def test_article_review_reuses_exact_source_validation(self):
        good=validate_output('article-review','{"issues":[]}',source=self.before)
        self.assertFalse(good.record['acceptance_allowed'])
        with self.assertRaises(OutputError): validate_output('article-review','{"issues":[]}')

    def test_article_revision_cannot_bypass_existing_patch_guard(self):
        raw=json.dumps({'revision_candidate':{'base_hash':self.before.sha256,
            'patches':[{'codepoint_span':{'start':0,'end':2},'exact_quote':'如果','replacement':'必然','accepted_issue_codes':['not-selected']}],
            'change_reasons':['test'],'protected_effects':[],'fact_effects':[],'voice_effects':[],'unresolved_issues':[]}})
        with self.assertRaises(OutputError): validate_output('article-local-revision',raw,source=self.before)

    def test_meaning_execution_scope_binds_both_versions(self):
        sources=[{'source_id':s.source_id,'version_id':s.version_id,'sha256':s.sha256,'text':s.text}
                 for s in (self.after,self.before)]
        inputs={'text_type':'essay','before_text':self.before.text,'after_text':self.after.text,
            'before_hash':self.before.sha256,'after_hash':self.after.sha256,'protected_spans':[],'goals':[],
            'author_constraints':[],'evidence_sources':sources}
        context=self.registry.prepare('meaning_review',inputs)
        scope=bind_output_scope(context,source=self.before,comparison_source=self.after)
        self.assertEqual(json.loads(scope)['comparison_id'],'after')
        with self.assertRaises(SkillError): bind_output_scope(context,source=self.after,comparison_source=self.before)


if __name__=='__main__': unittest.main()
