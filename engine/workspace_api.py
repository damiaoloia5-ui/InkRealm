"""Formal planning workspace behind the existing local session boundary."""
from pathlib import Path
from threading import RLock
from typing import Annotated

from fastapi import APIRouter, HTTPException
from pydantic import Field
from engine.library import Library, LibraryError, RevisionConflict, SCHEMA_VERSION
from engine.memory_contract import Contract, Id, Tick
from engine.plan_contract import PlanContent
from engine.plans import PlanStore


class Initialize(Contract):
    migrate: bool = False


class BackupInput(Contract):
    target: Annotated[str,Field(min_length=1,max_length=1024)]
    confirmed: bool = False


class VerifyBackupInput(Contract):
    source: Annotated[str,Field(min_length=1,max_length=1024)]


class RestoreBackupInput(BackupInput, VerifyBackupInput):
    pass


class ProjectInput(Contract):
    request_id: Id
    title: Annotated[str,Field(min_length=1,max_length=200)]


class SavePlan(Contract):
    version_id: Id
    parent_id: Id | None
    expected_plan_revision: Tick
    expected_manuscript_revision: Tick
    content: PlanContent


class SelectPlan(Contract):
    version_id: Id | None
    expected_plan_revision: Tick
    expected_current_version: Id | None
    expected_manuscript_revision: Tick
    request_id: Id
    author_confirmed: bool


def workspace_router(directory: Path, policy=None, background_ticks=None):
    router=APIRouter(prefix='/workspace')
    root=directory/'formal-library'
    lock=RLock()
    cached=None

    def absolute(value):
        path=Path(value)
        if not path.is_absolute():raise LibraryError('请填写完整的绝对目录路径。')
        return path

    @router.get('/backup-status')
    def backup_status():
        return {'directory':str(directory.resolve()),'credentials_included':False,
                'requires_new_directory':True,'available':(root/'library.sqlite3').is_file()}

    @router.post('/backup')
    def backup(payload: BackupInput):
        from engine.workspace_backup import create_workspace_backup
        if not payload.confirmed:raise LibraryError('请确认将全部已保存作品和运行记录备份到新目录。')
        try:return create_workspace_backup(directory,absolute(payload.target))
        except OSError as exc:raise LibraryError('备份未完成，请检查目录、磁盘空间和权限；原工作区未被替换。') from exc

    @router.post('/verify-backup')
    def verify(payload: VerifyBackupInput):
        from engine.workspace_backup import verify_workspace_backup
        try:
            result=verify_workspace_backup(absolute(payload.source))
            return {'verified':True,'files':len(result['files']),'created_at':result['created_at'],'credentials_included':False}
        except OSError as exc:raise LibraryError('无法读取完整备份，请检查路径与权限。') from exc

    @router.post('/restore-backup')
    def restore(payload: RestoreBackupInput):
        from engine.workspace_backup import restore_workspace_backup
        if not payload.confirmed:raise LibraryError('请确认恢复到新目录并暂停自动任务和旧授权。')
        try:return restore_workspace_backup(absolute(payload.source),absolute(payload.target))
        except OSError as exc:raise LibraryError('恢复未完成，请保留原工作区和备份，检查磁盘及权限后换一个新目录重试。') from exc

    def library():
        nonlocal cached
        with lock:
            if cached is None:
                if not (root/'library.sqlite3').exists():
                    raise HTTPException(409,'请先建立正式作品资料库。')
                cached=Library(root)
            return cached

    @router.get('/status')
    def status():
        if not (root/'library.sqlite3').exists():
            return {'state':'not_initialized','schema_version':SCHEMA_VERSION,'prototype_preserved':True}
        try:
            library()
            return {'state':'ready','schema_version':SCHEMA_VERSION,'prototype_preserved':True}
        except LibraryError as exc:
            return {'state':'needs_attention','message':str(exc),'schema_version':SCHEMA_VERSION,'prototype_preserved':True}

    @router.post('/initialize')
    def initialize(payload: Initialize):
        nonlocal cached
        with lock:
            cached=Library(root,upgrade=payload.migrate)
        return status()

    @router.get('/projects')
    def projects(): return library().list_projects()

    @router.post('/projects')
    def create_project(payload: ProjectInput):
        store=library()
        title=store.title(payload.title)
        # Request identity is the project identity, so lost acknowledgements do not create duplicates.
        with store.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            old=db.execute('SELECT * FROM projects WHERE id=?',(payload.request_id,)).fetchone()
            if old:
                if old['title']!=title: raise RevisionConflict('创建作品请求已用于其他书名。')
                return dict(old)
            import uuid
            db.execute('INSERT INTO projects VALUES (?,?,?,0)',(payload.request_id,title,uuid.uuid4().hex))
            return dict(db.execute('SELECT * FROM projects WHERE id=?',(payload.request_id,)).fetchone())

    @router.get('/projects/{project_id}/branches/{branch_id}/plans')
    def plans(project_id: str, branch_id: str):
        store=PlanStore(library())
        return {'state':store.state(project_id,branch_id),'versions':store.versions(project_id,branch_id)}

    @router.get('/projects/{project_id}/branches/{branch_id}/plans/{version_id}')
    def version(project_id: str, branch_id: str, version_id: str):
        return PlanStore(library()).version(project_id,branch_id,version_id)

    @router.post('/projects/{project_id}/branches/{branch_id}/plans')
    def save(project_id: str, branch_id: str, payload: SavePlan):
        return PlanStore(library()).save(project_id,branch_id,**payload.model_dump(),created_by='author')

    @router.get('/projects/{project_id}/branches/{branch_id}/plans/{version_id}/impact')
    def plan_impact(project_id: str, branch_id: str, version_id: str, baseline_id: str):
        return PlanStore(library()).impact(project_id,branch_id,version_id,baseline_id)

    @router.post('/projects/{project_id}/branches/{branch_id}/plan-selection')
    def select(project_id: str, branch_id: str, payload: SelectPlan):
        return PlanStore(library()).select(project_id,branch_id,**payload.model_dump())

    from engine.studio_api import studio_router
    # The studio shares the same explicit initialization and migration boundary.
    router.include_router(studio_router(directory, library, policy, background_ticks))
    return router
