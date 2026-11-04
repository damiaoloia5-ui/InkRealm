"""Local lookup of author-reviewed cases. Never dispatches a model or accepts candidates."""
import json
import re
from typing import Annotated
from pydantic import Field, model_validator
from engine.memory_contract import Contract
from engine.library import LibraryError
from engine.research_contract import ResearchChoice, TOPICS
from engine.skill_registry import canonical, digest


class KnowledgeSearch(Contract):
    query: Annotated[str, Field(max_length=80)] = ''
    topic: str = 'all'
    offset: Annotated[int, Field(ge=0, le=10000000)] = 0
    limit: Annotated[int, Field(ge=1, le=8)] = 6

    @model_validator(mode='after')
    def topic_known(self):
        if self.topic not in ('all', 'other', *TOPICS): raise ValueError('写法分类无效。')
        return self


class KnowledgeReuse:
    def __init__(self, cases):
        self.cases = cases

    def search(self, project, request):
        self.cases.intake._project(project)
        req = KnowledgeSearch.model_validate(request)
        words = list(dict.fromkeys(re.findall(r'[^\W_]+', req.query.lower())))
        if req.query.strip() and not words: raise LibraryError('请输入文字关键词。')
        if len(words) > 8: raise LibraryError('一次最多使用八个关键词。')
        # Match metadata before source validation; full novel text is never searched here.
        fields = "lower(coalesce(json_extract(c.value,'$.mechanism'),'')||' '||coalesce(json_extract(c.value,'$.applicable_context'),'')||' '||coalesce(json_extract(c.value,'$.genre_scope'),'')||' '||coalesce(json_extract(c.value,'$.counterexample'),''))"
        where = ["e.kind='research_case_release'", "json_extract(e.detail,'$.project_id')=?",
                 "NOT EXISTS (SELECT 1 FROM lifecycle_events w WHERE w.kind='research_case_withdrawn' AND w.entity=e.entity)"]
        params = [project]
        for word in words:
            where.append('instr('+fields+',?)>0'); params.append(word)
        if req.topic in TOPICS:
            where.append("json_extract(c.value,'$.id') LIKE ?"); params.append(req.topic+'-%')
        elif req.topic == 'other':
            for topic in TOPICS:
                where.append("json_extract(c.value,'$.id') NOT LIKE ?"); params.append(topic+'-%')
        with self.cases.runtime._transaction() as db:
            rows = db.execute("SELECT e.entity,json_extract(c.value,'$.id') AS case_id FROM lifecycle_events e,json_each(e.detail,'$.cases') c WHERE "+
                ' AND '.join(where)+" ORDER BY e.sequence DESC,c.key LIMIT 81 OFFSET ?", (*params, req.offset)).fetchall()
        checked = {}; items = []; identities = set(); consumed = 0; skipped = 0
        for row in rows[:80]:
            key = row['entity']
            if key not in checked:
                if len(checked) >= 12: break
                # Current permissions, changed source chapters and outline dependencies are checked here.
                checked[key] = self.cases.read(project, key)
            consumed += 1
            release = checked[key]
            if not release['active']:
                skipped += 1; continue
            case = next((c for c in release['cases'] if c['id'] == row['case_id']), None)
            if case is None: raise LibraryError('知识检索结果与审核版本不一致。')
            identity = digest(canonical([release['snapshot_id'], case]))
            if identity in identities: continue
            identities.add(identity)
            category = case['id'].split('-',1)[0]
            items.append({'release_id':key, 'case_id':case['id'], 'content_hash':release['content_hash'],
                'topic':category if category in TOPICS else 'other', 'mechanism':case['mechanism'][:400],
                'applicable_context':[v[:200] for v in case['applicable_context'][:3]],
                'genre_scope':[v[:100] for v in case['genre_scope'][:3]], 'counterexample':case['counterexample'][:300],
                'preview_only':True})
            if len(items) >= req.limit: break
        return {'mode':'local_reuse', 'model_calls':0, 'items':items, 'topics':TOPICS,
                'offset':req.offset, 'next_offset':req.offset+consumed if consumed<len(rows) else None,
                'skipped_inactive':skipped, 'checked_releases':len(checked), 'query_terms':words}

    def preview(self, project, request):
        choice = ResearchChoice.model_validate(request)
        full = self.cases.context(project, choice.release_id, choice.case_ids)
        selected = self.cases.context(project, choice.release_id, choice.case_ids, detail_level=choice.detail_level)
        full['selection_reason'] = selected['selection_reason'] = choice.selection_reason
        return {'mode':'local_reuse', 'model_calls':0, 'detail_level':choice.detail_level,
                'characters':len(canonical(selected)), 'full_characters':len(canonical(full)),
                'material_hash':digest(canonical(selected)), 'case_count':len(choice.case_ids),
                'boundary':'字符长度不等于计费 token；真正生成前仍会核对来源权限和完整请求预算。'}
