"""Small encrypted author worksheets, isolated by project with optimistic writes."""
import json
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter
from pydantic import Field, field_validator

from engine import database
from engine.library import LibraryError, RevisionConflict
from engine.memory_contract import Contract, Id
from engine.secure_storage import protector_for

Kind = Literal['market', 'reading', 'design', 'relations', 'image-design']
DDL = (
    'CREATE TABLE IF NOT EXISTS worksheets(project TEXT,kind TEXT,revision INTEGER,content TEXT,PRIMARY KEY(project,kind))',
    'CREATE TABLE IF NOT EXISTS receipts(project TEXT,kind TEXT,request TEXT,payload TEXT,result TEXT,PRIMARY KEY(project,kind,request))',
)


class WorksheetWrite(Contract):
    request_id: Id
    revision: Annotated[int, Field(strict=True, ge=0)]
    content: dict

    @field_validator('content')
    @classmethod
    def bounded(cls, value):
        try:
            raw = json.dumps(value, ensure_ascii=False, allow_nan=False)
        except (ValueError, RecursionError):
            raise ValueError('资料格式无效。') from None
        if len(raw.encode('utf-8')) > 262144:
            raise ValueError('这份工具资料超过 256 KB，请减少条目后保存。')
        return value


class AuthorTools:
    def __init__(self, directory):
        self.path = Path(directory) / 'author-tools.sqlite3'

    @contextmanager
    def transaction(self):
        if not protector_for(self.path):
            raise LibraryError('请先解锁加密资料库，再保存作者工具资料。')
        db = database.connect(self.path, isolation_level=None, timeout=15)
        try:
            db.row_factory = database.Row
            db.execute('BEGIN IMMEDIATE')
            for sql in DDL: db.execute(sql)
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def read(self, project, kind):
        with self.transaction() as db:
            row = db.execute('SELECT revision,content FROM worksheets WHERE project=? AND kind=?', (project, kind)).fetchone()
            return {'revision': row['revision'], 'content': json.loads(row['content'])} if row else {'revision': 0, 'content': {}}

    def write(self, project, kind, request):
        encoded = json.dumps(request.model_dump(), sort_keys=True, ensure_ascii=False, allow_nan=False)
        with self.transaction() as db:
            receipt = db.execute('SELECT payload,result FROM receipts WHERE project=? AND kind=? AND request=?', (project, kind, request.request_id)).fetchone()
            if receipt:
                if receipt['payload'] != encoded:
                    raise RevisionConflict('保存请求已用于其他内容，请重新读取资料。')
                return json.loads(receipt['result'])
            row = db.execute('SELECT revision FROM worksheets WHERE project=? AND kind=?', (project, kind)).fetchone()
            revision = row['revision'] if row else 0
            if request.revision != revision:
                raise RevisionConflict('资料已在另一处更新。当前输入保留，请重新打开工具后核对。')
            result = {'revision': revision + 1, 'content': request.content}
            db.execute('INSERT OR REPLACE INTO worksheets VALUES(?,?,?,?)',
                       (project, kind, revision + 1, json.dumps(request.content, ensure_ascii=False)))
            db.execute('INSERT INTO receipts VALUES(?,?,?,?,?)',
                       (project, kind, request.request_id, encoded, json.dumps(result, ensure_ascii=False)))
            return result


def author_tools_router(directory, check_project):
    router = APIRouter()
    store = AuthorTools(directory)

    @router.get('/market-sources')
    def collect(project_id: str):
        check_project(project_id)
        from engine.market_sources import collect_sources
        return collect_sources()

    @router.get('/market-sources/{source}')
    def market(project_id: str, source: Literal['qidian', 'fanqie']):
        check_project(project_id)
        from engine.market_sources import fetch_books
        return fetch_books(source)

    @router.get('/author-tools/{kind}')
    def read(project_id: str, kind: Kind):
        check_project(project_id)
        return store.read(project_id, kind)

    @router.put('/author-tools/{kind}')
    def write(project_id: str, kind: Kind, request: WorksheetWrite):
        check_project(project_id)
        return store.write(project_id, kind, request)

    return router
