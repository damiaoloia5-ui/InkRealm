"""Read-only detection import preview; never uploads, persists, or certifies prose."""
import argparse
from decimal import Decimal
import hashlib
import json
import math
from pathlib import Path
import re
import sys
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError


Hash = Annotated[str, Field(pattern=r'^[a-f0-9]{64}$')]
Text = Annotated[str, Field(min_length=1, max_length=2000)]


class Contract(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class Span(Contract):
    start: Annotated[int, Field(ge=0)]
    end: Annotated[int, Field(gt=0)]


class ImportRequest(Contract):
    schema_version: Literal['0.2.0']
    document_version: Text
    source_hash: Hash
    submission_hash: Hash
    raw_report_hash: Hash
    provider: Text
    endpoint: Text
    provider_version: Text
    scope: Literal['full_document', 'segments']
    spans: Annotated[list[Span], Field(min_length=1, max_length=256)]
    preprocessing: Literal['none', 'unknown']
    metric: Literal['ai', 'suspected', 'human', 'unknown']
    field_path: Annotated[list[Text], Field(min_length=1, max_length=16)]
    unit: Literal['percent', 'probability', 'unknown']
    interpretation: Literal['unverified', 'author_confirmed']
    goal: Literal['exact_numeric_zero', 'reported_zero']


def digest(data):
    return hashlib.sha256(data).hexdigest()


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('报告包含重复 JSON 字段。')
        result[key] = value
    return result


def read_json(data):
    if len(data) > 8_000_000:
        raise ValueError('JSON 文件超过导入预览上限。')
    def invalid(value):
        raise ValueError('报告含非有限数值：' + value)
    def finite(value):
        number = float(value)
        if not math.isfinite(number):
            return invalid(value)
        if number == 0 and Decimal(value) != 0:
            raise ValueError('数值超出浮点精度，不能将非零报告舍入为零。')
        return number
    return json.loads(data.decode('utf-8'), object_pairs_hook=_unique, parse_constant=invalid, parse_float=finite)


def preview(request, *, source_text, submission_text, raw_report, current_source_hash):
    """Mapping is author-supplied, not independently verified provider semantics.

    Only an exact, unprocessed full-text submission can meet a document goal.
    Segment coverage is reported as a union; segment scores never become a book score.
    """
    req = ImportRequest.model_validate(request)
    if not isinstance(source_text, str) or not source_text:
        raise ValueError('必须提供非空源正文。')
    if not isinstance(submission_text, str) or not submission_text:
        raise ValueError('必须提供实际提交文本。')
    if not isinstance(raw_report, bytes) or not raw_report:
        raise ValueError('必须提供报告原件。')
    if not isinstance(current_source_hash, str) or not re.fullmatch('[a-f0-9]{64}', current_source_hash):
        raise ValueError('必须提供当前正文哈希。')
    spans = sorted((s.start, s.end) for s in req.spans)
    merged = []
    for start, end in spans:
        if start >= end or end > len(source_text):
            raise ValueError('检测范围超出原文或为空。')
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    covered = sum(end - start for start, end in merged)
    if req.scope == 'full_document' and (len(spans) != 1 or spans[0] != (0, len(source_text))):
        raise ValueError('全文报告必须对应一个准确覆盖全文的范围。')
    source_hash = digest(source_text.encode('utf-8'))
    submission_hash = digest(submission_text.encode('utf-8'))
    report_hash = digest(raw_report)
    result = dict(schema_version='0.2.0', document_version=req.document_version,
                  status='unlinked', goal_result='not_evaluated', reason='',
                  source_hash=source_hash, submission_hash=submission_hash, raw_report_hash=report_hash,
                  coverage=covered / len(source_text), covered_characters=covered,
                  source_characters=len(source_text), metric=req.metric, field_value=None,
                  mapping_basis=req.interpretation, provider=req.provider, endpoint=req.endpoint,
                  provider_version=req.provider_version, scope=req.scope,
                  goal=req.goal, persisted=False, service_verified=False)
    if (source_hash, submission_hash, report_hash) != (req.source_hash, req.submission_hash, req.raw_report_hash):
        result['reason'] = '报告或文本哈希不匹配，不能绑定。'
        return result
    if current_source_hash != source_hash:
        result.update(status='stale', reason='当前正文已变化，旧报告不能用于当前稿。')
        return result
    if req.preprocessing != 'none':
        result['reason'] = '预处理尚不能核验，保留为未绑定。'
        return result
    if req.scope == 'full_document' and submission_text != source_text:
        result['reason'] = '实际提交文本不是准确原文，不能作全文判定。'
        return result
    if req.scope == 'segments':
        if len(spans) != 1 or submission_text != source_text[spans[0][0]:spans[0][1]]:
            result['reason'] = '多片段或片段文本无法逐项绑定，请逐份导入。'
            return result
    value = read_json(raw_report)
    for key in req.field_path:
        if not isinstance(value, dict) or key not in value:
            result.update(status='unsupported', reason='报告中没有指定指标字段。')
            return result
        value = value[key]
    if isinstance(value, (dict, list)):
        result.update(status='unsupported', reason='指标字段不是标量。')
        return result
    result.update(status='linked_preview', goal_result='indeterminate', field_value=value)
    if req.interpretation != 'author_confirmed' or req.metric in ('human', 'unknown') or req.unit == 'unknown':
        result['reason'] = '字段含义未确认，或人工/未知指标不能替代 AI、疑似指标。'
        return result
    if req.scope != 'full_document':
        result['reason'] = '片段结果不合成为全文目标结果。'
        return result
    if req.goal == 'exact_numeric_zero':
        if type(value) not in (int, float) or not 0 <= value <= (100 if req.unit == 'percent' else 1):
            result['reason'] = '原始字段不是单位范围内的数值，不能判定精确零。'
            return result
        result['goal_result'] = 'met' if value == 0 else 'not_met'
    else:
        # Display strings are preserved; labels and rounded numeric values are not converted.
        allowed = ('0', '0%') if req.unit == 'percent' else ('0',)
        if not isinstance(value, str) or value not in allowed:
            result['reason'] = '未取得已确认的显示零文本，不能推导报告显示零。'
            return result
        result['goal_result'] = 'met'
    result['reason'] = '仅按作者确认的字段映射判定该版本目标，不代表文学质量或服务真实性。'
    return result


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description='检测报告只读导入预览，不上传或保存')
    for name in ('request', 'source', 'submission', 'report', 'current'):
        parser.add_argument('--' + name, type=Path, required=True)
    args = parser.parse_args()
    try:
        # Decode bytes directly: universal-newline conversion would change text identity.
        value = preview(read_json(args.request.read_bytes()),
                        source_text=args.source.read_bytes().decode('utf-8'),
                        submission_text=args.submission.read_bytes().decode('utf-8'),
                        raw_report=args.report.read_bytes(), current_source_hash=digest(args.current.read_bytes()))
        print(json.dumps(value, ensure_ascii=False, allow_nan=False))
    except (ValueError, OSError, ValidationError, RecursionError) as error:
        print(json.dumps({'error': str(error)}, ensure_ascii=False))
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
