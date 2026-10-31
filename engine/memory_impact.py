"""Read-only propagation of recorded dependencies; never a semantic safety certificate."""
from collections import defaultdict, deque
import json
from typing import Annotated

from pydantic import Field, model_validator
from engine.library import LibraryError, RevisionConflict
from engine.memory_contract import Contract, Id, Tick
from engine.memory_readiness import MemoryReadiness
from engine.retirement_schema import retired_ids
from engine.skill_registry import canonical, digest
from engine.story_memory import MemoryStore


class ChangedRange(Contract):
    start: Tick
    end: Tick
    exact_quote: Annotated[str,Field(max_length=200000)]

    @model_validator(mode='after')
    def ordered(self):
        if self.start>self.end: raise ValueError('修改范围起点不能大于终点。')
        return self


class ImpactRequest(Contract):
    roots: Annotated[list[Id],Field(max_length=128)] = Field(default_factory=list)
    chapter_id: Id | None = None
    version_id: Id | None = None
    ranges: Annotated[list[ChangedRange],Field(max_length=128)] = Field(default_factory=list)

    @model_validator(mode='after')
    def scope(self):
        if len(self.roots)!=len(set(self.roots)): raise ValueError('影响起点不能重复。')
        if bool(self.chapter_id)!=bool(self.version_id) or bool(self.chapter_id)!=bool(self.ranges):
            raise ValueError('章版本与精确修改范围须同时提供。')
        if not self.roots and not self.ranges: raise ValueError('请选择记忆起点或正文范围。')
        return self


def dependency_closure(records, roots):
    """Reverse references plus event production/closure effects, with cycle-safe traversal."""
    reverse=defaultdict(set)
    for key,record in records.items():
        for relation,target,_ in MemoryStore._references(record):
            if target in records:reverse[target].add((key,relation))
        if record['kind']=='event':
            for relation in ('additions','closures'):
                for target in record[relation]:
                    if target in records:reverse[key].add((target,'event_'+relation))
    affected={key:None for key in sorted(roots)};queue=deque(affected)
    while queue:
        key=queue.popleft()
        for dependent,relation in sorted(reverse[key]):
            if dependent not in affected:
                affected[dependent]={'record_id':key,'relation':relation};queue.append(dependent)
    return affected


