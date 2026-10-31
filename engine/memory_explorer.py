"""Bounded, read-only relationship and timeline views over the memory projection."""
import json
from collections import Counter
from typing import Annotated, Literal

from pydantic import Field
from engine.library import LibraryError
from engine.memory_contract import Contract, Id, MemoryQuery
from engine.memory_readiness import MemoryReadiness
from engine.retirement_schema import retired_ids
from engine.story_memory import MemoryStore


class ExploreRequest(Contract):
    query: MemoryQuery
    focus_id: Id
    hops: Literal[1, 2] = 1
    relation_offset: Annotated[int, Field(ge=0, le=50000)] = 0
    timeline_offset: Annotated[int, Field(ge=0, le=50000)] = 0


class MemoryExplorer:
    def __init__(self, library):
        self.library = library
        self.memory = MemoryStore(library)
        self.gate = MemoryReadiness(library)

    def options(self, project, branch, *, search='', offset=0):
        if not isinstance(search, str) or len(search)>200 or type(offset) is not int or not 0<=offset<=50000:
            raise LibraryError('人物检索或分页无效。')
        with self.library.connection() as db:
            db.execute('BEGIN'); state=self.gate._state(db,project,branch)
            retired=retired_ids(db,project,branch)
            rows=db.execute("SELECT id,payload FROM memory_records WHERE project_id=? AND branch_id=? AND kind='entity' ORDER BY id LIMIT 50001",(project,branch)).fetchall()
            if len(rows)>50000: raise LibraryError('实体超过五万条，请分库检查；未返回截断结果。')
            items=[json.loads(row['payload']) for row in rows if row['id'] not in retired]
            items=[r for r in items if search.casefold() in (r['name']+' '+r['id']).casefold()]
            return {'snapshot':state,'items':items[offset:offset+100],'total':len(items),'offset':offset,
                    'purpose':'author_controls_only'}

    def explore(self, project, branch, request):
        req=ExploreRequest.model_validate(request); query=req.query
        if (query.policy=='character' and req.focus_id!=query.character_id or
            query.policy=='author_audit' and query.entity_ids!=[req.focus_id]):
            raise LibraryError('请选择一个中心人物或事物；人物视角的中心须为该人物。')
        if query.policy=='character' and req.hops!=1:
            raise LibraryError('人物视角不能扩展其他人物的作者记忆。')
        with self.library.connection() as db:
            db.execute('BEGIN'); state=self.gate._state(db,project,branch)
            count=db.execute('SELECT count(*) FROM (SELECT 1 FROM memory_records WHERE project_id=? AND branch_id=? LIMIT 50001)',(project,branch)).fetchone()[0]
            if count>50000: raise LibraryError('关系视图超过五万条记忆，请分库检查；未返回不完整网络。')
            projection=self.memory.query(project,branch,query.model_dump(),_db=db)
            records,invalid=self.memory._snapshot(db,project,branch,query,include_events=query.policy=='author_audit')
            relations=[]; timeline=[]; unresolved=list(projection['unresolved']); expanded=[req.focus_id]; omitted_expansions=0
            if query.policy=='character':
                for item in projection['knowledge']:
                    statement=item['statement']
                    relations.append({'id':item['id'],'subject_id':statement['subject_id'],'object_id':statement['object_id'],
                        'label':statement['predicate'],'value':statement['value'],'polarity':statement['polarity'],
                        'status':item['mode'],'story':item['story'],'narrative':item['narrative'],'evidence':None})
                    timeline.append({'id':item['id'],'kind':'knowledge','label':statement['predicate']+'：'+statement['value'],
                        'status':item['mode'],'story':item['story'],'narrative':item['narrative'],'evidence':None})
            else:
                if req.hops==2:
                    neighbours=sorted({r['object_id'] for r in projection['facts']+projection['claims'] if r['object_id'] and r['object_id']!=req.focus_id})
                    omitted_expansions=max(0,len(neighbours)-39)
                    expanded+=neighbours[:39]
                    query=query.model_copy(update={'entity_ids':expanded})
                    projection=self.memory.query(project,branch,query.model_dump(),_db=db)
                    records,invalid=self.memory._snapshot(db,project,branch,query,include_events=True)
                    unresolved=list(projection['unresolved'])
                for item in projection['facts']+projection['claims']:
                    if (item['narrative']['chapter'],item['narrative']['scene'])>(query.narrative.chapter,query.narrative.scene): continue
                    relations.append({'id':item['id'],'subject_id':item['subject_id'],'object_id':item['object_id'],
                        'label':item['predicate'],'value':item['value'],'polarity':item['polarity'],
                        'status':item['claim_mode']+':'+item['review_status'],'story':item['story'],
                        'narrative':item['narrative'],'evidence':item['evidence']})
                for item in records.values():
                    if item['kind']!='event' or not set(expanded).intersection(item['affected_entities']):continue
                    if (item['narrative']['chapter'],item['narrative']['scene'])>(query.narrative.chapter,query.narrative.scene):continue
                    story=item['story']
                    if item['id'] in invalid or story['start'] is None or story['axis']!=query.story_axis:
                        unresolved.append({'id':item['id'],'reason':invalid.get(item['id'],'story_time_unresolved')});continue
                    if story['start']>query.story_at:continue
                    timeline.append({'id':item['id'],'kind':'event','label':item['description'],'status':'recorded',
                        'story':story,'narrative':item['narrative'],'evidence':item['evidence']})
            relations.sort(key=lambda r:(r['story']['start'],r['id']))
            timeline.sort(key=lambda r:(r['story']['start'],r['narrative']['chapter'],r['narrative']['scene'],r['id']))
            visible=relations[req.relation_offset:req.relation_offset+100]
            node_ids=[req.focus_id]
            for relation in visible:
                for key in ('subject_id','object_id'):
                    if relation[key] and relation[key] not in node_ids:node_ids.append(relation[key])
            nodes=[]
            names=Counter(r['name'] for r in records.values() if r['kind']=='entity')
            duplicates={name for name,count in names.items() if count>1}
            for key in node_ids[:40]:
                item=records.get(key,{})
                label=(item.get('name',key[:8]) if query.policy=='author_audit' else
                       '视角人物' if key==req.focus_id else '已提及对象 '+key[:8])
                if query.policy=='author_audit' and item.get('name') in duplicates:label+='（同名 '+key[:8]+'）'
                nodes.append({'id':key,'label':label,'focus':key==req.focus_id})
            return {'request':req.model_dump(),'snapshot':state,'historical':
                    (query.base_revision,query.memory_revision)!=(state['manuscript_revision'],state['memory_revision']),
                'nodes':nodes,'graph_omitted_nodes':max(0,len(node_ids)-40),'expanded_entities':len(expanded),
                'omitted_expansions':omitted_expansions,
                'relations':visible,'relation_total':len(relations),'relation_offset':req.relation_offset,
                'timeline':timeline[req.timeline_offset:req.timeline_offset+100],'timeline_total':len(timeline),
                'timeline_offset':req.timeline_offset,'unresolved':list({r['id']:r for r in unresolved}.values()),
                'absence_means':'unknown_not_false','generation_ready':False,
                'limitations':['仅展示已登记且来源可核对的关系；未连线不代表没有关系。',
                    '按中心向外展开，最多两层、40 个图节点；完整本次关系用分页列表查看。',
                    '人物视角只返回该人物获知的内容，不提供作者原文引用、真实身份或其他人物认知。',
                    '未定时间、失效来源、未抽取伏笔需作者回读；此视图不会发布记忆或修改正文。']}
