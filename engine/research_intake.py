"""Local reference snapshots, isolated from the author's manuscript and memory."""
from dataclasses import asdict
import base64
from datetime import datetime
import json
from typing import Annotated

from pydantic import Field

from engine.library import LibraryError, RevisionConflict
from engine.memory_contract import Contract, Id
from engine.skill_registry import canonical, digest
from integrations.novel_source import BookManifest, ChapterRef, ChapterText, SourceError, validate_manifest, verify_delivery, plan_import
from integrations.opennovel import OpenNovelAdapter, list_books, encoded


class SourceLocation(Contract):
    database: Annotated[str, Field(min_length=1, max_length=4000)]


class CaptureSource(SourceLocation):
    request_id: Id
    local_book_id: Annotated[str, Field(min_length=1, max_length=256)]
    analysis_allowed: bool = False
    remote_processing_allowed: bool = False
    confirmed: bool = False


class WithdrawSource(Contract):
    request_id: Id
    reason: Annotated[str, Field(min_length=1, max_length=4000)]
    confirmed: bool


class ImportResearchFile(Contract):
    request_id: Id
    filename: Annotated[str, Field(min_length=1, max_length=256)]
    content_base64: Annotated[str, Field(min_length=1, max_length=22369624)]
    title: Annotated[str, Field(min_length=1, max_length=4000)]
    author: Annotated[str, Field(max_length=4000)] = ''
    source_key: Annotated[str, Field(max_length=256)] = ''
    encoding: Annotated[str, Field(max_length=20)] = 'utf-8-sig'
    analysis_allowed: bool = False
    remote_processing_allowed: bool = False
    confirmed: bool = False
    expected_snapshot: Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')] | None = None


def restored(snapshot):
    """Verify exact saved bytes and identities before exposing any research text."""
    try:
        raw=snapshot['raw']; value=snapshot['manifest']
        if digest(encoded(raw))!=value['snapshot_id']:raise ValueError('raw hash')
        manifest=BookManifest(**{**value,'captured_at':datetime.fromisoformat(value['captured_at']),
            'chapters':tuple(ChapterRef(**c) for c in value['chapters'])})
        validate_manifest(manifest)
        texts={r['chapter_id']:ChapterText(manifest.source_id,manifest.platform_id,manifest.book_id,
            manifest.snapshot_id,r['chapter_id'],'\n\n'.join(json.loads(r['paragraphs']))) for r in raw['chapters']}
        # Authorization is checked separately; integrity must also be checked for archived-only snapshots.
        check=BookManifest(**{**asdict(manifest),'analysis_allowed':True,'chapters':manifest.chapters})
        coverage=verify_delivery(check,texts)
        if snapshot['coverage']!=(coverage if manifest.analysis_allowed else 'analysis_not_authorized'):raise ValueError('coverage')
        if (raw['analysis_allowed']!=manifest.analysis_allowed or raw['remote_processing_allowed']!=manifest.remote_processing_allowed):
            raise ValueError('permissions')
        return manifest,texts
    except (KeyError,TypeError,ValueError,UnicodeError,RecursionError) as exc:
        raise LibraryError('研究快照未通过完整性检查，不能继续读取或分析。') from exc


