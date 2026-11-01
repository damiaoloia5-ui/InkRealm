"""Author setting extension of the formal library, sharing memory entity IDs."""
from datetime import datetime, timezone
import json
from typing import Annotated
from pydantic import Field
from engine.memory_contract import Contract, Id, Text
from engine.library import LibraryError, RevisionConflict
from engine.story_memory import MemoryStore
from engine.memory_readiness import MemoryReadiness
from engine.readiness_schema import invalidate
from engine.retirement_schema import retired_ids
from engine.skill_registry import canonical, digest
from engine.world_contract import WorldDocument, WorldView


class SaveWorld(Contract):
    request_id: Id
    parent_id: Id | None = None
    expected_revision: Annotated[int,Field(ge=0)]
    base_revision: Annotated[int,Field(ge=0)]
    memory_revision: Annotated[int,Field(ge=0)]
    document: WorldDocument


class SelectWorld(Contract):
    request_id: Id
    version_id: Id | None
    expected_revision: Annotated[int,Field(ge=0)]
    preview_hash: Annotated[str,Field(pattern='^[a-f0-9]{64}$')]
    note: Text
    confirmed: bool = False


class WorldStore:
    def __init__(self,library):self.library=library;self.memory=MemoryStore(library)

    @staticmethod
    def _head(db,project,branch):
        row=db.execute('SELECT revision,version_id FROM world_heads WHERE project_id=? AND branch_id=?',(project,branch)).fetchone()
        return dict(row) if row else {'revision':0,'version_id':None}

    def _read(self,db,project,branch,key):
        row=db.execute('SELECT * FROM world_versions WHERE project_id=? AND branch_id=? AND id=?',(project,branch,key)).fetchone()
        if not row:raise LibraryError('世界资料版本不属于当前作品或分支。')
        value=dict(row);document=WorldDocument.model_validate(json.loads(value.pop('payload'))).model_dump()
        if digest(canonical(document))!=value['content_hash']:raise LibraryError('世界资料哈希不符。')
        return value | {'document':document,'is_accepted_prose':False}

    def state(self,project,branch):
        with self.library.connection() as db:
            db.execute('BEGIN');book=self.memory._branch(db,project,branch);head=self._head(db,project,branch)
            return head | {'base_revision':book['active_revision'],'memory_revision':self.memory._revision(db,project,branch),
                'selected':self._read(db,project,branch,head['version_id']) if head['version_id'] else None}

    def versions(self,project,branch,offset=0):
        if type(offset)!=int or not 0<=offset<=50000:raise LibraryError('分页无效。')
        with self.library.connection() as db:
            self.memory._branch(db,project,branch)
            return [dict(r) for r in db.execute('SELECT id,parent_id,content_hash,created_at FROM world_versions WHERE project_id=? AND branch_id=? ORDER BY rowid DESC LIMIT 20 OFFSET ?',(project,branch,offset))]

    def read(self,project,branch,key):
        with self.library.connection() as db:self.memory._branch(db,project,branch);return self._read(db,project,branch,key)

    def save(self,project,branch,request):
        req=SaveWorld.model_validate(request);fingerprint=digest(canonical(req.model_dump()));encoded=canonical(req.document.model_dump())
        if len(encoded.encode('utf-8'))>2_000_000:raise LibraryError('世界资料版本超过两 MB，请拆分作品资料。')
        with self.library.connection() as db:
            db.execute('BEGIN IMMEDIATE');book=self.memory._branch(db,project,branch)
            old=db.execute('SELECT project_id,branch_id,fingerprint FROM world_versions WHERE id=?',(req.request_id,)).fetchone()
            if old:
                if tuple(old)!=(project,branch,fingerprint):raise RevisionConflict('保存请求已用于不同世界资料。')
                return self._read(db,project,branch,req.request_id)
            if (req.base_revision,req.memory_revision,req.expected_revision)!=(book['active_revision'],self.memory._revision(db,project,branch),self._head(db,project,branch)['revision']):raise RevisionConflict('正文、记忆或世界资料基准已变化。')
            if req.parent_id:self._read(db,project,branch,req.parent_id)
            db.execute('INSERT INTO world_versions VALUES (?,?,?,?,?,?,?,?,?,?,?)',(req.request_id,project,branch,req.parent_id,req.base_revision,req.memory_revision,req.expected_revision,encoded,digest(encoded),fingerprint,datetime.now(timezone.utc).isoformat()))
            return self._read(db,project,branch,req.request_id)

    def _preview(self,db,project,branch,key):
        book=self.memory._branch(db,project,branch);head=self._head(db,project,branch);memory_revision=self.memory._revision(db,project,branch)
        value=self._read(db,project,branch,key) if key else None
        cards=value['document']['cards'] if value else [];blockers=[];impacts=[];new=[];known={}
        removed=retired_ids(db,project,branch)
        for row in db.execute("SELECT id,payload FROM memory_records WHERE project_id=? AND branch_id=? AND kind='entity'",(project,branch)):
            known[row['id']]=json.loads(row['payload'])
        confirmed={c['entity_id']:c for c in cards if c['status']=='author_confirmed'}
        if value and (value['base_revision'],value['memory_revision'],value['world_revision'])!=(book['active_revision'],memory_revision,head['revision']):blockers.append('候选基准过期，须另存复核版本。')
        for card in confirmed.values():
            identifier=card['entity_id']
            if identifier in removed:blockers.append('实体已撤回：'+card['name'])
            if identifier not in known:new.append({'id':identifier,'kind':'entity','entity_type':card['entity_type'],'name':card['name']})
            elif (known[identifier]['entity_type'],known[identifier]['name'])!=(card['entity_type'],card['name']):blockers.append('实体类型或名称与稳定身份不同；别名请使用既有记忆入口：'+card['name'])
            for other in card['related_entity_ids']+[d['character_id'] for d in card['disclosures'] if d['character_id']]:
                if other in removed or other not in known and other not in confirmed:blockers.append('关联对象不存在或尚未确认：'+other)
            for d in card['disclosures']:
                if d['character_id']:
                    target=known.get(d['character_id']) or confirmed.get(d['character_id'])
                    if target and target['entity_type']!='character':blockers.append('信息接收者必须为角色。')
                if d['mode']=='known':
                    a,b=d['story'],card['story']
                    if a['axis'] is not None and b['axis'] is not None and (a['axis']!=b['axis'] or a['start']<b['start']):
                        blockers.append('已知信息早于设定成立或时间轴不同：'+card['name'])
            # Prose-derived assertions are surfaced, never relabelled or overwritten by settings.
            rows=db.execute("SELECT id,payload FROM memory_records WHERE project_id=? AND branch_id=? AND kind='assertion' AND json_extract(payload,'$.subject_id')=?",(project,branch,identifier)).fetchall()
            if rows and not card['conflict_notes']:blockers.append('此实体已有正文声明，请填写逐项影响核对说明：'+card['name'])
            impacts.extend({'entity_id':identifier,'assertion_id':r['id'],'statement':json.loads(r['payload']),'resolution_notes':card['conflict_notes']} for r in rows)
        result={'head':head,'base_revision':book['active_revision'],'memory_revision':memory_revision,'version_id':key,
            'content_hash':value['content_hash'] if value else None,'new_entities':new,'blockers':blockers,'prose_impacts':impacts,
            'boundary':'只确认作者设定及其披露条件；不生成正文证据，不改已有事实，不代表事件已经发生。'}
        return result | {'preview_hash':digest(canonical(result))}

    def preview(self,project,branch,key):
        with self.library.connection() as db:db.execute('BEGIN');return self._preview(db,project,branch,key)

    def select(self,project,branch,request):
        req=SelectWorld.model_validate(request);fingerprint=digest(canonical(req.model_dump()))
        if not req.confirmed:raise LibraryError('须明确确认作者设定和影响。')
        with self.library.connection() as db:
            db.execute('BEGIN IMMEDIATE');self.memory._branch(db,project,branch)
            old=db.execute('SELECT * FROM world_selections WHERE request_id=?',(req.request_id,)).fetchone()
            if old:
                if (old['project_id'],old['branch_id'],old['fingerprint'])!=(project,branch,fingerprint):raise RevisionConflict('确认请求标识冲突。')
                return dict(old)
            preview=self._preview(db,project,branch,req.version_id)
            if preview['head']['revision']!=req.expected_revision or preview['preview_hash']!=req.preview_hash:raise RevisionConflict('世界资料影响预览已变化。')
            if preview['blockers']:raise LibraryError('不能确认：'+'；'.join(preview['blockers']))
            new=preview['new_entities']
            # Batch identity creation and setting selection share the formal-library transaction.
            revision=preview['memory_revision']
            for offset in range(0,len(new),256):
                self.memory.apply_delta(project,branch,{'schema_version':'0.1.0','request_id':digest(req.request_id+str(offset))[:32],
                    'base_revision':preview['base_revision'],'expected_memory_revision':revision,'records':new[offset:offset+256]},author_confirmed=True,_db=db)
                revision+=1
            world_revision=req.expected_revision+1
            db.execute('INSERT INTO world_selections VALUES (?,?,?,?,?,?,?,?)',(req.request_id,project,branch,world_revision,req.version_id,fingerprint,req.note,datetime.now(timezone.utc).isoformat()))
            db.execute('INSERT INTO world_heads VALUES (?,?,?,?) ON CONFLICT(project_id,branch_id) DO UPDATE SET revision=excluded.revision,version_id=excluded.version_id',(project,branch,world_revision,req.version_id))
            invalidate(db,project,branch,revision=preview['base_revision'],memory_revision=revision,dirty_from=1,cause='author_world_setting',source_ref=req.request_id)
            return dict(db.execute('SELECT * FROM world_selections WHERE request_id=?',(req.request_id,)).fetchone())

    @staticmethod
    def _at(story,narrative,view):
        if (narrative['chapter'],narrative['scene'])>(view.narrative.chapter,view.narrative.scene):return False
        return (story['axis'] is not None and view.story_axis==story['axis'] and view.story_at is not None
            and story['start']<=view.story_at and (story['end'] is None or view.story_at<story['end']))

    def projection(self,project,branch,request,entity_ids=None):
        view=WorldView.model_validate(request);state=self.state(project,branch);cards=state['selected']['document']['cards'] if state['selected'] else []
        with self.library.connection() as db:removed=retired_ids(db,project,branch)
        visible=[]
        for card in cards:
            if card['status']!='author_confirmed' or card['entity_id'] in removed or entity_ids is not None and card['entity_id'] not in entity_ids:continue
            if view.policy=='author':visible.append(card);continue
            for disclosure in card['disclosures']:
                if (disclosure['audience']==view.policy and disclosure['character_id']==view.character_id
                    and disclosure['mode']!='unknown' and self._at(disclosure['story'],disclosure['narrative'],view)):
                    visible.append({'entity_id':card['entity_id'],'mode':disclosure['mode'],'text':disclosure['visible_text'],
                        'acquisition':disclosure['acquisition'],'source_kind':'author_confirmed_setting_not_prose','story':disclosure['story'],'narrative':disclosure['narrative']})
        return {'policy':view.policy,'items':visible,'absence_means':'unknown_not_false'}

    def context(self,project,branch,query,entity_ids,actions):
        state=self.state(project,branch)
        if not state['version_id']:return None
        view={'policy':'author' if query['policy']=='author_audit' else 'character','character_id':query['character_id'],
            'story_axis':query['story_axis'],'story_at':query['story_at'],'narrative':query['narrative']}
        projection=self.projection(project,branch,view,entity_ids)
        if view['policy']=='author':
            checked=WorldView.model_validate(view)
            projection['items']=[c | {'temporal_status':'active' if self._at(c['story'],c['narrative'],checked) else 'unknown'}
                for c in projection['items'] if c['story']['axis'] is None or self._at(c['story'],c['narrative'],checked)]
            for card in projection['items']:
                if card['temporal_status']=='active' and card['rule'] and set(card['rule']['forbidden_action_tags'])&set(actions):raise LibraryError('动作标签违反作者确认的世界规则：'+card['name'])
        return {'revision':state['revision'],'version_id':state['version_id'],'projection':projection}
