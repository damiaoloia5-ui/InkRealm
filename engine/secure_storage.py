"""Portable key envelope and authenticated files. Plaintext is never staged on disk."""
import json
import os
from pathlib import Path
import threading
import uuid

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from engine.credential_vault import VaultFailure

MAGIC = b'IRDATA1\0'
HEADER = 'vault.json'
_roots = {}
_lock = threading.RLock()


def atomic_write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name('.encrypted-' + uuid.uuid4().hex)
    try:
        with temporary.open('xb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists(): temporary.unlink()


def _password_key(password, salt):
    if not isinstance(password,str) or not 10 <= len(password) <= 200:
        raise VaultFailure('资料库密码需要 10–200 个字符。建议使用较长且独有的密码。')
    return Scrypt(salt=salt, length=32, n=2**17, r=8, p=1).derive(password.encode('utf-8'))


class DataProtector:
    storage_kind = 'portable_password_encrypted'
    def __init__(self, key):
        if len(key)!=32: raise VaultFailure('资料库密钥格式无效。')
        self.key = key

    def protect(self, data):
        nonce = os.urandom(12)
        return MAGIC + nonce + AESGCM(self.key).encrypt(nonce, data, MAGIC)

    def unprotect(self, data):
        if not data.startswith(MAGIC) or len(data)<36:
            raise VaultFailure('资料文件不是受支持的加密格式，已停止读取。')
        try:
            return AESGCM(self.key).decrypt(data[8:20], data[20:], MAGIC)
        except InvalidTag:
            raise VaultFailure('资料文件已损坏或不属于此资料库，原文件未被改写。') from None


def register(root, protector):
    with _lock:
        _roots[Path(root).resolve()] = protector


def unregister(root):
    root=Path(root).resolve()
    with _lock:
        for path in list(_roots):
            if path.is_relative_to(root): _roots.pop(path,None)


def protector_for(path):
    lexical=Path(path).absolute()
    target=lexical.resolve()
    with _lock:
        if any(lexical.is_relative_to(root) and not target.is_relative_to(root) for root in _roots):
            raise VaultFailure('资料路径通过链接离开了软件目录，已停止保存。')
        matches=[root for root in _roots if target.is_relative_to(root)]
        return _roots[max(matches,key=lambda value:len(value.parts))] if matches else None


def require_unlocked_if_vault(path):
    if not protector_for(path) and any((root/HEADER).is_file() for root in Path(path).absolute().parents):
        raise VaultFailure('此目录是加密资料库，请先在软件中解锁。')


def create_vault(root, password):
    root=Path(root).resolve()
    root.mkdir(parents=True,exist_ok=True)
    if any(path.name not in ('engine.lock',) for path in root.iterdir()):
        raise VaultFailure('此文件夹已有资料，不能直接初始化。请通过迁移功能复制旧资料。')
    salt,nonce,key=os.urandom(16),os.urandom(12),os.urandom(32)
    wrapped=AESGCM(_password_key(password,salt)).encrypt(nonce,key,b'InkRealm:vault:1')
    value={'version':1,'kdf':'scrypt-n17-r8-p1','salt':salt.hex(),'nonce':nonce.hex(),'wrapped_key':wrapped.hex()}
    # Exclusive creation prevents accidentally replacing the only copy of a key envelope.
    with (root/HEADER).open('xb') as stream:
        stream.write(json.dumps(value,separators=(',',':')).encode('ascii'))
        stream.flush();os.fsync(stream.fileno())
    protector=DataProtector(key)
    register(root,protector)
    return protector


def unlock_vault(root, password):
    root=Path(root).resolve()
    try:
        raw=(root/HEADER).read_bytes()
        if len(raw)>4096: raise ValueError()
        value=json.loads(raw)
        if value.get('version')!=1 or value.get('kdf')!='scrypt-n17-r8-p1':raise ValueError()
        salt,nonce,wrapped=(bytes.fromhex(value[name]) for name in ('salt','nonce','wrapped_key'))
        if len(salt)!=16 or len(nonce)!=12 or len(wrapped)!=48:raise ValueError()
        key=AESGCM(_password_key(password,salt)).decrypt(nonce,wrapped,b'InkRealm:vault:1')
    except InvalidTag:
        raise VaultFailure('密码不正确，或解锁文件已损坏。资料未被改动。') from None
    except (OSError,ValueError,TypeError,KeyError):
        raise VaultFailure('无法读取解锁文件，请保留原文件并从完整备份恢复。') from None
    protector=DataProtector(key)
    register(root,protector)
    return protector


def protect_file(path, data):
    require_unlocked_if_vault(path)
    protector=protector_for(path)
    return protector.protect(data) if protector else data


def inherit_vault(source, target):
    """Backup carries the wrapped key, never a plaintext key or login credentials."""
    protector=protector_for(source)
    if not protector:return
    current=protector_for(target)
    if current:
        if current.key!=protector.key:raise VaultFailure('不能把备份混入使用另一把密钥的资料库。')
        return
    source=Path(source).resolve()
    roots=[root for root in (source,*source.parents) if (root/HEADER).is_file()]
    if not roots:raise VaultFailure('缺少资料库解锁文件，不能创建不可恢复的备份。')
    raw=(roots[0]/HEADER).read_bytes()
    with (Path(target)/HEADER).open('xb') as stream:
        stream.write(raw);stream.flush();os.fsync(stream.fileno())
    register(target,protector)


def read_file(path):
    data=Path(path).read_bytes()
    protector=protector_for(path)
    if protector:return protector.unprotect(data)
    if data.startswith(MAGIC):raise VaultFailure('请先解锁资料库。')
    return data
