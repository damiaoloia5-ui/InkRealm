"""Consistent local library/runtime snapshots, restoring only into a new directory."""
from contextlib import ExitStack, closing, contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
from engine import database as sqlite3
from engine.secure_storage import read_file
from engine import library_backup as files
from engine.library import LibraryError, IntegrityError, SchemaError
from engine.skill_runtime import DDL as RUNTIME_DDL, APP_ID
from engine.store import PROTOTYPE_DDL

FORMAT='inkrealm-workspace-v1'
PATTERN=re.compile(r'formal-library/(?:library\.sqlite3|blobs/[0-9a-f]{32}/[0-9a-f]{64}|manifest\.json|COMPLETE)|formal-runtime/skill-runtime\.sqlite3|prototype\.sqlite3|exports\.sqlite3|author-tools\.sqlite3|exports/[0-9a-f]{32}\.irdata|preferences\.irdata|migration-report\.irdata')
INCOMPLETE='WORKSPACE_RESTORE_INCOMPLETE'


def guard_workspace(directory):
    root=Path(directory)
    if any((root/name).exists() for name in (INCOMPLETE,'WORKSPACE_BACKUP_INCOMPLETE','WORKSPACE_COMPLETE')):
        raise IntegrityError('此目录是备份包或尚未完成恢复，不能作为工作区打开。请恢复到另一个新目录。')


def _runtime_info(path):
    with closing(files._readonly(path)) as db,closing(sqlite3.connect(':memory:')) as expected:
        for sql in RUNTIME_DDL:expected.execute(sql)
        if db.execute('PRAGMA application_id').fetchone()[0]!=APP_ID or db.execute('PRAGMA user_version').fetchone()[0]!=1 or files._schema(db)!=files._schema(expected):
            raise SchemaError('运行库结构不受支持，不能完整备份或恢复。')
        if db.execute('PRAGMA integrity_check').fetchall()!=[('ok',)] or db.execute('PRAGMA foreign_key_check').fetchall():raise IntegrityError('运行库完整性检查失败。')
        if db.execute("SELECT 1 FROM skill_calls WHERE state IN ('reserved','preparing','dispatched') LIMIT 1").fetchone():
            raise LibraryError('仍有未结束的模型调用，请停止并确认中断后再备份。')
        if db.execute("SELECT 1 FROM lifecycle_events WHERE sequence IN (SELECT max(sequence) FROM lifecycle_events WHERE kind='zhuque_job' GROUP BY entity) AND json_extract(detail,'$.state')='dispatched' LIMIT 1").fetchone():
            raise LibraryError('仍有进行中的检测请求，请等待完成或确认中断后再备份。')
        if db.execute("SELECT 1 FROM lifecycle_events WHERE sequence IN (SELECT max(sequence) FROM lifecycle_events WHERE kind='longform_query_run' GROUP BY entity,json_extract(detail,'$.query_id')) AND json_extract(detail,'$.state')='running' LIMIT 1").fetchone():
            raise LibraryError('仍有进行中的长稿验收查询，请等待完成或确认中断后再备份。')
        return {table:db.execute('SELECT count(*) FROM '+table).fetchone()[0] for table in ('skill_versions','experiments','skill_calls','lifecycle_events')}


def _prototype_info(path):
    with closing(files._readonly(path)) as db,closing(sqlite3.connect(':memory:')) as expected:
        expected.executescript(PROTOTYPE_DDL)
        if files._schema(db)!=files._schema(expected):raise SchemaError('旧书库结构不受支持。')
        if db.execute('PRAGMA integrity_check').fetchall()!=[('ok',)] or db.execute('PRAGMA foreign_key_check').fetchall():raise IntegrityError('旧书库完整性检查失败。')
        if db.execute("SELECT 1 FROM metadata WHERE key<>'host_id'").fetchone():raise SchemaError('旧书库含未支持的配置，不打包未知敏感字段。')
        return {table:db.execute('SELECT count(*) FROM '+table).fetchone()[0] for table in ('books','drafts','revisions')}


def _export_info(path):
    with closing(files._readonly(path)) as db:
        tables={row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if tables != {'files','jobs','legacy'}: raise SchemaError('资料柜结构不受支持。')
        if db.execute('PRAGMA integrity_check').fetchall()!=[('ok',)]:raise IntegrityError('资料柜完整性检查失败。')
        return {name:db.execute('SELECT count(*) FROM '+name).fetchone()[0] for name in sorted(tables)}


def _author_tools_info(path):
    from engine.author_tools import DDL
    with closing(files._readonly(path)) as db, closing(sqlite3.connect(':memory:')) as expected:
        for sql in DDL: expected.execute(sql)
        if files._schema(db) != files._schema(expected): raise SchemaError('作者工具资料结构不受支持。')
        if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]: raise IntegrityError('作者工具资料完整性检查失败。')
        return {name: db.execute('SELECT count(*) FROM ' + name).fetchone()[0] for name in ('worksheets', 'receipts')}


