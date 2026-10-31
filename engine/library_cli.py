"""Explicit-directory M1 storage entrypoint: python -m engine.library_cli."""
import argparse
import inspect
import json
from pathlib import Path
import sqlite3
import sys

from engine.library import Library, LibraryError, SCHEMA_VERSION
from engine.library_backup import create_backup, verify_backup, restore_backup
from engine.drafts import DraftStore
from engine.preferences import PreferenceStore
from engine.documents import DocumentStore
from engine.story_memory import MemoryStore
from engine.memory_extraction import MemoryExtractor, ExtractionScope
from engine.skill_registry import canonical, SkillRegistry, SkillError, unique_keys
from engine.scene_runner import SceneRunner
from engine.scene_candidates import SceneCandidates
from engine.skill_runtime import SkillRuntime
from engine.skill_outputs import validate_output, OutputError
from engine.context_builder import ContextBuilder, ContextBlocked
from engine.plans import PlanStore
from engine.rebuild_review import RebuildReview
from engine.memory_readiness import MemoryReadiness
from engine.memory_retirement import MemoryRetirement
from engine.memory_replay import MemoryReplay
from engine.memory_release import MemoryRelease


def main():
    # Keep machine-readable receipts/errors UTF-8 even in Windows redirected pipes.
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description='墨境 M1 版本库（不会迁移 M0 草稿）')
    parser.add_argument('--directory', required=True, type=Path)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('projects')
    commands.add_parser('audit')
    commands.add_parser('migrate')
    commands.add_parser('verify-backup')
    commands.add_parser('workspace-verify')
    for name in ('workspace-backup','workspace-restore'):
        action=commands.add_parser(name)
        action.add_argument('target',type=Path,help='new workspace directory; existing parent required')
    scene = commands.add_parser('scene-prepare')
    scene.add_argument('project'); scene.add_argument('branch'); scene.add_argument('file',type=Path)
    scene.add_argument('--model',required=True)
    scene.add_argument('--skill-root',type=Path,default=Path(__file__).resolve().parents[1])
    scene.add_argument('--runtime-directory',type=Path)
    for name in ('scene-save','scene-accept'):
        candidate=commands.add_parser(name)
        candidate.add_argument('project'); candidate.add_argument('chapter'); candidate.add_argument('file',type=Path)
        candidate.add_argument('--runtime-directory',type=Path,required=True)
        candidate.add_argument('--skill-root',type=Path,default=Path(__file__).resolve().parents[1])
        if name=='scene-accept': candidate.add_argument('--confirm-author',action='store_true')
    for name in ('memory-withdraw-preview','memory-withdraw'):
        withdrawal=commands.add_parser(name)
        withdrawal.add_argument('project'); withdrawal.add_argument('branch')
        withdrawal.add_argument('file',type=Path)
        if name=='memory-withdraw': withdrawal.add_argument('--confirm-author',action='store_true')
    for name in ('rebuild-state','rebuild-jobs','rebuild-report','rebuild-history','rebuild-prepare','rebuild-review','rebuild-replay','rebuild-publish'):
        rebuild = commands.add_parser(name)
        rebuild.add_argument('project')
        rebuild.add_argument('branch')
        if name in ('rebuild-report','rebuild-history','rebuild-prepare','rebuild-replay'): rebuild.add_argument('--epoch',type=int,required=True)
        if name=='rebuild-prepare':
            rebuild.add_argument('chapter')
            rebuild.add_argument('--start',type=int,required=True)
            rebuild.add_argument('--end',type=int,required=True)
        if name in ('rebuild-review','rebuild-publish'):
            rebuild.add_argument('file',type=Path)
            rebuild.add_argument('--confirm-author',action='store_true')
    for name in ('plan-state', 'plan-versions', 'plan-version', 'plan-save', 'plan-revise', 'plan-select', 'plan-reference'):
        plan = commands.add_parser(name)
        plan.add_argument('project')
        plan.add_argument('branch')
        if name == 'plan-version': plan.add_argument('version')
        elif name not in ('plan-state', 'plan-versions'): plan.add_argument('file', type=Path)
        if name == 'plan-select': plan.add_argument('--confirm-author', action='store_true')
    context = commands.add_parser('context-build')
    context.add_argument('project')
    context.add_argument('branch')
    context.add_argument('file', type=Path, help='UTF-8 context request JSON')
    for name in ('extraction-prepare', 'extraction-check', 'extraction-accept'):
        extraction = commands.add_parser(name)
        extraction.add_argument('file', type=Path, help='UTF-8 JSON request')
        if name == 'extraction-accept':
            extraction.add_argument('--confirm-author', action='store_true')
    for name in ('memory-state', 'memory-apply', 'memory-query', 'memory-record', 'memory-alias'):
        memory = commands.add_parser(name)
        memory.add_argument('project')
        memory.add_argument('branch')
        if name in ('memory-apply', 'memory-query', 'memory-alias'):
            memory.add_argument('file', type=Path)
        if name == 'memory-apply':
            memory.add_argument('--confirm-author', action='store_true')
        if name == 'memory-record':
            memory.add_argument('record_id')
        if name == 'memory-alias':
            memory.add_argument('--name', required=True)
            memory.add_argument('--speaker')
    for name in ('documents', 'article-import', 'article-info', 'article-export', 'article-map',
                 'refinement-create', 'refinement-state', 'document-source'):
        document = commands.add_parser(name)
        document.add_argument('project')
        if name not in ('documents', 'refinement-create', 'refinement-state'):
            document.add_argument('document_id')
        if name in ('article-import', 'article-export', 'refinement-create'):
            document.add_argument('file', type=Path)
        if name == 'article-import':
            document.add_argument('--title', required=True)
            document.add_argument('--encoding', default='utf-8')
        if name == 'article-export':
            document.add_argument('--original', action='store_true')
        if name == 'article-map':
            document.add_argument('start', type=int)
            document.add_argument('end', type=int)
        if name == 'refinement-state':
            document.add_argument('job_id')
        if name == 'document-source':
            document.add_argument('version_id')
    for name in ('preference-event', 'preference-propose', 'preference-change', 'preference-release',
                 'preferences', 'preference-events', 'preference-release-state'):
        preference = commands.add_parser(name)
        preference.add_argument('project')
        if name in ('preference-event', 'preference-propose', 'preference-change', 'preference-release'):
            preference.add_argument('file', type=Path, help='UTF-8 JSON request')
        if name == 'preference-change':
            preference.add_argument('--confirm-author', action='store_true')
        if name == 'preference-release-state':
            preference.add_argument('release_id')
    for name in ('draft-start', 'drafts', 'draft-state', 'draft-save', 'draft-export', 'draft-recover'):
        draft = commands.add_parser(name)
        draft.add_argument('project')
        draft.add_argument('chapter')
        if name != 'drafts':
            draft.add_argument('draft_id', help='32 lowercase hex characters; reuse on retry')
        if name in ('draft-start', 'draft-save'):
            draft.add_argument('--writer-session', required=True)
            draft.add_argument('--kind', choices=('author', 'model'), required=True)
            draft.add_argument('--base-revision', type=int, required=True)
        if name == 'draft-start':
            draft.add_argument('--expected-current', required=True, help='version ID or none')
        if name in ('draft-save', 'draft-export'):
            draft.add_argument('file', type=Path)
        if name in ('draft-save', 'draft-export', 'draft-recover'):
            draft.add_argument('--seq', type=int, required=True)
        if name in ('draft-save', 'draft-recover'):
            draft.add_argument('--hash', dest='content_hash', required=True)
        if name == 'draft-save':
            draft.add_argument('--composition-pending', action='store_true')
        if name == 'draft-recover':
            draft.add_argument('--confirm-author', action='store_true')
    for name in ('backup', 'restore'):
        action = commands.add_parser(name)
        action.add_argument('target', type=Path, help='new directory; existing parent required')
    state = commands.add_parser('state')
    state.add_argument('project')
    state.add_argument('chapter')
    for name in ('accept', 'withdraw'):
        action = commands.add_parser(name)
        action.add_argument('project')
        action.add_argument('chapter')
        action.add_argument('target', help='version ID for accept, event ID for withdraw')
        action.add_argument('--base-revision', type=int, required=True)
        action.add_argument('--expected-current', required=True, help='version ID or none')
        action.add_argument('--request-id', required=True, help='32 lowercase hex characters; reuse on retry')
        action.add_argument('--confirm-author', action='store_true')
        if name == 'accept':
            action.add_argument('--review', type=Path, required=True, help='author review JSON')
            action.add_argument('--candidate-hash', required=True)
        else:
            action.add_argument('--reason', required=True)
    create = commands.add_parser('create-project')
    create.add_argument('title')
    chapters = commands.add_parser('chapters')
    chapters.add_argument('project')
    chapter = commands.add_parser('create-chapter')
    chapter.add_argument('project')
    chapter.add_argument('title')
    versions = commands.add_parser('versions')
    versions.add_argument('project')
    versions.add_argument('chapter')
    ingest = commands.add_parser('import')
    ingest.add_argument('project')
    ingest.add_argument('chapter')
    ingest.add_argument('file', type=Path)
    ingest.add_argument('--parent')
    export = commands.add_parser('export')
    export.add_argument('project')
    export.add_argument('chapter')
    export.add_argument('version')
    export.add_argument('file', type=Path)
    args = parser.parse_args()
    try:
        if args.command.startswith('workspace-'):
            from engine.workspace_backup import create_workspace_backup, verify_workspace_backup, restore_workspace_backup
            if args.command=='workspace-backup':result=create_workspace_backup(args.directory,args.target)
            elif args.command=='workspace-restore':result=restore_workspace_backup(args.directory,args.target)
            else:
                manifest=verify_workspace_backup(args.directory)
                result={'verified':True,'files':len(manifest['files']),'credentials_included':False}
            print(json.dumps(result,ensure_ascii=False,indent=2))
            return 0
        if args.command in ('backup', 'verify-backup', 'restore'):
            if args.command == 'backup':
                result = create_backup(args.directory, args.target)
            elif args.command == 'restore':
                result = restore_backup(args.directory, args.target)
            else:
                manifest = verify_backup(args.directory)
                result = {key: value for key, value in manifest.items() if key != 'files'}
                result.update(verified=True, files=len(manifest['files']))
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        library = Library(args.directory, upgrade=args.command == 'migrate')
        if args.command == 'scene-prepare':
            with args.file.open('rb') as source: raw = source.read(2_000_001)
            if len(raw)>2_000_000: raise LibraryError('场景请求文件超过上限。')
            request=json.loads(raw,object_pairs_hook=unique_keys)
            runtime=SkillRuntime(args.runtime_directory) if args.runtime_directory else None
            result=SceneRunner(library,SkillRegistry(args.skill_root),runtime).prepare(
                args.project,args.branch,request,model=args.model).record
        elif args.command in ('scene-save','scene-accept'):
            with args.file.open('rb') as source: raw=source.read(2_000_001)
            if len(raw)>2_000_000: raise LibraryError('场景候选请求超过上限。')
            request=json.loads(raw,object_pairs_hook=unique_keys)
            if not isinstance(request,dict) or 'author_confirmed' in request:
                raise LibraryError('场景候选请求须为对象，作者确认只能通过命令行参数提供。')
            service=SceneCandidates(library,SkillRegistry(args.skill_root),SkillRuntime(args.runtime_directory))
            method=service.save if args.command=='scene-save' else service.accept
            if args.command=='scene-accept': request['author_confirmed']=args.confirm_author
            try: inspect.signature(method).bind(args.project,args.chapter,**request)
            except TypeError as exc: raise LibraryError('场景候选字段缺失或包含额外字段。') from exc
            result=method(args.project,args.chapter,**request)
        elif args.command in ('memory-withdraw-preview','memory-withdraw'):
            request=json.loads(args.file.read_text('utf-8-sig'))
            service=MemoryRetirement(library)
            result=(service.preview(args.project,args.branch,request) if args.command=='memory-withdraw-preview' else
                    service.withdraw(args.project,args.branch,request,author_confirmed=args.confirm_author))
        elif args.command.startswith('rebuild-'):
            result = rebuild_command(library, args)
        elif args.command.startswith('plan-'):
            result = plan_command(PlanStore(library), args)
        elif args.command == 'context-build':
            result = context_command(ContextBuilder(library), args)
        elif args.command.startswith('extraction-'):
            result = extraction_command(MemoryExtractor(library), args)
        elif args.command.startswith('memory-'):
            result = memory_command(MemoryStore(library), args)
        elif args.command == 'documents' or args.command.startswith(('article-', 'refinement-', 'document-')):
            result = document_command(DocumentStore(library), args)
        elif args.command == 'preferences' or args.command.startswith('preference-'):
            result = preference_command(PreferenceStore(library), args)
        elif args.command == 'drafts' or args.command.startswith('draft-'):
            result = draft_command(DraftStore(library), args)
        elif args.command == 'projects':
            result = library.list_projects()
        elif args.command == 'audit':
            result = library.audit()
        elif args.command == 'migrate':
            result = {'schema_version': SCHEMA_VERSION, 'status': 'ready'}
        elif args.command == 'state':
            result = library.acceptance_state(args.project, args.chapter)
        elif args.command in ('accept', 'withdraw'):
            common = dict(base_revision=args.base_revision,
                          expected_current_version=None if args.expected_current == 'none' else args.expected_current,
                          request_id=args.request_id, author_confirmed=args.confirm_author)
            if args.command == 'accept':
                result = library.accept(args.project, args.chapter, args.target,
                                        candidate_hash=args.candidate_hash,
                                        review=json.loads(args.review.read_text('utf-8-sig')), **common)
            else:
                result = library.withdraw(args.project, args.chapter, args.target, reason=args.reason, **common)
        elif args.command == 'create-project':
            result = {'project_id': library.create_project(args.title)}
        elif args.command == 'chapters':
            result = library.list_chapters(args.project)
        elif args.command == 'create-chapter':
            result = {'chapter_id': library.create_chapter(args.project, args.title)}
        elif args.command == 'versions':
            result = library.list_versions(args.project, args.chapter)
        elif args.command == 'import':
            result = library.add_version(args.project, args.chapter, args.file.read_bytes(),
                                         parent_id=args.parent,
                                         status='candidate' if args.parent else 'original')
        else:
            data = library.read_version(args.project, args.chapter, args.version)
            with args.file.open('xb') as file:
                file.write(data)
            result = {'exported': str(args.file), 'bytes': len(data)}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 2 if args.command == 'audit' and result['recovery_required'] else 0
    except ContextBlocked as exc:
        print(json.dumps({'error':str(exc),'reason':exc.reason,'details':exc.details},ensure_ascii=False))
        return 1
    except (LibraryError, SkillError, OSError, sqlite3.Error, ValueError) as exc:
        print(json.dumps({'error': str(exc)}, ensure_ascii=False))
        return 1