class MemoryImpact:
    def __init__(self,library):self.library=library;self.gate=MemoryReadiness(library)

    def preview(self,project_id,branch_id,request,*,_db=None):
        req=ImpactRequest.model_validate(request)
        from contextlib import nullcontext
        with (nullcontext(_db) if _db is not None else self.library.connection()) as db:
            if _db is None:db.execute('BEGIN')
            snapshot=self.gate._state(db,project_id,branch_id)
            retired=retired_ids(db,project_id,branch_id)
            rows=db.execute('SELECT id,payload FROM memory_records WHERE project_id=? AND branch_id=? LIMIT 50001',
                (project_id,branch_id)).fetchall()
            if len(rows)>50000: raise LibraryError('影响图超过五万条记忆，未截断或给出不完整结论。')
            records={r['id']:json.loads(r['payload']) for r in rows if r['id'] not in retired}
            if not set(req.roots).issubset(records):raise LibraryError('起点不存在、已撤回或不属于当前作品。')
            roots=set(req.roots);source=None
            if req.chapter_id:
                chapter=self.library.chapter(db,project_id,req.chapter_id)
                version=db.execute('SELECT * FROM versions WHERE project_id=? AND chapter_id=? AND id=?',
                    (project_id,req.chapter_id,req.version_id)).fetchone()
                if not version:raise LibraryError('来源版本不属于该章节。')
                text=self.library.read_blob(project_id,version['content_hash']).decode('utf-8')
                for span in req.ranges:
                    if span.end>len(text) or text[span.start:span.end]!=span.exact_quote:raise LibraryError('影响范围与原文引用不一致。')
                head=db.execute('SELECT version_id FROM chapter_heads WHERE project_id=? AND chapter_id=?',(project_id,req.chapter_id)).fetchone()
                source={'chapter_id':req.chapter_id,'version_id':req.version_id,'content_hash':version['content_hash'],
                    'position':chapter['position'],'title':chapter['title'],'is_current':bool(head and head['version_id']==req.version_id)}
                for key,record in records.items():
                    e=record.get('evidence')
                    if not e or (e['chapter_id'],e['version_id'],e['text_hash'])!=(req.chapter_id,req.version_id,version['content_hash']):continue
                    if any((span.start<e['end'] and span.end>e['start']) if span.start!=span.end else
                           e['start']<=span.start<=e['end'] for span in req.ranges):roots.add(key)
            affected=dependency_closure(records,roots)
            if len(affected)>4096:raise LibraryError('单次影响清单超过 4096 项，请按修改范围分层审查；未返回部分清单。')
            chapters={r['id']:dict(r) for r in db.execute('SELECT id,title,position FROM chapters WHERE project_id=?',(project_id,))}
            chapter_at={c['position']:c['id'] for c in chapters.values()}
            chapter_reasons=defaultdict(set)
            for key in affected:
                record=records[key];e=record.get('evidence')
                if e:chapter_reasons[e['chapter_id']].add(key)
                position=record.get('narrative',{}).get('chapter')
                if position in chapter_at:chapter_reasons[chapter_at[position]].add(key)
            if req.chapter_id:chapter_reasons[req.chapter_id]
            body={'snapshot':snapshot,'request':req.model_dump(),'source':source,'roots':sorted(roots),
                'affected':[{'record_id':key,'kind':records[key]['kind'],'label':self.label(records[key]),
                    'direct':key in roots,'via':affected[key],'narrative':records[key].get('narrative'),
                    'story':records[key].get('story'),'evidence':records[key].get('evidence')} for key in sorted(affected)],
                'chapters':[{**chapters[key],'record_ids':sorted(values)} for key,values in sorted(chapter_reasons.items(),key=lambda kv:chapters[kv[0]]['position'])],
                'counts':{'active_records':len(records),'direct':len(roots),'dependent':len(affected)-len(roots),
                    'outside_recorded_dependencies':len(records)-len(affected)},
                'semantic_impact_verified':False,'gate_unchanged':True,'prose_changed':False,
                'limitations':['仅传播已登记依赖；未抽取的伏笔、语义关系和遗漏来源仍需回读。',
                    '未命中不等于不受影响；此清单不会缩小正式记忆重建或清除过期状态。']}
            return {**body,'preview_hash':digest(canonical(body))}

    @staticmethod
    def label(record):
        kind=record['kind']
        if kind=='entity':return record['name']
        if kind=='assertion':return record['predicate']+'：'+record['value']
        if kind=='event':return record['description']
        if kind=='knowledge':return '人物认知：'+record['mode']
        return '别名：'+record.get('surface',record.get('name',''))

    def options(self,project_id,branch_id,*,offset=0,query=''):
        if type(offset) is not int or not 0<=offset<=50000 or not isinstance(query,str) or len(query)>200:
            raise LibraryError('影响清单分页或搜索无效。')
        with self.library.connection() as db:
            db.execute('BEGIN');snapshot=self.gate._state(db,project_id,branch_id)
            retired=retired_ids(db,project_id,branch_id)
            rows=db.execute('SELECT id,payload FROM memory_records WHERE project_id=? AND branch_id=? ORDER BY id LIMIT 50001',
                (project_id,branch_id)).fetchall()
            if len(rows)>50000:raise LibraryError('记忆超过五万条，未静默截断选项。')
            options=[]
            for row in rows:
                if row['id'] in retired:continue
                record=json.loads(row['payload']);label=self.label(record)
                if query.casefold() not in (label+' '+row['id']).casefold():continue
                options.append({'id':row['id'],'kind':record['kind'],'label':label})
            return {'snapshot':snapshot,'total':len(options),'offset':offset,'items':options[offset:offset+100]}

    def recheck(self,report):
        if not isinstance(report,dict):raise LibraryError('缺少影响报告。')
        self.gate.recheck(report['snapshot'])
        current=self.preview(report['snapshot']['project_id'],report['snapshot']['branch_id'],report['request'])
        if current!=report:raise RevisionConflict('影响清单已变化，请重新生成。')
        return True
