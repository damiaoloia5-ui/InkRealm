"""Author-confirmed dependent withdrawals without overwriting prose or memory history."""
from collections import defaultdict, deque
from datetime import datetime, timezone
import json
from typing import Annotated

from pydantic import Field
from engine.library import LibraryError, RevisionConflict
from engine.memory_contract import Contract, Id, Text, Tick
from engine.memory_readiness import MemoryReadiness
from engine.story_memory import MemoryStore, _validate
from engine.readiness_schema import invalidate
from engine.retirement_schema import retired_ids
from engine.skill_registry import canonical, digest


class Withdrawal(Contract):
    request_id: Id
    epoch: Annotated[int,Field(ge=1)]
    base_revision: Tick
    expected_memory_revision: Tick
    roots: Annotated[list[Id],Field(min_length=1,max_length=128)]
    preview_hash: Annotated[str,Field(pattern=r'^[0-9a-f]{64}$')]
    reason: Text


class MemoryRetirement:
    def __init__(self,library):
        self.library=library
        self.gate=MemoryReadiness(library)

    def _preview(self,db,project_id,branch_id,roots):
        if not isinstance(roots,list) or not 1<=len(roots)<=128:
            raise LibraryError('须指定 1–128 项撤回起点。')
        for key in roots: self.library.identifier(key)
        if len(set(roots))!=len(roots): raise LibraryError('撤回起点不能重复。')
        state=self.gate._state(db,project_id,branch_id)
        retired=retired_ids(db,project_id,branch_id)
        rows=db.execute('SELECT id,payload FROM memory_records WHERE project_id=? AND branch_id=? LIMIT 50001',
                        (project_id,branch_id)).fetchall()
        if len(rows)>50000: raise LibraryError('记忆影响超过首版审查上限，未截断依赖。')
        records={r['id']:json.loads(r['payload']) for r in rows if r['id'] not in retired}
        if not set(roots).issubset(records): raise LibraryError('起点不存在、已撤回或不属于当前作品分支。')
        reverse=defaultdict(list)
        for record in records.values():
            for relation,target,_ in MemoryStore._references(record):
                if target: reverse[target].append((record['id'],relation))
        affected={key:None for key in roots}; queue=deque(sorted(roots))
        while queue:
            key=queue.popleft()
            for dependent,relation in sorted(reverse[key]):
                if dependent not in affected:
                    affected[dependent]={'record_id':key,'relation':relation}; queue.append(dependent)
                    if len(affected)>4096: raise LibraryError('撤回影响超过 4096 项；需分层审查，未部分撤回。')
        body={'snapshot':state,'roots':sorted(roots),'affected':[
            {'record_id':key,'kind':records[key]['kind'],'via':affected[key],'evidence':records[key].get('evidence')}
            for key in sorted(affected)],'prose_changed':False}
        return {**body,'preview_hash':digest(canonical(body))}

    def preview(self,project_id,branch_id,roots):
        with self.library.connection() as db:
            db.execute('BEGIN')
            return self._preview(db,project_id,branch_id,roots)

    def withdraw(self,project_id,branch_id,request,*,author_confirmed=False):
        if author_confirmed is not True: raise LibraryError('撤回须作者明确确认完整影响清单。')
        data=_validate(Withdrawal,request)
        fingerprint=digest(canonical({'operation':'withdraw_memory',**data.model_dump()}))
        with self.library.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            self.gate._branch(db,project_id,branch_id)
            previous=db.execute('SELECT * FROM memory_batches WHERE project_id=? AND branch_id=? AND request_id=?',
                                (project_id,branch_id,data.request_id)).fetchone()
            if previous:
                if previous['fingerprint']!=fingerprint: raise RevisionConflict('请求 ID 已用于其他记忆操作。')
                return dict(previous)
            preview=self._preview(db,project_id,branch_id,data.roots)
            state=preview['snapshot']
            if ((data.epoch,data.base_revision,data.expected_memory_revision)!=
                    (state['epoch'],state['manuscript_revision'],state['memory_revision']) or
                    preview['preview_hash']!=data.preview_hash):
                raise RevisionConflict('记忆影响或修订已变化，请重新审查撤回清单。')
            revision=data.expected_memory_revision+1
            db.execute('INSERT INTO memory_batches VALUES (?,?,?,?,?,?,?)',
                (project_id,branch_id,revision,data.base_revision,data.request_id,fingerprint,datetime.now(timezone.utc).isoformat()))
            db.executemany('INSERT INTO memory_retirements VALUES (?,?,?,?,?)',[
                (project_id,branch_id,item['record_id'],revision,data.reason) for item in preview['affected']])
            db.execute('UPDATE memory_heads SET revision=? WHERE project_id=? AND branch_id=?',
                       (revision,project_id,branch_id))
            invalidate(db,project_id,branch_id,revision=data.base_revision,memory_revision=revision,
                       dirty_from=1,cause='memory_withdrawal',source_ref=data.request_id)
            return dict(db.execute('SELECT * FROM memory_batches WHERE project_id=? AND branch_id=? AND revision=?',
                                  (project_id,branch_id,revision)).fetchone())
