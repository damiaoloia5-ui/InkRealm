"""Read-only OpenNovel schema-8 bridge; no crawler/account access or upstream writes."""
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from integrations.novel_source import (BookManifest,Capabilities,ChapterRef,ChapterText,
    SourceError,text_hash,validate_manifest,verify_delivery)

MAX_BYTES=64*1024*1024
MAX_CHAPTERS=10000


def encoded(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)


@contextmanager
def open_source(database):
    try:path=Path(database).resolve(strict=True)
    except (OSError,ValueError,TypeError) as exc:raise SourceError('source_unavailable','找不到可读取的本地来源书库。') from exc
    if not path.is_file():raise SourceError('invalid_payload','请选择 OpenNovel 的本地书库文件。')
    db=None
    try:
        db=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=5,isolation_level=None)
        db.row_factory=sqlite3.Row
        db.execute('PRAGMA query_only=ON');db.execute('PRAGMA trusted_schema=OFF');db.execute('BEGIN')
        if db.execute('PRAGMA user_version').fetchone()[0]!=8:
            raise SourceError('unsupported','当前桥接仅支持已核对的 OpenNovel schema 8；不会替来源程序升级书库。')
        for table,columns in {'books':{'id','source','remote_id','title','author','total'},
            'chapters':{'book_id','chapter_id','position','title','paragraphs'},
            'source_catalogs':{'book_id','catalog'}}.items():
            row=db.execute('SELECT type FROM sqlite_master WHERE name=?',(table,)).fetchone()
            if not row or row['type']!='table' or not columns.issubset({r['name'] for r in db.execute('PRAGMA table_info('+table+')')}):
                raise SourceError('invalid_payload','来源书库表结构与已核对版本不符。')
        def authorize(action,a,_b,_database,_trigger):
            if action==sqlite3.SQLITE_READ and a not in ('books','chapters','source_catalogs'):return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK
        db.set_authorizer(authorize)
        yield db
    except sqlite3.Error as exc:
        raise SourceError('source_unavailable','本地来源无法只读取得，请检查书库格式和占用状态。',retryable=isinstance(exc,sqlite3.OperationalError)) from exc
    finally:
        if db is not None:db.close()


def list_books(database):
    with open_source(database) as db:
        rows=db.execute('SELECT b.id,b.source,b.remote_id,b.title,b.author,b.total,COUNT(c.chapter_id) AS saved '
            'FROM books b LEFT JOIN chapters c ON c.book_id=b.id GROUP BY b.id ORDER BY b.title,b.id LIMIT 10001').fetchall()
        if len(rows)>10000:raise SourceError('limit_exceeded','来源作品超过一万本，未静默截断。')
        return [dict(r) for r in rows]