class ResearchIntake:
    def __init__(self,library,runtime):self.library,self.runtime=library,runtime

    def _project(self,project):
        with self.library.connection() as db:self.library.project(db,project)

    def books(self,project,database):
        self._project(project)
        try:return list_books(database)
        except SourceError as exc:raise LibraryError(str(exc)) from exc

    def _receipt(self,db,project,request):
        row=db.execute("SELECT detail FROM lifecycle_events WHERE kind='research_capture' AND entity=?",(request['request_id'],)).fetchone()
        if not row:return None
        value=json.loads(row['detail'])
        if value['project_id']!=project or value['request']!=request:raise RevisionConflict('导入请求标识已用于其他作品或内容。')
        return value['receipt']

    def capture(self,project,request):
        req=CaptureSource.model_validate(request);payload=req.model_dump();self._project(project)
        if not req.confirmed:raise LibraryError('请确认选定作品、快照保存和使用范围。')
        with self.runtime._transaction() as db:
            old=self._receipt(db,project,payload)
            if old:return old
        try:
            adapter=OpenNovelAdapter(req.database,req.local_book_id,analysis_allowed=req.analysis_allowed,
                remote_processing_allowed=req.remote_processing_allowed)
            snapshot=adapter.export_snapshot()
        except SourceError as exc:raise LibraryError(str(exc)) from exc
        with self.runtime._transaction() as db:
            return self._save_snapshot(db,project,payload,snapshot)

    def import_file(self, project, request):
        from integrations.research_files import snapshot as file_snapshot
        req = ImportResearchFile.model_validate(request); self._project(project)
        if not req.confirmed: raise LibraryError('请核对文件、作品身份和处理范围后确认导入。')
        try: data = base64.b64decode(req.content_base64, validate=True)
        except ValueError as exc: raise LibraryError('文件编码无效。') from exc
        # Receipt contains a file digest, not a duplicate of the entire upload.
        payload = req.model_dump(exclude={'content_base64'}) | {'file_digest': digest(req.content_base64)}
        with self.runtime._transaction() as db:
            old = self._receipt(db, project, payload)
            if old: return old
        try:
            saved = file_snapshot(data, req.filename, **req.model_dump(exclude={'request_id', 'filename', 'content_base64', 'confirmed', 'expected_snapshot'}))
        except (ValueError, TypeError, KeyError, RecursionError) as exc:
            raise LibraryError('文件未导入：' + str(exc)) from exc
        if req.expected_snapshot and saved['manifest']['snapshot_id'] != req.expected_snapshot:
            raise RevisionConflict('文件或导入选项与预览不一致，请重新预览。')
        with self.runtime._transaction() as db:
            return self._save_snapshot(db, project, payload, saved)

    def preview_file(self, project, request):
        from integrations.research_files import snapshot as file_snapshot
        req = ImportResearchFile.model_validate(request); self._project(project)
        try:
            data = base64.b64decode(req.content_base64, validate=True)
            saved = file_snapshot(data, req.filename, **req.model_dump(exclude={'request_id', 'filename', 'content_base64', 'confirmed', 'expected_snapshot'}))
        except (ValueError, TypeError, KeyError, RecursionError) as exc:
            raise LibraryError('无法预览：' + str(exc)) from exc
        return {'manifest': saved['manifest'], 'coverage': saved['coverage'],
            'warning': saved['provenance'].get('warning', '请核对清单声明的范围和来源。'),
            'missing': saved['provenance'].get('missing', []),
            'first_excerpt': json.loads(saved['raw']['chapters'][0]['paragraphs'])[0][:1500]}

    def _save_snapshot(self,db,project,payload,snapshot):
        """Internal transaction hook: snapshot receipt and worker checkpoint commit together."""
        old=self._receipt(db,project,payload)
        if old:return old
        manifest,texts=restored(snapshot)
        key=digest(canonical({'project_id':project,'snapshot_id':manifest.snapshot_id}))
        meta={'id':key,'project_id':project,'title':manifest.title,'author':snapshot['raw']['book']['author'],
            'platform_id':manifest.platform_id,'book_id':manifest.book_id,'snapshot_id':manifest.snapshot_id,
            'captured_at':manifest.captured_at.isoformat(),'coverage':snapshot['coverage'],
            'saved_chapters':len(manifest.chapters),'missing_chapters':snapshot['provenance']['missing_from_saved_count'],
            'characters':sum(len(t.text) for t in texts.values()),
            'nonspace_characters':sum(sum(not c.isspace() for c in t.text) for t in texts.values()),
            'analysis_allowed':manifest.analysis_allowed,'remote_processing_allowed':manifest.remote_processing_allowed,
            'research_key':plan_import(manifest).research_key if manifest.analysis_allowed else None}
        exists=db.execute("SELECT 1 FROM lifecycle_events WHERE kind='research_snapshot' AND entity=?",(key,)).fetchone()
        if not exists:self.runtime._event(db,'research_snapshot',key,{'metadata':meta,'snapshot':snapshot,'payload_hash':digest(canonical(snapshot))})
        receipt={'id':key,'reused':bool(exists)}
        self.runtime._event(db,'research_capture',payload['request_id'],{'project_id':project,'request':payload,'receipt':receipt})
        return receipt

    def _row(self,db,project,key):
        row=db.execute("SELECT detail FROM lifecycle_events WHERE kind='research_snapshot' AND entity=?",(key,)).fetchone()
        if not row:raise LibraryError('找不到这份研究快照。')
        value=json.loads(row['detail'])
        if value['metadata']['project_id']!=project:raise LibraryError('研究快照不属于当前作品。')
        if digest(canonical(value['snapshot']))!=value['payload_hash']:raise LibraryError('研究快照校验失败。')
        return value

    def list(self,project,offset=0,limit=50):
        self._project(project)
        if type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=100:raise LibraryError('研究分页范围无效。')
        with self.runtime._transaction() as db:
            where="kind='research_snapshot' AND json_extract(detail,'$.metadata.project_id')=?"
            total=db.execute('SELECT count(*) FROM lifecycle_events WHERE '+where,(project,)).fetchone()[0]
            rows=db.execute("SELECT entity,json_extract(detail,'$.metadata') AS metadata FROM lifecycle_events WHERE "+where+
                ' ORDER BY sequence DESC LIMIT ? OFFSET ?',(project,limit,offset)).fetchall()
            return {'total':total,'offset':offset,'items':[{**json.loads(r['metadata']),'withdrawn':self._withdrawn(db,r['entity'])} for r in rows]}

    def _withdrawn(self,db,key):return bool(db.execute("SELECT 1 FROM lifecycle_events WHERE kind='research_withdrawn' AND entity=?",(key,)).fetchone())

    def read(self,project,key):
        self._project(project)
        with self.runtime._transaction() as db:
            row=self._row(db,project,key);withdrawn=self._withdrawn(db,key)
            value=row['snapshot']['manifest']
            identity=digest(canonical([value['source_id'],value['platform_id'],value['book_id']]))
            reserved=bool(db.execute("SELECT 1 FROM lifecycle_events WHERE kind='longform_source_reserved' AND entity=?",(identity,)).fetchone())
        manifest,_=restored(row['snapshot'])
        return {**row['metadata'],'withdrawn':withdrawn,'evaluation_reserved':reserved,'chapters':[asdict(c) for c in manifest.chapters],
            'provenance':row['snapshot']['provenance'],'publication_status':manifest.publication_status,
            'catalog_complete':manifest.catalog_complete}

    def chapter(self,project,key,chapter_id,start=0,limit=20000):
        if type(start) is not int or start<0 or type(limit) is not int or not 1<=limit<=20000:raise LibraryError('正文读取范围无效。')
        snapshot=self.export(project,key);_,texts=restored(snapshot)
        if chapter_id not in texts:raise LibraryError('章节不属于这份快照。')
        text=texts[chapter_id].text
        if start>len(text):raise LibraryError('正文起点超出范围。')
        return {'chapter_id':chapter_id,'text':text[start:start+limit],'start':start,'end':min(len(text),start+limit),
            'total':len(text),'text_sha256':digest(text)}

    def export(self,project,key):
        self._project(project)
        with self.runtime._transaction() as db:snapshot=self._row(db,project,key)['snapshot']
        restored(snapshot)
        return snapshot

    def _reserved(self,db,kind,identity,hashes):
        if db.execute("SELECT 1 FROM lifecycle_events WHERE kind=? AND entity=?",(kind,identity)).fetchone():return True
        for start in range(0,len(hashes),500):
            values=hashes[start:start+500]
            if db.execute("SELECT 1 FROM lifecycle_events e,json_each(e.detail,'$.chapter_hashes') h WHERE e.kind=? AND h.value IN ("+
                ','.join('?' for _ in values)+') LIMIT 1',[kind,*values]).fetchone():return True
        return False

    def require_analysis(self,project,key,*,remote=False,purpose='research'):
        self._project(project)
        with self.runtime._transaction() as db:return self._require_analysis(db,project,key,remote=remote,purpose=purpose)

    def changed_chapters(self, db, project, key, chapters):
        """Only a newer saved snapshot of the same identity can supersede evidence."""
        old = self._row(db,project,key)['snapshot']['manifest']
        rows = db.execute("SELECT entity FROM lifecycle_events WHERE kind='research_snapshot' AND json_extract(detail,'$.metadata.project_id')=? AND json_extract(detail,'$.snapshot.manifest.source_id')=? AND json_extract(detail,'$.snapshot.manifest.platform_id')=? AND json_extract(detail,'$.snapshot.manifest.book_id')=? ORDER BY sequence DESC LIMIT 1", (project,old['source_id'],old['platform_id'],old['book_id'])).fetchall()
        if not rows or rows[0]['entity']==key:return []
        new = self._row(db,project,rows[0]['entity'])['snapshot']['manifest']
        before={c['chapter_id']:c for c in old['chapters']}; after={c['chapter_id']:c for c in new['chapters']}
        return [chapter for chapter in chapters if (chapter in after and after[chapter]!=before.get(chapter))
                or (chapter not in after and new['catalog_complete'])]

    def _require_analysis(self,db,project,key,*,remote=False,purpose='research'):
        if purpose not in ('research','longform_evaluation'):raise LibraryError('未知的资料处理用途。')
        row=self._row(db,project,key)
        if self._withdrawn(db,key):raise LibraryError('这份研究快照已撤回，不能用于新分析。')
        manifest,texts=restored(row['snapshot'])
        if not manifest.analysis_allowed or remote and not manifest.remote_processing_allowed:
            raise LibraryError('这份快照未允许所需的研究处理范围。')
        identity=digest(canonical([manifest.source_id,manifest.platform_id,manifest.book_id]))
        hashes=[c.text_sha256 for c in manifest.chapters]
        kind='longform_source_reserved' if purpose=='research' else 'research_source_reserved'
        if self._reserved(db,kind,identity,hashes):
            raise LibraryError('该作品或相同章节已保留用于另一处理用途，不能混入研究或独立长稿验收。')
        return manifest,texts

    def withdraw(self,project,key,request):
        req=WithdrawSource.model_validate(request);payload=req.model_dump();self._project(project)
        if not req.confirmed:raise LibraryError('请确认停用该快照的后续分析。')
        with self.runtime._transaction() as db:
            self._row(db,project,key)
            old=db.execute("SELECT detail FROM lifecycle_events WHERE kind='research_withdrawn' AND entity=?",(key,)).fetchone()
            if old:
                if json.loads(old['detail'])['request']!=payload:raise RevisionConflict('快照已撤回，保留原撤回记录。')
                return {'id':key,'withdrawn':True}
            self.runtime._event(db,'research_withdrawn',key,{'project_id':project,'request':payload})
            return {'id':key,'withdrawn':True}
