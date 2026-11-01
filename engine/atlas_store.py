"""Versioned diagram layouts and explicit travel/calendar semantics."""
import base64
import hashlib
import io
import json
from typing import Annotated
from pydantic import Field
from PIL import Image,UnidentifiedImageError
from engine.memory_contract import Contract,Id,Text
from engine.library import LibraryError,RevisionConflict
from engine.skill_registry import canonical,digest
from engine.atlas_contract import AtlasDocument,event_days
from engine.world_contract import WorldView
from engine.world_store import WorldStore
from engine.story_memory import MemoryStore
from engine.retirement_schema import retired_ids


def raster(encoded):
    if not isinstance(encoded,str) or len(encoded)>2800000:raise LibraryError('底图不得超过两 MB。')
    try:
        data=base64.b64decode(encoded,validate=True)
        if len(data)>2_000_000:raise ValueError('size')
        with Image.open(io.BytesIO(data)) as image:
            if image.format not in ('PNG','JPEG') or getattr(image,'n_frames',1)!=1:raise ValueError('format')
            w,h=image.size
            if not 1<=w<=4096 or not 1<=h<=4096 or w*h>8_000_000:raise ValueError('pixels')
            image.load();clean=image.convert('RGB');out=io.BytesIO();clean.save(out,format='PNG');normalized=out.getvalue()
        if len(normalized)>2_000_000:raise ValueError('normalized size')
    except (ValueError,OSError,UnidentifiedImageError,Image.DecompressionBombError) as exc:raise LibraryError('底图必须为有界静态 PNG/JPEG；已拒绝损坏、动画、超大或主动内容。') from exc
    return {'base64':base64.b64encode(normalized).decode('ascii'),'sha256':hashlib.sha256(normalized).hexdigest(),'width':w,'height':h,'mime':'image/png'}


class AtlasSave(Contract):
    request_id: Id
    expected_revision: Annotated[int,Field(ge=0)]
    preview_hash: Annotated[str,Field(pattern='^[a-f0-9]{64}$')]
    document: AtlasDocument
    note: Text
    confirmed: bool=False


