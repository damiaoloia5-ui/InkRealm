"""Explicit consent, bounded evidence and user-owned deletion/export. No manuscript scraping."""
import json
import uuid
from typing import Annotated, Literal
from fastapi import APIRouter, Header, HTTPException, Path
from pydantic import Field, StrictBool, StrictStr
from cloud.contracts import Contract, ConsentChange, UsageEvent, DiagnosticEvent, Feature

KINDS = ('usage', 'diagnostics', 'feedback', 'sample')
RETENTION = {'usage': 90, 'diagnostics': 30, 'feedback': 180, 'sample': 180}
ID = Annotated[str, Path(pattern=r'^[0-9a-f]{32}$')]


class Feedback(Contract):
    id: Annotated[StrictStr, Field(pattern=r'^[0-9a-f]{32}$')]
    feature_id: Feature
    rating: Literal['helpful', 'partly', 'unhelpful']
    reason: Literal['quality', 'consistency', 'repetition', 'instructions', 'usability', 'other']
    message: Annotated[StrictStr, Field(min_length=1, max_length=2000)]
    preview_confirmed: Literal[True]


class Sample(Contract):
    id: Annotated[StrictStr, Field(pattern=r'^[0-9a-f]{32}$')]
    feature_id: Feature
    input_text: Annotated[StrictStr, Field(max_length=4000)]
    output_text: Annotated[StrictStr, Field(min_length=1, max_length=4000)]
    edited_text: Annotated[StrictStr, Field(max_length=4000)]
    context_text: Annotated[StrictStr, Field(max_length=2000)]
    rights_confirmed: Literal[True]
    preview_confirmed: Literal[True]
    purpose: Literal['internal_evaluation_only']


class Reply(Contract):
    expected_revision: int = Field(ge=1)
    state: Literal['in_progress', 'needs_info', 'resolved']
    message: Annotated[StrictStr, Field(min_length=1, max_length=2000)]


class DeleteData(Contract):
    confirmed: Literal[True]


def document(db, kind, id):
    return db.execute('SELECT * FROM documents WHERE kind=? AND id=?', (kind, id)).fetchone()


def put(db, kind, id, owner, payload, now, state='active', revision=1):
    db.execute('INSERT INTO documents(kind,id,owner,revision,state,payload,created,updated) VALUES(?,?,?,?,?,?,?,?) '
               'ON CONFLICT(kind,id) DO UPDATE SET revision=excluded.revision,state=excluded.state,payload=excluded.payload,updated=excluded.updated',
               (kind, id, owner, revision, state, json.dumps(payload, ensure_ascii=False), now, now))


def consent(db, uid, purpose):
    row = document(db, 'consent', uid + '-' + purpose)
    return json.loads(row['payload']) | {'revision': row['revision']} if row else {
        'purpose': purpose, 'enabled': False, 'consent_version': 1, 'revision': 0, 'since': 0}


def visible(row):
    return {'id': row['id'], 'kind': row['kind'], 'revision': row['revision'], 'state': row['state'],
            'created': row['created'], 'content': json.loads(row['payload'])}


