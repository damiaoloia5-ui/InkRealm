"""Owner-bound, revision-checked pages. Deleted data never survives in a snapshot."""
import base64
import hashlib
import hmac
import json

from fastapi import APIRouter, Header, HTTPException, Query

KINDS = "('consent','usage','diagnostics','feedback','sample','privacy_deletion')"


def install(store, *, backup=True):
    with store.transaction() as db:
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE name='export_revisions'").fetchone()
    if exists: return
    if backup: store.backup()
    with store.transaction() as db:
        db.execute('CREATE TABLE IF NOT EXISTS export_revisions(owner TEXT PRIMARY KEY, revision INTEGER NOT NULL)')
        db.execute('CREATE INDEX IF NOT EXISTS export_owner_order ON documents(owner,kind,id)')
        for event, row in (('INSERT', 'NEW'), ('UPDATE', 'NEW'), ('DELETE', 'OLD')):
            db.execute(f'''CREATE TRIGGER IF NOT EXISTS export_revision_{event.lower()} AFTER {event} ON documents
                WHEN {row}.kind IN {KINDS} BEGIN
                INSERT INTO export_revisions VALUES({row}.owner,1)
                ON CONFLICT(owner) DO UPDATE SET revision=revision+1; END''')


def router(store, identity):
    from cloud.app import bearer
    from cloud.privacy import visible
    api = APIRouter()
    key = hmac.digest(store.settings.encryption_key, b'privacy-export-v1', 'sha256')

    def encode(value):
        raw = json.dumps(value, separators=(',', ':')).encode()
        return base64.urlsafe_b64encode(raw + hmac.digest(key, raw, 'sha256')).decode()

    def decode(value):
        try:
            raw = base64.b64decode(value, altchars=b'-_', validate=True)
            if len(raw) < 33 or not hmac.compare_digest(raw[-32:], hmac.digest(key, raw[:-32], 'sha256')):
                raise ValueError()
            return json.loads(raw[:-32])
        except (ValueError, TypeError):
            raise HTTPException(422, '导出进度无效，请重新开始。') from None

    @api.get('/v1/me/data-export-page')
    def page(cursor: str = Query(default='', max_length=2048), authorization: str | None = Header(default=None)):
        with store.transaction() as db:
            user, _ = identity.current(db, bearer(authorization)); uid = user['id']
            row = db.execute('SELECT revision FROM export_revisions WHERE owner=?', (uid,)).fetchone()
            revision = row[0] if row else 0
            value = decode(cursor) if cursor else {'owner': uid, 'revision': revision,
                'expires': identity.clock() + 3600, 'after': ['', ''], 'count': 0}
            if value['owner'] != uid: raise HTTPException(403, '导出进度不属于当前账号。')
            if value['expires'] < identity.clock() or value['revision'] != revision:
                raise HTTPException(409, '云端记录已变化或导出已过期，请重新开始。')
            items, size, after = [], 0, value['after']
            rows = db.execute(f'SELECT * FROM documents WHERE owner=? AND kind IN {KINDS} '
                              'AND (kind,id)>(?,?) ORDER BY kind,id LIMIT 26', (uid, *after))
            more = False
            for row in rows:
                item = visible(row)
                amount = len(json.dumps(item, ensure_ascii=False).encode())
                if amount > 1_500_000: raise HTTPException(413, '单条记录过大，请联系支持处理。')
                if len(items) == 25 or items and size + amount > 1_500_000:
                    more = True; break
                items.append(item); size += amount; after = [row['kind'], row['id']]
            count = value['count'] + len(items)
            total = db.execute(f'SELECT count(*) FROM documents WHERE owner=? AND kind IN {KINDS}', (uid,)).fetchone()[0]
            return {'protocol': 'privacy-pages-v1', 'account': {'email': user['email']},
                    'items': items, 'count': count, 'total': total,
                    'next': encode(value | {'after': after, 'count': count}) if more else None,
                    # A final empty page checks the revision again before local publication.
                    'verify': encode(value | {'after': after, 'count': count})}
    return api
