"""Durable encrypted deletion records, replayed before service or backup restore."""
import json
import os
import re
import uuid
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cloud.store import safe_path, StoreError


def write_record(store, user_id):
    if not re.fullmatch('[0-9a-f]{32}', user_id): raise StoreError('删除记录无效。')
    directory = safe_path(store.root / 'erasures')
    directory.mkdir(exist_ok=True)
    target = safe_path(directory / (user_id + '.enc'))
    if target.exists(): return user_id
    nonce = os.urandom(12)
    data = nonce + AESGCM(store.settings.encryption_key).encrypt(
        nonce, json.dumps({'user_id': user_id, 'version': 1}).encode(), b'InkRealm:erasure:1')
    temporary = directory / (uuid.uuid4().hex + '.tmp')
    try:
        with temporary.open('xb') as stream:
            stream.write(data); stream.flush(); os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        if temporary.exists(): temporary.unlink()
    return user_id


def records(store):
    directory = safe_path(store.root / 'erasures')
    result = []
    if directory.exists():
        for path in directory.glob('*.enc'):
            raw = safe_path(path).read_bytes()
            try:
                value = json.loads(AESGCM(store.settings.encryption_key).decrypt(raw[:12], raw[12:], b'InkRealm:erasure:1'))
                if value != {'user_id': path.stem, 'version': 1} or not re.fullmatch('[0-9a-f]{32}', path.stem):
                    raise ValueError()
            except Exception:
                raise StoreError('删除记录不完整，已停止启动；请恢复最新删除记录。') from None
            result.append((value['user_id'], raw))
    return result


def purge(db, user_id):
    row = db.execute('SELECT email FROM accounts WHERE id=?', (user_id,)).fetchone()
    if row: db.execute('DELETE FROM outbox WHERE recipient=?', (row['email'],))
    db.execute('DELETE FROM sessions WHERE user_id=?', (user_id,))
    db.execute('DELETE FROM actions WHERE user_id=?', (user_id,))
    db.execute('DELETE FROM documents WHERE owner=?', (user_id,))
    db.execute('DELETE FROM accounts WHERE id=?', (user_id,))
    # Audit keeps operational actions, but no deleted account identifier.
    db.execute("UPDATE audit SET actor='deleted' WHERE actor=?", (user_id,))
    db.execute("UPDATE audit SET object_id='deleted' WHERE object_id=?", (user_id,))


def replay(store):
    entries = records(store)
    if entries:
        with store.transaction() as db:
            for user_id, _raw in entries: purge(db, user_id)


def copy_and_purge(store, destination, db):
    entries = records(store)
    folder = safe_path(destination / 'erasures')
    folder.mkdir(exist_ok=True)
    for user_id, raw in entries:
        with (folder / (user_id + '.enc')).open('xb') as stream:
            stream.write(raw); stream.flush(); os.fsync(stream.fileno())
        purge(db, user_id)
