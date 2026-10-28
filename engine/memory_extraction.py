"""Bounded source extraction proposals, separate from accepted story memory."""
from dataclasses import dataclass
import hashlib
import json
from typing import Annotated
import uuid

from pydantic import Field, ValidationError

from engine.memory_contract import Contract, Record, Evidence, Id, Text, Tick
from engine.library import LibraryError, RevisionConflict
from engine.story_memory import MemoryStore
from engine.retirement_schema import retired_ids
from engine.skill_registry import SkillError, canonical


class EntitySource(Contract):
    entity_id: Id
    evidence: Evidence


class MemoryCandidate(Contract):
    records: Annotated[list[Record],Field(max_length=128)]
    entity_sources: Annotated[list[EntitySource],Field(max_length=128)]
    unresolved: Annotated[list[Text],Field(max_length=64)]


class MemoryOutput(Contract):
    memory_candidate: MemoryCandidate


class ExtractionRange(Contract):
    start: Tick
    end: Tick
    text: Annotated[str, Field(min_length=1, max_length=30000)]


class ScopeRecord(Contract):
    proposal_id: Id
    project_id: Id
    branch_id: Id
    base_revision: Tick
    memory_revision: Tick
    chapter_id: Id
    version_id: Id
    text_hash: Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')]
    chapter_position: Annotated[int, Field(ge=1)]
    ranges: Annotated[list[ExtractionRange], Field(min_length=1, max_length=32)]
    existing_records: Annotated[list[Record], Field(max_length=128)]
    source_text: Annotated[str, Field(min_length=1, max_length=200000)]


@dataclass(frozen=True)
class ExtractionScope:
    encoded: str

    def __post_init__(self):
        try:
            data=ScopeRecord.model_validate(json.loads(self.encoded))
        except (ValidationError, ValueError, TypeError) as exc:
            raise LibraryError('提取快照结构无效。') from exc
        previous=total=0
        for span in data.ranges:
            if not previous<=span.start<span.end<=len(data.source_text) or data.source_text[span.start:span.end]!=span.text:
                raise LibraryError('提取快照选区与正文不符。')
            previous=span.end
            total+=span.end-span.start
        if total>30000 or hashlib.sha256(data.source_text.encode('utf-8')).hexdigest()!=data.text_hash:
            raise LibraryError('提取快照内容哈希或范围上限无效。')

    @property
    def record(self): return json.loads(self.encoded)

    def inputs(self):
        data=self.record
        return {key:data[key] for key in ('proposal_id','project_id','branch_id','base_revision','memory_revision',
            'chapter_id','version_id','text_hash','chapter_position','ranges','existing_records')}

    def validate(self, candidate):
        data=self.record
        records=[item.model_dump() for item in candidate.records]
        new={item['id']:item for item in records}
        existing={item['id']:item for item in data['existing_records']}
        if len(new)!=len(records) or set(new).intersection(existing):
            raise SkillError('提取候选标识重复或试图覆盖已有记录。')
        def anchor(evidence):
            if (evidence['chapter_id']!=data['chapter_id'] or evidence['version_id']!=data['version_id'] or
                    evidence['text_hash']!=data['text_hash']):
                raise SkillError('提取证据不属于本次固定章节版本。')
            start,end=evidence['start'],evidence['end']
            if not any(span['start']<=start<end<=span['end'] for span in data['ranges']):
                raise SkillError('提取证据超出本次授权阅读范围。')
            if data['source_text'][start:end]!=evidence['exact_quote']:
                raise SkillError('提取证据原句不匹配。')
        entity_sources={item.entity_id:item.evidence.model_dump() for item in candidate.entity_sources}
        entities={item['id'] for item in records if item['kind']=='entity'}
        if len(entity_sources)!=len(candidate.entity_sources) or set(entity_sources)!=entities:
            raise SkillError('每个新实体都需要且只能有一条来源；不能凭空建立人物或道具。')
        impacts=[]
        for item in records:
            if item['kind']=='entity':
                anchor(entity_sources[item['id']])
            else:
                anchor(item['evidence'])
                if item['narrative']['chapter']!=data['chapter_position']:
                    raise SkillError('提取的叙述章节位置不匹配。')
            if item['kind']=='assertion' and item['review_status']!='proposed':
                raise SkillError('模型提取只能生成 proposed 声明，不能自行确认事实。')
            for relation, reference, allowed in MemoryStore._references(item):
                if reference is None: continue
                target=new.get(reference) or existing.get(reference)
                if not target or target['kind'] not in allowed:
                    raise SkillError('提取引用缺少已给出的同作品记录或引用类型不匹配。')
                if relation in ('character_id','speaker_id') and target['entity_type']!='character':
                    raise SkillError('认知/说话人引用必须是角色。')
                if relation in ('closures','after_events') and reference in new:
                    raise SkillError('结束对象和先行事件必须来自之前的记忆版本。')
            if item['kind']=='knowledge' and item['mode']=='known':
                target=new.get(item['assertion_id']) or existing[item['assertion_id']]
                if target['claim_mode'] not in ('objective','author_setting'):
                    raise SkillError('人物信念、传闻、预测不能提取为已知客观事实。')
            tags=[]
            if item['kind']=='entity': tags.append('new_entity')
            if item['kind']=='knowledge': tags.append('character_knowledge_change')
            if item['kind']=='event' and item['closures']: tags.append('closes_prior_state')
            if item['kind']=='assertion' and item['claim_mode'] in ('objective','author_setting'):
                tags.append('objective_claim_pending_confirmation')
            if tags: impacts.append({'record_id':item['id'],'review_tags':tags})
        return {'proposal_id':data['proposal_id'],'base_revision':data['base_revision'],
            'memory_revision':data['memory_revision'],'source_hash':data['text_hash'],
            'high_impact':impacts,'unresolved':candidate.unresolved,'acceptance_allowed':False,
            'semantic_status':'not_verified'}


