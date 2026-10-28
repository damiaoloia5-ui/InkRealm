"""Bounded post-draft mention recall; mentions are leads, not semantic proof."""
import json

from engine.context_builder import ContextBuilder, ContextBlocked
from engine.library import LibraryError
from engine.memory_readiness import MemoryReadiness
from engine.retirement_schema import retired_ids
from engine.story_memory import MemoryStore
from engine.skill_registry import canonical, digest


class SceneBackcheck:
    def __init__(self, library): self.library=library

    def scan(self, root, source):
        if len(source.text)>200000: raise LibraryError('单场景反查超过 20 万字符，请拆分后审查。')
        project,branch=root['project_id'],root['branch_id']
        gate=MemoryReadiness(self.library); gate.recheck(root['readiness_snapshot'])
        material=root['skill_context']['inputs']['context_material']
        with self.library.connection() as db:
            db.execute('BEGIN')
            MemoryStore(self.library)._branch(db,project,branch)
            rows=db.execute("SELECT payload FROM memory_records WHERE project_id=? AND branch_id=? AND kind IN ('entity','alias') LIMIT 4097",
                            (project,branch)).fetchall()
            if len(rows)>4096 or sum(len(r['payload'].encode('utf-8')) for r in rows)>2_000_000:
                raise ContextBlocked('mention_index_too_large',{'action':'narrow_memory_index'})
            withdrawn=retired_ids(db,project,branch)
            records=[json.loads(r['payload']) for r in rows]
        names={}
        for record in records:
            if record['id'] in withdrawn or record.get('entity_id') in withdrawn: continue
            names.setdefault(record['name'],[]).append(record)
        mentions=[]; extras=set(); unresolved=[]
        query=(root['context_pack'] or {}).get('request',{}).get('query')
        for name, matches in sorted(names.items()):
            start=source.text.find(name)
            if start<0: continue
            candidates={r['id'] for r in matches if r['kind']=='entity'}
            alias_unknown=False
            alias_entities={r['entity_id'] for r in matches if r['kind']=='alias'}
            if alias_entities and query and query['policy']=='author_audit':
                if len(alias_entities)>64: raise ContextBlocked('ambiguous_alias_scope',{'name':name})
                resolved=MemoryStore(self.library).resolve_alias(project,branch,{**query,'entity_ids':sorted(alias_entities)},name=name)
                candidates.update(r['entity_id'] for r in resolved['matches'])
                alias_unknown=bool(resolved['unresolved']) or resolved['status']!='resolved'
            elif alias_entities:
                alias_unknown=True
            ambiguous=len(candidates)!=1 or alias_unknown
            if ambiguous: unresolved.append('正文提及“'+name+'”的身份或别名范围仍需作者核对。')
            else: extras.update(candidates-set(material['scene']['entity_ids']))
            while start>=0:
                if len(mentions)>=256: raise ContextBlocked('too_many_mentions',{'action':'split_scene'})
                mentions.append({'name':name,'start':start,'end':start+len(name),'entity_ids':sorted(candidates),
                                 'identity_status':'needs_review' if ambiguous else 'registered_name_match'})
                start=source.text.find(name,start+len(name))
        if len(set(unresolved))>64: raise ContextBlocked('too_many_identity_questions',{'action':'split_scene'})
        expanded=None
        if extras and root['context_pack'] is not None and material['visibility']=='author_audit':
            request=json.loads(canonical(root['context_pack']['request']))
            entities=sorted(set(request['scene']['entity_ids'])|extras)
            if len(entities)>64: raise ContextBlocked('dependency_scope_too_large',{'entities':len(entities)})
            request['scene']['entity_ids']=entities
            builder=ContextBuilder(self.library); pack=builder.build(project,branch,request)
            builder.require_memory_ready(pack); expanded=pack.model_payload
        gate.recheck(root['readiness_snapshot'])
        # Character reviewers receive original knowledge; identity guesses stay local.
        hints={'mentions':[{'name':m['name'],'start':m['start'],'end':m['end']} for m in mentions],
               'review_actions':['核对道具持有/转交与人物位置','核对行为前提、时间顺序和人物所知','缺少事实时提出待核对问题，不能推断未召回即不存在'],
               'absence_means':'unknown_not_false','semantic_status':'not_verified','unknown_names_detected':False}
        return {'source_hash':source.sha256,'model_context':expanded,'model_hints':hints,
            'author_only':{'mentions':mentions,'unplanned_entity_ids':sorted(extras),'unresolved':sorted(set(unresolved))},
            'review_material_hash':digest(canonical(expanded or material)),
            'coverage':'registered_name_mentions_and_model_action_review','semantic_status':'not_verified'}
