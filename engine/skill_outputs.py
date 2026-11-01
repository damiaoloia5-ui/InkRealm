"""Untrusted model outputs become checked proposals, never accepted manuscripts."""
from dataclasses import dataclass
import json
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from engine.skill_registry import SkillError, canonical, digest, unique_keys
from engine.refinement_router import meaning_signals
from engine.memory_extraction import MemoryOutput
from engine.plan_contract import PlanOutput, PlanningInput
from engine.scene_draft import DraftOutput, SceneDraftInput
from engine.research_contract import ResearchOutput, validate_cases
from engine.workshop_contract import WorkshopOutput, validate_workshop


class OutputError(SkillError):
    pass


Text = Annotated[str, Field(min_length=1, max_length=12000, pattern=r'\S')]
Key = Annotated[str, Field(min_length=1, max_length=128, pattern=r'^[A-Za-z0-9_.:-]+$')]
Hash = Annotated[str, Field(pattern=r'^[a-f0-9]{64}$')]
Texts = Annotated[list[Text], Field(max_length=64)]


class Contract(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class Span(Contract):
    start: Annotated[int, Field(ge=0, le=2**53-1)]
    end: Annotated[int, Field(ge=1, le=2**53-1)]

    @model_validator(mode='after')
    def ordered(self):
        if self.start >= self.end:
            raise ValueError('跨度须非空且按起止顺序。')
        return self


class Evidence(Contract):
    source_id: Key
    source_hash: Hash
    codepoint_span: Span
    exact_quote: Text


class Issue(Contract):
    code: Key
    document_hash: Hash
    codepoint_span: Span
    exact_quote: Text
    context_evidence: Annotated[list[Evidence], Field(min_length=1, max_length=32)]
    problem: Text
    reader_effect: Text
    suggested_scope: Span
    preserve: Texts
    confidence: Literal['low', 'medium', 'high']


class ReviewOutput(Contract):
    issues: Annotated[list[Issue], Field(max_length=128)]


class VoiceConstraint(Contract):
    character_id: Key
    evidence_refs: Annotated[list[Evidence], Field(min_length=1, max_length=32)]
    attention: Texts
    expression_choices: Texts
    avoid_here: Texts
    exceptions: Texts
    uncertainty: Text


class VoiceOutput(Contract):
    voice_constraints: Annotated[list[VoiceConstraint], Field(max_length=64)]


class Patch(Contract):
    codepoint_span: Span
    exact_quote: Text
    replacement: Annotated[str, Field(max_length=50000)]
    accepted_issue_codes: Annotated[list[Key], Field(min_length=1, max_length=32)]


class RevisionCandidate(Contract):
    base_hash: Hash
    patches: Annotated[list[Patch], Field(max_length=128)]
    change_reasons: Texts
    protected_effects: Texts
    fact_effects: Texts
    voice_effects: Texts
    unresolved_issues: Texts


class RevisionOutput(Contract):
    revision_candidate: RevisionCandidate


class EvidenceReview(Contract):
    status: Literal['indeterminate', 'reviewed']
    linked_document_version: Key | None
    scope: Text
    field_interpretation: Texts
    goal_assessment: Literal['indeterminate', 'needs_adapter_assessment']
    missing_evidence: Texts
    limitations: Annotated[list[Text], Field(min_length=1, max_length=64)]


class EvidenceOutput(Contract):
    evidence_review: EvidenceReview


class MeaningRisk(Contract):
    category: Literal['negation','condition','quantity','attribution','quotation','tone','causality','other']
    before: Evidence | None
    after: Evidence | None
    explanation: Text
    severity: Literal['low','medium','high']

    @model_validator(mode='after')
    def has_evidence(self):
        if self.before is None and self.after is None:
            raise ValueError('风险须至少有一侧证据。')
        return self


class MeaningReview(Contract):
    before_hash: Hash
    after_hash: Hash
    risks: Annotated[list[MeaningRisk],Field(max_length=128)]
    overall: Literal['not_verified','needs_review']
    limitations: Annotated[list[Text],Field(min_length=1,max_length=64)]


class MeaningOutput(Contract):
    meaning_review: MeaningReview


from engine.copy_contract import CopyOutput, validate_copy, title_quantities
from engine.outline_contract import OutlineOutput, validate_outline


OUTPUT_CONTRACTS = {'story-workshop':WorkshopOutput, 'title-generate':CopyOutput, 'synopsis-generate':CopyOutput,
                    'source-outline-extract':OutlineOutput, 'source-continuity-track':OutlineOutput,
                    'character-voice':VoiceOutput, 'narrative-review':ReviewOutput,
                    'local-revision':RevisionOutput, 'detection-evidence-review':EvidenceOutput,
                    'article-review':ReviewOutput,'article-local-revision':RevisionOutput,
                    'meaning-preservation-review':MeaningOutput,'canon-propose':MemoryOutput,'story-planning':PlanOutput,
                    'scene-draft':DraftOutput,'corpus-research':ResearchOutput}


@dataclass(frozen=True)
class SourceText:
    source_id: str
    version_id: str
    text: str

    def __post_init__(self):
        if (not isinstance(self.source_id, str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', self.source_id) or
                not isinstance(self.version_id, str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', self.version_id) or
                not isinstance(self.text, str)):
            raise OutputError('源版本标识或文本无效。')
        try:
            if len(self.text.encode('utf-8')) > 2_000_000:
                raise OutputError('源文本超过当前校验上限。')
        except UnicodeError:
            raise OutputError('源文本不是有效 Unicode。') from None

    @property
    def sha256(self):
        return digest(self.text)


@dataclass(frozen=True)
class CheckedProposal:
    encoded: str

    @property
    def record(self):
        return json.loads(self.encoded)


def check_span(text, span, quote=None):
    if span.end > len(text) or (quote is not None and text[span.start:span.end] != quote):
        raise OutputError('原文跨度越界或引文不匹配；请重新对齐，不猜测位置。')


def check_evidence(evidence, sources):
    source = sources.get(evidence.source_id)
    if not source or source.sha256 != evidence.source_hash:
        raise OutputError('证据来源或版本 hash 不匹配。')
    check_span(source.text, evidence.codepoint_span, evidence.exact_quote)


def check_issue(issue, source, sources):
    if issue.document_hash != source.sha256:
        raise OutputError('审稿问题对应的正文已变化。')
    check_span(source.text, issue.codepoint_span, issue.exact_quote)
    check_span(source.text, issue.suggested_scope)
    if not (issue.suggested_scope.start <= issue.codepoint_span.start < issue.codepoint_span.end <= issue.suggested_scope.end):
        raise OutputError('建议修订范围未覆盖所述问题。')
    for evidence in issue.context_evidence:
        check_evidence(evidence, sources)


def validate_output(skill_id, raw, *, source=None, evidence_sources=(), accepted_issues=(),
                    protected_spans=(), known_characters=(), report_reference=None, comparison_source=None, memory_scope=None,
                    planning_input=None, drafting_input=None, voice_owners=None, research_input=None, copy_input=None, outline_input=None, workshop_input=None):
    if skill_id not in OUTPUT_CONTRACTS:
        raise OutputError('没有此 Skill 版本的输出契约。')
    if not isinstance(raw, str):
        raise OutputError('模型输出不是有界 JSON 文本。')
    try:
        if len(raw.encode('utf-8')) > 1_000_000:
            raise OutputError('模型输出不是有界 JSON 文本。')
        value = OUTPUT_CONTRACTS[skill_id].model_validate(json.loads(raw, object_pairs_hook=unique_keys))
        sources = {}
        for item in (*evidence_sources, *((source,) if source else ()), *((comparison_source,) if comparison_source else ())):
            if not isinstance(item, SourceText) or not isinstance(item.text, str):
                raise OutputError('证据输入无效。')
            if item.source_id in sources and sources[item.source_id] != item:
                raise OutputError('同一证据标识对应多个版本。')
            sources[item.source_id] = item
        preview, signals, memory_analysis = None, None, None
        if isinstance(value, (ReviewOutput, RevisionOutput, MeaningOutput)) and source is None:
            raise OutputError('审稿或修改必须绑定完整的源版本。')
        if isinstance(value, ReviewOutput):
            if len({issue.code for issue in value.issues}) != len(value.issues):
                raise OutputError('问题标识重复。')
            for issue in value.issues:
                check_issue(issue, source, sources)
        elif isinstance(value, VoiceOutput):
            if len({item.character_id for item in value.voice_constraints}) != len(value.voice_constraints):
                raise OutputError('同一人物有重复的声音方案。')
            for item in value.voice_constraints:
                if item.character_id not in known_characters:
                    raise OutputError('声音方案引用了未指定的人物。')
                for evidence in item.evidence_refs:
                    check_evidence(evidence, sources)
                    if voice_owners is not None and voice_owners.get(evidence.source_id)!=item.character_id:
                        raise OutputError('声音约束不能引用其他人物的认知来源。')
        elif isinstance(value, RevisionOutput):
            candidate = value.revision_candidate
            if candidate.base_hash != source.sha256:
                raise OutputError('修订基准正文已变化。')
            approved = {}
            for item in accepted_issues:
                issue = Issue.model_validate(item)
                check_issue(issue, source, sources)
                if issue.code in approved:
                    raise OutputError('已选问题标识重复。')
                approved[issue.code] = issue
            protected = [Evidence.model_validate(item) for item in protected_spans]
            for item in protected:
                if item.source_id != source.source_id or item.source_hash != source.sha256:
                    raise OutputError('保护区必须来自同一原文版本。')
                check_evidence(item, sources)
            patches = sorted(candidate.patches, key=lambda item:item.codepoint_span.start)
            previous = 0
            for patch in patches:
                span = patch.codepoint_span
                check_span(source.text, span, patch.exact_quote)
                if span.start < previous:
                    raise OutputError('修订补丁互相重叠。')
                previous = span.end
                if len(set(patch.accepted_issue_codes)) != len(patch.accepted_issue_codes):
                    raise OutputError('补丁的已选问题标识重复。')
                for code in patch.accepted_issue_codes:
                    issue = approved.get(code)
                    if not issue or not (issue.suggested_scope.start <= span.start < span.end <= issue.suggested_scope.end):
                        raise OutputError('补丁超出作者选定问题的范围。')
                if any(span.start < item.codepoint_span.end and item.codepoint_span.start < span.end for item in protected):
                    raise OutputError('修订补丁触碰保护范围。')
            preview = source.text
            for patch in reversed(patches):
                preview = preview[:patch.codepoint_span.start] + patch.replacement + preview[patch.codepoint_span.end:]
        elif isinstance(value, MeaningOutput):
            review=value.meaning_review
            if comparison_source is None or source.source_id==comparison_source.source_id:
                raise OutputError('原意复核需要两个明确区分的源版本。')
            if review.before_hash != source.sha256 or review.after_hash != comparison_source.sha256:
                raise OutputError('原意复核的前后文本 hash 不匹配。')
            for risk in review.risks:
                for evidence, expected in ((risk.before,source),(risk.after,comparison_source)):
                    if evidence is not None:
                        if evidence.source_id != expected.source_id:
                            raise OutputError('原意风险的前后证据对应错误版本。')
                        check_evidence(evidence,sources)
            signals=meaning_signals(source.text,comparison_source.text)
        elif isinstance(value,MemoryOutput):
            if memory_scope is None:
                raise OutputError('记忆提取需要应用固定的章节/选区上下文。')
            memory_analysis=memory_scope.validate(value.memory_candidate)
        elif isinstance(value,DraftOutput):
            if drafting_input is None: raise OutputError('正文初稿需要固定的章纲与上下文输入。')
            basis=SceneDraftInput.model_validate(drafting_input)
            candidate=value.draft_candidate
            if (candidate.plan_version_id,candidate.chapter_node_id,candidate.context_hash)!=(basis.plan_version_id,basis.chapter.id,basis.context_hash):
                raise OutputError('正文初稿引用了错误的规划或上下文。')
            preview=candidate.content
        elif isinstance(value,PlanOutput):
            if planning_input is None: raise OutputError('规划需要固定的作者输入。')
            basis=PlanningInput.model_validate(planning_input)
            candidate=value.plan_candidate
            if candidate.story_units != (basis.current_plan.story_units if basis.current_plan else None):
                raise OutputError('基础规划生成不能静默删除或改写已关联副本，请在工坊审查后更新。')
            if candidate.audience!=basis.audience: raise OutputError('规划不能擅自更换目标读者。')
            if basis.research:
                expected={(basis.research.knowledge_release_id,c.id) for c in basis.research.cases}
                notes=candidate.adaptation_notes or []
                if len(notes)!=len(expected) or {(n.release_id,n.case_id) for n in notes}!=expected:
                    raise OutputError('借鉴规划须逐项说明选定案例的机制、原创变化和局限。')
            elif candidate.adaptation_notes != (basis.current_plan.adaptation_notes if basis.current_plan else None):
                raise OutputError('没有选定研究依据时不能新增或更换借鉴来源。')
            chosen=basis.current_plan.chosen_direction_id if basis.current_plan else None
            if candidate.chosen_direction_id!=chosen: raise OutputError('模型不能替作者选定或更换方向。')
            if chosen is None and (candidate.arcs or candidate.chapters):
                raise OutputError('先由作者选择方向，再展开总纲与近期章纲。')
            if basis.current_plan:
                if not set(basis.current_plan.protected_constraints).issubset(candidate.protected_constraints):
                    raise OutputError('规划遗漏作者锁定的约束。')
                if chosen is not None:
                    old=next(item for item in basis.current_plan.directions if item.id==chosen)
                    new=next(item for item in candidate.directions if item.id==chosen)
                    if old!=new: raise OutputError('规划不能静默改写作者选定的故事承诺。')
        elif isinstance(value,WorkshopOutput):
            if workshop_input is None:raise OutputError('工坊输出须绑定固定任务与依据。')
            validate_workshop(value.model_dump(),workshop_input)
        elif isinstance(value,OutlineOutput):
            if outline_input is None: raise OutputError('原作拆解需要固定范围和下层结果。')
            validate_outline(value, outline_input)
            if skill_id == 'source-continuity-track' and any(n.kind not in ('character','relation','clue') for n in value.nodes):
                raise OutputError('连续性档案只能输出人物、关系或线索。')
        elif isinstance(value,CopyOutput):
            if copy_input is None:raise OutputError('书名简介需要固定故事依据。')
            validate_copy(value.model_dump(),copy_input)
            signals={c.id:title_quantities(c.content) for c in value.candidates} if copy_input['task']['kind']=='title' else {}
        elif isinstance(value,ResearchOutput):
            if research_input is None:raise OutputError('研究案例需要固定来源选段。')
            validate_cases(value,research_input)
        else:
            review = value.evidence_review
            if review.linked_document_version is not None and (source is None or review.linked_document_version != source.version_id):
                raise OutputError('报告解释绑定了错误正文版本。')
            if review.status == 'reviewed':
                if not isinstance(report_reference, dict) or set(report_reference) != {'source_id','sha256'}:
                    raise OutputError('没有已提供的报告原文引用，只能保留 indeterminate。')
                report = sources.get(report_reference['source_id'])
                if not report or report.sha256 != report_reference['sha256']:
                    raise OutputError('报告原文引用不可核对。')
        record = {'contract_version':'0.1.0', 'skill_id':skill_id, 'raw_output_hash':digest(raw),
                  'contract_hash':digest(canonical(OUTPUT_CONTRACTS[skill_id].model_json_schema())),
                  'source_version':source.version_id if source else None, 'source_hash':source.sha256 if source else None,
                  'comparison_version':comparison_source.version_id if comparison_source else None,
                  'comparison_hash':comparison_source.sha256 if comparison_source else None, 'deterministic_signals':signals,
                  'memory_analysis':memory_analysis,
                  'output':value.model_dump(), 'preview':preview, 'acceptance_allowed':False,
                  'validation':'structure_and_anchors_only', 'semantic_status':'not_verified'}
        return CheckedProposal(canonical(record))
    except (ValidationError, KeyError, TypeError, ValueError, RecursionError) as exc:
        if isinstance(exc, OutputError):
            raise
        raise OutputError('模型输出契约无效；未修复或自动应用原始内容。') from None
