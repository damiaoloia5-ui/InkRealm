"""Resumable encrypted pages, invisible until the remote revision is rechecked."""
import hashlib
import json
import uuid
from urllib.parse import quote

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from engine.export_store import ExportStore


class Advance(BaseModel):
    page: int = Field(ge=0)


class PrivacyExport:
    def __init__(self, bridge):
        self.bridge = bridge
        self.shelf = ExportStore(bridge.directory)

    def identity(self):
        token = self.bridge._read().get('token')
        if not token: raise HTTPException(401, '请先登录。')
        return token, hashlib.sha256((self.bridge.origin + token).encode()).hexdigest()

    @staticmethod
    def public(key, value, state):
        return {'id': key, 'page': value['page'], 'count': value['count'], 'total': value['total'], 'state': state}

    def start(self):
        with self.bridge.lock, self.shelf.transaction() as db:
            _, owner = self.identity()
            for row in db.execute("SELECT * FROM jobs WHERE state='pending'"):
                info = json.loads(row['info'])
                if info['owner'] == owner: return self.public(row['id'], info, row['state'])
            key = uuid.uuid4().hex
            value = {'owner': owner, 'cursor': '', 'verify': None, 'page': 0, 'count': 0, 'total': 0}
            db.execute('INSERT INTO jobs VALUES(?,?,?)', (key, 'pending', json.dumps(value)))
            return self.public(key, value, 'pending')

    def advance(self, key, page):
        with self.bridge.lock:
            token, owner = self.identity()
            with self.shelf.transaction() as db:
                row = db.execute('SELECT * FROM jobs WHERE id=?', (key,)).fetchone()
                if not row: raise HTTPException(404, '导出任务不存在，请重新开始。')
                info = json.loads(row['info'])
                if info['owner'] != owner: raise HTTPException(403, '请使用开始导出时的账号登录。')
                if row['state'] != 'pending' or page < info['page']: return self.public(key, info, row['state'])
                if page != info['page']: raise HTTPException(409, '导出进度已变化，请重新打开导出。')
            cursor = info['verify'] or info['cursor']
            value = self.bridge.request('GET', '/v1/me/data-export-page?cursor=' + quote(cursor, safe=''), token=token)
            if value.get('protocol') != 'privacy-pages-v1' or not isinstance(value.get('items'), list):
                raise HTTPException(502, '账号服务返回了不支持的导出格式。')
            complete = info['verify'] is not None
            count, total = value.get('count'), value.get('total')
            next_cursor, verify = value.get('next'), value.get('verify')
            if (type(count) is not int or type(total) is not int or not 0 <= count <= total
                    or count != info['count'] + len(value['items']) or len(value['items']) > 25
                    or (info['page'] and total != info['total'])
                    or any(v is not None and (not isinstance(v,str) or not 1 <= len(v) <= 2048) for v in (next_cursor,verify))
                    or (next_cursor is not None and (not value['items'] or next_cursor == cursor))
                    or (next_cursor is None and (not verify or count != total))):
                raise HTTPException(502, '导出分页不完整，已收到的资料暂不开放，请重新导出。')
            if complete and (value['items'] or next_cursor): raise HTTPException(409, '云端记录已变化，请重新导出。')
            with self.shelf.transaction() as db:
                if not complete:
                    raw = json.dumps({k:v for k,v in value.items() if k not in ('next','verify')}, ensure_ascii=False, indent=2).encode()
                    self.shelf.insert(db, f'云端资料-{key[:6]}-第{info["page"]+1}页.json', 'application/json', raw, job=key)
                info.update(page=info['page']+1, count=value['count'], total=value['total'],
                            cursor=value['next'], verify=value['verify'] if value['next'] is None else None)
                state = 'complete' if complete else 'pending'
                db.execute('UPDATE jobs SET state=?,info=? WHERE id=?', (state, json.dumps(info), key))
                return self.public(key, info, state)

    def cancel(self, key):
        with self.bridge.lock, self.shelf.transaction() as db:
            _, owner = self.identity()
            row = db.execute('SELECT * FROM jobs WHERE id=?', (key,)).fetchone()
            if row and json.loads(row['info'])['owner'] != owner: raise HTTPException(403, '导出不属于当前账号。')
            if row and row['state'] == 'pending':
                db.execute('DELETE FROM files WHERE job=?', (key,))
                db.execute('DELETE FROM jobs WHERE id=?', (key,))
            return {'cancelled': True}


def router(bridge):
    api = APIRouter(prefix='/export-jobs'); service = PrivacyExport(bridge)
    @api.post('')
    def start(): return service.start()
    @api.post('/{key}')
    def advance(key: str, payload: Advance): return service.advance(key, payload.page)
    @api.delete('/{key}')
    def cancel(key: str): return service.cancel(key)
    return api
