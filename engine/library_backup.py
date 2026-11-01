"""Explicit local snapshots of the formal library, never directory-wide copies."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
from engine import database as sqlite3
from engine.secure_storage import read_file, protect_file, inherit_vault

from engine.library import DDL, ACCEPTANCE_DDL, DRAFT_DDL, SCHEMA_VERSION, LibraryError, IntegrityError, SchemaError
from engine.preference_schema import PREFERENCE_DDL
from engine.document_schema import DOCUMENT_DDL, DOCUMENT_BLOB_QUERY
from engine.memory_schema import MEMORY_DDL
from engine.plan_schema import PLAN_DDL
from engine.readiness_schema import READINESS_DDL
from engine.rebuild_review_schema import REBUILD_REVIEW_DDL
from engine.retirement_schema import RETIREMENT_DDL
from engine.ready_release_schema import READY_RELEASE_DDL
from engine.scene_candidate_schema import SCENE_CANDIDATE_DDL
from engine.refinement_schema import REFINEMENT_DDL
from engine.detection_schema import DETECTION_DDL, DETECTION_BLOB_QUERY
from engine.detection_attempt_schema import ATTEMPT_DDL
from engine.longform_schema import LONGFORM_DDL, LONGFORM_BLOB_QUERY
from engine.article_revision_schema import replace_version_table
from engine.world_schema import WORLD_DDL


FORMAT_VERSION = 1
MAX_MANIFEST_BYTES = 10 * 1024 * 1024
MAX_FILES = 100_000
FILE_PATTERN = re.compile(r'library\.sqlite3|blobs/[0-9a-f]{32}/[0-9a-f]{64}')


def _readonly(path):
    db = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=10)
    db.execute('PRAGMA trusted_schema=OFF')
    return db


def _schema(db):
    return db.execute("SELECT type,name,tbl_name,sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY name").fetchall()


def _database_info(path):
    with closing(_readonly(path)) as db:
        version = db.execute('PRAGMA user_version').fetchone()[0]
        if version not in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18):
            raise SchemaError('备份 schema 不受支持。')
        # Fail closed for added tables/config, including credential-bearing extensions.
        with closing(sqlite3.connect(':memory:')) as expected:
            for sql in (DDL + (ACCEPTANCE_DDL if version >= 2 else []) + (DRAFT_DDL if version >= 3 else [])
                        + (PREFERENCE_DDL if version >= 4 else []) + (DOCUMENT_DDL if version >= 5 else [])
                        + (MEMORY_DDL if version >= 6 else []) + (PLAN_DDL if version >= 7 else [])
                        + (READINESS_DDL if version >= 8 else []) + (REBUILD_REVIEW_DDL if version >= 9 else [])
                        + (RETIREMENT_DDL if version >= 10 else []) + (READY_RELEASE_DDL if version >= 11 else [])
                        + (SCENE_CANDIDATE_DDL if version >= 12 else []) + (REFINEMENT_DDL if version >= 13 else [])
                        + (DETECTION_DDL if version >= 14 else []) + (ATTEMPT_DDL if version >= 15 else [])
                        + (LONGFORM_DDL if version >= 16 else []) + (WORLD_DDL if version >= 18 else [])):
                expected.execute(sql)
            if version>=17:replace_version_table(expected)
            if _schema(db) != _schema(expected):
                raise SchemaError('数据库结构与受支持版本不一致，拒绝打包或恢复。')
        if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)] or db.execute('PRAGMA foreign_key_check').fetchall():
            raise IntegrityError('数据库完整性或引用校验失败。')
        references = set()
        query = 'SELECT project_id,content_hash FROM versions'
        if version >= 3:
            query += ' UNION SELECT project_id,content_hash FROM draft_saves'
        if version >= 5:
            query += ' UNION ' + DOCUMENT_BLOB_QUERY
        if version >= 13:
            query += ' UNION SELECT project_id,content_hash FROM refinement_candidates'
        if version >= 14:
            query += ' UNION ' + DETECTION_BLOB_QUERY
        if version >= 16:
            query += ' UNION ' + LONGFORM_BLOB_QUERY
        for project, digest in db.execute(query):
            relative = f'blobs/{project}/{digest}'
            if not FILE_PATTERN.fullmatch(relative):
                raise IntegrityError('数据库含无效正文路径。')
            references.add(relative)
        info = {'schema_version': version, 'projects': db.execute('SELECT count(*) FROM projects').fetchone()[0],
                'chapters': db.execute('SELECT count(*) FROM chapters').fetchone()[0],
                'versions': db.execute('SELECT count(*) FROM versions').fetchone()[0]}
        if version >= 3:
            info.update(drafts=db.execute('SELECT count(*) FROM draft_sessions').fetchone()[0],
                        draft_saves=db.execute('SELECT count(*) FROM draft_saves').fetchone()[0])
        if version >= 4:
            info.update(preference_events=db.execute('SELECT count(*) FROM preference_events').fetchone()[0],
                        preferences=db.execute('SELECT count(*) FROM style_preferences').fetchone()[0],
                        preference_releases=db.execute('SELECT count(*) FROM preference_releases').fetchone()[0])
        if version >= 5:
            info.update(articles=db.execute('SELECT count(*) FROM text_documents').fetchone()[0],
                        article_versions=db.execute('SELECT count(*) FROM document_versions').fetchone()[0],
                        refinement_jobs=db.execute('SELECT count(*) FROM refinement_jobs').fetchone()[0])
        if version >= 6:
            info.update(memory_records=db.execute('SELECT count(*) FROM memory_records').fetchone()[0],
                        memory_batches=db.execute('SELECT count(*) FROM memory_batches').fetchone()[0])
        if version >= 7:
            info.update(plan_versions=db.execute('SELECT count(*) FROM plan_versions').fetchone()[0],
                        plan_selections=db.execute('SELECT count(*) FROM plan_selections').fetchone()[0])
        if version >= 8:
            info.update(memory_rebuilds=db.execute('SELECT count(*) FROM memory_rebuilds').fetchone()[0])
        if version >= 9:
            info.update(rebuild_reviews=db.execute('SELECT count(*) FROM rebuild_reviews').fetchone()[0])
        if version >= 10:
            info.update(memory_retirements=db.execute('SELECT count(*) FROM memory_retirements').fetchone()[0])
        if version >= 11:
            info.update(memory_ready_releases=db.execute('SELECT count(*) FROM memory_ready_releases').fetchone()[0])
        if version >= 12:
            info.update(scene_candidates=db.execute('SELECT count(*) FROM scene_candidates').fetchone()[0])
        if version >= 13:
            info.update(refinement_candidates=db.execute('SELECT count(*) FROM refinement_candidates').fetchone()[0])
        if version >= 14:
            info.update(detection_reports=db.execute('SELECT count(*) FROM detection_reports').fetchone()[0])
        if version >= 15:
            info.update(detection_groups=db.execute('SELECT count(*) FROM detection_groups').fetchone()[0],
                        detection_attempts=db.execute('SELECT count(*) FROM detection_attempts').fetchone()[0],
                        detection_outcomes=db.execute('SELECT count(*) FROM detection_outcomes').fetchone()[0])
        if version >= 16:
            info.update(longform_batches=db.execute('SELECT count(*) FROM longform_batches').fetchone()[0],
                        longform_events=db.execute('SELECT count(*) FROM longform_events').fetchone()[0],
                        longform_outputs=db.execute('SELECT count(*) FROM longform_outputs').fetchone()[0])
        return info, references


def _snapshot_db(source, target):
    with closing(_readonly(source)) as src, closing(sqlite3.connect(target)) as dest:
        src.backup(dest)
        dest.execute('PRAGMA journal_mode=DELETE')
    # Windows FlushFileBuffers requires a handle opened for writing.
    with target.open('r+b') as file:
        os.fsync(file.fileno())


def _file_info(path):
    digest, size = hashlib.sha256(), 0
    with path.open('rb') as file:
        while chunk := file.read(1024 * 1024):
            digest.update(chunk)
            size += len(chunk)
    return {'sha256': digest.hexdigest(), 'size': size}


def _copy_checked(source, target, expected=None):
    target.parent.mkdir(parents=True, exist_ok=True)
    digest, size = hashlib.sha256(), 0
    with source.open('rb') as src, target.open('xb') as dest:
        while chunk := src.read(1024 * 1024):
            dest.write(chunk)
            digest.update(chunk)
            size += len(chunk)
        dest.flush()
        os.fsync(dest.fileno())
    actual = {'sha256': digest.hexdigest(), 'size': size}
    if expected is not None and actual != expected:
        raise IntegrityError('文件复制校验失败。')
    if _file_info(target) != actual:
        raise IntegrityError('目标文件回读校验失败。')
    return actual


def _write(path, data):
    with path.open('xb') as file:
        file.write(protect_file(path,data) if path.suffix=='.json' else data)
        file.flush()
        os.fsync(file.fileno())


def _safe_file(root, relative):
    path = root / relative
    for part in (path, *path.parents):
        if part == root:
            break
        if part.is_symlink() or part.is_junction():
            raise IntegrityError('备份文件不能经过符号链接或目录联接。')
    if not path.is_file() or not path.resolve().is_relative_to(root):
        raise IntegrityError('引用文件缺失或路径越界。')
    return path


def _new_directory(target, source, *, allow_nested=False):
    target = Path(target).absolute()
    if target.is_symlink() or target.is_junction():
        raise LibraryError('目标必须是不存在的新目录。')
    target = target.resolve()
    if (source.is_relative_to(target) or target.is_relative_to(source / 'blobs')
            or (not allow_nested and target.is_relative_to(source))):
        raise LibraryError('目标不能覆盖来源或位于正文目录内。')
    # Require an existing parent; mkdir without exist_ok never reuses user data.
    target.mkdir()
    inherit_vault(source,target)
    return target


@contextmanager
def snapshot_lock(source):
    """Coordinate snapshots; any future blob collector must acquire this same lock."""
    path = source / '.snapshot.lock'
    if path.is_symlink():
        raise IntegrityError('快照锁不能是链接。')
    with path.open('a+b') as lock:
        if os.fstat(lock.fileno()).st_size == 0:
            lock.write(b'0')
            lock.flush()
        lock.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise LibraryError('该资料库已有备份操作，请稍后重试。') from exc
        try:
            yield
        finally:
            if os.name == 'nt':
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock, fcntl.LOCK_UN)


def create_backup(directory: Path, target: Path):
    source = Path(directory).resolve()
    if any((source / name).exists() for name in ('RESTORE_INCOMPLETE', 'BACKUP_INCOMPLETE', 'COMPLETE')):
        raise LibraryError('来源不是可用资料库；备份包需先恢复。')
    database = _safe_file(source, 'library.sqlite3')
    with snapshot_lock(source):
        return _create_backup(source, database, target)


def _create_backup(source, database, target):
    target = _new_directory(target, source, allow_nested=True)
    _write(target / 'BACKUP_INCOMPLETE', b'incomplete\n')
    _snapshot_db(database, target / 'library.sqlite3')
    info, references = _database_info(target / 'library.sqlite3')
    if len(references) + 1 > MAX_FILES:
        raise LibraryError('备份文件数量超出当前格式限制。')
    files = {'library.sqlite3': _file_info(target / 'library.sqlite3')}
    # All application writes publish immutable blobs before committing their references.
    # There is no garbage collector; new commits cannot invalidate this DB snapshot.
    for relative in sorted(references):
        record = _copy_checked(_safe_file(source, relative), target / relative)
        if hashlib.sha256(read_file(target / relative)).hexdigest() != relative.rsplit('/', 1)[1]:
            raise IntegrityError('来源正文 hash 不符，备份未完成。')
        files[relative] = record
    manifest = {'format_version': FORMAT_VERSION, **info,
                'created_at': datetime.now(timezone.utc).isoformat(), 'files': files}
    raw = json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2).encode('utf-8')
    if len(raw) > MAX_MANIFEST_BYTES:
        raise LibraryError('备份清单超出大小限制。')
    _write(target / 'manifest.json', raw)
    _write(target / 'COMPLETE', hashlib.sha256(raw).hexdigest().encode('ascii'))
    (target / 'BACKUP_INCOMPLETE').unlink()
    return {'backup': str(target), **info, 'files': len(files)}


def _json_unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise IntegrityError('备份清单含重复字段。')
        result[key] = value
    return result


def verify_backup(directory: Path):
    root = Path(directory).resolve()
    if (root / 'BACKUP_INCOMPLETE').exists() or (root / 'RESTORE_INCOMPLETE').exists():
        raise IntegrityError('备份未完成。')
    manifest_path = _safe_file(root, 'manifest.json')
    if manifest_path.stat().st_size > MAX_MANIFEST_BYTES:
        raise IntegrityError('备份清单过大。')
    raw = read_file(manifest_path)
    complete = _safe_file(root, 'COMPLETE')
    if complete.stat().st_size != 64 or complete.read_bytes() != hashlib.sha256(raw).hexdigest().encode('ascii'):
        raise IntegrityError('备份清单校验失败。')
    try:
        manifest = json.loads(raw, object_pairs_hook=_json_unique)
    except (ValueError, UnicodeError) as exc:
        raise IntegrityError('备份清单格式错误。') from exc
    if not isinstance(manifest, dict) or type(manifest.get('format_version')) is not int or manifest['format_version'] != FORMAT_VERSION:
        raise IntegrityError('备份格式不受支持。')
    files = manifest.get('files')
    if not isinstance(files, dict) or not 1 <= len(files) <= MAX_FILES:
        raise IntegrityError('备份文件清单无效。')
    for relative, expected in files.items():
        if (not FILE_PATTERN.fullmatch(relative) or not isinstance(expected, dict)
                or set(expected) != {'sha256', 'size'} or type(expected['size']) is not int
                or expected['size'] < 0 or not isinstance(expected['sha256'], str)
                or not re.fullmatch('[0-9a-f]{64}', expected['sha256'])):
            raise IntegrityError('备份文件条目无效。')
        path = _safe_file(root, relative)
        if _file_info(path) != expected:
            raise IntegrityError('备份文件 hash 或长度不符。')
        if relative.startswith('blobs/') and hashlib.sha256(read_file(path)).hexdigest() != relative.rsplit('/', 1)[1]:
            raise IntegrityError('正文地址与 hash 不符。')
    actual = set()
    for parent, directories, names in os.walk(root, followlinks=False):
        for name in directories + names:
            path = Path(parent) / name
            if path.is_symlink() or path.is_junction():
                raise IntegrityError('备份包含链接。')
        actual.update((Path(parent) / name).relative_to(root).as_posix() for name in names)
    if actual != set(files) | {'manifest.json', 'COMPLETE'} | ({'vault.json'} if (root/'vault.json').is_file() else set()):
        raise IntegrityError('备份包含未列明文件或缺少文件。')
    info, references = _database_info(_safe_file(root, 'library.sqlite3'))
    if set(files) != references | {'library.sqlite3'} or any(manifest.get(key) != value for key, value in info.items()):
        raise IntegrityError('备份清单与数据库引用不一致。')
    return manifest


def restore_backup(directory: Path, target: Path):
    source = Path(directory).resolve()
    manifest = verify_backup(source)
    target = _new_directory(target, source)
    _write(target / 'RESTORE_INCOMPLETE', b'incomplete\n')
    for relative, expected in manifest['files'].items():
        _copy_checked(_safe_file(source, relative), target / relative, expected)
    info, references = _database_info(target / 'library.sqlite3')
    if set(manifest['files']) != references | {'library.sqlite3'}:
        raise IntegrityError('恢复后的数据库引用不一致。')
    (target / 'blobs').mkdir(exist_ok=True)
    (target / 'RESTORE_INCOMPLETE').unlink()
    return {'restored': str(target), **info, 'files': len(manifest['files']),
            'requires_migration': info['schema_version'] < SCHEMA_VERSION}
