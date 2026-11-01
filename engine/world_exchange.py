"""Restricted Worldforge v2 data intake, with original snapshots and explicit adoption."""
import base64
from datetime import datetime,timezone
import hashlib
import json
from pathlib import PurePosixPath,PureWindowsPath
from typing import Annotated,Literal
from pydantic import Field
from engine.memory_contract import Contract,Id,Text
from engine.library import LibraryError,RevisionConflict
from engine.skill_registry import canonical,digest,unique_keys
from engine.world_contract import WorldCard,WorldDocument
from engine.world_store import WorldStore
from engine.atlas_contract import AtlasDocument
from engine.atlas_store import raster
from engine.atlas_store import AtlasStore


class WorldImport(Contract):
    source_namespace: Annotated[str,Field(min_length=1,max_length=200)]
    filename: Annotated[str,Field(min_length=1,max_length=200)]
    content_base64: Annotated[str,Field(max_length=12000000)]
    purpose: Literal['own_work','research']
    assets: Annotated[dict[str,str],Field(max_length=128)] = {}


class CommitImport(Contract):
    request_id: Id
    source: WorldImport
    preview_hash: Annotated[str,Field(pattern='^[a-f0-9]{64}$')]
    confirmed: bool=False


class ImportAction(Contract):
    confirmed: bool = False
    analysis_allowed: bool = False
    remote_processing_allowed: bool = False


class WorldExport(Contract):
    mode: Literal['editable','template']
    # Templates are an explicit subset. Empty means no cards, never the entire private world.
    entity_ids: Annotated[list[Id],Field(max_length=1000)] = []


def relative_path(value):
    if not isinstance(value,str) or len(value)>500 or '\x00' in value or value.startswith(('/','\\')) or PureWindowsPath(value).drive or ':' in value:raise LibraryError('素材或稿件路径必须在所选资料内，不能绝对定位或联网。')
    normalized=value.replace('\\','/');parts=normalized.split('/')
    if any(p in ('','.','..') for p in parts):raise LibraryError('素材路径越界或含歧义。')
    return str(PurePosixPath(normalized))


def bounded_json(raw):
    def invalid(value):raise ValueError('non-finite JSON')
    try:value=json.loads(raw.decode('utf-8-sig'),object_pairs_hook=unique_keys,parse_constant=invalid)
    except (ValueError,UnicodeError,RecursionError) as exc:raise LibraryError('资料必须为 UTF-8、键唯一且数值有限的 JSON。') from exc
    count=0
    def visit(node,depth):
        nonlocal count
        count+=1
        if depth>24 or count>100000:raise LibraryError('资料层级或条目超过受限导入上限。')
        if isinstance(node,dict):
            for child in node.values():visit(child,depth+1)
        elif isinstance(node,list):
            for child in node:visit(child,depth+1)
    visit(value,0)
    return value


