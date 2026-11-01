"""Offline HTTP acceptance against the packaged sidecar, using synthetic content."""
import base64
import argparse
from contextlib import nullcontext
import io
import json
from pathlib import Path
import tempfile
import uuid
from PIL import Image
from smoke_engine import start, stop, check_skills


def uid(): return uuid.uuid4().hex


def request(client, method, path, body=None):
    response=client.request(method,path,json=body) if body is not None else client.request(method,path)
    assert response.status_code==200, (method,path,response.status_code,response.text)
    return response.json()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--keep',type=Path,help='Create a new synthetic acceptance directory for subsequent native UI checks')
    keep=parser.parse_args().keep
    if keep:keep.resolve().mkdir(parents=True,exist_ok=False)
    with (nullcontext(str(keep.resolve())) if keep else tempfile.TemporaryDirectory(prefix='墨境 V2 V3 ')) as folder:
        root=Path(folder);directory=root/'验收工作区';directory.mkdir()
        process,client,cold=start(directory)
        try:
            request(client,'POST','/workspace/initialize',{'migrate':False})
            project=request(client,'POST','/workspace/projects',{'request_id':uid(),'title':'联合验收 合成作品'})
            base=f"/workspace/studio/projects/{project['id']}"
            check_skills(request(client,'GET',base+'/runtime'))
            rules=request(client,'PUT',base+'/writing-rules',{'request_id':uid(),'expected_revision':0,'profile':{'genre':'关系日常'}})
            resolved=request(client,'POST',base+'/writing-rules/resolve',{'stage':'draft','chapter_position':1})
            assert not any(r['key']=='urban_opening' for r in resolved['snapshot']['included'])
            task={'kind':'title','story_brief':'女儿想去远方，母亲希望她留下，两人决定先一起旅行。','emotion':'牵挂','max_characters':40}
            basis=request(client,'POST',base+'/book-copy/basis',task);source=basis['inputs']['sources'][0]
            copy=request(client,'POST',base+'/book-copy',{'request_id':uid(),'task':task,'basis_hash':basis['basis_hash'],
                'candidate':{'id':'copy_a','content':'她想远行，母亲却要她留下','conflict':'离乡与挽留','emotion':'牵挂',
                    'rationale':'呈现不同诉求','narrative_person':'third','questions':[],
                    'evidence':[{'source_id':source['id'],'start':0,'end':len(source['text']),'quote':source['text']}]}})
            request(client,'POST',base+'/book-copy/selection/title',{'request_id':uid(),'version_id':copy['id'],'expected_revision':0,'review_note':'回读合成依据','confirmed':True})
            request(client,'POST',base+'/research/files',{'request_id':uid(),'filename':'合成资料.txt','title':'验收短篇',
                'content_base64':base64.b64encode('第一章 归还\n她归还旧照片，母亲答应听她解释。'.encode()).decode(),
                'analysis_allowed':True,'remote_processing_allowed':False,'confirmed':True})
            request(client,'GET',base+'/source-outlines')
            text_fields=['title','entry','participation','refusal','goal','setting','information','relationship','cost','success','failure','exit','mainline','carry_in','carry_out','pacing']
            unit={k:'合成旅行方案：'+k for k in text_fields}
            unit.update(id='quiet-trip',kind='relationship',rules=[],choices=['是否谈起旧事'],action_sequence=['归还照片'],assumptions=[],unresolved=[],expected_changes=[],
                story_time={'axis':None,'start':None,'end':None,'label':'旅行当天'})
            task={'goal':'在旅行中继续对话','audience':'关系日常读者'}
            basis=request(client,'POST',base+'/workshop/basis',task)
            saved=request(client,'POST',base+'/workshop',{'request_id':uid(),'task':task,'basis_hash':basis['basis_hash'],'note':'合成手写方案',
                'output':{'basis_hash':basis['basis_hash'],'candidates':[unit],'differences':[],'impacts':[],'warnings':[],'no_solution':''}})
            package=request(client,'GET',base+'/workshop/unit-package/'+saved['id'])
            imported={'filename':'旅行.json','source_namespace':'合成方案包','content_base64':base64.b64encode(json.dumps(package,ensure_ascii=False).encode()).decode()}
            preview=request(client,'POST',base+'/workshop/unit-import/preview',imported)
            imported_version=request(client,'POST',base+'/workshop/unit-import/save',imported|{'request_id':uid(),'preview_hash':preview['preview_hash'],'confirmed':True,'note':'核对独立身份'})
            assert imported_version['output']['candidates'][0]['id']!=unit['id']
            preview=request(client,'POST',base+'/workshop/'+saved['id']+'/preview',{'unit_id':unit['id']})
            assert not preview['blockers'],preview
            request(client,'POST',base+'/workshop/'+saved['id']+'/adopt',{'request_id':uid(),'unit_id':unit['id'],'preview_hash':preview['preview_hash'],'review_note':'采用合成规划','confirmed':True})
            image=io.BytesIO();Image.new('RGB',(16,16),'white').save(image,format='PNG')
            raster=request(client,'POST',base+'/workshop/atlas/image',{'content_base64':base64.b64encode(image.getvalue()).decode()})
            assert raster['width']==16
            rejected=client.post(base+'/workshop/atlas/image',json={'content_base64':base64.b64encode(b'<svg onload="bad()"/>').decode()})
            assert rejected.status_code==422,rejected.text
            document={'maps':[{'id':uid(),'name':'合成底图','story':unit['story_time'],'narrative':{'chapter':1,'scene':1},
                'image_base64':raster['base64'],'image_sha256':raster['sha256']}]}
            preview=request(client,'POST',base+'/workshop/atlas/preview',document)
            atlas=request(client,'POST',base+'/workshop/atlas/save',{'request_id':uid(),'document':document,'expected_revision':0,'preview_hash':preview['preview_hash'],'note':'核对底图','confirmed':True})
            request(client,'POST',base+'/workshop/exchange/export',{'mode':'editable'})
            backup=root/'完整备份';restored=root/'恢复目录'
            request(client,'POST','/workspace/backup',{'target':str(backup),'confirmed':True})
            request(client,'POST','/workspace/restore-backup',{'source':str(backup),'target':str(restored),'confirmed':True})
        finally:stop(process,client)
        process,client,restart=start(restored)
        try:
            assert request(client,'GET',base+'/writing-rules/versions/'+rules['id'])==rules
            assert request(client,'GET',base+'/book-copy')['selected']['title']['id']==copy['id']
            assert request(client,'GET',base+'/workshop/'+saved['id'])==saved
            assert request(client,'GET',base+'/workshop/atlas/state')['current']==atlas
            assert request(client,'GET',base+'/workshop/planning-state')['selected']['content']['story_units'][0]['unit']['id']==unit['id']
            assert request(client,'GET',base+'/research/snapshots')['items']
            check_skills(request(client,'GET',base+'/runtime'))
        finally:stop(process,client)
        print(json.dumps({'status':'passed','cold_seconds':cold,'restore_ready_seconds':restart,
            'checks':['writing_rules_scope','title_save_select','local_txt_research','workshop_package_roundtrip','plan_adoption',
                'packaged_pillow_png','active_image_rejected','world_export','full_backup_restore_readback','packaged_skills'],
            'real_model_called':False,'native_ui_checked':False},ensure_ascii=False,indent=2))


if __name__=='__main__':main()
