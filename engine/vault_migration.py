"""Copy a validated legacy workspace into a new encrypted vault; never rekey in place."""
from contextlib import ExitStack, closing
import hashlib
import json
import os
from pathlib import Path

from engine.database import driver
from engine import database
from engine.credential_vault import CredentialVault, VaultFailure
from engine.secure_storage import atomic_write, protect_file, protector_for
from engine import library_backup as files
from engine.workspace_backup import guard_workspace, _write_fence, _runtime_info, _prototype_info, _references, _pause_restored_runtime


def migrate_legacy(source,target):
    source=Path(source).resolve();target=Path(target).resolve()
    marker=target/'MIGRATION_INCOMPLETE'
    atomic_write(marker,b'incomplete')
    if not source.is_dir() or source==target or source.is_relative_to(target) or target.is_relative_to(source):
        raise VaultFailure('请选择独立的旧资料目录，不能选择当前新目录或它的上级。')
    if (source/'vault.json').exists():raise VaultFailure('此处只迁移旧版资料；加密资料请使用完整文件夹或备份恢复。')
    if not protector_for(target):raise VaultFailure('目标资料库尚未解锁。')
    guard_workspace(source)
    relative_names=[name for name in ('prototype.sqlite3','formal-library/library.sqlite3','formal-runtime/skill-runtime.sqlite3') if (source/name).is_file()]
    if not relative_names:raise VaultFailure('所选目录中没有墨境资料库。')
    with files.snapshot_lock(source),ExitStack() as stack:
        for name in relative_names:stack.enter_context(_write_fence(files._safe_file(source,name)))
        refs=set()
        if 'formal-library/library.sqlite3' in relative_names:
            _,refs=files._database_info(source/'formal-library/library.sqlite3')
        if 'formal-runtime/skill-runtime.sqlite3' in relative_names:_runtime_info(source/'formal-runtime/skill-runtime.sqlite3')
        if 'prototype.sqlite3' in relative_names:_prototype_info(source/'prototype.sqlite3')
        for name in relative_names:
            original=files._safe_file(source,name);destination=target/name
            destination.parent.mkdir(parents=True,exist_ok=True)
            if destination.exists():raise VaultFailure('迁移目标已经有数据库，未覆盖。')
            with closing(driver.connect(original.as_uri()+'?mode=ro',uri=True)) as src:
                version=src.execute('PRAGMA user_version').fetchone()[0]
                application=src.execute('PRAGMA application_id').fetchone()[0]
                key=protector_for(target).key.hex()
                # SQLCipher's page-copy backup requires matching encryption settings;
                # export performs the documented plaintext-to-encrypted conversion.
                src.execute('ATTACH DATABASE ? AS secured KEY "x\''+key+'\'"',(str(destination),))
                src.execute("SELECT sqlcipher_export('secured')")
                src.execute(f'PRAGMA secured.user_version={version}')
                src.execute(f'PRAGMA secured.application_id={application}')
                src.commit()
                src.execute('DETACH DATABASE secured')
            with closing(database.connect(destination)) as dst:
                if dst.execute('PRAGMA integrity_check').fetchall()!=[('ok',)]:raise VaultFailure('新数据库检查失败，旧目录未改写。')
                dst.execute('PRAGMA journal_mode=DELETE')
            with destination.open('r+b') as handle:os.fsync(handle.fileno())
        for name in refs:
            raw=files._safe_file(source/'formal-library',name).read_bytes()
            if hashlib.sha256(raw).hexdigest()!=name.rsplit('/',1)[1]:raise VaultFailure('旧稿文件检查失败，迁移已停止。')
            destination=target/'formal-library'/name
            atomic_write(destination,protect_file(destination,raw))
        if 'formal-library/library.sqlite3' in relative_names:
            _references(target,'formal-runtime/skill-runtime.sqlite3' in relative_names)
        if 'formal-runtime/skill-runtime.sqlite3' in relative_names:_pause_restored_runtime(target/'formal-runtime/skill-runtime.sqlite3')
        credentials=source/'connection-runtime'/'connections.dpapi'
        credentials_copied=False
        if credentials.is_file():
            old=CredentialVault(credentials.parent).read()
            if old is not None:
                # Keep unknown/in-flight accounting; pause future dispatch until reviewed.
                for budget in old.get('budgets',{}).values():budget['paused']=True
                CredentialVault(target/'connection-runtime',protector=protector_for(target))._write(old)
                credentials_copied=True
        report={'databases':len(relative_names),'manuscript_files':len(refs),'credentials_copied':credentials_copied,
                'source_preserved':True,'automatic_tasks_paused':True}
        path=target/'migration-report.irdata'
        atomic_write(path,protect_file(path,json.dumps(report).encode()))
        marker.unlink()
        return report
