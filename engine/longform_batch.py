"""Sequential working branches preserve original coordinates, edits and review coverage."""
from datetime import datetime, timezone
from contextlib import nullcontext
import json
from typing import Annotated, Literal
import uuid

from pydantic import Field, model_serializer
from engine.documents import DocumentStore
from engine.library import LibraryError, RevisionConflict, IntegrityError
from engine.memory_contract import Contract, Id, Text
from engine.skill_registry import canonical, digest

Hash=Annotated[str,Field(pattern=r'^[0-9a-f]{64}$')]
Position=Annotated[int,Field(ge=0,le=10000000)]


class ProtectedSpan(Contract):
    start: Position
    end: Position
    exact_quote: Annotated[str,Field(min_length=1,max_length=20000)]


class BatchSource(Contract):
    document_id: Id
    version_id: Id
    source_hash: Hash
    protected: Annotated[list[ProtectedSpan],Field(max_length=100)]=[]


class BatchPlan(Contract):
    request_id: Id
    title: Annotated[str,Field(min_length=1,max_length=200)]
    sources: Annotated[list[BatchSource],Field(min_length=1,max_length=200)]
    chunk_characters: Annotated[int,Field(ge=256,le=20000)]=6000
    text_type: Literal['novel','essay','commentary','exposition']='novel'
    mode: Literal['style_preserving','structure']='style_preserving'
    goals: Annotated[list[Text],Field(min_length=1,max_length=32)]
    confirmed: bool


class BatchCommand(Contract):
    request_id: Id
    expected_revision: Annotated[int,Field(ge=0)]
    confirmed: bool


class BlockPatch(Contract):
    start: Position
    end: Position
    exact_quote: Annotated[str,Field(max_length=80000)]
    replacement: Annotated[str,Field(max_length=80000)]


class BatchEdit(BatchCommand):
    block_id: Id
    source_hash: Hash
    patches: Annotated[list[BlockPatch],Field(min_length=1,max_length=128)]
    note: Text


class BatchReview(BatchCommand):
    block_id: Id
    reviewed_hash: Hash
    context_hash: Hash
    meaning_checked: bool
    seams_checked: bool
    constraints_checked: bool
    note: Text
    resolutions: dict[str,Text] = Field(default_factory=dict)

    @model_serializer(mode='wrap')
    def compatible_payload(self,handler):
        value=handler(self)
        if not self.resolutions: value.pop('resolutions',None)
        return value


class BatchMove(BatchCommand):
    block_id: Id
    before_block_id: Id | None
    note: Text


class BatchAccept(BatchCommand):
    assembly_hash: Hash
    overall_checked: bool
    note: Text


def _now(): return datetime.now(timezone.utc).isoformat()