class OpenNovelAdapter:
    """A single captured read transaction remains immutable for this adapter's lifetime.

    The intake store must persist export_snapshot() for recovery across processes.
    Permissions are explicit caller declarations; OpenNovel does not certify them.
    """
    def __init__(self,database,local_book_id,*,analysis_allowed=False,remote_processing_allowed=False,reserve_read=None):
        if type(analysis_allowed) is not bool or type(remote_processing_allowed) is not bool or remote_processing_allowed and not analysis_allowed:
            raise SourceError('invalid_payload','研究与远端处理范围须明确指定。')
        if not isinstance(local_book_id,str) or not 1<=len(local_book_id)<=256:raise SourceError('invalid_payload','作品标识无效。')
        with open_source(database) as db:
            row=db.execute('SELECT id,source,remote_id,title,author,total FROM books WHERE id=?',(local_book_id,)).fetchone()
            if row is None:raise SourceError('not_found','来源书库中没有这部作品。')
            book=dict(row)
            if any(not isinstance(book[k],str) or not book[k].strip() or len(book[k])>4000 for k in ('id','source','remote_id','title')):
                raise SourceError('invalid_payload','作品身份或书名无效。')
            if not isinstance(book['author'],str) or len(book['author'])>4000 or type(book['total']) is not int or not 0<=book['total']<=MAX_CHAPTERS:
                raise SourceError('invalid_payload','作者或来源目录数量无效。')
            size=db.execute('SELECT COUNT(*),coalesce(SUM(length(CAST(paragraphs AS BLOB))),0) FROM chapters WHERE book_id=?',(local_book_id,)).fetchone()
            if not 0<size[0]<=MAX_CHAPTERS:raise SourceError('missing_content','尚无已保存正文，或章节数超过本次读取上限。')
            if size[0]>book['total'] or size[1]>MAX_BYTES:raise SourceError('limit_exceeded','来源数量不一致或正文超过 64 MiB，本次未读取。')
            catalog_size=db.execute('SELECT length(CAST(catalog AS BLOB)) FROM source_catalogs WHERE book_id=?',(local_book_id,)).fetchone()
            if catalog_size and (type(catalog_size[0]) is not int or catalog_size[0]>MAX_BYTES):
                raise SourceError('limit_exceeded','来源目录无效或超过大小限制。')
            if reserve_read is not None:
                labels=db.execute('SELECT coalesce(SUM(length(CAST(chapter_id AS BLOB))+length(CAST(title AS BLOB))),0) FROM chapters WHERE book_id=?',(local_book_id,)).fetchone()[0]
                reserve_read(size[1]+(catalog_size[0] if catalog_size else 0)+labels+len(encoded(book).encode('utf-8')))
            rows=db.execute('SELECT chapter_id,position,title,paragraphs FROM chapters WHERE book_id=? ORDER BY position',(local_book_id,)).fetchall()
            catalog=db.execute('SELECT catalog FROM source_catalogs WHERE book_id=?',(local_book_id,)).fetchone()
            raw_catalog=catalog['catalog'] if catalog else None
        chapters=[];previous=-1;ids=set();texts={}
        for row in rows:
            item=dict(row);key=item['chapter_id'];position=item['position']
            if (not isinstance(key,str) or not key or len(key)>256 or key in ids or type(position) is not int or
                position<=previous or position>=book['total'] or not isinstance(item['title'],str) or not item['title'].strip() or len(item['title'])>4000):
                raise SourceError('invalid_payload','章节身份、顺序或标题无效。')
            try:paragraphs=json.loads(item['paragraphs'])
            except (ValueError,TypeError,RecursionError) as exc:raise SourceError('invalid_payload','来源章节正文 JSON 无效。') from exc
            if not isinstance(paragraphs,list) or not paragraphs or any(not isinstance(p,str) for p in paragraphs):
                raise SourceError('invalid_payload','来源段落必须是非空字符串数组。')
            text='\n\n'.join(paragraphs)
            try:text.encode('utf-8')
            except UnicodeError as exc:raise SourceError('invalid_payload','来源含无效 Unicode 字符。') from exc
            if not text.strip():raise SourceError('missing_content','来源章节为空，不能当作已取得正文。')
            texts[key]=text;chapters.append(item);ids.add(key);previous=position
        self._raw={'adapter_version':'opennovel-schema8-v1','book':book,'chapters':chapters,'catalog_json':raw_catalog,
            'paragraph_conversion':'strings_joined_with_two_LF_no_trimming','analysis_allowed':analysis_allowed,
            'remote_processing_allowed':remote_processing_allowed}
        try:snapshot=sha256(encoded(self._raw).encode()).hexdigest()
        except (ValueError,TypeError,UnicodeError,RecursionError) as exc:
            raise SourceError('invalid_payload','来源元数据无法按 UTF-8 保存。') from exc
        self.manifest=BookManifest(source_id='opennovel-downloader',platform_id=book['source'],book_id=book['remote_id'],
            snapshot_id=snapshot,title=book['title'],author_id='name-sha256:'+text_hash(book['author']) if book['author'] else 'unknown',
            source_url='opennovel:'+book['source']+':'+book['remote_id'],captured_at=datetime.now(timezone.utc),
            publication_status='unknown',catalog_complete=False,published_chapter_count=book['total'],
            analysis_allowed=analysis_allowed,remote_processing_allowed=remote_processing_allowed,
            chapters=tuple(ChapterRef(r['chapter_id'],r['position']+1,r['title'],text_hash(texts[r['chapter_id']])) for r in chapters))
        validate_manifest(self.manifest)
        self._texts={key:ChapterText('opennovel-downloader',book['source'],book['remote_id'],snapshot,key,value) for key,value in texts.items()}
        self.provenance={'local_book_id':local_book_id,'upstream_schema':8,'saved_chapters':len(chapters),
            'declared_catalog_count':book['total'],'missing_from_saved_count':book['total']-len(chapters),
            'publication_status':'unknown','catalog_completeness':'not_certified_by_upstream',
            'permissions':'caller_declaration','raw_snapshot_sha256':snapshot}

    def capabilities(self):return Capabilities(rankings=False,immutable_snapshots=True)

    def fetch_ranking(self,platform_id,board_id,limit):
        raise SourceError('unsupported','OpenNovel 本地书库桥接不提供榜单。')

    def fetch_manifest(self,platform_id,book_id):
        if (platform_id,book_id)!=(self.manifest.platform_id,self.manifest.book_id):raise SourceError('not_found','捕获快照不属于请求作品。')
        return self.manifest

    def fetch_chapter(self,manifest,chapter_id):
        if manifest!=self.manifest or chapter_id not in self._texts:raise SourceError('source_changed','请求章节不属于捕获的固定快照。')
        return self._texts[chapter_id]

    def export_snapshot(self):
        manifest=asdict(self.manifest);manifest['captured_at']=self.manifest.captured_at.isoformat()
        return json.loads(encoded({'manifest':manifest,'raw':self._raw,'provenance':self.provenance,
            'coverage':verify_delivery(self.manifest,self._texts) if self.manifest.analysis_allowed else 'analysis_not_authorized'}))