def rebuild_command(library, args):
    if args.command=='rebuild-state': return MemoryReadiness(library).state(args.project,args.branch)
    if args.command=='rebuild-jobs': return MemoryReadiness(library).jobs(args.project,args.branch)
    if args.command=='rebuild-replay': return MemoryReplay(library).run(args.project,args.branch,epoch=args.epoch)
    if args.command=='rebuild-publish':
        return MemoryRelease(library).publish(args.project,args.branch,json.loads(args.file.read_text('utf-8-sig')),
                                              author_confirmed=args.confirm_author)
    store = RebuildReview(library)
    if args.command=='rebuild-history': return store.history(args.project,args.branch,epoch=args.epoch)
    if args.command=='rebuild-report': return store.report(args.project,args.branch,epoch=args.epoch)
    if args.command=='rebuild-prepare':
        return store.prepare(args.project,args.branch,epoch=args.epoch,chapter_id=args.chapter,start=args.start,end=args.end)
    return store.submit(args.project,args.branch,json.loads(args.file.read_text('utf-8-sig')),
                        author_confirmed=args.confirm_author)


def plan_command(store, args):
    if args.command == 'plan-state': return store.state(args.project, args.branch)
    if args.command == 'plan-versions': return store.versions(args.project, args.branch)
    if args.command == 'plan-version': return store.version(args.project, args.branch, args.version)
    request = json.loads(args.file.read_text('utf-8-sig'))
    if not isinstance(request, dict) or 'author_confirmed' in request:
        raise LibraryError('规划请求须为对象；作者确认只能由命令行参数提供。')
    method = {'plan-save':store.save, 'plan-revise':store.revise,
              'plan-select':store.select, 'plan-reference':store.generation_reference}[args.command]
    if args.command == 'plan-select': request['author_confirmed'] = args.confirm_author
    try:
        inspect.signature(method).bind(args.project, args.branch, **request)
    except TypeError as exc:
        raise LibraryError('规划请求字段缺失或包含额外字段。') from exc
    return method(args.project, args.branch, **request)


