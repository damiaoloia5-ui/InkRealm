"""Store model provenance beside immutable versions and gate author acceptance."""
from datetime import datetime, timezone
import json
from typing import Annotated, Literal

from pydantic import Field, ValidationError, model_validator

from engine.library import LibraryError, RevisionConflict
from engine.memory_contract import Contract, Text
from engine.scene_revision import SceneRevision
from engine.skill_registry import canonical, digest


class Resolution(Contract):
    item: Text
    note: Text


class AuthorSceneReview(Contract):
    decision: Literal['approved']
    reviewer: Literal['author']
    reviewed_hash: Annotated[str,Field(pattern=r'^[a-f0-9]{64}$')]
    continuity_checked: Literal[True]
    voice_checked: Literal[True]
    seams_checked: Literal[True]
    note: Text
    resolutions: Annotated[list[Resolution],Field(max_length=256)]

    @model_validator(mode='before')
    @classmethod
    def explicit_checks(cls, value):
        if not isinstance(value,dict) or any(value.get(key) is not True for key in ('continuity_checked','voice_checked','seams_checked')):
            raise ValueError('作者检查必须明确为 true。')
        return value


class SceneCandidates:
    def __init__(self, library, registry, runtime):
        self.library,self.registry,self.runtime=library,registry,runtime
        self.edits=SceneRevision(library,registry)

    @staticmethod
    def _provenance(node):
        return {'root_scope':node['root_scope'],'terminal_scope_hash':digest(canonical(node['scope'])),
                'stage':node['stage'],'round':node['round'],'unresolved':node['unresolved']}

    def save(self, project_id, chapter_id, call_id, *, version_id):
        self.library.identifier(version_id); self.library.identifier(call_id)
        with self.library.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            chapter=self.library.chapter(db,project_id,chapter_id)
            old=db.execute('SELECT * FROM scene_candidates WHERE project_id=? AND call_id=?',(project_id,call_id)).fetchone()
            if old:
                if (old['chapter_id'],old['version_id'])!=(chapter_id,version_id):
                    raise RevisionConflict('该调用已保存为另一候选。')
                self.library.read_blob(project_id,old['content_hash'])
                return dict(old)
            node=self.edits._node(self.runtime,call_id)
            root=node['root_scope']
            if root['project_id']!=project_id or root['plan_reference']['chapter']['position']!=chapter['position']:
                raise LibraryError('生成候选不属于目标作品或章节位置。')
            payload=canonical(self._provenance(node)); content=node['text'].encode('utf-8')
            if len(payload.encode('utf-8'))>2_500_000: raise LibraryError('候选来源快照超过上限。')
            head=db.execute('SELECT version_id FROM chapter_heads WHERE project_id=? AND chapter_id=?',
                            (project_id,chapter_id)).fetchone()
            content_hash=self.library.write_blob(project_id,content)
            db.execute('INSERT INTO versions VALUES (?,?,?,?,?,?,?,?)',
                (version_id,project_id,chapter_id,head['version_id'] if head else None,content_hash,'candidate',
                 'scene-workflow',datetime.now(timezone.utc).isoformat()))
            db.execute('INSERT INTO scene_candidates VALUES (?,?,?,?,?,?,?,?,?)',
                (project_id,chapter_id,version_id,root['branch_id'],call_id,node['root'],content_hash,digest(payload),payload))
            result=dict(db.execute('SELECT * FROM scene_candidates WHERE project_id=? AND call_id=?',(project_id,call_id)).fetchone())
        return result

    def accept(self, project_id, chapter_id, version_id, *, base_revision, expected_current_version,
               candidate_hash, review, request_id, author_confirmed=False):
        if author_confirmed is not True: raise LibraryError('生成候选仍须作者明确确认。')
        try:
            checked=AuthorSceneReview.model_validate(review)
        except ValidationError as exc:
            raise LibraryError('须对当前候选完成作者连续性、人物声音和接缝回读，并记录未决事项处理。') from exc
        if checked.reviewed_hash!=candidate_hash: raise RevisionConflict('作者回读 hash 与候选不一致。')
        if len({r.item for r in checked.resolutions})!=len(checked.resolutions): raise LibraryError('未决事项处理重复。')

        def guard(db, bound):
            node=self.edits._node(self.runtime,bound['call_id'])
            payload=canonical(self._provenance(node))
            if (payload!=bound['payload'] or digest(payload)!=bound['provenance_hash'] or
                    digest(node['text'])!=bound['content_hash'] or node['root']!=bound['root_call_id']):
                raise RevisionConflict('生成来源或候选内容与保存记录不一致。')
            root=node['root_scope']
            if root['project_id']!=project_id or root['branch_id']!=bound['branch_id']:
                raise LibraryError('生成来源跨作品或分支。')
            if set(r.item for r in checked.resolutions)!=set(node['unresolved']):
                raise LibraryError('须逐项记录生成链保留的未决事项处理，不能静默忽略。')

        return self.library._change_head(project_id,chapter_id,'accept',version_id,base_revision,
            expected_current_version,candidate_hash,checked.model_dump(),request_id,author_confirmed,scene_guard=guard)
