"""Read-only report comparison. Coverage unions never become whole-text scores."""
from typing import Annotated, Literal

from pydantic import Field, model_validator

from engine.detection_evidence import Contract
from engine.memory_contract import Id


class MetricGoal(Contract):
    metric: Literal['ai', 'suspected']
    goal: Literal['exact_numeric_zero', 'reported_zero']


class ComparisonRequest(Contract):
    report_ids: Annotated[list[Id], Field(min_length=1, max_length=200)]
    goals: Annotated[list[MetricGoal], Field(min_length=1, max_length=4)]

    @model_validator(mode='after')
    def unique(self):
        if len(set(self.report_ids)) != len(self.report_ids):
            raise ValueError('同一报告不能重复选择。')
        keys = [(g.metric, g.goal) for g in self.goals]
        if len(set(keys)) != len(keys):
            raise ValueError('目标配置不能重复。')
        return self


def coverage_union(spans):
    merged = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(end, merged[-1][1])
        else:
            merged.append([start, end])
    return merged, sum(end-start for start, end in merged)


def compare_records(records, goals):
    """Input records are loaded and hash-checked by DetectionStore in one snapshot."""
    groups = {}
    unlinked = []
    for record in records:
        mapping = record['payload']['mapping']
        if not mapping or not record['document_id']:
            unlinked.append(record['id'])
            continue
        key = (record['document_id'], record['version_id'], record['source_hash'],
               mapping['provider'], mapping['endpoint'], mapping['provider_version'])
        groups.setdefault(key, []).append(record)
    output = []
    for key, entries in groups.items():
        summaries = []
        for goal in goals:
            matches = [r for r in entries if r['payload']['mapping']['metric'] == goal.metric]
            spans = []
            source_length = 0
            full_results = []
            unknown = []
            segment_ids = []
            values = []
            for record in matches:
                mapping = record['payload']['mapping']
                result = record['current_result']
                values.append({'report_id': record['id'], 'report_hash': record['report_hash'],
                               'field_path': mapping['field_path'], 'value': result.get('field_value'),
                               'unit': mapping['unit'], 'status': result['status'],
                               'saved_goal': mapping['goal'], 'saved_goal_result': result['goal_result']})
                usable = (result['status'] == 'linked_preview' and
                          mapping['interpretation'] == 'author_confirmed' and
                          mapping['unit'] != 'unknown')
                if not usable:
                    unknown.append(record['id'])
                    continue
                source_length = result['source_characters']
                spans.extend((s['start'], s['end']) for s in mapping['spans'])
                if mapping['scope'] == 'segments':
                    segment_ids.append(record['id'])
                elif mapping['goal'] == goal.goal and result['goal_result'] in ('met', 'not_met'):
                    full_results.append(result['goal_result'])
                else:
                    unknown.append(record['id'])
            merged, covered = coverage_union(spans)
            # Preserve a negative full-report finding even alongside missing evidence.
            if 'not_met' in full_results:
                verdict = 'not_met'
            elif full_results and not unknown and not segment_ids:
                verdict = 'met'
            else:
                verdict = 'indeterminate'
            summaries.append({'metric': goal.metric, 'goal': goal.goal, 'goal_result': verdict,
                              'report_count': len(matches), 'whole_report_count': len(full_results),
                              'unknown_ids': unknown, 'segment_ids': segment_ids, 'values': values,
                              'covered_spans': merged, 'covered_characters': covered,
                              'source_characters': source_length,
                              'coverage': covered/source_length if source_length else 0,
                              'reason': '仅比较所选报告；分段覆盖不代表全文检测，缺指标或口径不符不能判满足。'})
        verdicts = [s['goal_result'] for s in summaries]
        overall = ('not_met' if 'not_met' in verdicts else
                   'met' if all(v == 'met' for v in verdicts) else 'indeterminate')
        output.append({'document_id': key[0], 'version_id': key[1], 'source_hash': key[2],
                       'provider': key[3], 'endpoint': key[4], 'provider_version': key[5],
                       'report_ids': [r['id'] for r in entries], 'goals': summaries,
                       'selected_reports_result': overall})
    return {'schema_version': '0.2.0', 'groups': output, 'unlinked_ids': unlinked,
            'selected_count': len(records), 'persisted': False, 'service_verified': False,
            'note': '这是所选历史报告的只读比较，不是预注册实验或全部尝试的成功率；不同正文版本和服务端点分别列出。'}
