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
    targets = [dict(r) for r in db.execute("SELECT kind,id FROM documents WHERE owner=? AND kind IN ('usage','diagnostics','feedback','sample')", (user_id,))]
    purge_data(db, {'user_id': user_id, 'targets': targets})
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
    with store.transaction() as db:
        for record, _raw in data_records(store): purge_data(db, record)


def copy_and_purge(store, destination, db):
    entries = records(store)
    folder = safe_path(destination / 'erasures')
    folder.mkdir(exist_ok=True)
    for user_id, raw in entries:
        with (folder / (user_id + '.enc')).open('xb') as stream:
            stream.write(raw); stream.flush(); os.fsync(stream.fileno())
        purge(db, user_id)
    data_folder = safe_path(destination / 'data-erasures')
    data_folder.mkdir(exist_ok=True)
    for record, raw in data_records(store):
        with (data_folder / (record['id'] + '.enc')).open('xb') as stream:
            stream.write(raw); stream.flush(); os.fsync(stream.fileno())
        purge_data(db, record)


def write_data_record(store, user_id, targets, now):
    value = {'version': 2, 'id': uuid.uuid4().hex, 'user_id': user_id, 'targets': targets, 'created': now}
    directory = safe_path(store.root / 'data-erasures'); directory.mkdir(exist_ok=True)
    nonce = os.urandom(12)
    raw = nonce + AESGCM(store.settings.encryption_key).encrypt(nonce, json.dumps(value).encode(), b'InkRealm:data-erasure:2')
    temporary = directory / (value['id'] + '.tmp')
    with temporary.open('xb') as stream:
        stream.write(raw); stream.flush(); os.fsync(stream.fileno())
    os.replace(temporary, directory / (value['id'] + '.enc'))
    return value


def data_records(store):
    directory = safe_path(store.root / 'data-erasures'); result = []
    if not directory.exists(): return result
    for path in directory.glob('*.enc'):
        raw = safe_path(path).read_bytes()
        try:
            value = json.loads(AESGCM(store.settings.encryption_key).decrypt(raw[:12], raw[12:], b'InkRealm:data-erasure:2'))
            if (value['version'] != 2 or value['id'] != path.stem or not re.fullmatch('[0-9a-f]{32}', value['id'])
                    or not re.fullmatch('[0-9a-f]{32}', value['user_id'])): raise ValueError()
            for target in value['targets']:
                if target['kind'] not in ('usage','diagnostics','feedback','sample') or not re.fullmatch('[0-9a-f]{32}', target['id']): raise ValueError()
        except Exception: raise StoreError('数据删除记录损坏，停止启动；请恢复最新记录。') from None
        result.append((value, raw))
    return result


def purge_data(db, record):
    ids = {target['id'] for target in record['targets']}
    for target in record['targets']:
        db.execute('DELETE FROM documents WHERE kind=? AND id=? AND owner=?', (target['kind'], target['id'], record['user_id']))
        db.execute("INSERT OR IGNORE INTO documents(kind,id,owner,revision,state,payload,created,updated) VALUES('deleted_item',?,?,1,'deleted','{}',0,0)",
                   (target['id'], record['user_id']))
    # Derived evaluation entries use explicit source_ids; never hide a source copy in an unrelated document.
    for row in db.execute("SELECT kind,id,payload FROM documents WHERE kind IN ('evaluation_case','evaluation_run','improvement')").fetchall():
        value = json.loads(row['payload'])
        if ids.intersection(value.get('source_ids', []) + value.get('feedback_ids', [])):
            db.execute('DELETE FROM documents WHERE kind=? AND id=?', (row['kind'], row['id']))