def split_ranges(text, target, protected):
    """Partition code points exactly; prefer paragraph ends, never split protected spans."""
    spans=[];start=0
    while start<len(text):
        end=min(start+target,len(text))
        if end<len(text):
            newline=text.rfind('\n',start+target//2,end)
            if newline>=0: end=newline+1
            for span in protected:
                if span['start']<end<span['end']: end=span['end']
            if end<len(text) and text[end-1:end+1]=='\r\n': end+=1
        spans.append((start,end));start=end
    return spans


class LongformBatch:
    def __init__(self,library):
        self.library=library;self.documents=DocumentStore(library)

    def create(self,project,request):
        req=BatchPlan.model_validate(request);payload=req.model_dump();fingerprint=digest(canonical(payload))
        if not req.confirmed: raise LibraryError('请确认来源版本、处理顺序、范围和目标。')
        if len({s.document_id for s in req.sources})!=len(req.sources): raise LibraryError('同一批次不能重复处理同一文档。')
        with self.library.connection() as db:
            db.execute('BEGIN IMMEDIATE');self.library.project(db,project)
            old=db.execute('SELECT * FROM longform_batches WHERE id=?',(req.request_id,)).fetchone()
            if old:
                if old['project_id']!=project or old['fingerprint']!=fingerprint: raise RevisionConflict('批次标识已用于不同来源或配置。')
                return {'id':req.request_id}
            sources=[];blocks=[];total=0;previous_position=0
            for item in req.sources:
                source=self.documents._source(db,project,item.document_id,item.version_id)
                if source['source_hash']!=item.source_hash: raise RevisionConflict('批次来源 hash 不符。')
                if source['chapter_id']:
                    if req.text_type!='novel': raise LibraryError('小说章节须按小说处理。')
                    chapter=self.library.chapter(db,project,source['chapter_id'])
                    head=db.execute('SELECT version_id FROM chapter_heads WHERE project_id=? AND chapter_id=?',(project,source['chapter_id'])).fetchone()
                    if not head or head['version_id']!=item.version_id: raise LibraryError('多章精修须固定当前正式版本。')
                    if chapter['position']<=previous_position: raise LibraryError('小说章节必须按章位顺序处理。')
                    previous_position=chapter['position'];source['position']=chapter['position']
                if not source['text']: raise LibraryError('空文档没有可精修范围。')
                total+=len(source['text'])
                if total>5000000: raise LibraryError('单批次最多五百万字符，请分批处理。')
                self.documents._spans(source['text'],item.protected)
                protected=[s.model_dump() for s in item.protected]
                for start,end in split_ranges(source['text'],req.chunk_characters,protected):
                    blocks.append({'id':digest(canonical([req.request_id,item.document_id,start,end]))[:32],
                        'document_id':item.document_id,'start':start,'end':end,
                        'original_hash':digest(source['text'][start:end]),
                        'protected':[{'start':s['start']-start,'end':s['end']-start,'exact_quote':s['exact_quote']}
                            for s in protected if start<=s['start']<s['end']<=end]})
                if len(blocks)>5000: raise LibraryError('单批次最多五千块，未截断剩余正文。')
                source.pop('text');sources.append((item,source))
            stored={'request':payload,'blocks':blocks,'structural_index_only':True}
            db.execute('INSERT INTO longform_batches VALUES (?,?,?,?,?)',(req.request_id,project,canonical(stored),fingerprint,_now()))
            for item,source in sources:
                db.execute('INSERT INTO longform_sources VALUES (?,?,?,?,?,?)',
                    (req.request_id,project,item.document_id,item.version_id,item.source_hash,canonical(source)))
            return {'id':req.request_id}

    def _state(self,db,project,batch_id):
        row=db.execute('SELECT * FROM longform_batches WHERE project_id=? AND id=?',(project,batch_id)).fetchone()
        if not row: raise LibraryError('精修批次不属于本作品。')
        stored=json.loads(row['payload']);plan=stored['request']
        if digest(canonical(plan))!=row['fingerprint']: raise IntegrityError('批次配置指纹不符。')
        sources={};originals={};stale=[]
        for item in db.execute('SELECT * FROM longform_sources WHERE project_id=? AND batch_id=?',(project,batch_id)):
            source=json.loads(item['payload']);sources[item['document_id']]={**source,'version_id':item['version_id']}
            originals[item['document_id']]=self.library.read_blob(project,item['content_hash']).decode('utf-8')
            current=self.documents._source(db,project,item['document_id'],item['version_id'])
            if any(current[key]!=source[key] for key in ('source_hash','source_revision')): stale.append(item['document_id'])
            if source['chapter_id']:
                head=db.execute('SELECT version_id FROM chapter_heads WHERE project_id=? AND chapter_id=?',(project,source['chapter_id'])).fetchone()
                position=self.library.chapter(db,project,source['chapter_id'])['position']
                if not head or head['version_id']!=item['version_id'] or position!=source['position']: stale.append(item['document_id'])
        blocks=[]
        for entry in stored['blocks']:
            text=originals[entry['document_id']][entry['start']:entry['end']]
            if digest(text)!=entry['original_hash']: raise IntegrityError('批次原块 hash 不符。')
            blocks.append({**entry,'text':text,'content_hash':digest(text),'review':None,'edited':False,'model_traces':[],'warnings':[]})
        revision=0
        for event in db.execute('SELECT * FROM longform_events WHERE batch_id=? ORDER BY revision',(batch_id,)):
            if event['revision']!=revision+1: raise IntegrityError('批次事件序列断裂。')
            revision+=1;p=json.loads(event['payload']);kind=event['kind']
            if digest(canonical(p['request']))!=event['fingerprint']: raise IntegrityError('批次事件指纹不符。')
            index=next((i for i,b in enumerate(blocks) if b['id']==p['request']['block_id']),None)
            if index is None: raise IntegrityError('批次事件引用未知文本块。')
            if kind=='edit':
                text=self.library.read_blob(project,event['content_hash']).decode('utf-8')
                blocks[index].update(text=text,content_hash=event['content_hash'],protected=p['protected'],edited=True)
                if p.get('model'):
                    blocks[index]['model_traces'].append(p['model'])
                    blocks[index]['warnings'].extend(p['model']['warnings'])
                for b in blocks[index:]: b['review']=None
            elif kind=='move':
                moving=blocks.pop(index);before=p['request']['before_block_id']
                target=next((i for i,b in enumerate(blocks) if b['id']==before),len(blocks)) if before else next(
                    (i+1 for i in range(len(blocks)-1,-1,-1) if blocks[i]['document_id']==moving['document_id']),0)
                blocks.insert(target,moving)
                for b in blocks[min(index,target):]: b['review']=None
            elif kind=='review': blocks[index]['review']=p['request']
            else: raise IntegrityError('不支持的批次历史事件。')
        accepted=db.execute('SELECT * FROM longform_acceptances WHERE batch_id=?',(batch_id,)).fetchone()
        assembled={doc:''.join(b['text'] for b in blocks if b['document_id']==doc) for doc in sources}
        assembly_hash=digest(canonical([{ 'document_id':s['document_id'],'content_hash':digest(assembled[s['document_id']])}
            for s in plan['sources']]))
        return {'id':batch_id,'plan':plan,'sources':sources,'originals':originals,'blocks':blocks,'revision':revision,
            'stale_documents':sorted(set(stale)) if not accepted else [],'assembled':assembled,'assembly_hash':assembly_hash,
            'acceptance':json.loads(accepted['payload']) if accepted else None}

    @staticmethod
    def _context_hash(state,index):
        return digest(canonical({'batch':state['id'],'goals':state['plan']['goals'],
            'prefix':[[b['id'],b['content_hash'],b['protected']] for b in state['blocks'][:index+1]],
            'source_versions':state['plan']['sources']}))

    @staticmethod
    def _coverage(state):
        blocks=state['blocks'];reviewed=[b for b in blocks if b['review']]
        return {'total_blocks':len(blocks),'structurally_indexed':len(blocks),'reviewed':len(reviewed),
            'edited':sum(b['edited'] for b in blocks),'join_checked':len(reviewed),
            'original_characters':sum(b['end']-b['start'] for b in blocks),
            'reviewed_original_characters':sum(b['end']-b['start'] for b in reviewed),
            'complete':len(reviewed)==len(blocks) and not state['stale_documents'],
            'unreviewed_ranges':[{'document_id':b['document_id'],'block_id':b['id'],'start':b['start'],'end':b['end']}
                for b in blocks if not b['review']],
            'note':'indexed 只表示原文范围已分块；回读是作者记录，不证明模型语义核验或文学质量。接缝按当前块与前文检查。'}

    def get(self,project,batch_id):
        with self.library.connection() as db:
            db.execute('BEGIN');state=self._state(db,project,batch_id)
            return {k:v for k,v in state.items() if k not in ('originals','assembled','blocks')}|{
                'blocks':[{k:v for k,v in b.items() if k!='text'}|{'preview':b['text'][:120]} for b in state['blocks']],
                'coverage':self._coverage(state)}

    def list(self,project):
        with self.library.connection() as db:
            self.library.project(db,project)
            return [{'id':r['id'],'title':json.loads(r['payload'])['request']['title'],'created_at':r['created_at']}
                for r in db.execute('SELECT * FROM longform_batches WHERE project_id=? ORDER BY rowid DESC LIMIT 200',(project,))]

    def source_options(self,project):
        with self.library.connection() as db:
            db.execute('BEGIN');self.library.project(db,project);result=[]
            for row in db.execute('SELECT c.document_id,c.title,h.version_id FROM chapters c JOIN chapter_heads h '
                    'ON h.project_id=c.project_id AND h.chapter_id=c.id WHERE c.project_id=? AND h.version_id IS NOT NULL ORDER BY c.position',(project,)):
                source=self.documents._source(db,project,row['document_id'],row['version_id'])
                result.append({**dict(row),'document_kind':'chapter','source_hash':source['source_hash']})
            for row in db.execute('SELECT d.id AS document_id,d.title,v.id AS version_id,v.content_hash AS source_hash '
                    'FROM text_documents d JOIN document_versions v ON v.project_id=d.project_id AND v.document_id=d.id WHERE d.project_id=?',(project,)):
                result.append({**dict(row),'document_kind':'article'})
            for row in db.execute('SELECT o.document_id,d.title,o.id AS version_id,o.content_hash AS source_hash FROM longform_outputs o '
                    'JOIN longform_acceptances a ON a.batch_id=o.batch_id JOIN text_documents d ON d.id=o.document_id '
                    'WHERE o.project_id=? AND o.chapter_id IS NULL ORDER BY a.rowid',(project,)):
                result.append({**dict(row),'title':row['title']+'（批次接受稿）','document_kind':'article'})
            return result

    def block(self,project,batch_id,block_id):
        with self.library.connection() as db:
            db.execute('BEGIN');state=self._state(db,project,batch_id)
            index=self._index(state,block_id);block=state['blocks'][index]
            previous=''.join(b['text'] for b in state['blocks'][:index])[-4000:]
            following=''.join(state['originals'][b['document_id']][b['start']:b['end']] for b in state['blocks'][index+1:])[:4000]
            return {**block,'context_hash':self._context_hash(state,index),'revision':state['revision'],
                'previous_working_context':previous,'following_original_context':following,
                'context_note':'前文是工作分支，后文是只读原稿；都不自动变成人物当时已知事实。',
                'can_process':not state['stale_documents'] and not state['acceptance'] and all(b['review'] for b in state['blocks'][:index])}

    @staticmethod
    def _index(state,block_id):
        index=next((i for i,b in enumerate(state['blocks']) if b['id']==block_id),None)
        if index is None: raise LibraryError('文本块不属于当前批次。')
        return index

    def _command(self,db,project,batch_id,req):
        if not req.confirmed: raise LibraryError('请确认本次工作分支操作。')
        encoded=canonical(req.model_dump());fp=digest(encoded)
        old=db.execute('SELECT * FROM longform_events WHERE request_id=?',(req.request_id,)).fetchone()
        if old:
            if (old['project_id'],old['batch_id'],old['fingerprint'])!=(project,batch_id,fp): raise RevisionConflict('批次请求标识已用于不同操作。')
            return None,{'request_id':req.request_id,'revision':old['revision']}
        state=self._state(db,project,batch_id)
        if state['acceptance']: raise LibraryError('批次已经接受，不能改写历史；请以新版本另建批次。')
        if state['stale_documents']: raise RevisionConflict('正式来源已变化，工作分支可导出但不能继续沿用旧基准。')
        if state['revision']!=req.expected_revision: raise RevisionConflict('工作分支已变化，请刷新后重新回读。')
        if state['revision']>=10000: raise LibraryError('单批次历史已达上限，请导出后另建批次。')
        return state,None

    def _event(self,db,project,state,kind,req,**extra):
        content_hash=extra.pop('content_hash',None);revision=state['revision']+1
        db.execute('INSERT INTO longform_events VALUES (?,?,?,?,?,?,?,?,?)',
            (req.request_id,state['id'],project,revision,kind,canonical({'request':req.model_dump(),**extra}),
             content_hash,digest(canonical(req.model_dump())),_now()))
        return {'request_id':req.request_id,'revision':revision}

    def edit(self,project,batch_id,request,*,_db=None,_model=None):
        req=BatchEdit.model_validate(request)
        with (self.library.connection() if _db is None else nullcontext(_db)) as db:
            if _db is None: db.execute('BEGIN IMMEDIATE')
            state,old=self._command(db,project,batch_id,req)
            if old:return old
            index=self._index(state,req.block_id);block=state['blocks'][index]
            if any(not b['review'] for b in state['blocks'][:index]): raise LibraryError('请先完成前块回读，再顺序处理当前块。')
            if block['content_hash']!=req.source_hash: raise RevisionConflict('块原文 hash 已变化。')
            patches=sorted(req.patches,key=lambda p:(p.start,p.end));previous=-1;seen=set()
            for p in patches:
                if p.start>p.end or p.end>len(block['text']) or p.start<previous or (p.start,p.end) in seen or block['text'][p.start:p.end]!=p.exact_quote:
                    raise LibraryError('块补丁越界、重叠、重复或原句不匹配。')
                seen.add((p.start,p.end));previous=p.end
                for protected in block['protected']:
                    if max(p.start,protected['start'])<min(p.end,protected['end']) or (p.start==p.end and protected['start']<p.start<protected['end']):
                        raise LibraryError('补丁触及受保护原文。')
            text=block['text']
            for p in reversed(patches):text=text[:p.start]+p.replacement+text[p.end:]
            if len(text)>80000: raise LibraryError('单块工作稿最多八万字符。')
            if text==block['text']: raise LibraryError('内容没有变化，可以直接回读保留原文。')
            protected=[]
            for span in block['protected']:
                shift=sum(len(p.replacement)-(p.end-p.start) for p in patches if p.end<=span['start'])
                protected.append({**span,'start':span['start']+shift,'end':span['end']+shift})
            content_hash=self.library.write_blob(project,text.encode())
            extra={'model':_model} if _model is not None else {}
            return self._event(db,project,state,'edit',req,content_hash=content_hash,protected=protected,**extra)

    def review(self,project,batch_id,request):
        req=BatchReview.model_validate(request)
        if not all((req.meaning_checked,req.seams_checked,req.constraints_checked)): raise LibraryError('须回读原意、前文接缝与原稿约束；未核验不能标完成。')
        with self.library.connection() as db:
            db.execute('BEGIN IMMEDIATE');state,old=self._command(db,project,batch_id,req)
            if old:return old
            index=self._index(state,req.block_id);block=state['blocks'][index]
            if any(not b['review'] for b in state['blocks'][:index]): raise LibraryError('须先完成前块回读。')
            if (req.reviewed_hash,req.context_hash)!=(block['content_hash'],self._context_hash(state,index)): raise RevisionConflict('回读正文或前文上下文已变化。')
            if block['review']: raise LibraryError('本块已有当前有效回读记录。')
            if set(req.resolutions)!={w['code'] for w in block['warnings']}: raise LibraryError('须逐项记录模型未决问题和原意风险的处理说明。')
            return self._event(db,project,state,'review',req)

    def move(self,project,batch_id,request):
        req=BatchMove.model_validate(request)
        with self.library.connection() as db:
            db.execute('BEGIN IMMEDIATE');state,old=self._command(db,project,batch_id,req)
            if old:return old
            if state['plan']['mode']!='structure': raise LibraryError('只有明确选择结构调整的批次能移动文本块。')
            index=self._index(state,req.block_id);block=state['blocks'][index]
            if req.before_block_id==req.block_id: raise LibraryError('不能把文本块移动到自身之前。')
            if req.before_block_id is not None:
                target=self._index(state,req.before_block_id)
                if state['blocks'][target]['document_id']!=block['document_id']: raise LibraryError('不能跨文档移动文本块。')
                if target==index+1: raise LibraryError('文本块已经在目标位置。')
            elif not any(b['document_id']==block['document_id'] for b in state['blocks'][index+1:]): raise LibraryError('文本块已经在文档末尾。')
            return self._event(db,project,state,'move',req)

    def export(self,project,batch_id):
        with self.library.connection() as db:
            db.execute('BEGIN');state=self._state(db,project,batch_id);coverage=self._coverage(state)
            return {'batch_id':batch_id,'revision':state['revision'],'assembly_hash':state['assembly_hash'],
                'status':'accepted' if state['acceptance'] else 'reviewed_working_draft' if coverage['complete'] else 'partial_working_draft',
                'coverage':coverage,'stale_documents':state['stale_documents'],
                'documents':[{'document_id':s['document_id'],'source_version':s['version_id'],
                    'content_hash':digest(state['assembled'][s['document_id']]),'text':state['assembled'][s['document_id']]}
                    for s in state['plan']['sources']]}

    def accept(self,project,batch_id,request,*,model_guard=None):
        req=BatchAccept.model_validate(request)
        if not req.confirmed or not req.overall_checked: raise LibraryError('批次接受须确认整体回读与覆盖范围。')
        fingerprint=digest(canonical(req.model_dump()))
        with self.library.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            old=db.execute('SELECT * FROM longform_acceptances WHERE request_id=?',(req.request_id,)).fetchone()
            if old:
                if (old['project_id'],old['batch_id'],old['fingerprint'])!=(project,batch_id,fingerprint): raise RevisionConflict('批次接受请求已用于不同操作。')
                return json.loads(old['payload'])
            state=self._state(db,project,batch_id)
            if state['acceptance']: raise LibraryError('本批次已经接受。')
            if state['revision']!=req.expected_revision or state['assembly_hash']!=req.assembly_hash or state['stale_documents']:
                raise RevisionConflict('批次、正式稿或整体回读内容已变化。')
            if not self._coverage(state)['complete']: raise LibraryError('仍有未回读范围，不能把部分精修稿作为完整批次接受。')
            traces=[t for b in state['blocks'] for t in b['model_traces']]
            if traces:
                if model_guard is None: raise LibraryError('含模型候选的批次须通过模型来源复核后接受。')
                model_guard(state,traces)
            outputs=[];current_revision=self.library.project(db,project)['active_revision']
            for source in state['plan']['sources']:
                doc=source['document_id'];basis=state['sources'][doc];text=state['assembled'][doc];content_hash=self.library.write_blob(project,text.encode())
                if content_hash==source['source_hash']:
                    outputs.append({'document_id':doc,'version_id':source['version_id'],'content_hash':content_hash,'unchanged':True});continue
                output_id=uuid.uuid4().hex;chapter=basis['chapter_id'];version=output_id if chapter else None
                if chapter:
                    db.execute('INSERT INTO versions VALUES (?,?,?,?,?,?,?,?)',
                        (version,project,chapter,source['version_id'],content_hash,'candidate','longform-working-branch',_now()))
                db.execute('INSERT INTO longform_outputs VALUES (?,?,?,?,?,?,?,?)',
                    (output_id,batch_id,project,doc,source['version_id'],content_hash,chapter,version))
                if chapter:
                    def guard(_db,bound):
                        if bound['batch_id']!=batch_id or bound['chapter_version_id']!=version: raise LibraryError('批次来源归属不符。')
                    receipt=self.library._change_head(project,chapter,'accept',version,current_revision,source['version_id'],content_hash,
                        {'decision':'approved','reviewer':'author','reviewed_hash':content_hash,'batch_id':batch_id,'note':req.note},
                        digest(canonical([req.request_id,doc]))[:32],True,batch_guard=guard,_db=db)
                    current_revision=receipt['revision']
                else:
                    db.execute('UPDATE text_documents SET active_revision=active_revision+1 WHERE project_id=? AND id=?',(project,doc))
                outputs.append({'document_id':doc,'version_id':output_id,'content_hash':content_hash,'unchanged':False})
            receipt={'batch_id':batch_id,'request_id':req.request_id,'outputs':outputs,'assembly_hash':state['assembly_hash'],
                'coverage':self._coverage(state),'review':req.model_dump(),'manuscript_revision':current_revision}
            db.execute('INSERT INTO longform_acceptances VALUES (?,?,?,?,?,?)',(req.request_id,batch_id,project,fingerprint,canonical(receipt),_now()))
            return receipt