def privacy_router(store, identity):
    from cloud.app import bearer
    router = APIRouter()
    from cloud.data_export import router as export_router
    router.include_router(export_router(store, identity))

    @router.get('/v1/me/privacy')
    def status(authorization: str | None = Header(default=None)):
        with store.transaction() as db:
            user, _ = identity.current(db, bearer(authorization)); uid = user['id']
            return {'consents': [consent(db, uid, p) for p in ('usage', 'diagnostics')],
                    'retention_days': RETENTION, 'backup_window_days': 30,
                    'items': [visible(row) for row in db.execute(
                        "SELECT * FROM documents WHERE owner=? AND kind IN ('usage','diagnostics','feedback','sample','privacy_deletion') ORDER BY created DESC LIMIT 200", (uid,))]}

    @router.put('/v1/me/consent')
    def change(payload: ConsentChange, authorization: str | None = Header(default=None)):
        if payload.consent_version != 1: raise HTTPException(409, '请先阅读当前隐私说明。')
        with store.transaction() as db:
            user, _ = identity.current(db, bearer(authorization)); uid = user['id']
            old = consent(db, uid, payload.purpose)
            if payload.expected_revision != old['revision']: raise HTTPException(409, '设置已在其他设备改变，请刷新。')
            value = {'purpose': payload.purpose, 'enabled': payload.enabled, 'consent_version': 1,
                     'since': round(identity.clock(), 6)}
            put(db, 'consent', uid + '-' + payload.purpose, uid, value, identity.clock(), revision=old['revision'] + 1)
            store.audit(db, uid, 'consent.changed', payload.purpose)
            return value | {'revision': old['revision'] + 1}

    @router.post('/v1/me/events')
    def event(payload: UsageEvent | DiagnosticEvent, authorization: str | None = Header(default=None)):
        with store.transaction() as db:
            user, _ = identity.current(db, bearer(authorization)); uid = user['id']; now = identity.clock()
            agreed = consent(db, uid, payload.purpose)
            occurred = payload.occurred_at.timestamp()
            if (not agreed['enabled'] or agreed['consent_version'] != payload.consent_version
                    or occurred < agreed['since'] or occurred > now + 60 or occurred < now - 86400):
                raise HTTPException(409, '此用途未同意、已撤回或记录已过期。')
            value = payload.model_dump(mode='json'); old = document(db, payload.purpose, payload.event_id)
            if document(db, 'deleted_item', payload.event_id): raise HTTPException(409, '此记录已删除。')
            if old:
                if old['owner'] != uid or json.loads(old['payload']) != value: raise HTTPException(409, '记录编号冲突。')
            else: put(db, payload.purpose, payload.event_id, uid, value, now)
            return {'received': True, 'id': payload.event_id}

    def submit(kind, payload, token):
        with store.transaction() as db:
            user, _ = identity.current(db, token); uid = user['id']; value = payload.model_dump(mode='json')
            if document(db, 'deleted_item', payload.id): raise HTTPException(409, '此记录已删除，不能重发。')
            old = document(db, kind, payload.id)
            if old:
                previous = json.loads(old['payload']); previous.pop('replies', None)
                if old['owner'] != uid or previous != value: raise HTTPException(409, '发送编号冲突，请刷新。')
            else: put(db, kind, payload.id, uid, value, identity.clock(), state='received')
            return {'id': payload.id, 'received': True}

    @router.post('/v1/me/feedback')
    def feedback(payload: Feedback, authorization: str | None = Header(default=None)):
        return submit('feedback', payload, bearer(authorization))

    @router.post('/v1/me/samples')
    def sample(payload: Sample, authorization: str | None = Header(default=None)):
        return submit('sample', payload, bearer(authorization))

    @router.get('/v1/me/data-export')
    def export(authorization: str | None = Header(default=None)):
        with store.transaction() as db:
            user, _ = identity.current(db, bearer(authorization))
            rows = db.execute("SELECT * FROM documents WHERE owner=? AND kind IN ('consent','usage','diagnostics','feedback','sample','privacy_deletion') ORDER BY created", (user['id'],))
            items, size = [], 0
            for row in rows:
                item = visible(row); size += len(json.dumps(item, ensure_ascii=False).encode())
                if size > 1_500_000: raise HTTPException(413, '请更新客户端后使用分页导出。')
                items.append(item)
            return {'account': {'email': user['email']}, 'exported_at': identity.clock(), 'items': items}

    def erase(token, item=None):
        from cloud.erasure import write_data_record, purge_data
        with store.transaction() as db:
            user, _ = identity.current(db, token); uid = user['id']; now = identity.clock()
            rows = db.execute("SELECT kind,id FROM documents WHERE owner=? AND kind IN ('usage','diagnostics','feedback','sample')" + (' AND id=?' if item else ''), (uid, item) if item else (uid,)).fetchall()
            targets = [dict(r) for r in rows]
            record = write_data_record(store, uid, targets, now)
            purge_data(db, record)
            if not item:
                for purpose in ('usage', 'diagnostics'):
                    old = consent(db, uid, purpose)
                    put(db, 'consent', uid + '-' + purpose, uid, {'purpose': purpose, 'enabled': False, 'consent_version': 1, 'since': now}, now, revision=old['revision'] + 1)
            receipt = {'online_deleted': True, 'backup_replay_protected': True, 'backup_cleanup_due': now + 30 * 86400,
                       'receipt': record['id'], 'count': len(targets)}
            put(db, 'privacy_deletion', record['id'], uid, receipt, now)
            return receipt

    @router.post('/v1/me/data-deletion')
    def delete_all(payload: DeleteData, authorization: str | None = Header(default=None)):
        return erase(bearer(authorization))

    @router.delete('/v1/me/data/{item_id}')
    def delete_item(item_id: ID, authorization: str | None = Header(default=None)):
        return erase(bearer(authorization), item_id)

    @router.get('/v1/admin/feedback')
    def tickets(authorization: str | None = Header(default=None)):
        with store.transaction() as db:
            identity.authorize(db, bearer(authorization), 'support.read')
            return {'items': [visible(r) for r in db.execute("SELECT * FROM documents WHERE kind='feedback' ORDER BY created DESC LIMIT 100")]}

    @router.put('/v1/admin/feedback/{item_id}')
    def reply(payload: Reply, item_id: ID, authorization: str | None = Header(default=None)):
        with store.transaction() as db:
            actor = identity.authorize(db, bearer(authorization), 'support.reply'); row = document(db, 'feedback', item_id)
            if not row: raise HTTPException(404, '反馈已删除或不存在。')
            if row['revision'] != payload.expected_revision: raise HTTPException(409, '反馈已更新，请刷新。')
            value = json.loads(row['payload']); replies = value.get('replies', [])
            if len(replies) >= 30: raise HTTPException(409, '此反馈的回复已达上限。')
            value['replies'] = replies + [{'text': payload.message, 'at': identity.clock()}]
            put(db, 'feedback', item_id, row['owner'], value, identity.clock(), payload.state, row['revision'] + 1)
            store.audit(db, actor['id'], 'feedback.replied', item_id)
            return {'saved': True}

    @router.get('/v1/admin/samples')
    def samples(authorization: str | None = Header(default=None)):
        with store.transaction() as db:
            identity.authorize(db, bearer(authorization), 'contribution.review')
            return {'items': [visible(r) for r in db.execute("SELECT * FROM documents WHERE kind='sample' ORDER BY created DESC LIMIT 100")]}

    @router.get('/v1/admin/metrics')
    def metrics(authorization: str | None = Header(default=None)):
        with store.transaction() as db:
            identity.authorize(db, bearer(authorization), 'metrics.read')
            groups = {}
            for row in db.execute("SELECT payload FROM documents WHERE kind='usage'"):
                value = json.loads(row['payload']); key = (value['feature_id'], value['outcome'], value['app_version'], value['rule_version'])
                groups[key] = groups.get(key, 0) + 1
            return {'items': [dict(zip(('feature_id','outcome','app_version','rule_version'), k)) | {'count': v} for k, v in groups.items()],
                    'meaning': '候选采纳不等于正式正文；计数不是文学质量评分。'}
    return router


def maintenance(store, now):
    """Run daily, including offline services before reopening. Never silently retain old evidence."""
    from cloud.erasure import write_data_record, purge_data
    removed = 0
    with store.transaction() as db:
        for kind, days in RETENTION.items():
            rows = db.execute('SELECT id,owner FROM documents WHERE kind=? AND created<?', (kind, now - days * 86400)).fetchall()
            for row in rows:
                record = write_data_record(store, row['owner'], [{'kind': kind, 'id': row['id']}], now)
                purge_data(db, record); removed += 1
    backups = 0
    folder = store.root / 'backups'
    if folder.exists():
        from cloud.store import safe_path
        for path in folder.glob('*.sqlite3'):
            path = safe_path(path)
            if path.stat().st_mtime < now - 30 * 86400: path.unlink(); backups += 1
    return {'expired_records_removed': removed, 'expired_backups_removed': backups}
