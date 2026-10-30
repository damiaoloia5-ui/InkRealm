"""Portable evidence; old metadata never gains modern semantic verification."""
import base64
from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator

from engine.detection_evidence import Contract, Hash, Span, digest, read_json

LegacyText = Annotated[str, Field(min_length=1)]


class EvidenceMetadata(Contract):
    origin: Literal['unknown', 'official_download', 'api_response', 'page_capture', 'locally_rendered'] = 'unknown'
    derived_from_report_id: Annotated[str, Field(pattern=r'^[a-f0-9]{32}$')] | None = None
    adapter_version: LegacyText = 'unknown'
    semantics_source: Annotated[str, Field(max_length=4000)] = ''
    capability_confirmed_at: str | None = None
    length_unit: Literal['unknown', 'unicode_characters', 'bytes', 'tokens'] = 'unknown'
    length_limit: Annotated[int, Field(gt=0)] | None = None

    @field_validator('capability_confirmed_at')
    @classmethod
    def timestamp(cls, value):
        if value is not None and datetime.fromisoformat(value.replace('Z', '+00:00')).tzinfo is None:
            raise ValueError('能力确认时间必须有时区。')
        return value


class LegacyResult(Contract):
    numeric_score: float | None
    score_unit: Literal['percent', 'probability', 'provider_native'] | None
    displayed_score: str | None
    label: str | None
    interpretation_verified: bool


class LegacyRaw(Contract):
    path: LegacyText
    sha256: Hash
    provider_version: LegacyText
    adapter_version: LegacyText


class LegacyRecord(Contract):
    schema_version: Literal['0.1.0']
    status: Literal['not_run', 'queued', 'running', 'completed', 'failed', 'unsupported', 'stale']
    document_version: LegacyText
    source_hash: Hash | None
    submission_hash: Hash | None
    provider: str | None
    scope: Literal['full_document', 'segments']
    coverage: Annotated[float, Field(ge=0, le=1)]
    goal: Literal['exact_numeric_zero', 'reported_zero']
    goal_result: Literal['not_evaluated', 'met', 'not_met', 'indeterminate']
    result: LegacyResult | None
    raw_report: LegacyRaw | None
    completed_at: str | None
    note: LegacyText

    @model_validator(mode='after')
    def consistency(self):
        if self.status == 'completed' and (not self.source_hash or not self.submission_hash or
                not self.provider or not self.raw_report or not self.result or not self.completed_at or
                self.goal_result == 'not_evaluated'):
            raise ValueError('旧格式完成记录缺少证据字段。')
        if self.status in ('not_run','queued','running','failed','unsupported') and (
                self.result is not None or self.completed_at is not None or self.goal_result != 'not_evaluated'):
            raise ValueError('旧格式未完成记录不能带有成功结果。')
        if self.status == 'stale' and self.goal_result != 'not_evaluated':
            raise ValueError('旧格式过期报告不能判定目标。')
        if self.goal_result == 'met':
            if (self.status != 'completed' or self.scope != 'full_document' or self.coverage != 1 or
                    not self.result or not self.result.interpretation_verified):
                raise ValueError('旧格式目标声明不符合其原有规则。')
            if self.goal == 'exact_numeric_zero' and (self.result.numeric_score != 0 or not self.result.score_unit):
                raise ValueError('旧格式精确零声明缺数值证据。')
            if self.goal == 'reported_zero' and self.result.displayed_score not in ('0','0%'):
                raise ValueError('旧格式显示零声明缺显示值。')
        if self.completed_at:
            value = datetime.fromisoformat(self.completed_at.replace('Z','+00:00'))
            if value.tzinfo is None: raise ValueError('旧记录完成时间缺时区。')
        return self


def read_legacy(raw):
    return LegacyRecord.model_validate(read_json(raw)).model_dump()


class Artifact(Contract):
    sha256: Hash
    base64: str

    @model_validator(mode='after')
    def content_hash(self):
        data = base64.b64decode(self.base64, validate=True)
        if digest(data) != self.sha256: raise ValueError('交换文件内容哈希不匹配。')
        return self


