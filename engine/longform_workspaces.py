"""Resumable exact source copies for LG experiments; originals are never edited."""
from datetime import datetime, timezone
import json
import time
from typing import Annotated

from pydantic import Field
from engine.library import LibraryError, RevisionConflict
from engine.longform_evaluation import LongformEvaluation, Hash
from engine.memory_contract import Contract, Id
from engine.skill_registry import canonical, digest


class CreateWorkspace(Contract):
    request_id: Id
    snapshot_id: Hash
    confirmed: bool
    case_id: Id | None = None


class CopyWorkspace(Contract):
    confirmed: bool
    max_chapters: Annotated[int, Field(ge=1, le=20)] = 10


def identity(workspace, kind, source=''):
    return digest(canonical([workspace, kind, source]))[:32]


class LongformWorkspaces:
    def __init__(self, library, runtime):
        self.library, self.runtime = library, runtime
        self.evaluation = LongformEvaluation(library, runtime)

    def _plan(self, db, project, study, workspace):
        self.evaluation._study(db, project, study)
        row = db.execute("SELECT detail FROM lifecycle_events WHERE kind='longform_workspace' AND entity=?", (workspace,)).fetchone()
        if not row: raise LibraryError('找不到长稿测试副本计划。')
        value = json.loads(row['detail'])
        if (value['project_id'], value['study_id']) != (project, study): raise LibraryError('副本不属于当前验收计划。')
        return value

    def create(self, project, study, request):
        req = CreateWorkspace.model_validate(request)
        if not req.confirmed: raise LibraryError('请确认仅在新建测试作品中复制并接受原文，不改变来源作品。')
        with self.runtime._transaction() as db:
            frozen = self.evaluation._study(db, project, study)
            if req.snapshot_id not in frozen['sources']: raise LibraryError('来源不属于固定长稿验收计划。')
            if req.case_id and not any(c['id']==req.case_id and c['snapshot_id']==req.snapshot_id for c in frozen['request']['changes']):
                raise LibraryError('改稿案例与固定来源不匹配。')
            old = db.execute("SELECT detail FROM lifecycle_events WHERE kind='longform_workspace' AND entity=?", (req.request_id,)).fetchone()
            if old:
                plan=self._plan(db,project,study,req.request_id)
                if CreateWorkspace.model_validate(plan['request']) != req: raise RevisionConflict('副本请求标识已用于其他来源。')
                return plan
            existing = db.execute("SELECT detail FROM lifecycle_events WHERE kind='longform_workspace' AND json_extract(detail,'$.study_id')=? "
                "AND json_extract(detail,'$.request.snapshot_id')=? AND json_extract(detail,'$.request.case_id') IS ?", (study,req.snapshot_id,req.case_id)).fetchone()
            if existing: return json.loads(existing['detail'])
            manifest, texts = self.evaluation.intake._require_analysis(db, project, req.snapshot_id, purpose='longform_evaluation')
            plan = {'id': req.request_id, 'project_id': project, 'study_id': study, 'request': req.model_dump(exclude_none=True),
                'copy_project_id': identity(req.request_id,'project'), 'copy_branch_id': identity(req.request_id,'branch'),
                'title': ('长稿验收 · '+(('改稿 '+req.case_id[:8]+' · ') if req.case_id else '')+manifest.title)[:200],
                'chapters': [{'source_id': c.chapter_id, 'chapter_id': identity(req.request_id,'chapter',c.chapter_id),
                    'version_id': identity(req.request_id,'version',c.chapter_id), 'document_id': identity(req.request_id,'document',c.chapter_id),
                    'title': self.library.title(c.title[:200] or f'第{i+1}章'), 'hash': c.text_sha256, 'position': i+1} for i,c in enumerate(manifest.chapters)],
                'characters': sum(len(t.text) for t in texts.values()), 'source_snapshot_id': manifest.snapshot_id,
                'created_at': datetime.now(timezone.utc).isoformat(), 'isolation': 'separate_project_original_bytes'}
            self.runtime._event(db,'longform_workspace',req.request_id,plan)
            return plan

    def _progress(self, db, plan):
        project = db.execute('SELECT * FROM projects WHERE id=?', (plan['copy_project_id'],)).fetchone()
        if not project: return 0
        if (project['title'], project['branch_id']) != (plan['title'], plan['copy_branch_id']):
            raise RevisionConflict('测试作品名称或分支已变化，停止导入以免覆盖人工修改。')
        chapters = [dict(r) for r in db.execute('SELECT c.*,h.version_id,v.content_hash FROM chapters c '
            'LEFT JOIN chapter_heads h ON h.project_id=c.project_id AND h.chapter_id=c.id '
            'LEFT JOIN versions v ON v.project_id=c.project_id AND v.id=h.version_id WHERE c.project_id=? ORDER BY c.position',
            (plan['copy_project_id'],))]
        if len(chapters)>len(plan['chapters']): raise RevisionConflict('测试副本新增了计划外章节，停止复制。')
        for actual, expected in zip(chapters,plan['chapters']):
            if any(actual[k] != expected[v] for k,v in (('id','chapter_id'),('document_id','document_id'),('title','title'),
                ('position','position'),('version_id','version_id'),('content_hash','hash'))):
                raise RevisionConflict('测试副本已有章节发生变化，停止复制，不覆盖修改。')
            self.library.read_blob(plan['copy_project_id'],expected['hash'])
        if project['active_revision'] != len(chapters): raise RevisionConflict('测试副本接受历史已变化，停止复制。')
        return len(chapters)

    def status(self, project, study, workspace):
        with self.runtime._transaction() as db: plan=self._plan(db,project,study,workspace)
        with self.library.connection() as db:
            db.execute('BEGIN'); count=self._progress(db,plan)
        return {'plan':plan,'copied':count,'total':len(plan['chapters']),'complete':count==len(plan['chapters']),
            'memory_verification':'not_checked_here','model_calls':0,
            'boundary':'此处只确认原文副本完整，不代表记忆已建立、改稿实验或连续试写通过。'}

    def step(self, project, study, workspace, request):
        req=CopyWorkspace.model_validate(request)
        if not req.confirmed: raise LibraryError('请确认继续建立独立测试副本。')
        started=time.monotonic()
        # The runtime fence protects source withdrawal and also serializes resumptions.
        with self.runtime._transaction() as runtime_db:
            plan=self._plan(runtime_db,project,study,workspace)
            manifest,texts=self.evaluation.intake._require_analysis(runtime_db,project,plan['request']['snapshot_id'],purpose='longform_evaluation')
            if manifest.snapshot_id != plan['source_snapshot_id']: raise RevisionConflict('来源快照已变化。')
            with self.library.connection() as db:
                db.execute('BEGIN IMMEDIATE')
                count=self._progress(db,plan)
                if not db.execute('SELECT 1 FROM projects WHERE id=?',(plan['copy_project_id'],)).fetchone():
                    db.execute('INSERT INTO projects VALUES (?,?,?,0)',(plan['copy_project_id'],plan['title'],plan['copy_branch_id']))
                copied=0
                for chapter in plan['chapters'][count:count+req.max_chapters]:
                    text=texts[chapter['source_id']].text
                    content_hash=self.library.write_blob(plan['copy_project_id'],text.encode('utf-8'))
                    if content_hash != chapter['hash']: raise LibraryError('原文字节校验失败，未提交本批复制。')
                    db.execute('INSERT INTO chapters VALUES (?,?,?,?,?)',(chapter['chapter_id'],plan['copy_project_id'],
                        chapter['document_id'],chapter['title'],chapter['position']))
                    db.execute('INSERT INTO versions VALUES (?,?,?,?,?,?,?,?)',(chapter['version_id'],plan['copy_project_id'],chapter['chapter_id'],
                        None,content_hash,'original','longform_source_copy',datetime.now(timezone.utc).isoformat()))
                    self.library._change_head(plan['copy_project_id'],chapter['chapter_id'],'accept',chapter['version_id'],
                        count+copied,None,content_hash,{'decision':'approved','reviewer':'author_authorized_source_copy',
                            'reviewed_hash':content_hash,'scope':'exact_copy_only_not_memory_or_quality_review'},
                        identity(workspace,'accept',chapter['source_id']),True,_db=db)
                    copied+=1
                    if time.monotonic()-started>5:break
            self.runtime._event(runtime_db,'longform_workspace_progress',workspace,{'copied':count+copied,
                'total':len(plan['chapters']),'elapsed_seconds':time.monotonic()-started})
        return self.status(project,study,workspace)

    def list(self, project, study):
        with self.runtime._transaction() as db:
            frozen=self.evaluation._study(db,project,study)
            ids=[r[0] for r in db.execute("SELECT entity FROM lifecycle_events WHERE kind='longform_workspace' AND json_extract(detail,'$.study_id')=?",(study,))]
        workspaces=[]
        for key in ids:
            try: workspaces.append(self.status(project,study,key))
            except LibraryError as exc:
                with self.runtime._transaction() as db: plan=self._plan(db,project,study,key)
                workspaces.append({'plan':plan,'copied':None,'total':len(plan['chapters']),'complete':False,
                    'blocked_reason':str(exc),'boundary':'副本已变化或有完整性问题；未覆盖内容，也不影响其他副本。'})
        return {'sources':[{'snapshot_id':key,'title':value['title']} for key,value in frozen['sources'].items()],
                'workspaces':workspaces}
