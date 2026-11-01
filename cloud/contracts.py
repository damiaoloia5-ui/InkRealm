"""P0 boundary contracts; authentication and business authorization are separate gates."""
from typing import Annotated, Literal
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr, model_validator


Version = Annotated[StrictStr, Field(pattern=r'^\d+\.\d+\.\d+(?:-[a-z0-9.]+)?$', max_length=64)]
Identifier = Annotated[StrictStr, Field(pattern=r'^[a-zA-Z0-9_-]{1,64}$')]
Digest = Annotated[StrictStr, Field(pattern=r'^[0-9a-f]{64}$')]
Positive = Annotated[StrictInt, Field(ge=1)]
Channel = Literal['stable', 'preview']
Feature = Literal['book_title', 'book_blurb', 'outline', 'scene_outline', 'prose', 'source_outline', 'world_workshop']


class Contract(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Announcement(Contract):
    id: Identifier
    revision: Positive
    kind: Literal['general', 'important', 'maintenance', 'release']
    title: Annotated[StrictStr, Field(min_length=1, max_length=120)]
    summary: Annotated[StrictStr, Field(min_length=1, max_length=360)]
    body_text: Annotated[StrictStr, Field(min_length=1, max_length=12000)]
    published_at: AwareDatetime
    expires_at: AwareDatetime
    release_id: Identifier | None = None
    important_correction: StrictBool = False

    @model_validator(mode='after')
    def chronology(self):
        if self.expires_at <= self.published_at:
            raise ValueError('公告失效时间必须晚于发布时间。')
        if (self.kind == 'release') != (self.release_id is not None):
            raise ValueError('更新公告必须且仅能关联一个发布记录。')
        return self


class CommunityEntry(Contract):
    id: Identifier
    revision: Positive
    state: Literal['available', 'refreshing', 'paused']
    name: Annotated[StrictStr, Field(min_length=1, max_length=80)]
    # Relative identifier, not an arbitrary administrator-provided redirect URL.
    image_asset: Identifier | None = None
    expires_at: AwareDatetime | None = None
    verified_at: AwareDatetime | None = None

    @model_validator(mode='after')
    def visibility(self):
        details = (self.image_asset, self.expires_at, self.verified_at)
        if self.state == 'available':
            if any(value is None for value in details) or self.verified_at >= self.expires_at:
                raise ValueError('可用群码需要图片、试扫记录和有效期。')
        elif any(value is not None for value in details):
            raise ValueError('停用或更新中的入口不能返回旧群码。')
        return self


class ReleaseDescriptor(Contract):
    release_id: Identifier
    version: Version
    channel: Channel
    platform: Literal['windows-x86_64']
    package_kind: Literal['portable', 'nsis']
    artifact_id: Identifier
    size_bytes: Annotated[StrictInt, Field(ge=1, le=2_000_000_000)]
    sha256: Digest
    # Full transport verification / trusted key selection is implemented in P4.
    signature: Annotated[StrictStr, Field(min_length=40, max_length=256)]
    signing_key_id: Identifier
    min_updater_version: Version
    engine_protocol: Positive
    data_schema_min: Positive
    data_schema_max: Positive
    published_at: AwareDatetime
    expires_at: AwareDatetime

    @model_validator(mode='after')
    def compatibility(self):
        if self.data_schema_min > self.data_schema_max or self.expires_at <= self.published_at:
            raise ValueError('发布兼容范围或有效期无效。')
        return self


class ConsentChange(Contract):
    purpose: Literal['usage', 'diagnostics']
    consent_version: Positive
    enabled: StrictBool
    expected_revision: Annotated[StrictInt, Field(ge=0)]


class UsageEvent(Contract):
    event_id: Annotated[StrictStr, Field(pattern=r'^[0-9a-f]{32}$')]
    operation_id: Annotated[StrictStr, Field(pattern=r'^[0-9a-f]{32}$')]
    schema_version: Literal['1']
    purpose: Literal['usage']
    consent_version: Positive
    feature_id: Feature
    app_version: Version
    rule_version: Version
    outcome: Literal['completed', 'failed', 'cancelled', 'candidate_adopted', 'adoption_reverted', 'prose_accepted']
    duration_bucket: Literal['under_5s', '5_to_30s', '30_to_120s', 'over_120s']
    occurred_at: AwareDatetime


class DiagnosticEvent(Contract):
    event_id: Annotated[StrictStr, Field(pattern=r'^[0-9a-f]{32}$')]
    schema_version: Literal['1']
    purpose: Literal['diagnostics']
    consent_version: Positive
    feature_id: Feature
    app_version: Version
    error_code: Literal['network_unavailable', 'provider_rejected', 'storage_failed', 'generation_interrupted']
    os_family: Literal['windows_10', 'windows_11', 'windows_other']
    occurred_at: AwareDatetime


CONTRACTS = {model.__name__: model for model in (
    Announcement, CommunityEntry, ReleaseDescriptor, ConsentChange, UsageEvent, DiagnosticEvent)}
