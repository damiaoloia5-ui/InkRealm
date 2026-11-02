"""User-bound encrypted runtime storage. Never part of a manuscript backup."""
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import tempfile
import threading
import time


class VaultFailure(Exception):
    pass


class WindowsDPAPI:
    """Protect with the current Windows user's DPAPI key, without UI prompts."""
    def __init__(self):
        if os.name != 'nt':
            raise VaultFailure('系统凭据保护仅支持 Windows；不会回退到明文。')

    def _transform(self, data, decrypt=False):
        class Blob(ctypes.Structure):
            _fields_ = [('length', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]
        buffer = ctypes.create_string_buffer(data)
        source = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
        entropy_buffer = ctypes.create_string_buffer(b'InkRealm:connections:v1')
        entropy = Blob(len(entropy_buffer) - 1, ctypes.cast(entropy_buffer, ctypes.POINTER(ctypes.c_ubyte)))
        result = Blob()
        crypt = ctypes.WinDLL('crypt32', use_last_error=True)
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.LocalFree.argtypes = [ctypes.c_void_p]
        kernel.LocalFree.restype = ctypes.c_void_p
        function = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
        function.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.POINTER(Blob),
                             ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
        function.restype = wintypes.BOOL
        if not function(ctypes.byref(source), None, ctypes.byref(entropy), None, None, 1, ctypes.byref(result)):
            raise VaultFailure('系统凭据加解密失败；请保留文件并检查当前 Windows 用户。')
        try:
            return ctypes.string_at(result.data, result.length)
        finally:
            kernel.LocalFree(result.data)

    def protect(self, data):
        return self._transform(data)

    def unprotect(self, data):
        return self._transform(data, True)


_locks = {}
_locks_guard = threading.Lock()


class CredentialVault:
    def __init__(self, directory: Path, *, protector=None):
        self.directory = directory.resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / 'connections.dpapi'
        self.protector = protector or WindowsDPAPI()
        with _locks_guard:
            self.lock = _locks.setdefault(str(self.path).casefold(), threading.Lock())

    def _read_file(self):
        try:
            if not self.path.exists():
                if (self.directory / 'usage.sqlite3').exists():
                    raise VaultFailure('连接索引缺失，禁止重建或自动重发。请保留完整运行目录。')
                return None
            data = self.path.read_bytes()
            if len(data) > 8_000_000 or not data.startswith(b'IRCV1\0'):
                raise VaultFailure('凭据文件格式无效；不会覆盖原文件。')
            value = json.loads(self.protector.unprotect(data[6:]))
            if not isinstance(value, dict) or value.get('version') not in (1, 2):
                raise VaultFailure('凭据版本无效；不会覆盖原文件。')
            return value
        except VaultFailure:
            raise
        except Exception:
            raise VaultFailure('无法读取凭据文件；不会重建或覆盖它。') from None

    def read(self):
        value = self._read_file()
        if value and value.get('version') == 2:
            from engine.usage_ledger import UsageLedger
            return UsageLedger(self).load()
        return value

    def _write_file(self, value):
        # No plaintext temporary file: serialize, encrypt, then atomically replace.
        data = b'IRCV1\0' + self.protector.protect(json.dumps(value, ensure_ascii=False).encode('utf-8'))
        if len(data) > 8_000_000:
            raise VaultFailure('连接运行记录超过当前版本容量；原文件保持不变。')
        target = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.directory, prefix='credentials-', suffix='.tmp', delete=False) as stream:
                target = Path(stream.name)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(target, self.path)
        except OSError:
            raise VaultFailure('凭据保存失败；新会话未启用。') from None
        finally:
            if target and target.exists():
                target.unlink()

    @contextmanager
    def transaction(self):
        if not self.lock.acquire(timeout=25):
            raise VaultFailure('凭据正在处理，请稍后重试。')
        lockfile = None
        acquired = False
        try:
            lockfile = open(self.directory / 'connections.lock', 'a+b')
            if os.fstat(lockfile.fileno()).st_size == 0:
                lockfile.write(b'0')
                lockfile.flush()
            deadline = time.monotonic() + 25
            while not acquired:
                try:
                    lockfile.seek(0)
                    if os.name == 'nt':
                        import msvcrt
                        msvcrt.locking(lockfile.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(lockfile, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    acquired = True
                except OSError:
                    if time.monotonic() >= deadline:
                        raise VaultFailure('另一引擎正在处理凭据，请稍后重试。') from None
                    time.sleep(.05)
            # Callers explicitly commit only after checking their revision and invariants.
            value = self._read_file()
            if value and (value.get('version') == 2 or {'calls','budgets','profiles'} <= value.keys()):
                from engine.usage_ledger import UsageLedger
                ledger = UsageLedger(self)
                if value['version'] == 1: ledger.migrate(value)
                with ledger.connection() as db:
                    db.execute('BEGIN IMMEDIATE')
                    def save(state):
                        ledger.save(db, state)
                        db.commit()
                        db.execute('BEGIN IMMEDIATE')
                    try: yield ledger.load(db), save
                    finally: db.rollback()
            else:
                yield value, self._write_file
        finally:
            if lockfile:
                if acquired:
                    lockfile.seek(0)
                    if os.name == 'nt':
                        import msvcrt
                        msvcrt.locking(lockfile.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(lockfile, fcntl.LOCK_UN)
                lockfile.close()
            self.lock.release()