def context_command(builder, args):
    request = json.loads(args.file.read_text('utf-8-sig'))
    return builder.build(args.project, args.branch, request).record


def extraction_command(extractor, args):
    request = json.loads(args.file.read_text('utf-8-sig'))
    if not isinstance(request, dict) or 'author_confirmed' in request:
        raise LibraryError('请求必须为对象；作者确认只能由显式命令行参数提供。')
    if args.command == 'extraction-prepare':
        try:
            inspect.signature(extractor.prepare).bind(**request)
        except TypeError as exc:
            raise LibraryError('提取准备字段缺失或包含不支持的字段。') from exc
        scope = extractor.prepare(**request)
        return {'scope':scope.record, 'model_inputs':scope.inputs(), 'acceptance_allowed':False}
    allowed = {'scope', 'output'} if args.command == 'extraction-check' else {
        'scope', 'output', 'selected_ids', 'confirm_assertion_ids'}
    if set(request) - allowed or not {'scope', 'output'}.issubset(request) or not isinstance(request['scope'],dict):
        raise LibraryError('提取审查/接受请求字段无效。')
    scope = ExtractionScope(canonical(request['scope']))
    if args.command == 'extraction-check':
        extractor.recheck(scope)
        try:
            return validate_output('canon-propose', canonical(request['output']), memory_scope=scope).record
        except OutputError as exc:
            raise LibraryError('记忆候选结构或来源无效。') from exc
    return extractor.accept(scope, request['output'], selected_ids=request.get('selected_ids'),
        confirm_assertion_ids=request.get('confirm_assertion_ids', ()), author_confirmed=args.confirm_author)


