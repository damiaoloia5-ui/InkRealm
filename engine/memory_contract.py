"""Manual memory ledger contracts. They do not certify source semantics."""
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator

Id = Annotated[str, Field(pattern=r'^[0-9a-f]{32}$')]
Text = Annotated[str, Field(min_length=1, max_length=4000, pattern=r'\S')]
Tick = Annotated[int, Field(ge=0, le=2**53 - 1)]
Ids = Annotated[list[Id], Field(max_length=64)]


class Contract(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class StoryTime(Contract):
    axis: Text | None
    start: Tick | None
    end: Tick | None
    label: Text

    @model_validator(mode='after')
    def ordered(self):
        if (self.axis is None) != (self.start is None):
            raise ValueError('时间轴与起点须同时明确或同时未知。')
        if self.end is not None and (self.start is None or self.end <= self.start):
            raise ValueError('故事有效区间必须为非空半开区间。')
        return self


class Narrative(Contract):
    chapter: Annotated[int, Field(ge=1)]
    scene: Annotated[int, Field(ge=1)]


class Evidence(Contract):
    chapter_id: Id
    version_id: Id
    text_hash: Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')]
    start: Tick
    end: Tick
    exact_quote: Text


class Entity(Contract):
    id: Id
    kind: Literal['entity']
    entity_type: Literal['character', 'object', 'place', 'organization', 'event', 'other']
    name: Text


class Sourced(Contract):
    id: Id
    story: StoryTime
    narrative: Narrative
    evidence: Evidence


class Alias(Sourced):
    kind: Literal['alias']
    entity_id: Id
    name: Text
    speaker_id: Id | None


class Assertion(Sourced):
    kind: Literal['assertion']
    subject_id: Id
    predicate: Text
    value: Text
    object_id: Id | None
    qualifiers: Annotated[list[Text], Field(max_length=32)]
    polarity: Literal['positive', 'negative']
    claim_mode: Literal['objective', 'author_setting', 'reported', 'belief', 'inference', 'plan']
    review_status: Literal['proposed', 'confirmed']

    @model_validator(mode='after')
    def never_promote_inference(self):
        if self.claim_mode in ('inference', 'plan') and self.review_status != 'proposed':
            raise ValueError('模型推断和未来规划必须保持 proposed。')
        return self


class EventDelta(Sourced):
    kind: Literal['event']
    description: Text
    affected_entities: Ids
    preconditions: Ids
    additions: Ids
    closures: Ids
    after_events: Ids


class Knowledge(Sourced):
    kind: Literal['knowledge']
    character_id: Id
    assertion_id: Id
    mode: Literal['known', 'believed', 'suspected', 'heard']
    acquired_event: Id
    transmission_source: Id | None


Record = Annotated[Entity | Alias | Assertion | EventDelta | Knowledge, Field(discriminator='kind')]


class MemoryDelta(Contract):
    schema_version: Literal['0.1.0']
    request_id: Id
    base_revision: Tick
    expected_memory_revision: Tick
    records: Annotated[list[Record], Field(min_length=1, max_length=256)]

    @model_validator(mode='after')
    def unique_ids(self):
        if len({record.id for record in self.records}) != len(self.records):
            raise ValueError('差量内 ID 不可重复。')
        return self


class MemoryQuery(Contract):
    memory_revision: Tick
    base_revision: Tick
    story_axis: Text
    story_at: Tick
    narrative: Narrative
    policy: Literal['author_audit', 'character']
    character_id: Id | None
    entity_ids: Ids

    @model_validator(mode='after')
    def viewpoint(self):
        if (self.policy == 'character') != (self.character_id is not None):
            raise ValueError('character 策略须指定人物，author_audit 不指定人物。')
        if self.policy == 'character' and self.entity_ids:
            raise ValueError('人物查询只使用 character_id，不接收作者事实筛选。')
        if self.policy == 'author_audit' and not self.entity_ids:
            raise ValueError('作者查询须明确指定实体范围。')
        if len(set(self.entity_ids)) != len(self.entity_ids):
            raise ValueError('实体范围不能重复。')
        return self
