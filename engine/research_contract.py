"""Bounded source observations, not source facts copied into an author's story."""
from typing import Annotated, Literal
from pydantic import Field, model_validator, model_serializer
from engine.memory_contract import Contract, Id, Text
from engine.skill_registry import digest

TOPICS = {'technique': '叙事写法', 'dialogue': '对话设计', 'prose': '语句推进',
          'character': '人物与情绪', 'plot': '剧情设计', 'world': '世界设定',
          'map': '地图设计', 'dungeon': '副本设计'}

Hash=Annotated[str,Field(pattern=r'^[a-f0-9]{64}$')]
Key=Annotated[str,Field(pattern=r'^[a-z][a-z0-9_-]{0,63}$')]


class ResearchExcerpt(Contract):
    chapter_id: Text
    chapter_hash: Hash
    start: Annotated[int,Field(ge=0)]
    text: Annotated[str,Field(min_length=1,max_length=20000)]


class ResearchInput(Contract):
    snapshot_id: Hash
    question: Text
    excerpts: Annotated[list[ResearchExcerpt],Field(min_length=1,max_length=8)]
    coverage: Literal['selected_excerpts_only'] = 'selected_excerpts_only'
    outline_context: Annotated[str, Field(max_length=24000)] | None = None

    @model_serializer(mode='wrap')
    def compatible(self, handler):
        result=handler(self)
        if self.outline_context is None:result.pop('outline_context',None)
        return result

    @model_validator(mode='after')
    def bounded(self):
        if sum(len(e.text) for e in self.excerpts)>40000:raise ValueError('一次案例分析最多四万字符。')
        if len({e.chapter_id for e in self.excerpts})!=len(self.excerpts):raise ValueError('一次分析每章仅选一个范围。')
        return self


class ResearchEvidence(Contract):
    chapter_id: Text
    chapter_hash: Hash
    start: Annotated[int,Field(ge=0)]
    end: Annotated[int,Field(ge=1)]
    exact_quote: Annotated[str,Field(min_length=1,max_length=240)]


class ResearchCase(Contract):
    id: Key
    observation: Text
    interpretation: Text
    mechanism: Text
    applicable_context: Annotated[list[Text],Field(min_length=1,max_length=8)]
    genre_scope: Annotated[list[Text],Field(min_length=1,max_length=8)]
    counterexample: Text
    unknowns: Annotated[list[Text],Field(max_length=12)]
    evidence: Annotated[list[ResearchEvidence],Field(min_length=1,max_length=8)]


class ResearchOutput(Contract):
    snapshot_id: Hash
    coverage: Literal['selected_excerpts_only']
    cases: Annotated[list[ResearchCase],Field(max_length=8)]


class ResearchChoice(Contract):
    release_id: Id
    case_ids: Annotated[list[Key],Field(min_length=1,max_length=3)]
    selection_reason: Text
    detail_level: Literal['full', 'mechanism'] = 'full'

    @model_serializer(mode='wrap')
    def compatible(self, handler):
        result = handler(self)
        if self.detail_level == 'full': result.pop('detail_level', None)
        return result

    @model_validator(mode='after')
    def distinct(self):
        if len(self.case_ids)!=len(set(self.case_ids)):raise ValueError('引用案例不能重复。')
        return self


class ResearchLocator(Contract):
    chapter_id: Text
    chapter_hash: Hash
    start: Annotated[int, Field(ge=0)]
    end: Annotated[int, Field(ge=1)]


class MechanismCase(Contract):
    id: Key
    mechanism: Text
    applicable_context: Annotated[list[Text], Field(min_length=1, max_length=8)]
    genre_scope: Annotated[list[Text], Field(min_length=1, max_length=8)]
    counterexample: Text
    unknowns: Annotated[list[Text], Field(max_length=12)]
    evidence_refs: Annotated[list[ResearchLocator], Field(min_length=1, max_length=8)]


class ResearchContext(Contract):
    knowledge_release_id: Id
    content_hash: Hash
    source_snapshot_id: Hash
    kind: Literal['external_observations_not_story_facts']
    cases: Annotated[list[ResearchCase | MechanismCase],Field(min_length=1,max_length=3)]
    selection_reason: Text
    representation: Literal['mechanism_v1'] | None = None

    @model_serializer(mode='wrap')
    def compatible(self, handler):
        result = handler(self)
        if self.representation is None: result.pop('representation', None)
        return result

    @model_validator(mode='after')
    def representation_matches(self):
        expected = MechanismCase if self.representation else ResearchCase
        if not all(isinstance(case, expected) for case in self.cases):
            raise ValueError('知识材料格式与表示方式不一致。')
        return self


def validate_cases(value,basis):
    basis=ResearchInput.model_validate(basis)
    if value.snapshot_id!=basis.snapshot_id:raise ValueError('研究结果来自其他快照。')
    if len({c.id for c in value.cases})!=len(value.cases):raise ValueError('案例标识重复。')
    excerpts={e.chapter_id:e for e in basis.excerpts}
    for case in value.cases:
        seen=set()
        for evidence in case.evidence:
            source=excerpts.get(evidence.chapter_id)
            key=(evidence.chapter_id,evidence.start,evidence.end)
            if key in seen:raise ValueError('重复证据。')
            seen.add(key)
            if (source is None or source.chapter_hash!=evidence.chapter_hash or evidence.start<source.start or
                evidence.end<=evidence.start or evidence.end>source.start+len(source.text) or
                source.text[evidence.start-source.start:evidence.end-source.start]!=evidence.exact_quote):
                raise ValueError('案例引文越出所选范围或与原文不一致。')


def engineering_input():
    return {'snapshot_id':'1'*64,'question':'观察场景中的选择与后果',
        'excerpts':[{'chapter_id':'chapter','chapter_hash':digest('他把信收回口袋。'),'start':0,'text':'他把信收回口袋。'}],
        'coverage':'selected_excerpts_only','author_constraints':[]}
