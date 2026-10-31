"""Build LG context requests from explicit UI selections, without answer labels."""
from typing import Annotated, Literal
import json
from pydantic import Field
from engine.memory_contract import Contract, Id, Ids, Text, Tick
from engine.context_builder import ContextBudget
from engine.library import LibraryError
from engine.memory_readiness import MemoryReadiness
from engine.retirement_schema import retired_ids
from engine.story_memory import MemoryStore


class QuerySelection(Contract):
    query_id: Id
    memory_project_id: Id
    policy: Literal['author_audit','character']
    entity_ids: Ids
    character_id: Id | None = None
    story_axis: Text
    story_at: Tick
    narrative_scene: Annotated[int,Field(ge=1,le=100000)]
    budget: ContextBudget


class LongformSelectors:
    def __init__(self,execution):self.execution=execution;self.library=execution.library

    def options(self,project,study,query_id,memory_project_id=None):
        task=self.execution.evaluation.task(project,study,query_id);query=task['query']
        manifest,_=self.execution.evaluation.intake.require_analysis(project,query['snapshot_id'],purpose='longform_evaluation')
        expected=[c.text_sha256 for c in manifest.chapters]
        with self.library.connection() as db:
            db.execute('BEGIN')
            projects=[dict(p) for p in db.execute('SELECT * FROM projects ORDER BY rowid')]
            rows=db.execute('SELECT c.project_id,c.position,v.content_hash FROM chapters c '
                'LEFT JOIN chapter_heads h ON h.project_id=c.project_id AND h.chapter_id=c.id '
                'LEFT JOIN versions v ON v.project_id=c.project_id AND v.id=h.version_id ORDER BY c.project_id,c.position').fetchall()
            by_project={}
            for row in rows:by_project.setdefault(row['project_id'],[]).append(row)
            matches=[p for p in projects if [c['content_hash'] for c in by_project.get(p['id'],[])]==expected]
            result={'query':query,'projects':[{'id':p['id'],'title':p['title']} for p in matches],
                'selected':None,'entities':[],'story_axes':[]}
            if memory_project_id:
                selected=next((p for p in matches if p['id']==memory_project_id),None)
                if not selected:raise LibraryError('请选择与固定原稿完整对应的记忆作品。')
                excluded=retired_ids(db,memory_project_id,selected['branch_id'])
                entities=[json.loads(row['payload']) for row in db.execute("SELECT id,payload FROM memory_records "
                    "WHERE project_id=? AND branch_id=? AND kind='entity' ORDER BY id",(memory_project_id,selected['branch_id'])) if row['id'] not in excluded]
                if len(entities)>5000:raise LibraryError('实体选择超过五千项，请先整理记忆，未返回截断列表。')
                axes=sorted({row[0] for row in db.execute("SELECT DISTINCT json_extract(payload,'$.story.axis') FROM memory_records "
                    "WHERE project_id=? AND branch_id=? AND kind<>'entity'",(memory_project_id,selected['branch_id'])) if row[0]})
                chapter_index=next(i for i,c in enumerate(manifest.chapters) if c.chapter_id==query['chapter_id'])
                result.update(selected={'id':selected['id'],'branch_id':selected['branch_id'],
                    'chapter_position':by_project[memory_project_id][chapter_index]['position']},
                    entities=[{k:e[k] for k in ('id','name','entity_type')} for e in entities],story_axes=axes)
        if memory_project_id:
            result['memory_state']=MemoryStore(self.library).state(memory_project_id,result['selected']['branch_id'])
            result['readiness']=MemoryReadiness(self.library).state(memory_project_id,result['selected']['branch_id'])
        return result

    def prepare(self,project,study,raw):
        req=QuerySelection.model_validate(raw);options=self.options(project,study,req.query_id,req.memory_project_id)
        entities={e['id']:e for e in options['entities']}
        if len(req.entity_ids)!=len(set(req.entity_ids)) or not set(req.entity_ids)<=entities.keys():
            raise LibraryError('选中实体不存在、已撤回或不属于该记忆作品。')
        if req.policy=='character':
            if req.entity_ids or not req.character_id or entities.get(req.character_id,{}).get('entity_type')!='character':
                raise LibraryError('人物查询必须选择本作品的人物，不混入作者实体选择。')
            scene_entities=[req.character_id]
        else:
            if not req.entity_ids or req.character_id:raise LibraryError('作者核对须明确选择实体，不能同时指定人物视角。')
            scene_entities=req.entity_ids
        if req.story_axis not in options['story_axes']:raise LibraryError('时间轴不属于当前记忆，请先在故事记忆中建立时间资料。')
        state=options['memory_state'];selection=options['selected']
        context={'query':{'memory_revision':state['memory_revision'],'base_revision':state['base_revision'],
            'story_axis':req.story_axis,'story_at':req.story_at,'narrative':{'chapter':selection['chapter_position'],'scene':req.narrative_scene},
            'policy':req.policy,'character_id':req.character_id,'entity_ids':req.entity_ids},
            'scene':{'goal':options['query']['question'],'entity_ids':scene_entities,'actions':[]},
            'author_constraints':[],'required_record_ids':[],'rules':[],'optional_excerpts':[],'budget':req.budget.model_dump()}
        request={'query_id':req.query_id,'memory_project_id':req.memory_project_id,'context':context}
        prepared,_=self.execution.prepare(project,study,request)
        return {**prepared,'request':request}
