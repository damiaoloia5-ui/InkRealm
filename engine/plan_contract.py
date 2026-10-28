"""Proposed future narrative, never assertions about the accepted manuscript."""
from typing import Annotated
from pydantic import Field, model_validator
from engine.memory_contract import Contract, Text

NodeId=Annotated[str,Field(pattern=r'^[a-z][a-z0-9_-]{0,63}$')]
Title=Annotated[str,Field(min_length=1,max_length=200)]


class Direction(Contract):
    id: NodeId
    title: Title
    premise: Text
    reader_promise: Text
    central_conflict: Text
    emotional_cost: Text


class StoryArc(Contract):
    id: NodeId
    title: Title
    narrative: Text
    turning_points: Annotated[list[Text],Field(min_length=1,max_length=16)]


class ChapterOutline(Contract):
    id: NodeId
    position: Annotated[int,Field(ge=1,le=100000)]
    arc_id: NodeId
    title: Title
    narrative: Text
    scene_beats: Annotated[list[Text],Field(min_length=1,max_length=32)]
    depends_on: Annotated[list[NodeId],Field(max_length=32)]


class PlanContent(Contract):
    title: Title
    audience: Text
    directions: Annotated[list[Direction],Field(min_length=1,max_length=5)]
    chosen_direction_id: NodeId | None
    arcs: Annotated[list[StoryArc],Field(max_length=32)]
    chapters: Annotated[list[ChapterOutline],Field(max_length=100)]
    protected_constraints: Annotated[list[Text],Field(max_length=64)]
    unresolved: Annotated[list[Text],Field(max_length=64)]

    @model_validator(mode='after')
    def references(self):
        directions={item.id for item in self.directions}
        arcs={item.id for item in self.arcs}
        chapters={item.id:item for item in self.chapters}
        if (len(directions)!=len(self.directions) or len(arcs)!=len(self.arcs) or len(chapters)!=len(self.chapters) or
                len(directions|arcs|set(chapters))!=len(directions)+len(arcs)+len(chapters)):
            raise ValueError('规划节点 ID 必须全局唯一。')
        if self.chosen_direction_id is not None and self.chosen_direction_id not in directions:
            raise ValueError('选定方向不在候选清单。')
        positions=[item.position for item in self.chapters]
        if positions!=sorted(set(positions)):
            raise ValueError('近期章节须按不重复的位置排序。')
        for chapter in self.chapters:
            if chapter.arc_id not in arcs or len(set(chapter.depends_on))!=len(chapter.depends_on):
                raise ValueError('章纲对应总纲不存在或依赖重复。')
            for reference in chapter.depends_on:
                if reference not in chapters or chapters[reference].position>=chapter.position:
                    raise ValueError('章纲依赖必须指向本规划中更早的章纲节点。')
        return self


class PlanOutput(Contract):
    plan_candidate: PlanContent


class PlanningInput(Contract):
    seed: Text
    audience: Text
    current_plan: PlanContent | None = None


def narrative_view(content):
    """The readable outline is derived from the same nodes, not a second editable copy."""
    data=PlanContent.model_validate(content)
    blocks=[data.title, '读者：'+data.audience]
    for direction in data.directions:
        marker='（待作者选用）' if direction.id!=data.chosen_direction_id else '（规划中的方向）'
        blocks.append(direction.title+marker+'\n'+direction.premise+'\n读者承诺：'+direction.reader_promise+
            '\n核心冲突：'+direction.central_conflict+'\n情绪代价：'+direction.emotional_cost)
    for arc in data.arcs:
        blocks.append(arc.title+'\n'+arc.narrative+'\n'+'\n'.join(arc.turning_points))
        for chapter in data.chapters:
            if chapter.arc_id==arc.id:
                blocks.append(f'第 {chapter.position} 章 {chapter.title}\n{chapter.narrative}\n'+'\n'.join(chapter.scene_beats))
    if data.protected_constraints: blocks.append('锁定约束\n'+'\n'.join(data.protected_constraints))
    if data.unresolved: blocks.append('待决定\n'+'\n'.join(data.unresolved))
    return '\n\n'.join(blocks)
