"""Proposed future narrative, never assertions about the accepted manuscript."""
from typing import Annotated
from pydantic import Field, model_validator, model_serializer
from engine.memory_contract import Contract, Text, Id
from engine.research_contract import ResearchContext
from engine.workshop_contract import PlanUnit, unit_narrative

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


class VolumeOutline(Contract):
    id: NodeId
    title: Title
    narrative: Text
    first_position: Annotated[int,Field(ge=1,le=100000)]
    last_position: Annotated[int,Field(ge=1,le=100000)]
    arc_ids: Annotated[list[NodeId],Field(max_length=256)]


class SubplotTrigger(Contract):
    chapter_id: NodeId
    condition: Text
    consequence: Text
    setup_chapter_ids: Annotated[list[NodeId],Field(max_length=32)]


class SubplotOutline(Contract):
    id: NodeId
    title: Title
    throughline: Text
    triggers: Annotated[list[SubplotTrigger],Field(min_length=1,max_length=256)]


class LongformOutline(Contract):
    volumes: Annotated[list[VolumeOutline],Field(max_length=64)]
    subplots: Annotated[list[SubplotOutline],Field(max_length=128)]


class AdaptationNote(Contract):
    release_id: Id
    case_id: NodeId
    mechanism_used: Text
    original_change: Text
    limitation: Text


class PlanContent(Contract):
    title: Title
    audience: Text
    directions: Annotated[list[Direction],Field(min_length=1,max_length=5)]
    chosen_direction_id: NodeId | None
    arcs: Annotated[list[StoryArc],Field(max_length=256)]
    chapters: Annotated[list[ChapterOutline],Field(max_length=2000)]
    protected_constraints: Annotated[list[Text],Field(max_length=64)]
    unresolved: Annotated[list[Text],Field(max_length=64)]
    longform: LongformOutline | None = None
    adaptation_notes: Annotated[list[AdaptationNote],Field(max_length=3)] | None = None
    story_units: Annotated[list[PlanUnit],Field(max_length=128)] | None = None

    @model_serializer(mode='wrap')
    def compatible_payload(self, handler):
        result=handler(self)
        # Existing immutable versions and frozen workflow hashes must retain their bytes.
        if self.longform is None: result.pop('longform',None)
        if self.adaptation_notes is None: result.pop('adaptation_notes',None)
        if self.story_units is None: result.pop('story_units',None)
        return result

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
        unit_ids=set()
        for binding in self.story_units or []:
            if binding.unit.id in unit_ids or len(set(binding.chapter_ids))!=len(binding.chapter_ids) or set(binding.chapter_ids)-set(chapters):
                raise ValueError('副本标识重复或所映射章纲不存在。')
            unit_ids.add(binding.unit.id)
        if positions!=sorted(set(positions)):
            raise ValueError('近期章节须按不重复的位置排序。')
        for chapter in self.chapters:
            if chapter.arc_id not in arcs or len(set(chapter.depends_on))!=len(chapter.depends_on):
                raise ValueError('章纲对应总纲不存在或依赖重复。')
            for reference in chapter.depends_on:
                if reference not in chapters or chapters[reference].position>=chapter.position:
                    raise ValueError('章纲依赖必须指向本规划中更早的章纲节点。')
        if self.longform:
            extra=[v.id for v in self.longform.volumes]+[s.id for s in self.longform.subplots]
            if len(set(extra))!=len(extra) or set(extra)&(directions|arcs|set(chapters)):
                raise ValueError('卷与支线 ID 必须与全部规划节点唯一。')
            previous_end=0;assigned=set()
            for volume in self.longform.volumes:
                if volume.first_position<=previous_end or volume.last_position<volume.first_position:
                    raise ValueError('卷范围须按不重叠的位置排序，可以保留尚未细化的章位。')
                previous_end=volume.last_position
                if (len(set(volume.arc_ids))!=len(volume.arc_ids) or set(volume.arc_ids)-arcs or assigned&set(volume.arc_ids)):
                    raise ValueError('卷引用的事件弧须存在且不能重复归卷。')
                assigned.update(volume.arc_ids)
                for chapter in self.chapters:
                    inside=volume.first_position<=chapter.position<=volume.last_position
                    if inside!=(chapter.arc_id in volume.arc_ids):
                        raise ValueError('卷内章纲的事件弧归属与章位范围不一致。')
            for subplot in self.longform.subplots:
                targets=set()
                for trigger in subplot.triggers:
                    target=chapters.get(trigger.chapter_id)
                    if target is None or trigger.chapter_id in targets:
                        raise ValueError('同一支线的触发章纲须存在且不重复。')
                    targets.add(trigger.chapter_id)
                    if len(set(trigger.setup_chapter_ids))!=len(trigger.setup_chapter_ids):
                        raise ValueError('支线前置章纲不得重复。')
                    for source in trigger.setup_chapter_ids:
                        if source not in chapters or chapters[source].position>=target.position:
                            raise ValueError('支线触发只能依赖本规划更早的章纲。')
        return self


class PlanOutput(Contract):
    plan_candidate: PlanContent


class PlanningInput(Contract):
    seed: Text
    audience: Text
    current_plan: PlanContent | None = None
    research: ResearchContext | None = None

    @model_serializer(mode='wrap')
    def compatible(self, handler):
        result = handler(self)
        if self.research is None: result.pop('research', None)
        return result


def narrative_view(content):
    """The readable outline is derived from the same nodes, not a second editable copy."""
    data=PlanContent.model_validate(content)
    blocks=[data.title, '读者：'+data.audience]
    for binding in data.story_units or []:
        blocks.append('剧情单元（仅规划）\n'+unit_narrative(binding.unit)+'\n对应章纲：'+', '.join(binding.chapter_ids))
    for note in data.adaptation_notes or []:
        blocks.append('原创借鉴说明\n机制：'+note.mechanism_used+'\n重新设计：'+note.original_change+'\n适用边界：'+note.limitation)
    for direction in data.directions:
        marker='（待作者选用）' if direction.id!=data.chosen_direction_id else '（规划中的方向）'
        blocks.append(direction.title+marker+'\n'+direction.premise+'\n读者承诺：'+direction.reader_promise+
            '\n核心冲突：'+direction.central_conflict+'\n情绪代价：'+direction.emotional_cost)
    for arc in data.arcs:
        blocks.append(arc.title+'\n'+arc.narrative+'\n'+'\n'.join(arc.turning_points))
        for chapter in data.chapters:
            if chapter.arc_id==arc.id:
                blocks.append(f'第 {chapter.position} 章 {chapter.title}\n{chapter.narrative}\n'+'\n'.join(chapter.scene_beats))
    if data.longform:
        for volume in data.longform.volumes:
            blocks.append(f'卷：{volume.title}（第 {volume.first_position}–{volume.last_position} 章，规划）\n{volume.narrative}')
        for subplot in data.longform.subplots:
            blocks.append('支线：'+subplot.title+'\n'+subplot.throughline)
            for trigger in subplot.triggers:
                target=next(c for c in data.chapters if c.id==trigger.chapter_id)
                blocks.append(f'拟在第 {target.position} 章触发：{trigger.condition}\n预期后果：{trigger.consequence}')
    if data.protected_constraints: blocks.append('锁定约束\n'+'\n'.join(data.protected_constraints))
    if data.unresolved: blocks.append('待决定\n'+'\n'.join(data.unresolved))
    return '\n\n'.join(blocks)
