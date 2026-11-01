import base64
import copy
import io
import unittest
from PIL import Image
from engine.atlas_store import AtlasStore,raster
from engine.atlas_contract import AtlasDocument,event_days
from engine.library import LibraryError
from tests.test_world_store import WorldTests,card
from engine.skill_runtime import SkillRuntime
from tests.test_scene_runner import uid


class AtlasTests(unittest.TestCase):
    def setUp(self):
        f=WorldTests();f.setUp();self.addCleanup(f.doCleanups);self.f=f
        self.hero,self.port,self.secret=uid(),uid(),uid()
        public=card(self.port,name='港口',entity_type='place',category='place',secret=False)
        public['disclosures']=[{'audience':'character','character_id':self.hero,'mode':'known','visible_text':'他知道港口。','acquisition':'初始设定','story':public['story'],'narrative':public['narrative']}]
        f.select(f.save([card(self.hero),public,card(self.secret,name='秘密仓库',entity_type='place',category='place')]))
        self.rt=SkillRuntime(f.root/'runtime');self.service=AtlasStore(f.lib,self.rt)
        self.doc=AtlasDocument.model_validate({'maps':[{'id':uid(),'name':'秘密总图','story':public['story'],'narrative':public['narrative'],
            'pins':[{'entity_id':self.port,'x':100.0,'y':200.0},{'entity_id':self.secret,'x':800.0,'y':700.0}],
            'routes':[{'id':uid(),'from_id':self.port,'to_id':self.secret,'label':'秘密路线','conditions':'需要许可','distance_km':42.0}]}]}).model_dump()

    def save(self,document):
        preview=self.service.preview(self.f.p,document)
        request={'request_id':uid(),'expected_revision':preview['revision'],'preview_hash':preview['preview_hash'],'document':document,'note':'核对布局及日期','confirmed':True}
        result=self.service.save(self.f.p,request);self.assertEqual(self.service.save(self.f.p,request),result);return result

    def test_layout_only_and_filtered_export(self):
        self.save(self.doc);changed=copy.deepcopy(self.doc);changed['maps'][0]['pins'][0]['x']=300.0
        preview=self.service.preview(self.f.p,changed);self.assertEqual(preview['layout_and_route_changes'][0]['layout_only_moved'],[self.port]);self.assertFalse(preview['layout_and_route_changes'][0]['route_semantics_changed'])
        self.save(changed)
        view=self.service.export(self.f.p,{'policy':'character','character_id':self.hero,'story_axis':'main','story_at':1,'narrative':{'chapter':1,'scene':1}})
        self.assertEqual(len(view['document']['maps'][0]['pins']),1);self.assertNotIn(self.secret,str(view));self.assertNotIn('秘密',str(view));self.assertEqual(view['document']['maps'][0]['routes'],[])
        self.assertEqual(self.service.state(self.f.p)['current']['document']['maps'][0]['routes'][0]['distance_km'],42)

    def test_calendar_changes_only_dates_not_chapters(self):
        cal=uid();a,b=uid(),uid();doc={'calendars':[{'id':cal,'name':'灯历','era':'建城','year_name':'年','months':[{'name':'初月','days':30},{'name':'末月','days':20}]}],
            'events':[{'id':a,'title':'出发','calendar_id':cal,'year':1,'month':2,'day':1,'original':'建城元年末月初一','narrative':{'chapter':3,'scene':1}},
                      {'id':b,'title':'抵达','relative_to':a,'relative_days':3,'original':'出发后三日','narrative':{'chapter':1,'scene':1}}]}
        self.assertEqual(event_days(doc)[b]['day'],83)
        self.save(doc);other=copy.deepcopy(doc);other['calendars'][0]['months'][0]['days']=31
        self.assertEqual(set(self.service.preview(self.f.p,other)['calendar_affected_events']),{a,b})
        invalid=copy.deepcopy(doc);invalid['events'][0]['day']=21
        with self.assertRaises(ValueError):AtlasDocument.model_validate(invalid)
        circular=copy.deepcopy(doc);circular['events'][0].update(relative_to=b,relative_days=1)
        with self.assertRaises(ValueError):AtlasDocument.model_validate(circular)
        self.assertEqual(self.f.lib.list_chapters(self.f.p),[])

    def test_raster_and_reference_boundaries(self):
        image=Image.new('RGB',(8,8),'white');out=io.BytesIO();image.save(out,format='PNG');value=raster(base64.b64encode(out.getvalue()).decode())
        self.assertEqual(value['width'],8)
        for data in (b'<svg onload="alert(1)"></svg>',b'MZ executable',b'broken png'):
            with self.assertRaises(LibraryError):raster(base64.b64encode(data).decode())
        unknown=copy.deepcopy(self.doc);unknown['maps'][0]['pins'][0]['entity_id']=uid()
        with self.assertRaises(ValueError):self.service.preview(self.f.p,unknown)
        foreign=copy.deepcopy(self.doc);foreign['maps'][0]['pins'][0]['entity_id']=self.hero;foreign['maps'][0]['routes']=[]
        with self.assertRaises(LibraryError):self.service.preview(self.f.p,foreign)
