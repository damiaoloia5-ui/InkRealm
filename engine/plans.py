"""Immutable planning versions and explicit author selection, separate from canon."""
import copy
from contextlib import nullcontext
from datetime import datetime, timezone
import json

from pydantic import ValidationError
from engine.library import LibraryError, RevisionConflict, IntegrityError
from engine.plan_contract import PlanContent, narrative_view
from engine.story_memory import MemoryStore
from engine.skill_registry import canonical, digest


class PlanStore:
    def __init__(self, library):
        self.library=library
        self.memory=MemoryStore(library)

    @staticmethod
    def _head(db, project_id, branch_id):
        row=db.execute('SELECT revision,version_id FROM plan_heads WHERE project_id=? AND branch_id=?',
                       (project_id,branch_id)).fetchone()
        return dict(row) if row else {'revision':0,'version_id':None}

    @staticmethod
    def _revision(value):
        if type(value) is not int or value<0: raise LibraryError('规划修订须为非负整数。')

    def _read(self, db, project_id, branch_id, version_id):
        self.library.identifier(version_id)
        row=db.execute('SELECT * FROM plan_versions WHERE project_id=? AND branch_id=? AND id=?',
                       (project_id,branch_id,version_id)).fetchone()
        if not row: raise LibraryError('规划版本不属于作品/分支。')
        try:
            content=PlanContent.model_validate(json.loads(row['payload'])).model_dump()
        except (ValidationError,ValueError) as exc:
            raise IntegrityError('规划内容结构损坏。') from exc
        if digest(canonical(content))!=row['content_hash']: raise IntegrityError('规划内容哈希不符。')
        return {**{key:row[key] for key in row.keys() if key!='payload'},'content':content,
            'narrative_view':narrative_view(content),'is_canon':False}

    def state(self, project_id, branch_id):
        with self.library.connection() as db:
            db.execute('BEGIN')
            project=self.memory._branch(db,project_id,branch_id)
            head=self._head(db,project_id,branch_id)
            return {**head,'manuscript_revision':project['active_revision'],'is_canon':False,
                'selected':self._read(db,project_id,branch_id,head['version_id']) if head['version_id'] else None}

    def versions(self, project_id, branch_id):
        with self.library.connection() as db:
            db.execute('BEGIN')
            self.memory._branch(db,project_id,branch_id)
            return [dict(row) for row in db.execute('SELECT id,parent_id,content_hash,created_by,created_at '
                'FROM plan_versions WHERE project_id=? AND branch_id=? ORDER BY rowid',(project_id,branch_id))]

    def version(self, project_id, branch_id, version_id):
        with self.library.connection() as db:
            self.memory._branch(db,project_id,branch_id)
            return self._read(db,project_id,branch_id,version_id)

    def save(self, project_id, branch_id, *, version_id, parent_id, expected_plan_revision,
             expected_manuscript_revision, content, created_by='author', source_run_id=None, _db=None):
        self.library.identifier(version_id)
        self._revision(expected_plan_revision); self._revision(expected_manuscript_revision)
        if created_by not in ('author','model'): raise LibraryError('规划来源类型无效。')
        if source_run_id is not None: self.library.identifier(source_run_id)
        if created_by=='model' and source_run_id is None: raise LibraryError('模型规划须记录来源运行标识。')
        try:
            encoded=canonical(PlanContent.model_validate(content).model_dump())
        except ValidationError as exc:
            raise LibraryError('规划内容字段、顺序或依赖无效。') from exc
        if len(encoded.encode('utf-8'))>1800000: raise LibraryError('规划最多 1.8 MB，请缩小单份规划范围。')
        fingerprint=digest(canonical({'content':encoded,'parent_id':parent_id,'created_by':created_by,
            'source_run_id':source_run_id,'expected_plan_revision':expected_plan_revision,
            'expected_manuscript_revision':expected_manuscript_revision}))
        with (nullcontext(_db) if _db is not None else self.library.connection()) as db:
            if _db is None: db.execute('BEGIN IMMEDIATE')
            project=self.memory._branch(db,project_id,branch_id)
            old=db.execute('SELECT project_id,branch_id,fingerprint FROM plan_versions WHERE id=?',(version_id,)).fetchone()
            if old:
                if (old['project_id'],old['branch_id'],old['fingerprint'])!=(project_id,branch_id,fingerprint):
                    raise RevisionConflict('规划版本标识已用于不同内容。')
                return self._read(db,project_id,branch_id,version_id)
            if (self._head(db,project_id,branch_id)['revision']!=expected_plan_revision or
                    project['active_revision']!=expected_manuscript_revision):
                raise RevisionConflict('规划选择或正文修订已变化，请重新审查后保存候选。')
            if parent_id is not None: self._read(db,project_id,branch_id,parent_id)
            db.execute('INSERT INTO plan_versions VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                (version_id,project_id,branch_id,parent_id,expected_plan_revision,expected_manuscript_revision,
                 encoded,digest(encoded),fingerprint,created_by,source_run_id,datetime.now(timezone.utc).isoformat()))
            return self._read(db,project_id,branch_id,version_id)

    def select(self, project_id, branch_id, *, version_id, expected_plan_revision, expected_current_version,
               expected_manuscript_revision, request_id, author_confirmed=False, _db=None):
        if author_confirmed is not True: raise LibraryError('选用或撤下规划须作者明确确认。')
        self.library.identifier(request_id)
        self._revision(expected_plan_revision); self._revision(expected_manuscript_revision)
        for value in (version_id,expected_current_version):
            if value is not None: self.library.identifier(value)
        fingerprint=digest(canonical({'version_id':version_id,'expected_plan_revision':expected_plan_revision,
            'expected_current_version':expected_current_version,'expected_manuscript_revision':expected_manuscript_revision}))
        with (nullcontext(_db) if _db is not None else self.library.connection()) as db:
            if _db is None: db.execute('BEGIN IMMEDIATE')
            project=self.memory._branch(db,project_id,branch_id)
            old=db.execute('SELECT * FROM plan_selections WHERE request_id=?',(request_id,)).fetchone()
            if old:
                if (old['project_id'],old['branch_id'],old['fingerprint'])!=(project_id,branch_id,fingerprint):
                    raise RevisionConflict('规划选择请求标识已用于其他内容。')
                return dict(old)
            head=self._head(db,project_id,branch_id)
            if head!={'revision':expected_plan_revision,'version_id':expected_current_version} or project['active_revision']!=expected_manuscript_revision:
                raise RevisionConflict('规划指针或正文修订已变化，请重新选择。')
            if version_id==head['version_id']: raise LibraryError('该规划已在当前选择状态。')
            if version_id is not None: self._read(db,project_id,branch_id,version_id)
            revision=head['revision']+1
            db.execute('INSERT INTO plan_selections VALUES (?,?,?,?,?,?,?,?)',
                (request_id,project_id,branch_id,revision,head['version_id'],version_id,fingerprint,datetime.now(timezone.utc).isoformat()))
            db.execute('INSERT INTO plan_heads VALUES (?,?,?,?) ON CONFLICT(project_id,branch_id) '
                'DO UPDATE SET revision=excluded.revision,version_id=excluded.version_id',(project_id,branch_id,revision,version_id))
            return dict(db.execute('SELECT * FROM plan_selections WHERE request_id=?',(request_id,)).fetchone())

    def revise(self, project_id, branch_id, *, parent_id, version_id, expected_plan_revision,
               expected_manuscript_revision, replacements):
        parent=self.version(project_id,branch_id,parent_id)
        content=copy.deepcopy(parent['content'])
        if not isinstance(replacements,list) or not 1<=len(replacements)<=64:
            raise LibraryError('局部规划修改须为 1–64 个文本替换。')
        seen=set()
        for change in replacements:
            if not isinstance(change,dict) or set(change)!={'path','old','text'}:
                raise LibraryError('局部修改字段无效。')
            path=change['path']
            if (not isinstance(path,list) or not 1<=len(path)<=6 or
                    any(type(key) not in (str,int) for key in path) or
                    any(key in ('id','arc_id','chosen_direction_id','depends_on','arc_ids','chapter_id','setup_chapter_ids') for key in path) or
                    tuple(path) in seen or not isinstance(change['old'],str) or not isinstance(change['text'],str)):
                raise LibraryError('局部修改路径无效；结构调整须另存完整规划版本。')
            seen.add(tuple(path))
            target=content
            try:
                for key in path[:-1]:
                    if not isinstance(target,(dict,list)) or (isinstance(target,list) and (type(key) is not int or key<0)):
                        raise KeyError(key)
                    target=target[key]
                key=path[-1]
                if not isinstance(target,(dict,list)) or (isinstance(target,list) and (type(key) is not int or key<0)):
                    raise KeyError(key)
                if not isinstance(target[key],str) or target[key]!=change['old']: raise KeyError(key)
                target[key]=change['text']
            except (KeyError,IndexError,TypeError) as exc:
                raise RevisionConflict('局部规划原文/路径不符，未保存任何修改。') from exc
        return self.save(project_id,branch_id,version_id=version_id,parent_id=parent_id,
            expected_plan_revision=expected_plan_revision,expected_manuscript_revision=expected_manuscript_revision,content=content)

    def generation_reference(self, project_id, branch_id, *, version_id, expected_plan_revision, chapter_node_id):
        state=self.state(project_id,branch_id)
        self._revision(expected_plan_revision)
        if state['revision']!=expected_plan_revision or state['version_id']!=version_id or state['selected'] is None:
            raise RevisionConflict('生成规划必须是作者当前选用的准确版本。')
        content=state['selected']['content']
        if content['chosen_direction_id'] is None or content['unresolved']:
            raise LibraryError('方向尚未确定或仍有待决定事项，不能作为章纲引用。')
        chapter=next((item for item in content['chapters'] if item['id']==chapter_node_id),None)
        if chapter is None: raise LibraryError('章纲节点不属于所选规划。')
        reference={'project_id':project_id,'branch_id':branch_id,'plan_revision':state['revision'],'version_id':version_id,
            'content_hash':state['selected']['content_hash'],'manuscript_revision':state['manuscript_revision'],
            'direction':next(item for item in content['directions'] if item['id']==content['chosen_direction_id']),
            'arc':next(item for item in content['arcs'] if item['id']==chapter['arc_id']),'chapter':chapter,
            'protected_constraints':content['protected_constraints'],'is_canon':False,'status':'planned_not_occurred',
            'generation_authorized':False}
        if content.get('longform'):
            extension=content['longform']
            # Only this chapter's triggers enter its context; future reveals remain in the plan.
            reference['longform']={'volume':next(({'id':v['id'],'title':v['title']} for v in extension['volumes']
                if v['first_position']<=chapter['position']<=v['last_position']),None),
                'triggers':[{'subplot_id':s['id'],'subplot_title':s['title'],**trigger}
                    for s in extension['subplots'] for trigger in s['triggers'] if trigger['chapter_id']==chapter_node_id]}
        return reference

    def impact(self, project_id, branch_id, version_id, baseline_id):
        from engine.plan_impact import compare_plans
        with self.library.connection() as db:
            db.execute('BEGIN')
            self.memory._branch(db,project_id,branch_id)
            before=self._read(db,project_id,branch_id,baseline_id)
            after=self._read(db,project_id,branch_id,version_id)
            return {'baseline_id':baseline_id,'version_id':version_id,
                'baseline_hash':before['content_hash'],'version_hash':after['content_hash'],
                **compare_plans(before['content'],after['content']), 'is_canon':False,
                'note':'仅按已登记规划依赖追踪；未登记的语义关联需作者回读。正文记忆的失效门禁不因此放宽。'}

    def recheck_reference(self, reference):
        current=self.generation_reference(reference['project_id'],reference['branch_id'],version_id=reference['version_id'],
            expected_plan_revision=reference['plan_revision'],chapter_node_id=reference['chapter']['id'])
        if current!=reference: raise RevisionConflict('规划引用或正文基准已变化，请重新生成上下文。')
        return True
