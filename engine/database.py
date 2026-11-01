"""SQLite-compatible connections with SQLCipher for registered portable vaults."""
from pathlib import Path
from urllib.parse import unquote, urlparse
import sqlite3 as plain
from sqlcipher3 import dbapi2 as driver
from engine.secure_storage import protector_for, require_unlocked_if_vault

Error = plain.Error
CipherError = driver.Error
IntegrityError = plain.IntegrityError
OperationalError = plain.OperationalError


def Row(cursor, values):
    return (plain.Row if isinstance(cursor, plain.Cursor) else driver.Row)(cursor, values)


def connect(database, *args, **kwargs):
    path=None
    if str(database)!=':memory:':
        value=str(database)
        if kwargs.get('uri'):
            value=unquote(urlparse(value).path)
            if len(value)>2 and value[0]=='/' and value[2]==':':value=value[1:]
        path=Path(value)
    protector=protector_for(path) if path else None
    if not protector:
        if path:require_unlocked_if_vault(path)
        return plain.connect(database,*args,**kwargs)
    db=driver.connect(database,*args,**kwargs)
    try:
        if not db.execute('PRAGMA cipher_version').fetchone():
            raise OperationalError('数据库加密组件不可用；拒绝回退为明文。')
        if protector:
            # Only generated 32-byte keys reach this literal; passwords never enter SQL.
            db.execute('PRAGMA key = "x\''+protector.key.hex()+'\'"')
            # Keep SQLCipher's default allocator. The Windows community wheel's
            # optional global memory-security allocator recurses after VirtualLock
            # failure in restricted processes. Disk-page encryption stays enabled.
        db.execute('PRAGMA temp_store=MEMORY')
        return db
    except BaseException:
        db.close()
        raise