class MemoryExtractor:
    def __init__(self, library):
        self.library=library
        self.memory=MemoryStore(library)

    def prepare(self, project_id, branch_id, chapter_id, version_id, *, ranges=None, existing_ids=()):
        if (not isinstance(existing_ids,(list,tuple)) or len(existing_ids)>128 or
                any(not isinstance(key,str) for key in existing_ids) or len(set(existing_ids))!=len(existing_ids)):
            raise LibraryError('旧记忆范围最多 128 个不重复标识。')
        with self.library.connection() as db:
            db.execute('BEGIN')
            project=self.memory._branch(db,project_id,branch_id)
            chapter=self.library.chapter(db,project_id,chapter_id)
            version=db.execute('SELECT * FROM versions WHERE project_id=? AND chapter_id=? AND id=?',
                               (project_id,chapter_id,version_id)).fetchone()
            if not version: raise LibraryError('提取源版本不属于该章节。')
            text=self.library.read_blob(project_id,version['content_hash']).decode('utf-8')
            if not text or len(text)>200000:
                raise LibraryError('提取需要非空、20 万字符内的单章版本。')
            spans=[{'start':0,'end':len(text)}] if ranges is None else ranges
            if not isinstance(spans,list) or not 1<=len(spans)<=32:
                raise LibraryError('提取范围须为 1–32 个不重叠选区。')
            previous=0
            selected=[]
            for span in spans:
                if not isinstance(span,dict) or set(span)!={'start','end'}:
                    raise LibraryError('提取选区字段无效。')
                start,end=span['start'],span['end']
                if type(start) is not int or type(end) is not int or not previous<=start<end<=len(text):
                    raise LibraryError('提取选区重叠、越界或未按原文排序。')
                selected.append({'start':start,'end':end,'text':text[start:end]})
                previous=end
            if sum(span['end']-span['start'] for span in selected)>30000:
                raise LibraryError('单次最多提取 3 万字符，请缩小范围，不自动截断。')
            existing=[]
            retired=retired_ids(db,project_id,branch_id)
            evidence_cache={version['content_hash']:text}
            for identifier in existing_ids:
                self.library.identifier(identifier)
                if identifier in retired: raise LibraryError('已撤回记忆不能进入提取上下文。')
                row=db.execute('SELECT payload FROM memory_records WHERE project_id=? AND branch_id=? AND id=?',
                               (project_id,branch_id,identifier)).fetchone()
                if not row: raise LibraryError('所选旧记忆不属于本作品/分支。')
                item=json.loads(row['payload'])
                self.memory._evidence(db,project_id,item,project['active_revision'],
                    require_accepted=not (item['kind']=='assertion' and item['review_status']=='proposed'),cache=evidence_cache)
                existing.append(item)
            record={'proposal_id':uuid.uuid4().hex,'project_id':project_id,'branch_id':branch_id,
                'base_revision':project['active_revision'],'memory_revision':self.memory._revision(db,project_id,branch_id),
                'chapter_id':chapter_id,'version_id':version_id,'text_hash':version['content_hash'],
                'chapter_position':chapter['position'],'ranges':selected,'existing_records':existing,'source_text':text}
            return ExtractionScope(canonical(record))

    def recheck(self, scope):
        data=scope.record
        current=self.prepare(data['project_id'],data['branch_id'],data['chapter_id'],data['version_id'],
            ranges=[{'start':s['start'],'end':s['end']} for s in data['ranges']],
            existing_ids=[item['id'] for item in data['existing_records']]).record
        if any(current[key]!=data[key] for key in data if key!='proposal_id'):
            raise RevisionConflict('正文、旧记忆或提取范围已变化，请重新提取/审查。')
        return True

    def accept(self, scope, raw, *, selected_ids, confirm_assertion_ids=(), author_confirmed=False):
        if author_confirmed is not True:
            raise LibraryError('记忆提议必须由作者明确选择与确认。')
        try:
            output=MemoryOutput.model_validate(raw)
            scope.validate(output.memory_candidate)
        except (ValidationError,SkillError) as exc:
            raise LibraryError('记忆提议未通过来源或结构校验。') from exc
        candidate=output.memory_candidate
        if candidate.unresolved:
            raise LibraryError('仍有未解决歧义，不能直接接受此提议。')
        records={item.id:item.model_dump() for item in candidate.records}
        if (not isinstance(selected_ids,list) or not selected_ids or
                any(not isinstance(key,str) for key in selected_ids) or
                not isinstance(confirm_assertion_ids,(list,tuple)) or
                any(not isinstance(key,str) for key in confirm_assertion_ids) or
                len(set(confirm_assertion_ids))!=len(confirm_assertion_ids) or len(set(selected_ids))!=len(selected_ids) or
                not set(selected_ids).issubset(records) or not set(confirm_assertion_ids).issubset(selected_ids)):
            raise LibraryError('选择的记录或确认声明不属于本次提议。')
        for identifier in confirm_assertion_ids:
            item=records[identifier]
            if item['kind']!='assertion' or item['claim_mode'] in ('inference','plan'):
                raise LibraryError('推断/计划不能升级为已确认事实。')
            item['review_status']='confirmed'
        data=scope.record
        payload={'schema_version':'0.1.0','request_id':data['proposal_id'],'base_revision':data['base_revision'],
             'expected_memory_revision':data['memory_revision'],'records':[records[key] for key in selected_ids]}
        with self.library.connection() as db:
            old=db.execute('SELECT 1 FROM memory_batches WHERE project_id=? AND branch_id=? AND request_id=?',
                           (data['project_id'],data['branch_id'],data['proposal_id'])).fetchone()
        if old:
            # The existing transaction checks the exact payload fingerprint; this
            # is a historical receipt, not a fresh readiness claim.
            return self.memory.apply_delta(data['project_id'],data['branch_id'],payload,author_confirmed=True)
        self.recheck(scope)
        # Entity provenance is in this proposal; even an entity-only acceptance
        # must require the source chapter to be accepted at the frozen revision.
        with self.library.connection() as db:
            head=db.execute('SELECT version_id FROM acceptance_events WHERE project_id=? AND chapter_id=? '
                'AND revision<=? ORDER BY revision DESC LIMIT 1',(data['project_id'],data['chapter_id'],data['base_revision'])).fetchone()
            if not head or head['version_id']!=data['version_id']:
                raise RevisionConflict('记忆提议来源尚未成为该修订的正式正文。')
        return self.memory.apply_delta(data['project_id'],data['branch_id'],payload,author_confirmed=True)