def memory_command(store, args):
    if args.command == 'memory-state':
        return store.state(args.project, args.branch)
    if args.command == 'memory-record':
        return store.record(args.project, args.branch, args.record_id)
    request = json.loads(args.file.read_text('utf-8-sig'))
    if args.command == 'memory-apply':
        return store.apply_delta(args.project, args.branch, request, author_confirmed=args.confirm_author)
    if args.command == 'memory-alias':
        return store.resolve_alias(args.project, args.branch, request, name=args.name, speaker_id=args.speaker)
    return store.query(args.project, args.branch, request)


def document_command(store, args):
    if args.command == 'documents':
        return store.list_documents(args.project)
    if args.command == 'article-import':
        return store.import_article(args.project, document_id=args.document_id, title=args.title,
                                    data=args.file.read_bytes(), filename=args.file.name, encoding=args.encoding)
    if args.command == 'article-info':
        return store.article(args.project, args.document_id)
    if args.command == 'article-map':
        return store.map_span(args.project, args.document_id, args.start, args.end)
    if args.command == 'document-source':
        return store.source(args.project, args.document_id, args.version_id)
    if args.command == 'refinement-create':
        return store.create_job(args.project, json.loads(args.file.read_text('utf-8-sig')))
    if args.command == 'refinement-state':
        return store.job(args.project, args.job_id)
    data = store.read_article(args.project, args.document_id, original=args.original)
    with args.file.open('xb') as file:
        file.write(data)
    return {'exported': str(args.file), 'bytes': len(data), 'original': args.original}


