from dataclasses import replace
from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from integrations.opennovel import OpenNovelAdapter,list_books,open_source
from integrations.novel_source import SourceError,ContractError,plan_import,verify_delivery


class OpenNovelBridgeTests(unittest.TestCase):
    @contextmanager
    def database(self):
        db=sqlite3.connect(self.path)
        try:
            with db:yield db
        finally:db.close()

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.path=Path(self.temp.name)/'书库 with spaces.db'
        with self.database() as db:
            db.executescript('CREATE TABLE books(id TEXT PRIMARY KEY,source TEXT,remote_id TEXT,title TEXT,author TEXT,total INTEGER);'
                'CREATE TABLE chapters(book_id TEXT,chapter_id TEXT,position INTEGER,title TEXT,paragraphs TEXT,PRIMARY KEY(book_id,chapter_id));'
                'CREATE TABLE source_catalogs(book_id TEXT PRIMARY KEY,catalog TEXT);CREATE TABLE accounts(secret TEXT);PRAGMA user_version=8;')
            db.execute('INSERT INTO books VALUES (?,?,?,?,?,?)',('local-book','local-json','remote-book','合成作品','合成作者',3))
            db.executemany('INSERT INTO chapters VALUES (?,?,?,?,?)',[
                ('local-book','a',0,'开篇',json.dumps(['  原始空格🙂','第二段\r\n保留'],ensure_ascii=False)),
                ('local-book','c',2,'后段',json.dumps(['后文条件'],ensure_ascii=False))])
            db.execute('INSERT INTO accounts VALUES (?)',('synthetic-account-value-must-not-copy',))

    def adapter(self,**kw):return OpenNovelAdapter(self.path,'local-book',**kw)

    def test_read_only_snapshot_preserves_paragraphs_and_partial_scope(self):
        before=sha256(self.path.read_bytes()).hexdigest();adapter=self.adapter(analysis_allowed=True)
        manifest=adapter.fetch_manifest('local-json','remote-book')
        self.assertEqual([c.ordinal for c in manifest.chapters],[1,3])
        self.assertEqual(adapter.fetch_chapter(manifest,'a').text,'  原始空格🙂\n\n第二段\r\n保留')
        self.assertEqual(verify_delivery(manifest,adapter._texts),'partial')
        snapshot=adapter.export_snapshot();self.assertEqual(snapshot['provenance']['missing_from_saved_count'],1)
        self.assertEqual(snapshot['manifest']['publication_status'],'unknown')
        self.assertNotIn('synthetic-account-value-must-not-copy',json.dumps(snapshot))
        self.assertEqual(sha256(self.path.read_bytes()).hexdigest(),before)

    def test_default_processing_closed_and_non_boolean_permissions_rejected(self):
        adapter=self.adapter();self.assertEqual(adapter.export_snapshot()['coverage'],'analysis_not_authorized')
        with self.assertRaises(ContractError):plan_import(adapter.manifest)
        for kw in ({'analysis_allowed':1},{'remote_processing_allowed':True}):
            with self.assertRaises(SourceError):self.adapter(**kw)

    def test_source_changes_do_not_mutate_existing_snapshot_and_change_research_key(self):
        old=self.adapter(analysis_allowed=True);old_text=old.fetch_chapter(old.manifest,'a').text
        with self.database() as db:db.execute('UPDATE chapters SET paragraphs=? WHERE chapter_id=?',(json.dumps(['修改后']), 'a'))
        new=self.adapter(analysis_allowed=True)
        self.assertEqual(old.fetch_chapter(old.manifest,'a').text,old_text)
        self.assertNotEqual(old.manifest.snapshot_id,new.manifest.snapshot_id)
        plan=plan_import(new.manifest,old.manifest)
        self.assertEqual(plan.fetch_ids,('a',));self.assertEqual(plan.reuse_ids,('c',))
        with self.assertRaises(SourceError):new.fetch_chapter(old.manifest,'a')

    def test_accounts_and_writes_are_denied_by_read_connection(self):
        with open_source(self.path) as db:
            with self.assertRaises(sqlite3.DatabaseError):db.execute('SELECT secret FROM accounts').fetchall()
            with self.assertRaises(sqlite3.DatabaseError):db.execute('UPDATE books SET title=?',('覆盖',))
        self.assertEqual(list_books(self.path)[0]['saved'],2)

    def test_missing_unknown_schema_or_view_is_rejected_without_migration(self):
        with self.assertRaises(SourceError):OpenNovelAdapter(self.path.parent/'missing.db','x')
        self.assertFalse((self.path.parent/'missing.db').exists())
        with self.database() as db:db.execute('PRAGMA user_version=9')
        with self.assertRaises(SourceError):self.adapter()
        with self.database() as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0],9)
            db.execute('PRAGMA user_version=8');db.execute('ALTER TABLE books RENAME TO real_books');db.execute('CREATE VIEW books AS SELECT * FROM real_books')
        with self.assertRaises(SourceError):self.adapter()

    def test_invalid_json_empty_text_and_wrong_snapshot_cannot_succeed(self):
        for raw in ('{','[]','[1]','["  "]','["\\ud800"]'):
            with self.database() as db:db.execute('UPDATE chapters SET paragraphs=? WHERE chapter_id=?',(raw,'a'))
            with self.assertRaises(SourceError):self.adapter()
        with self.database() as db:db.execute('UPDATE chapters SET paragraphs=? WHERE chapter_id=?',('["恢复"]','a'))
        adapter=self.adapter(analysis_allowed=True)
        with self.assertRaises(SourceError):adapter.fetch_chapter(replace(adapter.manifest,book_id='foreign'),'a')
        with self.assertRaises(SourceError):adapter.fetch_ranking('local-json','榜单',20)

    def test_export_is_detached_and_complete_local_count_is_not_claimed_whole_book(self):
        with self.database() as db:
            db.execute('UPDATE books SET total=2');db.execute("UPDATE chapters SET position=1 WHERE chapter_id='c'")
        adapter=self.adapter(analysis_allowed=True);snapshot=adapter.export_snapshot()
        snapshot['raw']['book']['title']='改写'
        self.assertEqual(adapter.export_snapshot()['raw']['book']['title'],'合成作品')
        self.assertEqual(adapter.export_snapshot()['coverage'],'partial')