class WorldExchange:
    def __init__(self,library,runtime):self.library,self.runtime=library,runtime

    def project(self,project):
        with self.library.connection() as db:return dict(self.library.project(db,project))

    def preview(self,project,request):
        try:return self._preview(project,request)
        except LibraryError:raise
        except (ValueError,TypeError,KeyError,OverflowError) as exc:raise LibraryError('资料结构或引用无效，请核对已支持的导出格式。') from exc

    def _preview(self,project,request):
        req=WorldImport.model_validate(request);self.project(project)
        try:raw=base64.b64decode(req.content_base64,validate=True)
        except ValueError as exc:raise LibraryError('资料编码无效。') from exc
        if len(raw)>8_000_000:raise LibraryError('单份世界资料最多八 MB。')
        source=bounded_json(raw);sha=hashlib.sha256(raw).hexdigest();assets={};total=0
        for key,value in req.assets.items():
            path=relative_path(key)
            extension=PurePosixPath(path).suffix.lower()
            if extension not in ('.png','.jpg','.jpeg','.txt'):raise LibraryError('素材仅接受静态 PNG/JPEG 或 UTF-8 文本。')
            if path in assets:raise LibraryError('素材路径规范化后重复。')
            try:data=base64.b64decode(value,validate=True)
            except ValueError as exc:raise LibraryError('素材编码无效。') from exc
            total+=len(data)
            if total>16_000_000 or len(data)>2_000_000:raise LibraryError('单素材最多两 MB，合计最多十六 MB。')
            assets[path]=data
            if extension!='.txt':raster(value)
        if not isinstance(source,dict):raise LibraryError('资料根节点必须是对象。')
        if source.get('protocol')=='inkrealm-world-v1':
            return self._native(project,req,source,sha)
        if type(source.get('version')) is not int or source['version']!=2 or not isinstance(source.get('entities'),list) or not isinstance(source.get('meta'),dict):
            raise LibraryError('仅支持经核对的世界工坊数据 version=2；未知格式未导入。')
        if len(source['entities'])>1000:raise LibraryError('词条超过一千条，请分批。')
        mapping={};cards=[];gaps=[];unknown=[];chapters=[];names={}
        for entry in source['entities']:
            if not isinstance(entry,dict) or not isinstance(entry.get('id'),str) or not entry['id'] or not isinstance(entry.get('name'),str):raise LibraryError('词条缺少明确来源 ID 或名称。')
            if entry['id'] in mapping:raise LibraryError('来源词条 ID 重复。')
            mapping[entry['id']]=digest(canonical([project,req.source_namespace,entry['id']]))[:32]
        entity_types={'character':('character','person'),'person':('character','person'),'region':('place','place'),'location':('place','place'),'place':('place','place'),
            'faction':('organization','faction'),'organization':('organization','faction'),'item':('object','item'),'artifact':('object','item'),'ability':('other','ability'),'skill':('other','ability'),
            'culture':('other','culture'),'history':('event','history'),'world':('other','custom')}
        for entry in source['entities']:
            eid=mapping[entry['id']];kind,category=entity_types.get(entry.get('type'),('other','custom'))
            text='\n\n'.join(str(entry[k]) for k in ('summary','body') if isinstance(entry.get(k),str) and entry[k]) or '原资料暂无正文说明。'
            if entry.get('fields'):text+='\n来源扩展字段：'+canonical(entry['fields'])
            if entry.get('secrets'):text+='\n来源秘密（仅作者候选）：'+canonical(entry['secrets'])
            if len(text)>4000:gaps.append('词条展示超过四千字，仅预览前段，完整原件保留：'+entry['name']);text=text[:4000]
            if not isinstance(entry.get('images',[]),list):raise LibraryError('词条素材必须是数组。')
            for image in entry.get('images',[]):
                path=image if isinstance(image,str) else image.get('src') if isinstance(image,dict) else None
                if not isinstance(path,str):raise LibraryError('词条素材缺少路径。')
                if path.startswith('data:'):
                    if not path.startswith(('data:image/png;base64,','data:image/jpeg;base64,')):raise LibraryError('词条素材只接受静态 PNG/JPEG。')
                    raster(path.split(',',1)[1])
                elif relative_path(path) not in assets:gaps.append('词条素材未提供：'+path)
            cards.append(WorldCard(entity_id=eid,entity_type=kind,name=entry['name'],category=category,status='candidate',origin='import_candidate',
                source_note=f'{req.source_namespace} / {entry["id"]} / SHA256 {sha}',body=text,story={'axis':None,'start':None,'end':None,'label':'导入未确认时间'},narrative={'chapter':1,'scene':1},secret=bool(entry.get('secrets'))).model_dump())
            names.setdefault(entry['name'],[]).append(entry['id'])
            extra=set(entry)-{'id','type','name','alias','summary','body','fields','tags','images','secrets','created','updated'}
            if extra:unknown.append({'entity_id':entry['id'],'fields':sorted(extra)})
        relations=[];byid={c['entity_id']:c for c in cards}
        if not isinstance(source.get('relations',[]),list):raise LibraryError('关系集合须为数组。')
        for relation in source.get('relations',[]):
            if not isinstance(relation,dict):raise LibraryError('关系条目无效。')
            a,b=relation.get('from'),relation.get('to')
            if a not in mapping or b not in mapping:gaps.append('关系端点缺失：'+str(relation.get('id','未知')));continue
            relations.append({'source_id':str(relation.get('id','')),'from_id':mapping[a],'to_id':mapping[b],'label':str(relation.get('label') or relation.get('kind') or '关系'),'note':str(relation.get('note',''))})
            if mapping[b] not in byid[mapping[a]]['related_entity_ids'] and len(byid[mapping[a]]['related_entity_ids'])<32:byid[mapping[a]]['related_entity_ids'].append(mapping[b])
        manuscript=source.get('manuscript',{})
        if not isinstance(manuscript,dict) or not isinstance(manuscript.get('books',[]),list):raise LibraryError('稿件须使用已核对的书、卷、章数组结构。')
        for book in manuscript.get('books',[]) if isinstance(manuscript,dict) else []:
            if not isinstance(book,dict) or not isinstance(book.get('volumes',[]),list):raise LibraryError('书卷结构无效。')
            for volume in book.get('volumes',[]):
                if not isinstance(volume,dict) or not isinstance(volume.get('chapters',[]),list):raise LibraryError('卷章结构无效。')
                for chapter in volume.get('chapters',[]):
                    if not isinstance(chapter,dict):raise LibraryError('章节条目无效。')
                    text=chapter.get('content');path=chapter.get('file')
                    if path:
                        path=relative_path(path)
                        if not isinstance(text,str) and path in assets:
                            try:text=assets[path].decode('utf-8-sig')
                            except UnicodeError:gaps.append('稿件不是 UTF-8：'+path)
                    if not isinstance(text,str):gaps.append('章节正文缺失：'+str(chapter.get('title','未命名')));continue
                    if len(text)>200000:raise LibraryError('单章超过二十万字，请先拆分。')
                    chapters.append({'source_id':str(chapter.get('id') or len(chapters)),'title':str(chapter.get('title') or '未命名章'),
                        'position':len(chapters)+1,'content':text,'book_title':str(book.get('title','')),'volume_title':str(volume.get('title','')),'sha256':digest(text)})
        if len(chapters)>2000:raise LibraryError('稿件超过两千章，请分批。')
        if len({c['source_id'] for c in chapters})!=len(chapters):raise LibraryError('来源章 ID 重复。')
        atlas={'maps':[],'calendars':[],'events':[]}
        calendar=source.get('calendar')
        if isinstance(calendar,dict) and calendar.get('months'):
            atlas['calendars'].append({'id':digest(req.source_namespace+'calendar')[:32],'name':str(calendar.get('name') or '导入历法'),'era':str(calendar.get('name') or '未定纪元'),
                'year_name':str(calendar.get('yearLabel') or '年'),'months':calendar['months'],'weekdays':calendar.get('weekdays',[]),'mapping_note':'来源 version=2 固定月长；没有跨历法换算。'})
        source_maps=([source['map']] if isinstance(source.get('map'),dict) else [])
        if source.get('mapLibrary'):gaps.append('地图库额外视图保留原件，当前适配器仅转换主地图。')
        for i,sheet in enumerate(source_maps):
            width,height=sheet.get('width'),sheet.get('height')
            if not isinstance(width,(float,int)) or not isinstance(height,(float,int)) or width<=0 or height<=0:raise LibraryError('地图缺少有效布局尺寸。')
            pins=[]
            if not isinstance(sheet.get('pins',[]),list):raise LibraryError('地图图钉须为数组。')
            for pin in sheet.get('pins',[]):
                if not isinstance(pin,dict):raise LibraryError('地图图钉条目无效。')
                eid=mapping.get(pin.get('entityId'))
                if not eid or byid[eid]['entity_type']!='place':gaps.append('图钉缺少地点实体：'+str(pin.get('entityId')));continue
                if type(pin.get('x')) not in (float,int) or type(pin.get('y')) not in (float,int):raise LibraryError('地图坐标须为数值。')
                pins.append({'entity_id':eid,'x':float(pin['x'])/width*1000,'y':float(pin['y'])/height*1000})
            converted={'id':digest(req.source_namespace+'map'+str(i))[:32],'name':'导入主地图','story':{'axis':None,'start':None,'end':None,'label':'来源未标时间'},'narrative':{'chapter':1,'scene':1},'pins':pins}
            background=sheet.get('backgroundRaw') or sheet.get('background')
            if background:
                if not isinstance(background,str):raise LibraryError('地图底图路径无效。')
                if background.startswith('data:'):
                    if not background.startswith(('data:image/png;base64,','data:image/jpeg;base64,')):raise LibraryError('地图只接受静态 PNG/JPEG，禁止 SVG/HTML。')
                    image=raster(background.split(',',1)[1])
                else:
                    path=relative_path(background)
                    image=raster(base64.b64encode(assets[path]).decode()) if path in assets else None
                    if image is None:gaps.append('地图底图未提供：'+path)
                if image:converted.update(image_base64=image['base64'],image_sha256=image['sha256'])
            atlas['maps'].append(converted)
        unknown_root=sorted(set(source)-{'version','id','meta','entities','relations','manuscript','calendar','map','mapLibrary','mindPositions','favorites','createdAt','updatedAt'})
        with self.library.connection() as db:
            branch=self.library.project(db,project)['branch_id'];world=WorldStore(self.library)._head(db,project,branch)
            existing=WorldStore(self.library)._read(db,project,branch,world['version_id'])['document']['cards'] if world['version_id'] else []
            existing_ids={r['id'] for r in db.execute('SELECT id FROM memory_records WHERE project_id=? AND branch_id=?',(project,branch))}|{c['entity_id'] for c in existing}
        collisions=sorted(set(mapping.values())&existing_ids)
        result={'format':'worldforge-data-v2','source_namespace':req.source_namespace,'source_sha256':sha,'purpose':req.purpose,'id_mapping':mapping,
            'document':WorldDocument(cards=cards).model_dump(),'atlas':AtlasDocument.model_validate(atlas).model_dump(),'relations':relations,'chapters':chapters,
            'gaps':gaps,'unknown_fields':unknown,'unknown_root_fields':unknown_root,'same_names':{k:v for k,v in names.items() if len(v)>1},'existing_id_conflicts':collisions,
            'boundary':'原件与未知字段保存；词条仅候选，正文仅原件，接受必须另行确认。'}
        return result | {'preview_hash':digest(canonical(result))}

    def commit(self,project,request):
        req=CommitImport.model_validate(request);payload=req.model_dump();self.project(project)
        if not req.confirmed:raise LibraryError('请确认来源、用途、缺口与冲突。')
        with self.runtime._transaction() as db:
            row=db.execute("SELECT detail FROM lifecycle_events WHERE kind='world_import_snapshot' AND entity=?",(req.request_id,)).fetchone()
            if row:
                value=json.loads(row['detail'])
                if value['project_id']!=project or value['request']!=payload:raise RevisionConflict('导入批次标识冲突。')
                return value
        preview=self.preview(project,req.source.model_dump())
        if preview['preview_hash']!=req.preview_hash:raise RevisionConflict('导入预览已变化，请重审。')
        value={'id':req.request_id,'project_id':project,'request':payload,'preview':preview,'created_at':datetime.now(timezone.utc).isoformat()}
        value['payload_hash']=digest(canonical(value))
        with self.runtime._transaction() as db:
            row=db.execute("SELECT detail FROM lifecycle_events WHERE kind='world_import_snapshot' AND entity=?",(req.request_id,)).fetchone()
            if row:
                if json.loads(row['detail'])!=value:raise RevisionConflict('导入批次并发冲突。')
            else:self.runtime._event(db,'world_import_snapshot',req.request_id,value)
        return value

    def read(self,project,key):
        self.project(project)
        with self.runtime._transaction() as db:
            row=db.execute("SELECT detail FROM lifecycle_events WHERE kind='world_import_snapshot' AND entity=?",(key,)).fetchone()
        if not row or json.loads(row['detail'])['project_id']!=project:raise LibraryError('导入批次不属于作品。')
        value=json.loads(row['detail'])
        if digest(canonical({k:v for k,v in value.items() if k!='payload_hash'}))!=value.get('payload_hash'):raise LibraryError('导入快照校验失败。')
        return value

    def list(self,project):
        self.project(project)
        with self.runtime._transaction() as db:
            return [{'id':r['entity'],'filename':json.loads(r['detail'])['request']['source']['filename'],'purpose':json.loads(r['detail'])['preview']['purpose']} for r in db.execute("SELECT entity,detail FROM lifecycle_events WHERE kind='world_import_snapshot' AND json_extract(detail,'$.project_id')=? ORDER BY sequence DESC LIMIT 100",(project,))]

    def apply_settings(self,project,key):
        self._active(project,key)
        batch=self.read(project,key);preview=batch['preview'];book=self.project(project)
        if preview['purpose']!='own_work':raise LibraryError('外部研究资料不能写入本作设定。')
        store=WorldStore(self.library);identifier=digest(key+'settings')[:32]
        with self.library.connection() as db:
            old=db.execute('SELECT 1 FROM world_versions WHERE id=? AND project_id=?',(identifier,project)).fetchone()
            if old:return store._read(db,project,book['branch_id'],identifier)
        state=store.state(project,book['branch_id']);existing=state['selected']['document']['cards'] if state['selected'] else []
        if {c['entity_id'] for c in existing}&set(preview['id_mapping'].values()):raise RevisionConflict('原导入实体已存在或被修改；请保留现版本，另设来源命名空间或逐项合并。')
        return store.save(project,book['branch_id'],{'request_id':identifier,'parent_id':state['version_id'],'expected_revision':state['revision'],
            'base_revision':state['base_revision'],'memory_revision':state['memory_revision'],'document':{'cards':existing+preview['document']['cards']}})

    def import_originals(self,project,key,confirmed=False):
        if not confirmed:raise LibraryError('请确认导入为原件，不接受为正文。')
        self._active(project,key)
        batch=self.read(project,key)
        if batch['preview']['purpose']!='own_work':raise LibraryError('外部作品不得导入本作章节原件。')
        chapters=batch['preview']['chapters'];results=[]
        with self.library.connection() as db:
            db.execute('BEGIN IMMEDIATE');self.library.project(db,project)
            position=db.execute('SELECT coalesce(max(position),0) FROM chapters WHERE project_id=?',(project,)).fetchone()[0]
            for source in chapters:
                chapter_id=digest(key+source['source_id']+'chapter')[:32];version_id=digest(key+source['source_id']+'version')[:32]
                old=db.execute('SELECT content_hash FROM versions WHERE id=? AND project_id=? AND chapter_id=?',(version_id,project,chapter_id)).fetchone()
                if old:
                    if old['content_hash']!=source['sha256']:raise RevisionConflict('导入原件记录与源快照不一致。')
                else:
                    position+=1;content_hash=self.library.write_blob(project,source['content'].encode('utf-8'))
                    db.execute('INSERT INTO chapters VALUES (?,?,?,?,?)',(chapter_id,project,digest(chapter_id+'document')[:32],self.library.title(source['title']),position))
                    db.execute('INSERT INTO versions VALUES (?,?,?,?,?,?,?,?)',(version_id,project,chapter_id,None,content_hash,'original','worldforge_import',datetime.now(timezone.utc).isoformat()))
                results.append({'chapter_id':chapter_id,'version_id':version_id,'status':'original_not_accepted'})
        return {'chapters':results,'accepted':False}

    def _active(self,project,key):
        self.read(project,key)
        with self.runtime._transaction() as db:
            if db.execute("SELECT 1 FROM lifecycle_events WHERE kind='world_import_withdrawn' AND entity=?",(key,)).fetchone():raise LibraryError('此批资料已撤回，不能继续采用；已确认的设定或正文需在各自版本页处理。')

    def withdraw(self,project,key,confirmed=False):
        self.read(project,key)
        if not confirmed:raise LibraryError('请确认停止此批资料的后续采用。')
        value={'id':key,'project_id':project,'boundary':'停止后续采用；原件、已保存版本、已接受正文均保留。'}
        with self.runtime._transaction() as db:
            if not db.execute("SELECT 1 FROM lifecycle_events WHERE kind='world_import_withdrawn' AND entity=?",(key,)).fetchone():self.runtime._event(db,'world_import_withdrawn',key,value)
        return value

    def impact(self,project,key):
        batch=self.read(project,key);book=self.project(project);ids=set(batch['preview']['id_mapping'].values())
        selected=WorldStore(self.library).state(project,book['branch_id'])['selected']
        cards=selected['document']['cards'] if selected else []
        atlas=AtlasStore(self.library,self.runtime).state(project)
        maps=atlas['current']['document']['maps'] if atlas['current'] else []
        chapter_ids=[digest(key+c['source_id']+'chapter')[:32] for c in batch['preview']['chapters']]
        with self.library.connection() as db:
            chapters=[dict(r) for r in db.execute('SELECT c.id,c.title,h.version_id AS accepted_version FROM chapters c LEFT JOIN chapter_heads h ON c.id=h.chapter_id WHERE c.project_id=?',(project,)) if r['id'] in chapter_ids]
        return {'selected_cards':[c['name'] for c in cards if c['entity_id'] in ids or ids&set(c['related_entity_ids'])],
            'map_references':[m['name'] for m in maps if any(p['entity_id'] in ids for p in m['pins'])],
            'imported_chapters':chapters,'boundary':'撤回仅停止此批后续采用。以上设定、地图、原件和已接受正文均保留，若需调整请分别另建版本。'}

    def atlas_preview(self,project,key):
        self._active(project,key);batch=self.read(project,key)
        if batch['preview']['purpose']!='own_work':raise LibraryError('外部研究地图不能写入本作。')
        store=AtlasStore(self.library,self.runtime);state=store.state(project)
        current=state['current']['document'] if state['current'] else AtlasDocument().model_dump()
        imported=batch['preview']['atlas'];document={}
        for field in ('maps','calendars','events'):
            ids={x['id'] for x in current[field]}
            if any(x['id'] in ids for x in imported[field]):raise RevisionConflict('此批地图或日期标识已存在，请在地图页比较现版本，不能覆盖。')
            document[field]=current[field]+imported[field]
        return store.preview(project,document)

    def research(self,project,key,request):
        from engine.research_intake import ResearchIntake
        req=ImportAction.model_validate(request);self._active(project,key);batch=self.read(project,key);preview=batch['preview']
        if not req.confirmed:raise LibraryError('请确认将原文送入隔离研究区及其使用权限。')
        if req.remote_processing_allowed and not req.analysis_allowed:raise LibraryError('远端分析需先允许研究。')
        chapters=preview['chapters']
        if not chapters:raise LibraryError('此批没有可研究的完整章节正文。')
        manifest={'protocol':'inkrealm-source-v1','platform_id':preview['format'],'book_id':preview['source_namespace'],
            'title':batch['request']['source']['filename'],'author':'','source_url':'local:world-import:'+key,'snapshot_id':preview['source_sha256'],
            'exported_at':batch['created_at'],'chapters':[{'chapter_id':c['source_id'],'ordinal':c['position'],'title':c['title'],'sha256':c['sha256'],'text':c['content']} for c in chapters],
            'catalog_complete':False,'published_chapter_count':None,'publication_status':'unknown','analysis_allowed':req.analysis_allowed,
            'remote_processing_allowed':req.remote_processing_allowed,'missing':preview['gaps']}
        # Stable source conversion bytes make retries and permission changes auditable.
        return ResearchIntake(self.library,self.runtime).import_file(project,{'request_id':digest(key+'research'+canonical(req.model_dump()))[:32],
            'filename':'world-source.json','content_base64':base64.b64encode(canonical(manifest).encode()).decode(),
            'title':manifest['title'],'source_key':preview['source_namespace'],'analysis_allowed':req.analysis_allowed,
            'remote_processing_allowed':req.remote_processing_allowed,'confirmed':True})

    def export(self,project,request):
        req=WorldExport.model_validate(request);book=self.project(project);state=WorldStore(self.library).state(project,book['branch_id'])
        cards=state['selected']['document']['cards'] if state['selected'] else []
        atlas=AtlasStore(self.library,self.runtime).export(project,{'policy':'author','narrative':{'chapter':1,'scene':1}})['document']
        if req.mode=='template':
            ids=set(req.entity_ids)
            if ids-{c['entity_id'] for c in cards}:raise LibraryError('模板选择包含不存在的实体。')
            if any(c['secret'] for c in cards if c['entity_id'] in ids):raise LibraryError('秘密资料不能进入通用模板；请先另存并审阅公开版本。')
            cards=[{**c,'disclosures':[],'reveal_plan':'','source_note':'作者选择的独立模板','conflict_notes':[],
                'related_entity_ids':[i for i in c['related_entity_ids'] if i in ids]} for c in cards if c['entity_id'] in ids]
            atlas=AtlasDocument().model_dump()
        if req.mode=='editable':
            needed={i for c in cards for i in c['related_entity_ids']}|{d['character_id'] for c in cards for d in c['disclosures'] if d['character_id']}
            for m in atlas['maps']:
                needed.update(i for p in m['pins'] for i in (p['entity_id'],p['parent_entity_id']) if i)
                needed.update(r['faction_id'] for r in m['regions'])
                needed.update(i for r in m['routes']+m['regions'] for i in r['visibility']['characters'])
            needed.update(e['entity_id'] for e in atlas['events'] if e['entity_id'])
            needed.update(i for e in atlas['events'] for i in e['visibility']['characters'])
            with self.library.connection() as db:
                for key in sorted(needed-{c['entity_id'] for c in cards}):
                    row=db.execute("SELECT payload FROM memory_records WHERE id=? AND project_id=? AND branch_id=? AND kind='entity'",(key,project,book['branch_id'])).fetchone()
                    if not row:raise LibraryError('导出引用缺失，请先修复实体引用。')
                    entity=json.loads(row['payload'])
                    cards.append(WorldCard(entity_id=key,entity_type=entity['entity_type'],name=entity['name'],category='custom',
                        source_note='可编辑导出中的引用身份占位',body='仅复制身份供资料引用；正文事实与认知历史不在此包中。',
                        story={'axis':None,'start':None,'end':None,'label':'未复制事实时间'},narrative={'chapter':1,'scene':1}).model_dump())
        document=WorldDocument(cards=cards).model_dump()
        payload={'mode':req.mode,'document':document,'atlas':atlas}
        result={'protocol':'inkrealm-world-v1','payload':payload,'sha256':digest(canonical(payload)),
            'boundary':'仅含当前选用世界资料与地图历法；不含正文、候选历史、运行记录或凭据。完整恢复请使用工作区备份。'}
        if len(canonical(result).encode('utf-8'))>8_000_000:raise LibraryError('此资料包超过八 MB 的往返上限，请减少底图或使用完整工作区备份。')
        return result

    def _native(self,project,req,source,sha):
        payload=source.get('payload')
        if not isinstance(payload,dict) or source.get('sha256')!=digest(canonical(payload)):raise LibraryError('世界资料包内容或哈希不符。')
        if set(payload)!={'mode','document','atlas'} or payload['mode'] not in ('editable','template'):raise LibraryError('世界资料包版本或字段不兼容。')
        document=WorldDocument.model_validate(payload['document']).model_dump();atlas=AtlasDocument.model_validate(payload['atlas']).model_dump()
        mapping={c['entity_id']:digest(canonical([project,req.source_namespace,c['entity_id']]))[:32] for c in document['cards']}
        gaps=[]
        def mapped(key):
            if key is None:return None
            if key not in mapping:raise LibraryError('资料包引用缺失实体；请先补齐世界资料后重新导出。')
            return mapping[key]
        def local(key):return digest(canonical([project,req.source_namespace,'atlas',key]))[:32] if key else None
        for c in document['cards']:
            c.update(entity_id=mapped(c['entity_id']),status='candidate',origin='import_candidate',source_note=f'{req.source_namespace} / {sha} / 原说明：{c["source_note"]}'[:4000])
            c['related_entity_ids']=[mapped(x) for x in c['related_entity_ids']]
            for d in c['disclosures']:d['character_id']=mapped(d['character_id'])
        def visibility(v):v['characters']=[mapped(i) for i in v['characters']]
        for m in atlas['maps']:
            m['id']=local(m['id']);m['parent_map_id']=local(m['parent_map_id'])
            for p in m['pins']:p.update(entity_id=mapped(p['entity_id']),parent_entity_id=mapped(p['parent_entity_id']))
            for r in m['routes']:
                r.update(id=local(r['id']),from_id=mapped(r['from_id']),to_id=mapped(r['to_id']));visibility(r['visibility'])
            for r in m['regions']:r['faction_id']=mapped(r['faction_id']);visibility(r['visibility'])
            if m['image_base64']:
                image=raster(m['image_base64'])
                if image['sha256']!=m['image_sha256']:raise LibraryError('地图底图哈希或标准化格式不符。')
        for c in atlas['calendars']:c['id']=local(c['id'])
        for e in atlas['events']:
            e.update(id=local(e['id']),entity_id=mapped(e['entity_id']),calendar_id=local(e['calendar_id']),relative_to=local(e['relative_to']));visibility(e['visibility'])
        with self.library.connection() as db:
            existing={r[0] for r in db.execute('SELECT id FROM memory_records WHERE project_id=?',(project,))}
        names={}
        for c in payload['document']['cards']:names.setdefault(c['name'],[]).append(c['entity_id'])
        result={'format':'inkrealm-world-v1','source_namespace':req.source_namespace,'source_sha256':sha,'purpose':req.purpose,'id_mapping':mapping,
            'document':WorldDocument.model_validate(document).model_dump(),'atlas':AtlasDocument.model_validate(atlas).model_dump(),'relations':[],'chapters':[],
            'gaps':gaps,'unknown_fields':[],'unknown_root_fields':sorted(set(source)-{'protocol','payload','sha256','boundary'}),
            'same_names':{k:v for k,v in names.items() if len(v)>1},'existing_id_conflicts':sorted(existing&set(mapping.values())),
            'boundary':'新身份独立复制；词条仅候选；不含正文或完整备份历史。'}
        return result | {'preview_hash':digest(canonical(result))}