def preference_command(store, args):
    if args.command == 'preferences':
        return store.state(args.project)
    if args.command == 'preference-events':
        return store.events(args.project)
    if args.command == 'preference-release-state':
        return store.release_state(args.project, args.release_id)
    payload = json.loads(args.file.read_text('utf-8-sig'))
    if not isinstance(payload, dict) or 'author_confirmed' in payload:
        raise LibraryError('请求必须为 JSON 对象；作者确认只能由命令行显式参数提供。')
    method = {'preference-event': store.record_event, 'preference-propose': store.propose,
              'preference-change': store.change, 'preference-release': store.release}[args.command]
    if args.command == 'preference-change':
        payload['author_confirmed'] = args.confirm_author
    try:
        inspect.signature(method).bind(args.project, **payload)
    except TypeError as exc:
        raise LibraryError('偏好请求字段缺失或包含不支持的字段。') from exc
    return method(args.project, **payload)


def draft_command(store, args):
    location = (args.project, args.chapter)
    if args.command == 'drafts':
        return store.list(*location)
    location += (args.draft_id,)
    if args.command == 'draft-start':
        return store.create(args.project, args.chapter, draft_id=args.draft_id,
                            writer_session_id=args.writer_session, writer_kind=args.kind,
                            base_accepted_revision=args.base_revision,
                            expected_current_version=None if args.expected_current == 'none' else args.expected_current)
    if args.command == 'draft-state':
        return store.state(*location)
    if args.command == 'draft-save':
        return store.save(*location, args.file.read_bytes(), writer_session_id=args.writer_session,
                          writer_kind=args.kind, base_accepted_revision=args.base_revision,
                          edit_seq=args.seq, content_hash=args.content_hash, composition_pending=args.composition_pending)
    if args.command == 'draft-recover':
        return store.recover(*location, edit_seq=args.seq, content_hash=args.content_hash,
                             author_confirmed=args.confirm_author)
    data = store.preview(*location, edit_seq=args.seq)
    with args.file.open('xb') as file:
        file.write(data)
    return {'exported': str(args.file), 'bytes': len(data)}


if __name__ == '__main__':
    raise SystemExit(main())
