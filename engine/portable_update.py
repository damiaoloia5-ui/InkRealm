"""Bounded portable replacement transaction. Never reads or writes UserData.

Only public release metadata, program bytes and their hashes live in .updates.
Private update preferences belong in the existing encrypted local vault.
"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import stat
import time
import uuid
import zipfile
from engine.update_protocol import (PROGRAMS, UpdateError, canonical, sha256_file,
                                    validate_archive, verify_manifest, verify_policy)


def safe(path):
    path=Path(path).absolute()
    for part in (path,*path.parents):
        if part.exists() or part.is_symlink():
            info=part.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info,'st_file_attributes',0)&0x400:
                raise UpdateError('更新路径经过链接，已停止。')
    return path


def atomic(path, data):
    path=safe(path);temporary=safe(path.with_name('.writing-'+uuid.uuid4().hex))
    try:
        with temporary.open('xb') as stream:
            stream.write(data);stream.flush();os.fsync(stream.fileno())
        os.replace(temporary,path)
    finally:
        if temporary.exists():temporary.unlink()


def copy_file(source,target):
    source=safe(source);target=safe(target);temporary=target.with_name('.writing-'+uuid.uuid4().hex)
    try:
        with source.open('rb') as reader,temporary.open('xb') as writer:
            shutil.copyfileobj(reader,writer,1024*1024);writer.flush();os.fsync(writer.fileno())
        os.replace(temporary,target)
    finally:
        if temporary.exists():temporary.unlink()


@contextmanager
def file_lock(path):
    path=safe(path)
    with path.open('a+b') as stream:
        if stream.seek(0,os.SEEK_END)==0:stream.write(b'0');stream.flush()
        stream.seek(0)
        try:
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:raise UpdateError('另一个更新或恢复正在进行。') from None
        try:yield
        finally:
            stream.seek(0)
            if os.name=='nt':msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)
            else:fcntl.flock(stream,fcntl.LOCK_UN)


class PortableUpdate:
    def __init__(self,root,roots,threshold=1):
        self.root=safe(root);self.roots=roots;self.threshold=threshold
        if (self.root/'.git').exists() or not all(safe(self.root/name).is_file() for name in PROGRAMS):
            raise UpdateError('更新仅适用于完整的便携软件文件夹。')
        marker=safe(self.root/'portable.json')
        try:
            if json.loads(marker.read_bytes())!={'product':'InkRealm','format':1}:raise ValueError()
        except (OSError,ValueError):raise UpdateError('缺少便携发行标识，安装版不能使用此更新助手。') from None
        self.area=safe(self.root/'.updates');self.area.mkdir(exist_ok=True)

    def _save(self,value):atomic(self.area/'transaction.json',canonical(value))

    def state(self):
        path=safe(self.area/'transaction.json')
        if not path.exists():return None
        try:
            if path.stat().st_size>100000:raise ValueError()
            value=json.loads(path.read_bytes())
            if set(value)!={'state','manifest','policy','prepared_at','old','old_version'}:raise ValueError()
            if value['state'] not in ('prepared','pending_health','committed','rolled_back'):raise ValueError()
            policy=verify_policy(value['policy'],self.roots,value['prepared_at'],threshold=self.threshold)
            manifest=verify_manifest(value['manifest'],policy,value['prepared_at'],channel=value['manifest']['signed']['channel'],
                                     current_version=value['old_version'])
            if set(value['old'])!=set(PROGRAMS):raise ValueError()
            import re
            if any(not re.fullmatch('[0-9a-f]{64}',digest) for digest in value['old'].values()):raise ValueError()
            return value
        except (ValueError,KeyError,TypeError):raise UpdateError('更新记录不完整，已保留现场。请使用完整包恢复。') from None

    def prepare(self,archive,envelope,policy_envelope,current_version,*,now=None,hook=lambda name:None):
        now=int(time.time() if now is None else now)
        policy=verify_policy(policy_envelope,self.roots,now,threshold=self.threshold)
        manifest=verify_manifest(envelope,policy,now,channel=envelope['signed']['channel'],current_version=current_version)
        validate_archive(Path(archive),manifest)
        with file_lock(self.area/'update.lock'):
            existing=self.state()
            if existing and existing['state'] not in ('committed','rolled_back'):raise UpdateError('上次更新尚未结束，请先恢复。')
            if existing:
                expected={name:existing['manifest']['signed']['files'][name]['sha256'] if existing['state']=='committed' else existing['old'][name] for name in PROGRAMS}
                if any(sha256_file(safe(self.root/name))!=expected[name] for name in PROGRAMS):raise UpdateError('当前程序有未知修改，请保留现场。')
            required=sum(item.size for item in manifest.files.values())*2+sum((self.root/name).stat().st_size for name in PROGRAMS)+50_000_000
            if shutil.disk_usage(self.root).free<required:raise UpdateError('磁盘空间不足，请先腾出空间。')
            # Archive prior transaction outside the live slot before replacing its backups.
            if existing:
                history=safe(self.area/'history');history.mkdir(exist_ok=True)
                atomic(history/(uuid.uuid4().hex+'.json'),canonical(existing))
                safe(self.area/'transaction.json').unlink()
            for name in ('backup','staged'):
                folder=safe(self.area/name);folder.mkdir(exist_ok=True)
            before={name:sha256_file(safe(self.root/name)) for name in PROGRAMS}
            with zipfile.ZipFile(archive) as bundle:
                for name in PROGRAMS:
                    copy_file(self.root/name,self.area/'backup'/name)
                    target=safe(self.area/'staged'/name)
                    # No extraction API: names are the fixed allowlist above.
                    temporary=safe(target.with_name('.writing-'+uuid.uuid4().hex))
                    try:
                        with bundle.open(name) as source,temporary.open('xb') as stream:
                            shutil.copyfileobj(source,stream,1024*1024);stream.flush();os.fsync(stream.fileno())
                        os.replace(temporary,target)
                    finally:
                        if temporary.exists():temporary.unlink()
                    if sha256_file(target)!=manifest.files[name].sha256 or sha256_file(self.area/'backup'/name)!=before[name]:
                        raise UpdateError('暂存或备份校验失败，原程序未修改。')
                    hook('prepared_file:'+name)
            self._save({'state':'prepared','manifest':envelope,'policy':policy_envelope,'prepared_at':now,'old':before,'old_version':current_version})
            hook('prepared')
        return manifest.release_id

    def install(self,*,now=None,hook=lambda name:None):
        with file_lock(self.area/'update.lock'):
            value=self.state()
            if not value or value['state']!='prepared':raise UpdateError('没有准备好的更新。')
            policy=verify_policy(value['policy'],self.roots,time.time() if now is None else now,threshold=self.threshold)
            manifest=verify_manifest(value['manifest'],policy,time.time() if now is None else now,
                                     channel=value['manifest']['signed']['channel'],current_version=value['old_version'])
            for name in PROGRAMS:
                for path,expected in ((self.root/name,value['old'][name]),(self.area/'backup'/name,value['old'][name]),
                                      (self.area/'staged'/name,manifest.files[name].sha256)):
                    if sha256_file(safe(path))!=expected:raise UpdateError('更新文件发生变化，已停止。')
            for name in PROGRAMS:
                hook('before_replace:'+name);copy_file(self.area/'staged'/name,self.root/name);hook('after_replace:'+name)
            value['state']='pending_health';self._save(value);hook('pending_health')
        return manifest.release_id

    def accept_health(self,ui_version,engine_version,*,unlocked):
        with file_lock(self.area/'update.lock'):
            value=self.state()
            if not value or value['state']!='pending_health':return False
            manifest=value['manifest']['signed']
            if not unlocked or ui_version!=manifest['version'] or engine_version!=manifest['version']:
                raise UpdateError('窗口、引擎或解锁检查未全部通过，尚未确认更新成功。')
            if any(sha256_file(safe(self.root/name))!=manifest['files'][name]['sha256'] for name in PROGRAMS):
                raise UpdateError('启动程序与已验证的更新不一致。')
            value['state']='committed';self._save(value)
            return True

    def discard_prepared(self):
        with file_lock(self.area/'update.lock'):
            value=self.state()
            if not value or value['state']!='prepared':return False
            if any(sha256_file(safe(self.root/name))!=value['old'][name] for name in PROGRAMS):
                raise UpdateError('更新已经开始替换，请先恢复，不能直接丢弃。')
            safe(self.area/'transaction.json').unlink()
            return True

    def recover(self,hook=lambda name:None):
        with file_lock(self.area/'update.lock'):
            value=self.state()
            if not value:return 'not_started'
            if value['state'] in ('committed','rolled_back'):
                expected={name:value['manifest']['signed']['files'][name]['sha256'] if value['state']=='committed' else value['old'][name] for name in PROGRAMS}
                if any(sha256_file(safe(self.root/name))!=expected[name] for name in PROGRAMS):raise UpdateError('已结束更新的程序存在未知修改，请保留现场。')
                return value['state']
            for name in PROGRAMS:
                expected=value['old'][name]
                if sha256_file(safe(self.area/'backup'/name))!=expected:raise UpdateError('旧版恢复副本损坏，请保留文件夹并使用完整包。')
                if sha256_file(safe(self.root/name)) not in (expected,value['manifest']['signed']['files'][name]['sha256']):
                    raise UpdateError('程序存在未知修改，拒绝覆盖。')
            for name in PROGRAMS:
                hook('before_restore:'+name);copy_file(self.area/'backup'/name,self.root/name);hook('after_restore:'+name)
            value['state']='rolled_back';self._save(value);hook('rolled_back')
            return 'rolled_back'
