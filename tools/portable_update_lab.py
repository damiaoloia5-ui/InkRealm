"""P0 crash-recovery experiment, deliberately unusable against a real installation.

Only two synthetic program files in a marked, isolated fixture can be replaced.
There is no downloader, archive extractor, executable launcher or production CLI.
The journal contains public fixture hashes only, never user content or credentials.
"""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import stat


MARKER = '.inkrealm-update-lab'
MARKER_CONTENT = b'InkRealm synthetic update laboratory v1\n'
PROGRAMS = ('inkrealm.exe', 'inkrealm-engine.exe')
AREA = '.update-lab'


class UpdateLabError(ValueError):
    pass


def digest(data):
    return hashlib.sha256(data).hexdigest()


def checkpoint(_name):
    pass


def _regular(path):
    """Reject links and Windows junctions, including a linked ancestor."""
    for part in (path, *path.parents):
        if part.exists() or part.is_symlink():
            attrs = part.lstat()
            if stat.S_ISLNK(attrs.st_mode) or getattr(attrs, 'st_file_attributes', 0) & 0x400:
                raise UpdateLabError('实验路径不能包含链接或重解析点。')
    if path.exists() and not path.is_file():
        raise UpdateLabError('实验文件路径不是普通文件。')


def _atomic(path, data):
    _regular(path)
    temporary = path.with_name(path.name + '.writing')
    _regular(temporary)
    # A prior abrupt exit may leave this same, bounded scratch file behind.
    with temporary.open('wb') as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


class UpdateLab:
    def __init__(self, root):
        self.root = Path(root).absolute()
        marker = self.root / MARKER
        _regular(marker)
        if not marker.is_file() or marker.read_bytes() != MARKER_CONTENT:
            raise UpdateLabError('仅允许在专用合成测试目录运行。')
        if (self.root / '.git').exists():
            raise UpdateLabError('不能以源码仓库作为更新实验目录。')
        self.area = self.root / AREA
        for path in (self.area / 'journal.json', self.area / 'lock'):
            _regular(path)
        self.area.mkdir(exist_ok=True)
        for name in PROGRAMS:
            _regular(self.root / name)

    @contextmanager
    def _lock(self):
        path = self.area / 'lock'
        _regular(path)
        with path.open('a+b') as stream:
            if stream.seek(0, os.SEEK_END) == 0:
                stream.write(b'0')
                stream.flush()
            stream.seek(0)
            if os.name == 'nt':
                import msvcrt
                try:
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError:
                    raise UpdateLabError('另一个更新实验正在运行。') from None
            else:
                import fcntl
                try:
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError:
                    raise UpdateLabError('另一个更新实验正在运行。') from None
            try:
                yield
            finally:
                stream.seek(0)
                if os.name == 'nt':
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(stream, fcntl.LOCK_UN)

    def _save(self, value):
        _atomic(self.area / 'journal.json', json.dumps(value, sort_keys=True).encode('ascii'))

    def _journal(self):
        path = self.area / 'journal.json'
        _regular(path)
        if not path.exists():
            return None
        try:
            if path.stat().st_size > 4096:
                raise ValueError()
            data = json.loads(path.read_bytes())
            if set(data) != {'version', 'state', 'files'} or data['version'] != 1:
                raise ValueError()
            if data['state'] not in ('prepared', 'pending_health', 'committed', 'rolled_back'):
                raise ValueError()
            if set(data['files']) != set(PROGRAMS):
                raise ValueError()
            for entry in data['files'].values():
                if set(entry) != {'old', 'new'}:
                    raise ValueError()
                if any(not isinstance(h, str) or len(h) != 64 or any(c not in '0123456789abcdef' for c in h)
                       for h in entry.values()):
                    raise ValueError()
            return data
        except (ValueError, TypeError, KeyError, AttributeError):
            raise UpdateLabError('实验事务记录损坏；保留现场，不覆盖程序。') from None

    def _read(self, path):
        _regular(path)
        return path.read_bytes()

    def prepare(self, files, hook=checkpoint):
        if set(files) != set(PROGRAMS) or any(not isinstance(v, bytes) or len(v) > 1_000_000 for v in files.values()):
            raise UpdateLabError('实验仅接受指定的两个小型合成程序文件。')
        with self._lock():
            if self._journal() is not None:
                raise UpdateLabError('已有实验事务；请使用新的夹具目录。')
            before = {name: self._read(self.root / name) for name in PROGRAMS}
            for folder in ('backup', 'staged'):
                target = self.area / folder
                _regular(target / 'probe')
                target.mkdir(exist_ok=True)
            for name in PROGRAMS:
                _atomic(self.area / 'backup' / name, before[name])
                _atomic(self.area / 'staged' / name, files[name])
                hook('prepared_file:' + name)
            data = {'version': 1, 'state': 'prepared', 'files': {
                name: {'old': digest(before[name]), 'new': digest(files[name])} for name in PROGRAMS}}
            self._save(data)
            hook('prepared')

    def install(self, hook=checkpoint):
        with self._lock():
            data = self._journal()
            if not data or data['state'] != 'prepared':
                raise UpdateLabError('没有可安装的实验事务。')
            # Verify every original, rollback copy and staged file before the first replacement.
            for name, entry in data['files'].items():
                for path, expected in ((self.root / name, entry['old']),
                                       (self.area / 'backup' / name, entry['old']),
                                       (self.area / 'staged' / name, entry['new'])):
                    if digest(self._read(path)) != expected:
                        raise UpdateLabError('实验文件已变化，未开始安装。')
            for name in PROGRAMS:
                hook('before_replace:' + name)
                _atomic(self.root / name, self._read(self.area / 'staged' / name))
                hook('after_replace:' + name)
            data['state'] = 'pending_health'
            self._save(data)
            hook('pending_health')

    def accept_health(self, hook=checkpoint):
        """The lab caller simulates health; this is NOT a real application health check."""
        with self._lock():
            data = self._journal()
            if not data or data['state'] != 'pending_health':
                raise UpdateLabError('实验尚未进入启动检查阶段。')
            for name in PROGRAMS:
                if digest(self._read(self.root / name)) != data['files'][name]['new']:
                    raise UpdateLabError('新文件校验失败，不能确认启动成功。')
            hook('before_commit')
            data['state'] = 'committed'
            self._save(data)
            hook('committed')

    def recover(self, hook=checkpoint):
        with self._lock():
            data = self._journal()
            if data is None:
                return 'not_started'
            if data['state'] in ('committed', 'rolled_back'):
                expected = 'new' if data['state'] == 'committed' else 'old'
                if any(digest(self._read(self.root / n)) != data['files'][n][expected] for n in PROGRAMS):
                    raise UpdateLabError('已结束的事务文件已变化，请保留现场。')
                return data['state']
            # Validate all backups and recognize current bytes before touching any target.
            for name, entry in data['files'].items():
                if digest(self._read(self.area / 'backup' / name)) != entry['old']:
                    raise UpdateLabError('恢复副本损坏；保留全部文件，未开始恢复。')
                if digest(self._read(self.root / name)) not in (entry['old'], entry['new']):
                    raise UpdateLabError('程序出现未知修改；保留现场，未开始恢复。')
            for name in PROGRAMS:
                hook('before_restore:' + name)
                _atomic(self.root / name, self._read(self.area / 'backup' / name))
                hook('after_restore:' + name)
            data['state'] = 'rolled_back'
            self._save(data)
            hook('rolled_back')
            return 'rolled_back'
