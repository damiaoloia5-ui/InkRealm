"""Book copy candidates and exact story evidence; never a popularity score."""
import re
import unicodedata
from typing import Annotated, Literal
from pydantic import Field, model_validator
from engine.memory_contract import Contract, Id, Text
from engine.skill_registry import canonical, digest

CopyKind = Literal['title', 'synopsis']
Hash = Annotated[str, Field(pattern=r'^[a-f0-9]{64}$')]


class CopyTask(Contract):
    kind: CopyKind
    story_brief: Annotated[str, Field(max_length=8000)] = ''
    emotion: Annotated[str, Field(min_length=1, max_length=500)]
    style: Literal['auto', 'crisis', 'relationship', 'mystery'] = 'auto'
    narrative_person: Literal['first', 'third'] = 'third'
    max_characters: Annotated[int, Field(ge=10, le=2000)] = 300
    count: Annotated[int, Field(ge=1, le=10)] = 5
    chapter_ids: Annotated[list[Id], Field(max_length=3)] = Field(default_factory=list)
    rules_version_id: Id | None = None

    @model_validator(mode='after')
    def unique(self):
        if len(self.chapter_ids) != len(set(self.chapter_ids)):
            raise ValueError('章节不能重复。')
        if not self.emotion.strip():
            raise ValueError('请说明希望引起的情绪。')
        if self.kind == 'title' and self.max_characters > 100:
            raise ValueError('书名长度上限不能超过一百字符。')
        return self


class CopySource(Contract):
    id: Text
    version: Text
    kind: Literal['author_brief', 'plan_promise', 'accepted_prose']
    text: Annotated[str, Field(min_length=1, max_length=40000)]
    sha256: Hash

    @model_validator(mode='after')
    def exact(self):
        if self.sha256 != digest(self.text):
            raise ValueError('故事材料 hash 不一致。')
        return self


class CopyInput(Contract):
    task: CopyTask
    sources: Annotated[list[CopySource], Field(min_length=1, max_length=5)]
    rules_snapshot: dict | None = None


class CopyEvidence(Contract):
    source_id: Text
    start: Annotated[int, Field(ge=0)]
    end: Annotated[int, Field(ge=1)]
    quote: Annotated[str, Field(min_length=1, max_length=2000)]


class CopyCandidate(Contract):
    id: Annotated[str, Field(pattern=r'^[a-z][a-z0-9_-]{0,63}$')]
    content: Annotated[str, Field(min_length=1, max_length=2000)]
    conflict: Text
    emotion: Text
    rationale: Text
    narrative_person: Literal['first', 'third']
    evidence: Annotated[list[CopyEvidence], Field(min_length=1, max_length=16)]
    questions: Annotated[list[Text], Field(max_length=16)] = Field(default_factory=list)

    @model_validator(mode='after')
    def meaningful(self):
        if any(not value.strip() for value in (self.content, self.conflict, self.emotion, self.rationale)):
            raise ValueError('文案、矛盾、情绪和依据说明不能是空白。')
        return self


class CopyOutput(Contract):
    candidates: Annotated[list[CopyCandidate], Field(max_length=10)]
    missing_information: Annotated[list[Text], Field(max_length=16)]


def title_quantities(text):
    # Exempt only explicit lexical uses, not unrestricted "一+anything" rules.
    masked = unicodedata.normalize('NFKC', text)
    for word in ('一心', '一旦', '一直', '一起', '一切', '一向', '唯一', '统一', '万般', '万万没想到'):
        masked = masked.replace(word, '□' * len(word))
    findings = []
    pattern = r'[零〇一二三四五六七八九十百千万亿两俩壹贰叁肆伍陆柒捌玖拾佰仟萬億廿卅卌]+'
    for match in re.finditer(pattern, masked):
        findings.append({'expression': match.group(), 'reason': '具体数量或数量边界表达，请改用不含数量的书名。'})
    # Inspect original numerals too: NFKC turns Roman numerals into ASCII letters.
    for char in dict.fromkeys(text + masked):
        if char.isnumeric():
            if not re.fullmatch(pattern, char):
                findings.append({'expression': char, 'reason': '数字或数值符号不能用于书名。'})
    return findings


def validate_copy(output, inputs):
    value = CopyOutput.model_validate(output)
    basis = CopyInput.model_validate(inputs)
    if len(value.candidates) > basis.task.count:
        raise ValueError('候选数量超出本次请求。')
    if not value.candidates and not value.missing_information:
        raise ValueError('没有候选时须说明缺少的材料。')
    if len({c.id for c in value.candidates}) != len(value.candidates):
        raise ValueError('文案候选标识重复。')
    sources = {s.id: s for s in basis.sources}
    if len(sources) != len(basis.sources):
        raise ValueError('故事来源标识重复。')
    for item in value.candidates:
        if not item.content.strip() or len(item.content) > basis.task.max_characters:
            raise ValueError('文案为空或超过作者设置长度。')
        if item.narrative_person != basis.task.narrative_person:
            raise ValueError('简介人称声明与本次要求不一致。')
        for evidence in item.evidence:
            source = sources.get(evidence.source_id)
            if not source or not 0 <= evidence.start < evidence.end <= len(source.text) or source.text[evidence.start:evidence.end] != evidence.quote:
                raise ValueError('文案依据不属于本次故事材料或引文位置不准确。')
    return value


def engineering_input(kind='title'):
    text = '女儿想离开家乡，母亲希望她留下，两人仍愿意一起旅行。'
    return {'task': CopyTask(kind=kind, emotion='牵挂', max_characters=40 if kind == 'title' else 300).model_dump(),
            'sources': [{'id': 'brief', 'version': digest(text), 'kind': 'author_brief', 'text': text, 'sha256': digest(text)}],
            'rules_snapshot': None, 'author_constraints': []}
