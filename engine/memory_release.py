"""Publish memory readiness only against reviewed, replayed, current evidence."""
from datetime import datetime, timezone
import json
from typing import Annotated

from pydantic import Field
from engine.library import LibraryError, RevisionConflict
from engine.memory_contract import Contract, Id, Text
from engine.story_memory import _validate
from engine.memory_replay import MemoryReplay
from engine.memory_readiness import MemoryReadiness
from engine.skill_registry import canonical, digest


class PublishInput(Contract):
    request_id: Id
    epoch: Annotated[int,Field(ge=1)]
    replay_hash: Annotated[str,Field(pattern=r'^[0-9a-f]{64}$')]
    author_note: Text


class MemoryRelease:
    def __init__(self,library): self.library=library

    @staticmethod
    def receipt(row):
        return {'request_id':row['request_id'],'epoch':row['epoch'],'replay_hash':row['replay_hash'],
                'created_at':row['created_at'],'evidence':json.loads(row['payload']),
                'current_status_not_asserted':True,'model_dispatch_authorized':False}

    def publish(self,project_id,branch_id,request,*,author_confirmed=False):
        if author_confirmed is not True: raise LibraryError('发布记忆水位须作者确认审查与重放结果。')
        data=_validate(PublishInput,request); fingerprint=digest(canonical(data.model_dump()))
        with self.library.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            gate=MemoryReadiness(self.library)
            state=gate._state(db,project_id,branch_id)
            old=db.execute('SELECT * FROM memory_ready_releases WHERE project_id=? AND branch_id=? AND request_id=?',
                           (project_id,branch_id,data.request_id)).fetchone()
            if old:
                if old['fingerprint']!=fingerprint: raise RevisionConflict('发布请求 ID 已用于其他内容。')
                return self.receipt(old)
            if state['memory_ready']: raise LibraryError('当前记忆已就绪，无需重复发布。')
            replay=MemoryReplay(self.library).run(project_id,branch_id,epoch=data.epoch)
            if replay['replay_hash']!=data.replay_hash: raise RevisionConflict('审查或重放结果变化，请重新核对。')
            if not replay['publishable']: raise LibraryError('审查未覆盖完整或仍存在来源/事件冲突，不能发布。')
            review_seq=db.execute('SELECT coalesce(max(rowid),0) FROM rebuild_reviews WHERE project_id=? AND branch_id=? AND epoch=?',
                                  (project_id,branch_id,data.epoch)).fetchone()[0]
            job=db.execute('SELECT * FROM memory_rebuilds WHERE project_id=? AND branch_id=? AND epoch=?',
                           (project_id,branch_id,data.epoch)).fetchone()
            if job['status'] in ('failed','paused_budget','needs_input','superseded'):
                raise LibraryError('重建仍暂停或失败，须恢复任务并完成审查。')
            encoded=canonical({'request':data.model_dump(),'replay':replay})
            db.execute('INSERT INTO memory_ready_releases VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                       (project_id,branch_id,data.request_id,data.epoch,state['manuscript_revision'],state['memory_revision'],
                        review_seq,job['checkpoint_seq'],fingerprint,data.replay_hash,encoded,datetime.now(timezone.utc).isoformat()))
            return self.receipt(db.execute('SELECT * FROM memory_ready_releases WHERE project_id=? AND branch_id=? AND request_id=?',
                                          (project_id,branch_id,data.request_id)).fetchone())
