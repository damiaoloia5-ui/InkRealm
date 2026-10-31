from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import shutil

import httpx
import asyncio
from engine.app import create_app
from engine.library import Library, LibraryError, IntegrityError
from engine.skill_registry import SkillRegistry
from engine.skill_runtime import SkillRuntime
from engine.store import Store
from engine import workspace_backup as backup

ROOT=Path(__file__).resolve().parents[1]


class WorkspaceBackupTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.source=self.root/'workspace'
        self.lib=Library(self.source/'formal-library');self.project=self.lib.create_project('完整备份')
        self.chapter=self.lib.create_chapter(self.project,'原文')
        self.raw=b'\xef\xbb\xbf'+ '原稿不可丢。\r\n保留换行。'.encode()
        self.version=self.lib.add_version(self.project,self.chapter,self.raw,status='original')
        self.store=Store(self.source);self.store.create('旧书','保留原型草稿')
        self.runtime=SkillRuntime(self.source/'formal-runtime');registry=SkillRegistry(ROOT)
        versions=self.runtime.register(registry)
        self.profile=self.runtime.authorize(registry,project_id=self.project,task_types=['scene_draft'],
            models=['fixture-model'],skill_keys=[v['key'] for v in versions if v['skill_id']=='scene-draft'],
            max_calls=2,max_input_tokens=200000,confirmed=True)
        with self.runtime._transaction() as db:
            for kind in ('research_schedule','research_analysis_config'):
                self.runtime._event(db,kind,self.project,{'revision':3,'plan':{'enabled':True}})
            self.runtime._event(db,'research_source_fixture',self.project,{'text':'研究原文与证据'})
        (self.source/'connection-runtime').mkdir();(self.source/'connection-runtime'/'credential-fixture').write_text('not-a-real-secret')
        self.target=self.root/'backup';self.restored=self.root/'restored'

    def test_roundtrip_preserves_bytes_history_and_pauses_only_restored_authority(self):
        backup.create_workspace_backup(self.source,self.target)
        manifest=backup.verify_workspace_backup(self.target)
        self.assertFalse(any('connection-runtime' in name for name in manifest['files']))
        report=backup.restore_workspace_backup(self.target,self.restored)
        self.assertEqual(report['experiments_disabled'],1);self.assertEqual(report['plans_paused'],2)
        restored=Library(self.restored/'formal-library')
        self.assertEqual(restored.read_version(self.project,self.chapter,self.version['id']),self.raw)
        self.assertEqual(Store(self.restored).books(),self.store.books())
        for root,active in ((self.source,1),(self.restored,0)):
            with closing(sqlite3.connect(root/'formal-runtime'/'skill-runtime.sqlite3')) as db:
                self.assertEqual(db.execute('SELECT active FROM experiments').fetchone()[0],active)
                for kind in ('research_schedule','research_analysis_config'):
                    value=json.loads(db.execute('SELECT detail FROM lifecycle_events WHERE kind=? ORDER BY sequence DESC LIMIT 1',(kind,)).fetchone()[0])
                    self.assertEqual(value['plan']['enabled'],bool(active))
                self.assertIn('研究原文与证据',db.execute("SELECT detail FROM lifecycle_events WHERE kind='research_source_fixture'").fetchone()[0])
        backup.verify_workspace_backup(self.target)
        backup.guard_workspace(self.restored)

    def test_tampering_extra_files_and_existing_target_rejected(self):
        backup.create_workspace_backup(self.source,self.target)
        with self.assertRaises((LibraryError,FileExistsError)):backup.restore_workspace_backup(self.target,self.source)
        with self.assertRaises(IntegrityError):create_app(self.target,'fixture',53418)
        (self.target/'unexpected').write_text('extra')
        with self.assertRaises(IntegrityError):backup.verify_workspace_backup(self.target)
        (self.target/'unexpected').unlink()
        with (self.target/'formal-runtime'/'skill-runtime.sqlite3').open('ab') as file:file.write(b'tampered')
        with self.assertRaises(IntegrityError):backup.restore_workspace_backup(self.target,self.restored)
        self.assertFalse(self.restored.exists())

    def test_partial_restore_is_not_openable_and_source_backup_survives(self):
        backup.create_workspace_backup(self.source,self.target)
        original=backup.files._copy_checked;count=0
        def fail(source,target,expected=None):
            nonlocal count
            count+=1
            if count==3:raise OSError('injected disk full')
            return original(source,target,expected)
        with patch('engine.library_backup._copy_checked',side_effect=fail):
            with self.assertRaises(OSError):backup.restore_workspace_backup(self.target,self.restored)
        self.assertTrue((self.restored/backup.INCOMPLETE).exists())
        with self.assertRaises(IntegrityError):create_app(self.restored,'fixture',53418)
        self.assertFalse((self.restored/'connection-runtime').exists())
        backup.verify_workspace_backup(self.target)
        self.assertEqual(self.lib.read_version(self.project,self.chapter,self.version['id']),self.raw)

    def test_active_calls_rejected(self):
        with self.runtime._transaction() as db:
            key=db.execute('SELECT key FROM skill_versions LIMIT 1').fetchone()[0]
            db.execute('INSERT INTO skill_calls VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                ('pending',self.profile,'request','run',key,'{}','dispatched',1,None,'{}',0))
        with self.assertRaises(LibraryError):backup.create_workspace_backup(self.source,self.target)
        self.assertTrue((self.target/'WORKSPACE_BACKUP_INCOMPLETE').exists())
        self.assertFalse((self.target/'WORKSPACE_COMPLETE').exists())

    def test_copy_checks_original_verified_hash_again(self):
        backup.create_workspace_backup(self.source,self.target)
        original=backup.files._copy_checked
        def corrupt(source,target,expected=None):
            if source.name=='prototype.sqlite3':
                with source.open('ab') as file:file.write(b'changed after verify')
            return original(source,target,expected)
        with patch('engine.library_backup._copy_checked',side_effect=corrupt):
            with self.assertRaises(IntegrityError):backup.restore_workspace_backup(self.target,self.restored)
        self.assertTrue((self.restored/backup.INCOMPLETE).exists())

    def test_all_existing_databases_are_fenced_before_snapshot(self):
        original=backup.files._snapshot_db;checked=[]
        def snapshot(source,target):
            for relative in ('formal-library/library.sqlite3','formal-runtime/skill-runtime.sqlite3','prototype.sqlite3'):
                with closing(sqlite3.connect(self.source/relative,timeout=0)) as db:
                    with self.assertRaises(sqlite3.OperationalError):db.execute('BEGIN IMMEDIATE')
            checked.append(str(source))
            return original(source,target)
        with patch('engine.library_backup._snapshot_db',side_effect=snapshot):backup.create_workspace_backup(self.source,self.target)
        self.assertEqual(len(checked),3)

    def test_unknown_runtime_schema_is_not_silently_dropped(self):
        with self.runtime._transaction() as db:db.execute('CREATE TABLE unknown_extension(value TEXT)')
        with self.assertRaises(LibraryError):backup.create_workspace_backup(self.source,self.target)
        self.assertFalse((self.target/'WORKSPACE_COMPLETE').exists())

    def test_generated_candidate_and_its_call_survive_together(self):
        from tests import test_scene_candidates as fixture
        f=fixture.SceneCandidateTests();f.setUp();self.addCleanup(f.doCleanups);f.save()
        source=self.root/'generated';source.mkdir()
        shutil.copytree(f.f.root/'library',source/'formal-library')
        shutil.copytree(f.f.root/'runtime',source/'formal-runtime')
        backup.create_workspace_backup(source,self.target)
        backup.restore_workspace_backup(self.target,self.restored)
        restored=Library(self.restored/'formal-library')
        self.assertEqual(restored.read_version(f.p,f.c,f.version),f.lib.read_version(f.p,f.c,f.version))
        runtime=SkillRuntime(self.restored/'formal-runtime')
        self.assertEqual(runtime.execution_record(f.call)['call']['state'],'completed')
        missing=self.root/'missing-runtime';missing.mkdir()
        shutil.copytree(f.f.root/'library',missing/'formal-library')
        with self.assertRaises(IntegrityError):backup.create_workspace_backup(missing,self.root/'invalid')

    def test_api_boundary_confirmation_and_verify_restore(self):
        app=create_app(self.source,'fixture',53418)
        async def run():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://127.0.0.1:53418') as client:
                response=await client.post('/workspace/backup',json={'target':str(self.target),'confirmed':True})
                self.assertEqual(response.status_code,401)
                client.headers['Authorization']='Bearer fixture'
                response=await client.post('/workspace/backup',json={'target':str(self.target)})
                self.assertEqual(response.status_code,422);self.assertFalse(self.target.exists())
                response=await client.post('/workspace/backup',json={'target':str(self.target),'confirmed':True})
                self.assertEqual(response.status_code,200,response.text)
                response=await client.post('/workspace/verify-backup',json={'source':str(self.target)})
                self.assertTrue(response.json()['verified'])
                response=await client.post('/workspace/restore-backup',json={'source':str(self.target),'target':str(self.restored),'confirmed':True})
                self.assertEqual(response.status_code,200,response.text)
                self.assertTrue(response.json()['automatic_tasks_paused'])
        asyncio.run(run())
