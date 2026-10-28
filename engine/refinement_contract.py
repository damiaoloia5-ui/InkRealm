"""Storage-only refinement input. Execution is introduced in IR-021b/c."""
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator

Identifier = Annotated[str, Field(pattern=r'^[0-9a-f]{32}$')]
Digest = Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')]
Text = Annotated[str, Field(min_length=1, max_length=4000, pattern=r'\S')]
Revision = Annotated[int, Field(ge=0, le=2**53 - 1)]


class Contract(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class Span(Contract):
    start: Revision
    end: Revision
    exact_quote: Annotated[str, Field(min_length=1)]

    @model_validator(mode='after')
    def ordered(self):
        if self.start >= self.end:
            raise ValueError('跨度必须非空且按起止顺序。')
        return self


class ProtectedSpan(Span):
    reason: Text


class LengthPolicy(Contract):
    min_characters: Revision
    max_characters: Revision

    @model_validator(mode='after')
    def ordered(self):
        if self.min_characters > self.max_characters:
            raise ValueError('长度下限不能大于上限。')
        return self


class Budget(Contract):
    max_input_tokens: Annotated[int, Field(gt=0, le=2**53 - 1)]
    max_output_tokens: Annotated[int, Field(gt=0, le=2**53 - 1)]
    max_rounds: Annotated[int, Field(ge=1, le=5)]


class SkillVersion(Contract):
    id: Annotated[str, Field(min_length=1, max_length=200)]
    version: Annotated[str, Field(min_length=1, max_length=100)]
    sha256: Digest


class RefinementTask(Contract):
    schema_version: Literal['0.1.0']
    job_id: Identifier
    document_id: Identifier
    source_version: Identifier
    source_revision: Revision
    source_hash: Digest
    text_type: Literal['novel', 'essay', 'commentary', 'exposition']
    scope: Annotated[list[Span], Field(min_length=1, max_length=256)]
    mode: Literal['proofread', 'preserve_style', 'structure_plan', 'diagnose', 'suggest_only']
    goals: Annotated[list[Text], Field(min_length=1, max_length=64)]
    protected_spans: Annotated[list[ProtectedSpan], Field(max_length=256)]
    length_policy: LengthPolicy | None
    connection_id: Identifier | None
    skill_versions: Annotated[list[SkillVersion], Field(max_length=32)]
    budget: Budget | None
    external_search: Literal['not_authorized']
    external_detection: Literal['not_authorized']

    @model_validator(mode='after')
    def unique_skills(self):
        if len({skill.id for skill in self.skill_versions}) != len(self.skill_versions):
            raise ValueError('Skill ID 不能重复。')
        return self
