from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import uuid

from engine.documents import DocumentStore
from engine.library import Library, LibraryError, RevisionConflict, SchemaError, SCHEMA_VERSION
from engine.library_backup import create_backup, verify_backup, restore_backup
from engine.longform_batch import LongformBatch, split_ranges
from engine.memory_readiness import MemoryReadiness
from engine.skill_registry import digest


def uid():return uuid.uuid4().hex


class LongformBatchTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        self.lib=Library(self.root/'formal-library');self.project=self.lib.create_project('批次精修')
        self.branch=self.lib.list_projects()[0]['branch_id'];self.docs=DocumentStore(self.lib);self.service=LongformBatch(self.lib)
        self.text=('甲保留这个判断。🙂\n'*25)+('乙仍不知道真相。\n'*25)+('后来才揭晓条件。\n'*25)
        self.article=self.docs.import_article(self.project,document_id=uid(),title='完整原稿',data=self.text.encode(),filename='原件.txt')

    def plan(self,**changes):
        return {'request_id':uid(),'title':'顺序精修','sources':[{'document_id':self.article['id'],
            'version_id':self.article['version_id'],'source_hash':self.article['text_hash'],'protected':[]}],
            'chunk_characters':256,'text_type':'essay','mode':'style_preserving','goals':['保留条件与原意'],'confirmed':True,**changes}

    def create(self,**changes):
        req=self.plan(**changes);result=self.service.create(self.project,req)
        self.assertEqual(result,self.service.create(self.project,req));return result['id']

    def state(self,batch):return self.service.get(self.project,batch)

    def command(self,batch):return {'request_id':uid(),'expected_revision':self.state(batch)['revision'],'confirmed':True}

    def edit(self,batch,index=0,replacement='修改后的原意。'):
        block=self.state(batch)['blocks'][index];current=self.service.block(self.project,batch,block['id'])
        req={**self.command(batch),'block_id':block['id'],'source_hash':block['content_hash'],
            'patches':[{'start':0,'end':len(current['text']),'exact_quote':current['text'],'replacement':replacement}], 'note':'作者修改'}
        result=self.service.edit(self.project,batch,req)
        self.assertEqual(result,self.service.edit(self.project,batch,req));return req,result

    def review(self,batch,index):
        block=self.service.block(self.project,batch,self.state(batch)['blocks'][index]['id'])
        req={**self.command(batch),'block_id':block['id'],'reviewed_hash':block['content_hash'],'context_hash':block['context_hash'],
            'meaning_checked':True,'seams_checked':True,'constraints_checked':True,'note':'作者回读原意及前文接缝'}
        result=self.service.review(self.project,batch,req)
        self.assertEqual(result,self.service.review(self.project,batch,req));return req

    def accept_args(self,batch):
        return {**self.command(batch),'assembly_hash':self.state(batch)['assembly_hash'],'overall_checked':True,'note':'作者整体回读完整批次'}

    def chapters(self,count=2):
        result=[]
        for i in range(count):
            chapter=self.lib.create_chapter(self.project,f'第 {i+1} 章');version=self.lib.add_version(self.project,chapter,('甲保留原意。'+str(i)).encode(),status='original')
            self.lib.accept(self.project,chapter,version['id'],base_revision=self.lib.list_projects()[0]['active_revision'],
                expected_current_version=None,candidate_hash=version['content_hash'],review={'decision':'approved','reviewer':'author','reviewed_hash':version['content_hash']},
                request_id=uid(),author_confirmed=True)
            with self.lib.connection() as db:doc=self.lib.chapter(db,self.project,chapter)['document_id']
            result.append({'document_id':doc,'version_id':version['id'],'source_hash':version['content_hash']})
        return result

    def test_exact_partition_unicode_crlf_protection_and_no_original_change(self):
        text=('甲🙂\r\n'*140)+'锁定引文'+('乙\n'*150);start=text.index('锁定引文')
        ranges=split_ranges(text,256,[{'start':start,'end':start+4,'exact_quote':'锁定引文'}])
        self.assertEqual(''.join(text[a:b] for a,b in ranges),text)
        self.assertTrue(all(text[b-1:b+1]!='\r\n' for _,b in ranges))
        batch=self.create();state=self.state(batch)
        self.assertEqual(state['coverage']['reviewed'],0);self.assertFalse(state['coverage']['complete'])
        self.assertEqual(self.service.export(self.project,batch)['documents'][0]['text'],self.text)
        self.edit(batch)
        self.assertEqual(self.docs.read_article(self.project,self.article['id'],original=True),self.text.encode())
        self.assertEqual(self.state(batch)['coverage']['reviewed'],0)
        self.assertTrue(self.service.export(self.project,batch)['documents'][0]['text'].endswith('后来才揭晓条件。\n'*25))

    def test_sequential_review_partial_coverage_and_early_edit_invalidates_downstream(self):
        batch=self.create()
        with self.assertRaises(LibraryError):self.edit(batch,1)
        with self.assertRaises(LibraryError):self.review(batch,1)
        self.review(batch,0);self.review(batch,1)
        self.assertEqual(self.state(batch)['coverage']['reviewed'],2)
        self.edit(batch,0)
        state=self.state(batch);self.assertEqual(state['coverage']['reviewed'],0)
        self.assertEqual(self.service.export(self.project,batch)['status'],'partial_working_draft')
        with self.assertRaises(LibraryError):self.service.accept(self.project,batch,self.accept_args(batch))
        reopened=LongformBatch(Library(self.lib.directory)).get(self.project,batch)
        self.assertEqual(reopened,state)

    def test_protected_patch_and_offset_mapping(self):
        sources=self.plan()['sources'];sources[0]['protected']=[{'start':1,'end':3,'exact_quote':self.text[1:3]}]
        batch=self.create(sources=sources);block=self.state(batch)['blocks'][0]
        with self.assertRaises(LibraryError):self.edit(batch)
        req={**self.command(batch),'block_id':block['id'],'source_hash':block['content_hash'],
            'patches':[{'start':0,'end':0,'exact_quote':'','replacement':'前言。'}],'note':'只改保护区之前'}
        self.service.edit(self.project,batch,req);updated=self.service.block(self.project,batch,block['id'])
        self.assertEqual(updated['protected'][0]['start'],4)
        span=updated['protected'][0];self.assertEqual(updated['text'][span['start']:span['end']],self.text[1:3])
        with self.assertRaises(RevisionConflict):self.service.edit(self.project,batch,{**req,'patches':[{**req['patches'][0],'replacement':'其他'}]})

    def test_structure_move_preserves_stable_blocks_and_invalidates_joins(self):
        batch=self.create(mode='structure');initial=self.state(batch)['blocks'];self.review(batch,0);self.review(batch,1)
        req={**self.command(batch),'block_id':initial[0]['id'],'before_block_id':None,'note':'已明确选择结构移动'}
        result=self.service.move(self.project,batch,req)
        self.assertEqual(result,self.service.move(self.project,batch,req))
        moved=self.state(batch);self.assertEqual(moved['blocks'][-1]['id'],initial[0]['id'])
        self.assertCountEqual([b['id'] for b in moved['blocks']],[b['id'] for b in initial]);self.assertEqual(moved['coverage']['reviewed'],0)
        exported=self.service.export(self.project,batch)['documents'][0]['text']
        self.assertEqual(exported,self.text[initial[0]['end']:]+self.text[:initial[0]['end']])
        other=self.create()
        with self.assertRaises(LibraryError):self.service.move(self.project,other,{**self.command(other),'block_id':self.state(other)['blocks'][0]['id'],'before_block_id':None,'note':'未授权结构调整'})

    def test_stale_scope_and_cross_project_do_not_cover_current_text(self):
        batch=self.create();request=self.review(batch,0)
        with self.assertRaises(LibraryError):self.service.get('f'*32,batch)
        self.edit(batch,0)
        with self.assertRaises(RevisionConflict):self.service.review(self.project,batch,{**request,'request_id':uid(),'expected_revision':self.state(batch)['revision']})
        with self.lib.connection() as db:db.execute('UPDATE text_documents SET active_revision=active_revision+1 WHERE id=?',(self.article['id'],))
        self.assertEqual(self.state(batch)['stale_documents'],[self.article['id']])
        with self.assertRaises(RevisionConflict):self.review(batch,0)
        self.assertFalse(self.service.export(self.project,batch)['coverage']['complete'])

    def test_concurrent_edits_only_one_wins(self):
        batch=self.create();block=self.service.block(self.project,batch,self.state(batch)['blocks'][0]['id'])
        def run(replacement):
            req={'request_id':uid(),'expected_revision':0,'confirmed':True,'block_id':block['id'],'source_hash':block['content_hash'],
                'patches':[{'start':0,'end':1,'exact_quote':block['text'][0],'replacement':replacement}],'note':'并发合成编辑'}
            try:self.service.edit(self.project,batch,req);return 'saved'
            except RevisionConflict:return 'conflict'
        with ThreadPoolExecutor(2) as pool:self.assertCountEqual(list(pool.map(run,['丙','丁'])),['saved','conflict'])
        self.assertEqual(self.state(batch)['revision'],1)

    def test_article_acceptance_outputs_are_versioned_and_reusable(self):
        batch=self.create();self.edit(batch)
        for i in range(len(self.state(batch)['blocks'])):self.review(batch,i)
        req=self.accept_args(batch);receipt=self.service.accept(self.project,batch,req)
        self.assertEqual(receipt,self.service.accept(self.project,batch,req))
        self.assertEqual(self.service.export(self.project,batch)['status'],'accepted')
        output=receipt['outputs'][0];source=self.docs.source(self.project,self.article['id'],output['version_id'])
        self.assertEqual(source['source_hash'],output['content_hash']);self.assertEqual(source['source_revision'],1)
        next_batch=self.create(sources=[{'document_id':self.article['id'],'version_id':output['version_id'],'source_hash':output['content_hash']}])
        self.assertFalse(self.state(next_batch)['stale_documents'])
        with self.assertRaises(LibraryError):self.edit(batch)
        self.assertTrue(any(o['version_id']==output['version_id'] for o in self.service.source_options(self.project)))

    def test_novel_batch_accept_is_atomic_and_marks_memory_dirty(self):
        sources=self.chapters();batch=self.create(sources=sources,text_type='novel')
        self.edit(batch,0,'甲改变了行动。');self.review(batch,0);self.edit(batch,1,'乙回应了行动。');self.review(batch,1)
        gate=MemoryReadiness(self.lib);before=gate.state(self.project,self.branch)
        req=self.accept_args(batch);original=self.lib._change_head;calls=[]
        def fail_second(*args,**kwargs):
            calls.append(args[1])
            if len(calls)==2:raise OSError('injected second acceptance failure')
            return original(*args,**kwargs)
        with patch.object(self.lib,'_change_head',side_effect=fail_second), self.assertRaises(OSError):self.service.accept(self.project,batch,req)
        self.assertEqual(gate.state(self.project,self.branch),before)
        with self.lib.connection() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM longform_outputs').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT count(*) FROM longform_acceptances').fetchone()[0],0)
        receipt=self.service.accept(self.project,batch,req)
        self.assertEqual(len(receipt['outputs']),2);self.assertEqual(receipt['manuscript_revision'],before['manuscript_revision']+2)
        self.assertGreater(gate.state(self.project,self.branch)['epoch'],before['epoch'])
        self.assertFalse(gate.state(self.project,self.branch)['memory_ready'])

    def test_source_order_duplicates_and_unaccepted_chapters_rejected(self):
        sources=self.chapters()
        with self.assertRaises(LibraryError):self.create(sources=list(reversed(sources)),text_type='novel')
        with self.assertRaises(LibraryError):self.create(sources=[sources[0],sources[0]],text_type='novel')
        with self.assertRaises(LibraryError):self.create(sources=sources,text_type='essay')
        chapter=self.lib.create_chapter(self.project,'未接受章');v=self.lib.add_version(self.project,chapter,b'pending')
        with self.lib.connection() as db:doc=self.lib.chapter(db,self.project,chapter)['document_id']
        with self.assertRaises(LibraryError):self.create(sources=[{'document_id':doc,'version_id':v['id'],'source_hash':v['content_hash']}],text_type='novel')

    def test_backup_restore_retains_all_branch_history_and_raw_bytes(self):
        batch=self.create();self.edit(batch);self.review(batch,0)
        backup=self.root/'backup';create_backup(self.lib.directory,backup)
        report=verify_backup(backup);self.assertEqual(report['schema_version'],SCHEMA_VERSION);self.assertEqual(report['longform_events'],2)
        restored=self.root/'restored';restore_backup(backup,restored);library=Library(restored)
        self.assertEqual(LongformBatch(library).get(self.project,batch),self.state(batch))
        self.assertEqual(LongformBatch(library).export(self.project,batch),self.service.export(self.project,batch))
        self.assertFalse(library.audit()['recovery_required'])
        for table in ('longform_batches','longform_sources','longform_events'):
            with self.assertRaises(sqlite3.IntegrityError), self.lib.connection() as db:db.execute(f'DELETE FROM {table}')

    def test_v15_requires_explicit_upgrade_and_verified_preupgrade_snapshot(self):
        with self.lib.connection() as db:
            from tests.article_schema_fixture import restore_v16_version_table
            restore_v16_version_table(db)
            for table in ('longform_acceptances','longform_outputs','longform_events','longform_sources','longform_batches'):db.execute('DROP TABLE '+table)
            db.execute('PRAGMA user_version=15')
        with self.assertRaises(SchemaError):Library(self.lib.directory)
        upgraded=Library(self.lib.directory,upgrade=True)
        backups=list((upgraded.directory/'schema-backups').iterdir());self.assertEqual(len(backups),1)
        self.assertEqual(verify_backup(backups[0])['schema_version'],15)
        self.assertEqual(DocumentStore(upgraded).read_article(self.project,self.article['id'],original=True),self.text.encode())
        self.assertEqual(LongformBatch(upgraded).list(self.project),[])

    def test_authenticated_api_and_lost_ack_retries(self):
        from fastapi.testclient import TestClient
        from engine.app import create_app
        with TestClient(create_app(self.root,'fixture-session',12345),base_url='http://127.0.0.1:12345',
                headers={'Authorization':'Bearer fixture-session','Origin':'http://tauri.localhost'}) as client:
            base=f'/workspace/studio/projects/{self.project}/longform-batches';req=self.plan()
            a=client.post(base,json=req);self.assertEqual(a.status_code,200,a.text)
            self.assertEqual(client.post(base,json=req).json(),a.json())
            self.assertEqual(len(client.get(base).json()),1)
            self.assertEqual(client.get(base+'/'+a.json()['id'],headers={'Authorization':''}).status_code,401)
            self.assertEqual(client.get(base+'/'+a.json()['id']).json()['coverage']['reviewed'],0)
