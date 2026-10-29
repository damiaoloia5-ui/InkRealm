import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from engine.detection_evidence import digest, preview, read_json


class DetectionEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.text = '原文😀\r\n不改换行。'
        self.raw = b'{"ai":0,"suspected":15,"human":"human"}'
        self.request = dict(schema_version='0.2.0', document_version='version-a',
                            source_hash=digest(self.text.encode()), submission_hash=digest(self.text.encode()),
                            raw_report_hash=digest(self.raw), provider='fixture', endpoint='fixture-json',
                            provider_version='unknown', scope='full_document',
                            spans=[dict(start=0,end=len(self.text))], preprocessing='none',
                            metric='ai', field_path=['ai'], unit='percent', interpretation='author_confirmed',
                            goal='exact_numeric_zero')

    def check(self, **changes):
        return preview({**self.request, **changes}, source_text=self.text, submission_text=self.text,
                       raw_report=self.raw, current_source_hash=digest(self.text.encode()))

    def test_exact_zero_and_suspected_are_separate(self):
        self.assertEqual(self.check()['goal_result'], 'met')
        self.assertEqual(self.check(metric='suspected', field_path=['suspected'])['goal_result'], 'not_met')
        self.assertEqual(self.check(metric='human', field_path=['human'])['goal_result'], 'indeterminate')

    def test_mapping_and_unit_require_confirmation(self):
        for change in [dict(interpretation='unverified'), dict(unit='unknown'), dict(metric='unknown')]:
            self.assertEqual(self.check(**change)['goal_result'], 'indeterminate')

    def test_mismatched_evidence_never_meets_goal(self):
        for field in ('source_hash', 'submission_hash', 'raw_report_hash'):
            self.assertEqual(self.check(**{field:'a'*64})['status'], 'unlinked')
        self.assertEqual(self.check(preprocessing='unknown')['status'], 'unlinked')

    def test_changed_manuscript_is_stale(self):
        result=preview(self.request, source_text=self.text, submission_text=self.text,
                       raw_report=self.raw,current_source_hash=digest(b'changed'))
        self.assertEqual((result['status'], result['goal_result']), ('stale','not_evaluated'))

    def test_display_zero_is_not_exact_zero_or_numeric_rounding(self):
        for score, goal, expected in [('0%', 'reported_zero', 'met'), ('0%', 'exact_numeric_zero','indeterminate'),
                                      (0.004,'exact_numeric_zero','not_met'), (0,'reported_zero','indeterminate'),
                                      ('human','reported_zero','indeterminate'), (False,'exact_numeric_zero','indeterminate')]:
            with self.subTest(score=score, goal=goal):
                self.raw=json.dumps({'ai':score}).encode();self.request['raw_report_hash']=digest(self.raw)
                self.assertEqual(self.check(goal=goal)['goal_result'],expected)

    def test_coverage_union_does_not_invent_full_report(self):
        result=self.check(scope='segments', spans=[dict(start=0,end=6),dict(start=3,end=len(self.text))])
        self.assertEqual(result['coverage'],1)
        self.assertEqual(result['status'],'unlinked')
        self.assertEqual(self.check(scope='segments')['goal_result'],'indeterminate')

    def test_partial_submission_bound_without_full_goal(self):
        submission=self.text[:4]
        request={**self.request,'scope':'segments','spans':[dict(start=0,end=4)],
                 'submission_hash':digest(submission.encode())}
        result=preview(request,source_text=self.text,submission_text=submission,
                       raw_report=self.raw,current_source_hash=digest(self.text.encode()))
        self.assertEqual(result['status'],'linked_preview')
        self.assertEqual(result['covered_characters'],4)
        self.assertEqual(result['goal_result'],'indeterminate')

    def test_bad_ranges_and_missing_field(self):
        for spans in [[dict(start=0,end=999)], [dict(start=3,end=2)], [dict(start=0,end=1)]]:
            with self.assertRaises(ValueError):self.check(spans=spans)
        self.assertEqual(self.check(field_path=['absent'])['status'],'unsupported')

    def test_json_duplicate_nonfinite_and_extra_fields_rejected(self):
        for raw in [b'{"x":0,"x":1}',b'{"x":NaN}',b'{"x":Infinity}',b'{"x":1e999}',b'{"x":1e-999}']:
            with self.assertRaises(ValueError):read_json(raw)
        with self.assertRaises(ValueError):self.check(goal_result='met')

    def test_cli_preserves_crlf_and_does_not_write_inputs(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder);values={'source':self.text.encode(),'submission':self.text.encode(),
                                  'current':self.text.encode(),'report':self.raw,
                                  'request':json.dumps(self.request).encode()}
            args=[]
            for key,data in values.items():
                path=p/key;path.write_bytes(data);args.extend(['--'+key,str(path)])
            run=subprocess.run([sys.executable,'-m','engine.detection_evidence',*args],capture_output=True)
            self.assertEqual(run.returncode,0,run.stderr)
            result=json.loads(run.stdout)
            self.assertEqual(result['goal_result'],'met')
            self.assertFalse(result['persisted'])
            self.assertEqual({f.name:f.read_bytes() for f in p.iterdir()},values)
