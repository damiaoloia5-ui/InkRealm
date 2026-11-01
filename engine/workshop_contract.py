"""Bounded author proposals. None of these objects assert a canon change."""
from typing import Annotated, Literal
from pydantic import Field, model_validator
from engine.memory_contract import Contract, Id, Text, StoryTime
from engine.context_builder import ContextRequest
from engine.research_contract import ResearchChoice, Hash

Key = Annotated[str, Field(pattern=r'^[a-z][a-z0-9_-]{0,63}$')]
Lines = Annotated[list[Text], Field(max_length=32)]


class ExpectedChange(Contract):
    id: Key
    entity_ids: Annotated[list[Id], Field(max_length=16)]
    condition: Text
    possible_result: Text
    downstream: Text


class StoryUnit(Contract):
    id: Key
    title: Annotated[str, Field(min_length=1,max_length=200)]
    kind: Literal['adventure','case','contest','travel','daily','relationship','other']
    entry: Text
    participation: Text
    refusal: Text
    goal: Text
    setting: Text
    rules: Lines
    choices: Lines
    action_sequence: Lines
    information: Text
    relationship: Text
    cost: Text
    success: Text
    failure: Text
    exit: Text
    mainline: Text
    carry_in: Text
    carry_out: Text
    pacing: Text
    assumptions: Lines
    unresolved: Lines
    expected_changes: Annotated[list[ExpectedChange], Field(max_length=32)]
    story_time: StoryTime

    @model_validator(mode='after')
    def unique_changes(self):
        if len({c.id for c in self.expected_changes}) != len(self.expected_changes):
            raise ValueError('预期变化标识不能重复。')
        return self


class PlanUnit(Contract):
    version_id: Id
    unit: StoryUnit
    chapter_ids: Annotated[list[Key], Field(min_length=1,max_length=100)]


class WorkshopTask(Contract):
    mode: Literal['free','continue','goal'] = 'free'
    operation: Literal['directions','expand','variant','review','reconcile','simulate'] = 'directions'
    goal: Text
    audience: Text
    story_position: Annotated[int, Field(ge=1,le=100000)] = 1
    candidate_count: Annotated[int, Field(ge=1,le=5)] = 3
    seed: Annotated[int, Field(ge=0,le=2**32-1)] = 0
    allow_assumptions: bool = False
    parent_id: Id | None = None
    unit_id: Key | None = None
    editable_fields: Annotated[list[str], Field(max_length=32)] = []
    locked_fields: Annotated[list[str], Field(max_length=32)] = []
    semantic_locks: Lines = []
    context_request: ContextRequest | None = None
    research_choice: ResearchChoice | None = None
    writing_rules_id: Id | None = None
    preview_depth: Annotated[int,Field(ge=1,le=3)] = 1

    @model_validator(mode='after')
    def scope(self):
        fields=set(StoryUnit.model_fields)-{'id'}
        if set(self.editable_fields+self.locked_fields)-fields:
            raise ValueError('局部修改或保护字段不属于副本。')
        if len(set(self.editable_fields))!=len(self.editable_fields) or len(set(self.locked_fields))!=len(self.locked_fields):
            raise ValueError('字段清单重复。')
        if set(self.editable_fields)&set(self.locked_fields):raise ValueError('锁定字段不能同时重抽。')
        if self.operation!='directions' and (not self.parent_id or not self.unit_id):
            raise ValueError('展开、重抽和审阅须绑定已有方案。')
        if self.operation=='variant' and not self.editable_fields:raise ValueError('局部重抽须明确修改范围。')
        if self.operation!='directions' and self.candidate_count!=1:raise ValueError('局部任务每次只处理一个方案。')
        return self


class WorkshopInput(Contract):
    task: WorkshopTask
    basis_hash: Hash
    current_unit: StoryUnit | None
    context: dict
    research: dict | None
    local_cues: Lines


class WorkshopOutput(Contract):
    basis_hash: Hash
    candidates: Annotated[list[StoryUnit], Field(max_length=5)]
    differences: Lines
    impacts: Lines
    warnings: Lines
    no_solution: str = Field(max_length=4000)
    possible_steps: Annotated[list[Text],Field(max_length=3)] = []


def validate_workshop(output, inputs):
    value=WorkshopOutput.model_validate(output); source=WorkshopInput.model_validate(inputs)
    task=source.task
    if value.basis_hash!=source.basis_hash:raise ValueError('事件依据哈希不符。')
    if bool(value.candidates)==bool(value.no_solution.strip()):raise ValueError('返回方案或明确无解原因，不能两者同时出现。')
    if len(value.candidates)>task.candidate_count:raise ValueError('候选超过授权数量。')
    if len({c.id for c in value.candidates})!=len(value.candidates):raise ValueError('候选 ID 重复。')
    if task.operation=='simulate':
        if value.candidates and not 1<=len(value.possible_steps)<=task.preview_depth:raise ValueError('预演须在作者指定深度内给出可能步骤。')
    elif value.possible_steps:raise ValueError('只有明确预演任务可以输出后续可能步骤。')
    identities=set()
    for unit in value.candidates:
        if unit.assumptions and not task.allow_assumptions:raise ValueError('当前任务不允许自行补设定。')
        signature=(unit.goal,tuple(unit.action_sequence),unit.information,unit.relationship,unit.success)
        if signature in identities:raise ValueError('候选仅换名称，行动与后果没有区别。')
        identities.add(signature)
        if source.current_unit:
            old=source.current_unit.model_dump(); new=unit.model_dump()
            if old['id']!=new['id']:raise ValueError('局部操作不能更换副本标识。')
            protected=set(task.locked_fields)
            if task.operation=='variant':protected|=set(old)-set(task.editable_fields)
            if task.operation in ('review','reconcile','simulate'):protected=set(old)
            if any(old[k]!=new[k] for k in protected):raise ValueError('修改了锁定字段或局部任务之外的内容。')
    return value


def unit_narrative(unit):
    unit=StoryUnit.model_validate(unit)
    labels={'entry':'入口','participation':'参与理由','refusal':'拒绝或延期','goal':'局部目标','setting':'场域',
        'rules':'规则与办法','choices':'选择','action_sequence':'行动顺序','information':'信息变化','relationship':'关系变化',
        'cost':'代价','success':'成功或部分成功','failure':'失败','exit':'退出与收束','mainline':'主线作用',
        'carry_in':'前接','carry_out':'后续影响','pacing':'篇幅与节奏','assumptions':'新设假定','unresolved':'待解决'}
    blocks=[unit.title,'故事时间：'+unit.story_time.label]
    for key,label in labels.items():
        val=getattr(unit,key)
        if val:blocks.append(label+'：'+('\n'.join(val) if isinstance(val,list) else val))
    blocks.extend('预期变化（未发生）：'+c.condition+' → '+c.possible_result+'；后续：'+c.downstream for c in unit.expected_changes)
    return '\n\n'.join(blocks)


def engineering_input():
    return WorkshopInput(task=WorkshopTask(goal='作者灵感',audience='小说读者'),basis_hash='a'*64,
        current_unit=None,context={},research=None,local_cues=[]).model_dump() | {'author_constraints':[]}