@contextmanager
def _write_fence(path):
    db=sqlite3.connect(path.as_uri()+'?mode=rw',uri=True,timeout=10,isolation_level=None)
    try:
        db.execute('PRAGMA trusted_schema=OFF');db.execute('BEGIN IMMEDIATE')
        yield
    finally:
        if db.in_transaction:db.rollback()
        db.close()


def _inventory(root):
    actual=set()
    for parent,dirs,names in os.walk(root,followlinks=False):
        for name in dirs+names:
            path=Path(parent)/name
            if path.is_symlink() or path.is_junction():raise IntegrityError('完整备份不能包含链接或目录联接。')
        actual.update((Path(parent)/name).relative_to(root).as_posix() for name in names)
    return actual


def _references(root,has_runtime):
    with closing(files._readonly(root/'formal-library'/'library.sqlite3')) as library:
        projects={r[0] for r in library.execute('SELECT id FROM projects')}
        tables={r[0] for r in library.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        calls=set()
        for table in ('scene_candidates','refinement_candidates'):
            if table in tables:calls.update(r[0] for r in library.execute('SELECT call_id FROM '+table))
        if 'scene_candidates' in tables:calls.update(r[0] for r in library.execute('SELECT root_call_id FROM scene_candidates'))
    if not has_runtime:
        if calls:raise IntegrityError('正文候选引用运行记录，但运行库缺失。')
        return
    with closing(files._readonly(root/'formal-runtime'/'skill-runtime.sqlite3')) as runtime:
        if any(r[0] not in projects for r in runtime.execute('SELECT project_id FROM experiments')):raise IntegrityError('运行授权引用不存在的作品。')
        known={r[0] for r in runtime.execute('SELECT id FROM skill_calls')}
        if not calls<=known:raise IntegrityError('正文候选的模型调用记录不完整。')


def create_workspace_backup(directory,target):
    source=Path(directory).resolve()
    if any((source/name).exists() for name in (INCOMPLETE,'WORKSPACE_BACKUP_INCOMPLETE','WORKSPACE_COMPLETE')):raise LibraryError('来源工作区尚未完成恢复或本身是备份包。')
    library=files._safe_file(source,'formal-library/library.sqlite3')
    optional=[name for name in ('formal-runtime/skill-runtime.sqlite3','prototype.sqlite3','exports.sqlite3','author-tools.sqlite3') if (source/name).exists()]
    sources=[library,*[files._safe_file(source,name) for name in optional]]
    with files.snapshot_lock(source),ExitStack() as stack:
        for path in sources:stack.enter_context(_write_fence(path))
        # All write fences are held before taking any database snapshot.
        target=files._new_directory(target,source)
        files._write(target/'WORKSPACE_BACKUP_INCOMPLETE',b'incomplete\n')
        files.create_backup(source/'formal-library',target/'formal-library')
        info={}
        for relative in optional:
            path=target/relative;path.parent.mkdir(exist_ok=True)
            files._snapshot_db(source/relative,path)
            info[relative]=_runtime_info(path) if relative.startswith('formal-runtime/') else _export_info(path) if relative=='exports.sqlite3' else _author_tools_info(path) if relative=='author-tools.sqlite3' else _prototype_info(path)
        _references(target,'formal-runtime/skill-runtime.sqlite3' in optional)
        extra=[path for path in (source/'exports').glob('*.irdata')]
        extra.extend(source/name for name in ('preferences.irdata','migration-report.irdata') if (source/name).is_file())
        for path in extra:
            relative=path.relative_to(source).as_posix()
            if not PATTERN.fullmatch(relative):raise LibraryError('附加资料名称无效，未完成备份。')
            files._copy_checked(files._safe_file(source,relative),target/relative)
        names=_inventory(target)-{'WORKSPACE_BACKUP_INCOMPLETE','vault.json'}
        records={name:files._file_info(files._safe_file(target,name)) for name in sorted(names)}
        manifest={'format':FORMAT,'created_at':datetime.now(timezone.utc).isoformat(),'files':records,'databases':info,
                  'credentials_included':False,'restore_requires_new_directory':True}
        raw=json.dumps(manifest,ensure_ascii=False,sort_keys=True).encode('utf-8')
        if len(raw)>files.MAX_MANIFEST_BYTES:raise LibraryError('完整备份清单超过上限。')
        files._write(target/'workspace-manifest.json',raw)
        files._write(target/'WORKSPACE_COMPLETE',hashlib.sha256(raw).hexdigest().encode('ascii'))
        (target/'WORKSPACE_BACKUP_INCOMPLETE').unlink()
        return {'backup':str(target),'files':len(records),'databases':info,'credentials_included':False}


def verify_workspace_backup(directory):
    root=Path(directory).resolve()
    if any((root/name).exists() for name in (INCOMPLETE,'WORKSPACE_BACKUP_INCOMPLETE')):raise IntegrityError('完整工作区备份未完成。')
    path=files._safe_file(root,'workspace-manifest.json')
    if path.stat().st_size>files.MAX_MANIFEST_BYTES:raise IntegrityError('完整备份清单过大。')
    raw=read_file(path);complete=files._safe_file(root,'WORKSPACE_COMPLETE')
    if complete.stat().st_size!=64 or complete.read_bytes()!=hashlib.sha256(raw).hexdigest().encode('ascii'):raise IntegrityError('完整备份清单指纹不匹配。')
    try:manifest=json.loads(raw,object_pairs_hook=files._json_unique)
    except (ValueError,UnicodeError) as exc:raise IntegrityError('完整备份清单格式无效。') from exc
    if not isinstance(manifest,dict) or manifest.get('format')!=FORMAT or manifest.get('credentials_included') is not False:raise IntegrityError('完整备份格式不受支持。')
    records=manifest.get('files')
    if not isinstance(records,dict) or not 1<=len(records)<=files.MAX_FILES+5:raise IntegrityError('完整备份文件清单无效。')
    for name,expected in records.items():
        if not PATTERN.fullmatch(name) or not isinstance(expected,dict) or set(expected)!={'sha256','size'} or type(expected['size']) is not int or expected['size']<0 or not isinstance(expected['sha256'],str) or not re.fullmatch('[0-9a-f]{64}',expected['sha256']):raise IntegrityError('完整备份含未支持文件或路径。')
        if files._file_info(files._safe_file(root,name))!=expected:raise IntegrityError('完整备份文件内容已变化。')
    if _inventory(root)!=set(records)|{'workspace-manifest.json','WORKSPACE_COMPLETE'}|({'vault.json'} if (root/'vault.json').is_file() else set()):raise IntegrityError('完整备份含多余或缺失文件。')
    files.verify_backup(root/'formal-library')
    info={}
    for name,inspect in (('formal-runtime/skill-runtime.sqlite3',_runtime_info),('prototype.sqlite3',_prototype_info),('exports.sqlite3',_export_info),('author-tools.sqlite3',_author_tools_info)):
        if name in records:info[name]=inspect(root/name)
    if info!=manifest.get('databases'):raise IntegrityError('完整备份数据库清单不匹配。')
    _references(root,'formal-runtime/skill-runtime.sqlite3' in records)
    return manifest


def _pause_restored_runtime(path):
    with closing(sqlite3.connect(path)) as db,db:
        disabled=db.execute('UPDATE experiments SET active=0,revision=revision+1 WHERE active<>0').rowcount
        paused=0
        for kind in ('research_schedule','research_analysis_config','folder_learning_config'):
            rows=db.execute('SELECT entity,detail FROM lifecycle_events WHERE sequence IN (SELECT max(sequence) FROM lifecycle_events WHERE kind=? GROUP BY entity)',(kind,)).fetchall()
            for entity,raw in rows:
                value=json.loads(raw)
                if value['plan']['enabled']:
                    value['plan']['enabled']=False;value['revision']+=1
                    db.execute('INSERT INTO lifecycle_events(kind,entity,detail,created) VALUES(?,?,?,?)',(kind,entity,json.dumps(value,ensure_ascii=False),datetime.now(timezone.utc).timestamp()));paused+=1
        db.execute('INSERT INTO lifecycle_events(kind,entity,detail,created) VALUES(?,?,?,?)',('workspace_restored','workspace',json.dumps({'experiments_disabled':disabled,'plans_paused':paused}),datetime.now(timezone.utc).timestamp()))
    return {'experiments_disabled':disabled,'plans_paused':paused}


def restore_workspace_backup(directory,target):
    source=Path(directory).resolve();manifest=verify_workspace_backup(source)
    target=files._new_directory(target,source);files._write(target/INCOMPLETE,b'incomplete\n')
    # Copy against the originally verified hashes; a changing backup cannot replace the snapshot unnoticed.
    for relative,expected in manifest['files'].items():files._copy_checked(files._safe_file(source,relative),target/relative,expected)
    files.verify_backup(target/'formal-library')
    for name,inspect in (('formal-runtime/skill-runtime.sqlite3',_runtime_info),('prototype.sqlite3',_prototype_info),('exports.sqlite3',_export_info),('author-tools.sqlite3',_author_tools_info)):
        if name in manifest['files']:inspect(target/name)
    _references(target,'formal-runtime/skill-runtime.sqlite3' in manifest['files'])
    safety=_pause_restored_runtime(target/'formal-runtime'/'skill-runtime.sqlite3') if 'formal-runtime/skill-runtime.sqlite3' in manifest['files'] else {}
    # Formal library backup markers are not part of an opened library; only remove the known copies in this new target.
    for name in ('manifest.json','COMPLETE'):(target/'formal-library'/name).unlink()
    report={'restored':str(target),'files':len(manifest['files']),'credentials_included':False,'automatic_tasks_paused':True,**safety}
    files._write(target/'WORKSPACE_RESTORE_REPORT.json',json.dumps(report,ensure_ascii=False,indent=2).encode('utf-8'))
    (target/INCOMPLETE).unlink()
    return report