class AtlasStore:
    def __init__(self,library,runtime):self.library,self.runtime=library,runtime

    def _project(self,project):
        with self.library.connection() as db:return dict(self.library.project(db,project))

    @staticmethod
    def _latest(db,project,branch):
        row=db.execute("SELECT detail FROM lifecycle_events WHERE kind='atlas_version' AND json_extract(detail,'$.project_id')=? AND json_extract(detail,'$.branch_id')=? ORDER BY sequence DESC LIMIT 1",(project,branch)).fetchone()
        return json.loads(row['detail']) if row else None

    def state(self,project):
        book=self._project(project)
        with self.runtime._transaction() as db:value=self._latest(db,project,book['branch_id'])
        if value and digest(canonical(AtlasDocument.model_validate(value['document']).model_dump()))!=value['content_hash']:raise LibraryError('地图版本内容校验失败。')
        return {'revision':value['revision'] if value else 0,'current':value}

    def preview(self,project,document):
        doc=AtlasDocument.model_validate(document).model_dump();state=self.state(project);book=self._project(project)
        for sheet in doc['maps']:
            if sheet['image_base64']:
                try:raw=base64.b64decode(sheet['image_base64'],validate=True)
                except ValueError as exc:raise LibraryError('底图编码无效。') from exc
                if hashlib.sha256(raw).hexdigest()!=sheet['image_sha256']:raise LibraryError('底图内容哈希不符。')
                image=raster(sheet['image_base64']);sheet.update(image_base64=image['base64'],image_sha256=image['sha256'])
        if len(canonical(doc).encode('utf-8'))>16_000_000:raise LibraryError('地图资料超过十六 MB，请减少底图。')
        with self.library.connection() as db:
            removed=retired_ids(db,project,book['branch_id'])
            known={r['id']:json.loads(r['payload']) for r in db.execute("SELECT id,payload FROM memory_records WHERE project_id=? AND branch_id=? AND kind='entity'",(project,book['branch_id'])) if r['id'] not in removed}
            memory_revision=MemoryStore._revision(db,project,book['branch_id'])
        references=[]
        for sheet in doc['maps']:
            for pin in sheet['pins']:
                if known.get(pin['entity_id'],{}).get('entity_type')!='place':raise LibraryError('图钉必须绑定当前作品的地点实体。')
                if pin['parent_entity_id'] and known.get(pin['parent_entity_id'],{}).get('entity_type')!='place':raise LibraryError('上级地点不存在。')
                references.append(pin['entity_id'])
            for region in sheet['regions']:
                if known.get(region['faction_id'],{}).get('entity_type')!='organization':raise LibraryError('区域须绑定势力实体。')
        for event in doc['events']:
            if event['entity_id'] and event['entity_id'] not in known:raise LibraryError('日期事件关联实体不存在。')
        for visibility in [r['visibility'] for m in doc['maps'] for r in m['routes']+m['regions']]+[e['visibility'] for e in doc['events']]:
            if any(known.get(k,{}).get('entity_type')!='character' for k in visibility['characters']):raise LibraryError('可见人物必须属于当前作品。')
        previous=state['current']['document'] if state['current'] else {'maps':[],'calendars':[],'events':[]}
        previous_maps={m['id']:m for m in previous['maps']};changes=[]
        for sheet in doc['maps']:
            old=previous_maps.get(sheet['id'])
            if old:
                oldpins={p['entity_id']:p for p in old['pins']};newpins={p['entity_id']:p for p in sheet['pins']}
                changes.append({'map_id':sheet['id'],'layout_only_moved':[key for key in oldpins.keys()&newpins.keys() if (oldpins[key]['x'],oldpins[key]['y'])!=(newpins[key]['x'],newpins[key]['y'])],
                    'removed_view_pins':sorted(oldpins.keys()-newpins.keys()),'route_semantics_changed':old['routes']!=sheet['routes'],
                    'hierarchy_changed':[key for key in oldpins.keys()&newpins.keys() if oldpins[key]['parent_entity_id']!=newpins[key]['parent_entity_id']]})
        before_days=event_days(previous);after_days=event_days(doc)
        result={'revision':state['revision'],'branch_id':book['branch_id'],'memory_revision':memory_revision,'document':doc,'layout_and_route_changes':changes,
            'calendar_affected_events':[key for key in before_days.keys()&after_days.keys() if before_days[key]!=after_days[key]],'resolved_dates':after_days,
            'boundary':'图钉移动仅改布局；路线距离和旅行时间单独填写；历法不改变章节顺序；移除图钉不删除地点。'}
        return result | {'preview_hash':digest(canonical(result))}

    def save(self,project,request):
        req=AtlasSave.model_validate(request);payload=req.model_dump();book=self._project(project)
        if not req.confirmed:raise LibraryError('请核对地图与历法变更预览后保存。')
        with self.runtime._transaction() as db:
            old=db.execute("SELECT detail FROM lifecycle_events WHERE kind='atlas_version' AND entity=?",(req.request_id,)).fetchone()
            if old:
                value=json.loads(old['detail'])
                if value['project_id']!=project or value['request']!=payload:raise RevisionConflict('地图保存请求标识冲突。')
                return value
        preview=self.preview(project,req.document.model_dump())
        if (preview['revision'],preview['preview_hash'])!=(req.expected_revision,req.preview_hash):raise RevisionConflict('地图、日期或引用实体基准已变化。')
        value={'id':req.request_id,'project_id':project,'branch_id':book['branch_id'],'revision':req.expected_revision+1,
            'document':preview['document'],'request':payload,'content_hash':digest(canonical(preview['document'])),'changes':preview,'is_accepted_prose':False}
        with self.runtime._transaction() as db:
            head=self._latest(db,project,book['branch_id'])
            if (head['revision'] if head else 0)!=req.expected_revision:raise RevisionConflict('地图被另一操作更新。')
            self.runtime._event(db,'atlas_version',req.request_id,value)
        return value

    @staticmethod
    def _visible(visibility,view):return view.policy=='author' or view.policy=='reader' and visibility['reader'] or view.policy=='character' and view.character_id in visibility['characters']

    def export(self,project,request):
        view=WorldView.model_validate(request);book=self._project(project);state=self.state(project)
        doc=state['current']['document'] if state['current'] else AtlasDocument().model_dump()
        if view.policy=='author':return {'format':'inkrealm-atlas-v1','document':doc,'sha256':digest(canonical(doc))}
        visible=WorldStore(self.library).projection(project,book['branch_id'],view.model_dump())
        known={item['entity_id'] for item in visible['items']};maps=[]
        for sheet in doc['maps']:
            if not WorldStore._at(sheet['story'],sheet['narrative'],view):continue
            pins=[p | {'parent_entity_id':p['parent_entity_id'] if p['parent_entity_id'] in known else None} for p in sheet['pins'] if p['entity_id'] in known]
            ids={p['entity_id'] for p in pins}
            if not pins:continue
            maps.append({'id':sheet['id'],'name':'可见地点示意图','parent_map_id':None,'story':sheet['story'],'narrative':sheet['narrative'],'pins':pins,
                'routes':[r for r in sheet['routes'] if r['from_id'] in ids and r['to_id'] in ids and self._visible(r['visibility'],view)],
                'regions':[r for r in sheet['regions'] if r['faction_id'] in known and self._visible(r['visibility'],view)],
                'image_base64':sheet['image_base64'] if sheet['background_public'] else None,'image_sha256':sheet['image_sha256'] if sheet['background_public'] else None,'background_public':sheet['background_public']})
        events=[e for e in doc['events'] if self._visible(e['visibility'],view) and (not e['entity_id'] or e['entity_id'] in known) and (e['narrative']['chapter'],e['narrative']['scene'])<=(view.narrative.chapter,view.narrative.scene)]
        # Do not include hidden reference IDs, audience lists or private calendar metadata.
        events=[{k:v for k,v in e.items() if k not in ('visibility','relative_to','relative_days','calendar_id')} for e in events]
        for sheet in maps:
            sheet['routes']=[{k:v for k,v in r.items() if k!='visibility'} for r in sheet['routes']]
            sheet['regions']=[{k:v for k,v in r.items() if k!='visibility'} for r in sheet['regions']]
        filtered={'maps':maps,'events':events,'calendars':[]}
        return {'format':'inkrealm-atlas-view-v1','policy':view.policy,'document':filtered,'sha256':digest(canonical(filtered)),
            'boundary':'视角导出已经过滤，不能冒充作者完整可编辑备份。'}
