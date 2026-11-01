"""Faithful source outlines, with independent narrative order and interpretation."""
from typing import Annotated, Literal
from pydantic import Field, model_validator
from engine.memory_contract import Contract, Text
from engine.research_contract import Hash, Key, ResearchExcerpt, ResearchEvidence
from engine.skill_registry import digest

Short = Annotated[str, Field(max_length=1000)]


class SourceSpan(Contract):
    chapter_id: Text
    chapter_hash: Hash
    start: Annotated[int, Field(ge=0)]
    end: Annotated[int, Field(ge=1)]


class OutlineNode(Contract):
    id: Key
    kind: Literal['scene', 'chapter', 'unit', 'outline', 'character', 'relation', 'clue']
    title: Annotated[str, Field(min_length=1, max_length=200)]
    summary: Annotated[str, Field(min_length=1, max_length=1200)]
    certainty: Literal['observed', 'inferred', 'unknown']
    state: Literal['open', 'closed', 'candidate', 'echo', 'confirmed_payoff', 'unknown'] = 'unknown'
    participants: Annotated[list[Short], Field(max_length=12)] = Field(default_factory=list)
    viewpoint: Short = ''
    story_time: Short = ''
    place: Short = ''
    goal: Short = ''
    obstacle: Short = ''
    action_sequence: Annotated[list[Short], Field(max_length=12)] = Field(default_factory=list)
    dialogue_intent: Short = ''
    psychological_change: Short = ''
    information_gap: Short = ''
    cost: Short = ''
    result: Short = ''
    mainline_role: Short = ''
    carry_in: Short = ''
    carry_out: Short = ''
    # Use stable textual disambiguators; aliases are observations, not automatic merges.
    identity_key: Short = ''
    aliases: Annotated[list[Short], Field(max_length=12)] = Field(default_factory=list)
    known_information: Short = ''
    capability_boundary: Short = ''
    evidence: Annotated[list[ResearchEvidence], Field(min_length=1, max_length=8)]
    unknowns: Annotated[list[Short], Field(max_length=8)] = Field(default_factory=list)


class OutlineInput(Contract):
    snapshot_id: Hash
    unit_id: Key
    stage: Literal['extract', 'aggregate', 'continuity']
    scope: Annotated[list[SourceSpan], Field(min_length=1, max_length=10000)]
    excerpts: Annotated[list[ResearchExcerpt], Field(min_length=1, max_length=128)]
    prior_results: Annotated[list[dict], Field(max_length=2)] = Field(default_factory=list)
    context_note: Short = '仅分析明确给出的原文和下层结果；缺失内容保持未知。'

    @model_validator(mode='after')
    def bounded(self):
        if sum(len(e.text) for e in self.excerpts) > 40000: raise ValueError('本次拆解原文超过四万字符。')
        if any(s.start >= s.end for s in self.scope): raise ValueError('拆解范围为空或倒序。')
        return self


class OutlineOutput(Contract):
    snapshot_id: Hash
    unit_id: Key
    coverage: Literal['provided_ranges_only']
    nodes: Annotated[list[OutlineNode], Field(max_length=16)]
    missing_information: Annotated[list[Short], Field(max_length=16)]


def validate_outline(value, basis):
    value = OutlineOutput.model_validate(value); basis = OutlineInput.model_validate(basis)
    if (value.snapshot_id, value.unit_id) != (basis.snapshot_id, basis.unit_id): raise ValueError('拆解结果绑定了其他快照或处理单元。')
    if len({n.id for n in value.nodes}) != len(value.nodes): raise ValueError('拆解项标识重复。')
    if not value.nodes and not value.missing_information: raise ValueError('空结果须说明缺失信息。')
    if len(value.model_dump_json().encode('utf-8')) > 24000: raise ValueError('单次拆解输出超过检查点上限，请减少重复说明。')
    for node in value.nodes:
        if not node.title.strip() or not node.summary.strip(): raise ValueError('拆解项标题或内容为空白。')
        if node.kind in ('character', 'relation') and not node.identity_key.strip(): raise ValueError('人物与关系须提供可区分同名对象的身份说明。')
        if node.certainty == 'unknown' and not node.unknowns: raise ValueError('未知结论须说明缺口。')
        if node.kind == 'clue' and node.state == 'confirmed_payoff' and len(node.evidence) < 2:
            raise ValueError('确认回收须同时引用首次线索与呼应依据。')
        for anchor in node.evidence:
            if not any(e.chapter_id == anchor.chapter_id and e.chapter_hash == anchor.chapter_hash
                and e.start <= anchor.start < anchor.end <= e.start + len(e.text)
                and e.text[anchor.start - e.start:anchor.end - e.start] == anchor.exact_quote for e in basis.excerpts):
                raise ValueError('拆解锚点超出本次提供的原文，或引文不一致。')
    return value


def engineering_input():
    text = '她把信还给母亲，却留下了信封。'
    return {'snapshot_id': '1' * 64, 'unit_id': 'leaf-a', 'stage': 'extract',
        'scope': [{'chapter_id': 'chapter-a', 'chapter_hash': digest(text), 'start': 0, 'end': len(text)}],
        'excerpts': [{'chapter_id': 'chapter-a', 'chapter_hash': digest(text), 'start': 0, 'text': text}],
        'prior_results': [], 'author_constraints': []}
