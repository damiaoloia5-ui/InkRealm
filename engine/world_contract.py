"""Author settings and information disclosure; never synthetic prose evidence."""
from typing import Annotated, Literal
from pydantic import Field, model_validator
from engine.memory_contract import Contract, Id, Text, StoryTime, Narrative

Lines=Annotated[list[Text],Field(max_length=32)]


class WorldRule(Contract):
    action: Text
    prerequisite: Text
    limit: Text
    cost: Text
    exception: Text
    scope: Text
    forbidden_action_tags: Annotated[list[Text],Field(max_length=16)] = []


class Disclosure(Contract):
    character_id: Id | None
    audience: Literal['character','reader']
    mode: Literal['known','believed','suspected','misunderstood','unknown']
    visible_text: Text
    acquisition: Text
    story: StoryTime
    narrative: Narrative

    @model_validator(mode='after')
    def viewer(self):
        if (self.audience=='character')!=(self.character_id is not None):raise ValueError('人物信息须指定角色；读者信息不指定角色。')
        return self


class Faction(Contract):
    goals: Lines
    resources: Lines
    limits: Lines
    internal_conflicts: Lines
    public_stance: Text
    interests: Lines
    debts: Lines
    territory: Lines


class WorldCard(Contract):
    entity_id: Id
    entity_type: Literal['character','object','place','organization','event','other']
    name: Annotated[str,Field(min_length=1,max_length=200)]
    category: Literal['person','place','faction','item','ability','institution','culture','history','custom']
    status: Literal['candidate','author_confirmed'] = 'candidate'
    origin: Literal['author','model_proposal','import_candidate'] = 'author'
    source_note: Text
    body: Text
    story: StoryTime
    narrative: Narrative
    rule: WorldRule | None = None
    faction: Faction | None = None
    secret: bool = False
    reveal_plan: str = Field(default='',max_length=4000)
    disclosures: Annotated[list[Disclosure],Field(max_length=64)] = []
    related_entity_ids: Annotated[list[Id],Field(max_length=32)] = []
    conflict_notes: Lines = []


class WorldDocument(Contract):
    cards: Annotated[list[WorldCard],Field(max_length=1000)] = []

    @model_validator(mode='after')
    def ids(self):
        if len({c.entity_id for c in self.cards})!=len(self.cards):raise ValueError('同一实体只能有一张当前资料卡；不可按重名自动合并。')
        return self


class WorldView(Contract):
    policy: Literal['author','character','reader']
    character_id: Id | None = None
    story_axis: Text | None = None
    story_at: Annotated[int,Field(ge=0)] | None = None
    narrative: Narrative

    @model_validator(mode='after')
    def scoped(self):
        if (self.policy=='character')!=(self.character_id is not None):raise ValueError('视角人物设置不匹配。')
        if (self.story_axis is None)!=(self.story_at is None):raise ValueError('故事轴与时间点须同时明确或同时未知。')
        return self
