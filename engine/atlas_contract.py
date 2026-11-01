"""Layout is separate from geography; dates never reorder narrative chapters."""
from typing import Annotated,Literal
from pydantic import Field,model_validator
from engine.memory_contract import Contract,Id,Text,StoryTime,Narrative

Coord=Annotated[float,Field(ge=0,le=1000)]


class Visibility(Contract):
    reader: bool=False
    characters: Annotated[list[Id],Field(max_length=64)]=[]


class MapPin(Contract):
    entity_id: Id
    parent_entity_id: Id | None=None
    x: Coord
    y: Coord


class Route(Contract):
    id: Id
    from_id: Id
    to_id: Id
    label: Text
    one_way: bool=False
    availability: Literal['open','closed','seasonal','permit','ability','unknown']='unknown'
    conditions: Text
    distance_km: Annotated[float,Field(gt=0,le=100000000)] | None=None
    travel_hours: Annotated[float,Field(gt=0,le=100000000)] | None=None
    speed_kmh: Annotated[float,Field(gt=0,le=1000000)] | None=None
    visibility: Visibility=Visibility()


class Region(Contract):
    faction_id: Id
    label: Text
    points: Annotated[list[Annotated[list[Coord],Field(min_length=2,max_length=2)]],Field(min_length=3,max_length=128)]
    visibility: Visibility=Visibility()


class MapSheet(Contract):
    id: Id
    name: Text
    parent_map_id: Id | None=None
    story: StoryTime
    narrative: Narrative
    pins: Annotated[list[MapPin],Field(max_length=500)]=[]
    routes: Annotated[list[Route],Field(max_length=1000)]=[]
    regions: Annotated[list[Region],Field(max_length=64)]=[]
    image_base64: Annotated[str,Field(max_length=2800000)] | None=None
    image_sha256: Annotated[str,Field(pattern='^[a-f0-9]{64}$')] | None=None
    background_public: bool=False

    @model_validator(mode='after')
    def references(self):
        pins={p.entity_id for p in self.pins}
        if len(pins)!=len(self.pins) or len({r.id for r in self.routes})!=len(self.routes):raise ValueError('图钉或路线标识重复。')
        if any(r.from_id not in pins or r.to_id not in pins or r.from_id==r.to_id for r in self.routes):raise ValueError('路线端点缺失或相同。')
        parents={p.entity_id:p.parent_entity_id for p in self.pins}
        for pin in self.pins:
            seen={pin.entity_id};parent=pin.parent_entity_id
            while parent:
                if parent in seen:raise ValueError('地点层级不能成环。')
                seen.add(parent);parent=parents.get(parent)
        if (self.image_base64 is None)!=(self.image_sha256 is None):raise ValueError('底图须同时提供内容与哈希。')
        return self


class Month(Contract):
    name: Text
    days: Annotated[int,Field(ge=1,le=1000)]


class Calendar(Contract):
    id: Id
    name: Text
    era: Text
    year_name: Text
    months: Annotated[list[Month],Field(min_length=1,max_length=48)]
    weekdays: Annotated[list[Text],Field(max_length=32)]=[]
    mapping_note: Text='固定月长；没有其他历法的换算映射。'


class DatedEvent(Contract):
    id: Id
    entity_id: Id | None=None
    title: Text
    calendar_id: Id | None=None
    year: Annotated[int,Field(ge=0,le=1000000)] | None=None
    month: Annotated[int,Field(ge=1,le=48)] | None=None
    day: Annotated[int,Field(ge=1,le=1000)] | None=None
    original: Text
    relative_to: Id | None=None
    relative_days: Annotated[int,Field(ge=-10000000,le=10000000)] | None=None
    uncertainty: Text='未知或需作者核对'
    narrative: Narrative
    visibility: Visibility=Visibility()


class AtlasDocument(Contract):
    maps: Annotated[list[MapSheet],Field(max_length=16)]=[]
    calendars: Annotated[list[Calendar],Field(max_length=16)]=[]
    events: Annotated[list[DatedEvent],Field(max_length=2000)]=[]

    @model_validator(mode='after')
    def references(self):
        calendars={c.id:c for c in self.calendars};maps={m.id:m for m in self.maps};events={e.id:e for e in self.events}
        if len(calendars)!=len(self.calendars) or len(maps)!=len(self.maps) or len(events)!=len(self.events):raise ValueError('地图、历法或事件标识重复。')
        for sheet in self.maps:
            seen={sheet.id};parent=sheet.parent_map_id
            while parent:
                if parent not in maps or parent in seen:raise ValueError('上级地图不存在或层级成环。')
                seen.add(parent);parent=maps[parent].parent_map_id
        for event in self.events:
            if event.calendar_id is not None and event.calendar_id not in calendars:raise ValueError('事件历法不存在。')
            parts=(event.year,event.month,event.day)
            if event.relative_to is not None and any(x is not None for x in parts):raise ValueError('请选择绝对日期或相对日期，不同时指定矛盾基准。')
            if any(x is not None for x in parts) and (event.calendar_id is None or any(x is None for x in parts)):raise ValueError('绝对日期须同时提供历法及年月日；不确定日期保留原始表达。')
            if event.month is not None:
                cal=calendars[event.calendar_id]
                if event.month>len(cal.months) or event.day>cal.months[event.month-1].days:raise ValueError('日期超出此历法月份。')
            if (event.relative_to is None)!=(event.relative_days is None):raise ValueError('相对日期须提供参照事件与天数。')
            seen={event.id};parent=event.relative_to
            while parent:
                if len(seen)>64:raise ValueError('相对日期链超过六十四层，请明确中间日期。')
                if parent not in events or parent in seen:raise ValueError('相对日期参照不存在或成环。')
                seen.add(parent);parent=events[parent].relative_to
        return self


def event_days(document):
    doc=AtlasDocument.model_validate(document);calendars={c.id:c for c in doc.calendars};events={e.id:e for e in doc.events};result={}
    def resolve(key):
        if key in result:return result[key]
        event=events[key];value=None
        if event.year is not None:
            c=calendars[event.calendar_id]
            value={'calendar_id':c.id,'day':event.year*sum(m.days for m in c.months)+sum(m.days for m in c.months[:event.month-1])+event.day-1}
        elif event.relative_to:
            prior=resolve(event.relative_to)
            if prior and (event.calendar_id is None or event.calendar_id==prior['calendar_id']):value={'calendar_id':prior['calendar_id'],'day':prior['day']+event.relative_days}
        result[key]=value;return value
    for key in events:resolve(key)
    return result
