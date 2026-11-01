import copy
from contextlib import closing
import sqlite3
import tempfile
import unittest
from pathlib import Path
from engine.library import Library, LibraryError, SchemaError
from engine.library_backup import create_backup,restore_backup
from engine.world_store import WorldStore
from engine.world_schema import WORLD_DDL
from engine.world_contract import WorldCard
from tests.test_scene_runner import uid


def card(identifier=None,**updates):
    value={'entity_id':identifier or uid(),'entity_type':'character','name':'林舟','category':'person','status':'author_confirmed',
        'origin':'author','source_note':'作者独立设定，尚未写入正文','body':'同伴曾与失踪船队同行，这是作者秘密。',
        'story':{'axis':'main','start':0,'end':None,'label':'事件之前'},'narrative':{'chapter':1,'scene':1},'secret':True}
    return WorldCard.model_validate(value|updates).model_dump()


class WorldTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.lib=Library(self.root/'library');self.p=self.lib.create_project('世界资料');self.b=self.lib.list_projects()[0]['branch_id'];self.store=WorldStore(self.lib)

    def save(self,cards):
        state=self.store.state(self.p,self.b)
        return self.store.save(self.p,self.b,{'request_id':uid(),'parent_id':state['version_id'],'expected_revision':state['revision'],
            'base_revision':state['base_revision'],'memory_revision':state['memory_revision'],'document':{'cards':cards}})

    def select(self,value):
        preview=self.store.preview(self.p,self.b,value['id'])
        self.assertEqual(preview['blockers'],[])
        req={'request_id':uid(),'version_id':value['id'],'expected_revision':preview['head']['revision'],'preview_hash':preview['preview_hash'],'note':'作者已核对','confirmed':True}
        result=self.store.select(self.p,self.b,req);self.assertEqual(result,self.store.select(self.p,self.b,req));return result

    def test_source_layers_stable_identity_and_visibility(self):
        hero=uid();secret=card(hero);secret['disclosures']=[{'audience':'character','character_id':hero,'mode':'believed','visible_text':'他以为船队只是普通商队。','acquisition':'作者设定的初始误信',
            'story':{'axis':'main','start':3,'end':None,'label':'第三天'},'narrative':{'chapter':2,'scene':1}}]
        candidate=self.save([secret]);self.assertEqual(self.store.state(self.p,self.b)['version_id'],None)
        self.select(candidate)
        with self.lib.connection() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM memory_records').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT kind FROM memory_records').fetchone()[0],'entity')
        author=self.store.projection(self.p,self.b,{'policy':'author','narrative':{'chapter':9,'scene':1}})
        self.assertIn('作者秘密',str(author))
        view={'policy':'character','character_id':hero,'story_axis':'main','story_at':3,'narrative':{'chapter':2,'scene':1}}
        character=self.store.projection(self.p,self.b,view)
        self.assertEqual(character['items'][0]['mode'],'believed');self.assertNotIn('作者秘密',str(character));self.assertNotIn('source_note',str(character))
        self.assertEqual(self.store.projection(self.p,self.b,view|{'story_at':2})['items'],[])
        self.assertEqual(self.store.projection(self.p,self.b,view|{'narrative':{'chapter':1,'scene':1}})['items'],[])
        self.assertEqual(self.store.projection(self.p,self.b,{'policy':'reader','narrative':{'chapter':9,'scene':1}})['items'],[])
        self.assertEqual(self.lib.list_chapters(self.p),[])

    def test_stale_and_cross_project_and_withdraw(self):
        first=self.save([card()]);second=self.save([card()]);self.select(first)
        self.assertTrue(self.store.preview(self.p,self.b,second['id'])['blockers'])
        other=self.lib.create_project('别书');branch=next(p for p in self.lib.list_projects() if p['id']==other)['branch_id']
        with self.assertRaises(LibraryError):self.store.read(other,branch,first['id'])
        preview=self.store.preview(self.p,self.b,None)
        self.store.select(self.p,self.b,{'request_id':uid(),'version_id':None,'expected_revision':1,'preview_hash':preview['preview_hash'],'note':'撤下设定不删除实体','confirmed':True})
        self.assertIsNone(self.store.state(self.p,self.b)['selected'])
        self.assertEqual(self.store.read(self.p,self.b,first['id']),first)

    def test_rule_matches_explicit_action_tag_only_and_faction_shape(self):
        rule={'action':'读取残留','prerequisite':'触摸物体','limit':'不能读取全部人格','cost':'失去听觉','exception':'无已知例外','scope':'接触物体','forbidden_action_tags':['读取完整人格']}
        value=self.save([card(rule=rule)]);self.select(value);identifier=value['document']['cards'][0]['entity_id']
        q={'policy':'author_audit','character_id':None,'story_axis':'main','story_at':1,'narrative':{'chapter':1,'scene':1}}
        with self.assertRaises(LibraryError):self.store.context(self.p,self.b,q,[identifier],['读取完整人格'])
        self.assertIsNotNone(self.store.context(self.p,self.b,q,[identifier],['提问']))

    def test_migrate_v17_backup_then_restore_v18(self):
        # Reconstruct an authentic previous schema by removing only the new empty tables/triggers.
        with closing(sqlite3.connect(self.lib.path)) as db:
            for table in ('world_heads','world_selections','world_versions'):db.execute('DROP TABLE '+table)
            db.execute('PRAGMA user_version=17');db.commit()
        with self.assertRaises(SchemaError):Library(self.lib.directory)
        migrated=Library(self.lib.directory,upgrade=True);self.lib=migrated;self.store=WorldStore(migrated)
        self.assertTrue(list((migrated.directory/'schema-backups').iterdir()))
        value=self.save([card()]);self.select(value)
        create_backup(migrated.directory,self.root/'backup');restore_backup(self.root/'backup',self.root/'restored')
        restored=WorldStore(Library(self.root/'restored'))
        self.assertEqual(restored.state(self.p,self.b),self.store.state(self.p,self.b))

    def test_context_builder_rebuilds_character_projection_and_stales_old_pack(self):
        from tests.test_context_builder import ContextTests
        f=ContextTests();f.setUp();self.addCleanup(f.doCleanups)
        self.lib=f.lib;self.p=f.project;self.b=f.branch;self.store=WorldStore(f.lib)
        secret=card(f.hero['id'],name=f.hero['name'])
        secret['disclosures']=[{'audience':'character','character_id':f.hero['id'],'mode':'suspected','visible_text':'他怀疑同伴有所隐瞒。','acquisition':'作者设定的初始怀疑',
            'story':{'axis':'main','start':1,'end':None,'label':'首日'},'narrative':{'chapter':1,'scene':1}}]
        self.select(self.save([secret]));pack=f.build(f.character())
        self.assertIn('初始怀疑',str(pack.model_payload));self.assertNotIn('作者秘密',str(pack.model_payload))
        self.assertNotIn('reveal_plan',str(pack.model_payload));self.assertIn('作者秘密',str(f.build().model_payload))
        edited=copy.deepcopy(secret);edited['body']='作者纠正的另一份秘密';self.select(self.save([edited]))
        with self.assertRaises(LibraryError):f.builder.recheck(pack)