class ExportProfile(Contract):
    provider: str | None
    endpoint: str | None
    provider_version: str | None
    metadata: EvidenceMetadata
    service_verified: Literal[False] = False


class ExportMetric(Contract):
    metric: Literal['ai','suspected','human','unknown']
    field_path: list[str]
    raw_value: str | int | float | bool | None
    unit: str | None
    interpretation: Literal['unverified','author_confirmed']


class ExportSubmission(Contract):
    document_id: str | None
    document_version: str | None
    source_hash: Hash | None
    submission_hash: Hash | None
    scope: Literal['full_document','segments','unknown']
    spans: list[Span]
    preprocessing: Literal['none','unknown']
    truncated: bool | None


class EvidenceExport(Contract):
    schema_version: Literal['0.2.0']
    record_kind: Literal['report','legacy_record']
    record_id: str
    project_id: str
    created_at: str
    provider_profile: ExportProfile
    metrics: list[ExportMetric]
    submission: ExportSubmission
    goal_definition: dict | None
    saved_assessment: dict
    current_assessment: dict
    original: Artifact
    source: Artifact | None
    submitted: Artifact | None
    transcription: Artifact | None
    legacy_claims: LegacyRecord | None
    note: str


def artifact(data):
    return {'sha256': digest(data), 'base64': base64.b64encode(data).decode('ascii')}


def export_record(record, read_blob):
    payload = record['payload']; mapping = payload['mapping']; legacy = payload.get('legacy_claims')
    metadata = EvidenceMetadata.model_validate(payload.get('evidence') or {}).model_dump()
    profile = {'provider': mapping['provider'] if mapping else (legacy or {}).get('provider'),
               'endpoint': mapping['endpoint'] if mapping else None,
               'provider_version': mapping['provider_version'] if mapping else None,
               'metadata': metadata, 'service_verified': False}
    metrics = []
    if mapping:
        metrics.append({'metric':mapping['metric'], 'field_path':mapping['field_path'],
                        'raw_value':payload['preview'].get('field_value'), 'unit':mapping['unit'],
                        'interpretation':mapping['interpretation']})
    elif legacy:
        raw = legacy.get('raw_report') or {}
        profile['provider_version'] = raw.get('provider_version')
        profile['metadata']['adapter_version'] = raw.get('adapter_version','unknown')
        for field in ('numeric_score','displayed_score','label'):
            value = (legacy.get('result') or {}).get(field)
            if value is not None:
                metrics.append({'metric':'unknown','field_path':['result',field], 'raw_value':value,
                                'unit':(legacy.get('result') or {}).get('score_unit'), 'interpretation':'unverified'})
    data = {'schema_version':'0.2.0', 'record_kind':'legacy_record' if legacy else 'report',
            'record_id':record['id'], 'project_id':record['project_id'], 'created_at':record['created_at'],
            'provider_profile':profile, 'metrics':metrics,
            'submission':{'document_id':record['document_id'], 'document_version':record['version_id'],
                'source_hash':record['source_hash'], 'submission_hash':record['submission_hash'],
                'scope':mapping['scope'] if mapping else 'unknown', 'spans':mapping['spans'] if mapping else [],
                'preprocessing':mapping['preprocessing'] if mapping else 'unknown',
                'truncated':False if mapping and payload['preview']['status']=='linked_preview' else None},
            'goal_definition':{k:mapping[k] for k in ('metric','field_path','unit','goal')} if mapping else None,
            'saved_assessment':payload['preview'], 'current_assessment':record['current_result'],
            'original':artifact(read_blob(record['report_hash'])),
            'source':artifact(read_blob(record['source_hash'])) if record['source_hash'] else None,
            'submitted':artifact(read_blob(record['submission_hash'])) if record['submission_hash'] else None,
            'transcription':artifact(payload['transcription'].encode()) if payload['transcription'] else None,
            'legacy_claims':legacy, 'note':payload['note']}
    return EvidenceExport.model_validate(data).model_dump()
