"""Offline integration against the packaged engine, using only synthetic reviewed knowledge."""
import json
from pathlib import Path
import subprocess
import sys
import time
import uuid
from smoke_engine import start, stop
from smoke_v23 import request

ROOT = Path(__file__).resolve().parents[1]

def main():
    subprocess.run([sys.executable,str(ROOT/'tools/folder_learning_browser_fixture.py'),'--reviewed','--seed-only'],cwd=ROOT,check=True)
    fixture=json.loads((ROOT/'.cache/folder-learning-fixture.json').read_text('utf-8'))
    directory=Path(fixture['root']); base='/workspace/studio/projects/'+fixture['project']
    process,client,cold=start(directory)
    try:
        found=request(client,'POST',base+'/knowledge/search',{'query':'地图 目标','topic':'map'})
        assert len(found['items'])==1 and found['model_calls']==0,found
        item=found['items'][0]
        choice={'release_id':item['release_id'],'case_ids':[item['case_id']], 'selection_reason':'合成验收，仅借鉴路线作用','detail_level':'mechanism'}
        preview=request(client,'POST',base+'/knowledge/preview',choice)
        assert preview['characters']<preview['full_characters'] and preview['model_calls']==0,preview
        project=request(client,'POST','/workspace/projects',{'request_id':uuid.uuid4().hex,'title':'本地文件监测合成验收'})
        local='/workspace/studio/projects/'+project['id']
        assert not request(client,'POST',local+'/knowledge/search',{})['items']
        config=request(client,'GET',local+'/folder-learning')
        plan=config['plan']|{'directory':fixture['source'],'enabled':True,'analysis_allowed':True}
        request(client,'PUT',local+'/folder-learning',{'request_id':uuid.uuid4().hex,'expected_revision':config['revision'],'plan':plan,'confirmed':True})
        request(client,'POST',local+'/folder-learning/check');time.sleep(2.2)
        request(client,'POST',local+'/folder-learning/check')
        status=request(client,'GET',local+'/folder-learning')
        assert len(status['jobs'])==1 and status['jobs'][0]['state']=='local_only' and status['calls']==0,status
        request(client,'PUT',local+'/folder-learning/control',{'enabled':False,'expected_revision':status['revision']})
        backup=directory.parent/(directory.name+'-backup');restored=directory.parent/(directory.name+'-restored')
        request(client,'POST','/workspace/backup',{'target':str(backup),'confirmed':True})
        request(client,'POST','/workspace/restore-backup',{'source':str(backup),'target':str(restored),'confirmed':True})
    finally:stop(process,client)
    process,client,_=start(directory)
    try:
        assert request(client,'POST',base+'/knowledge/preview',choice)==preview
        assert request(client,'GET',local+'/folder-learning')['plan']['enabled'] is False
        assert len(request(client,'GET',local+'/folder-learning')['jobs'])==1
    finally:stop(process,client)
    process,client,_=start(restored)
    try:
        assert request(client,'GET',local+'/folder-learning')['plan']['enabled'] is False
        assert request(client,'GET',base+'/research-cases')['total']==1
    finally:stop(process,client)
    for location in (directory,restored):
        for path in location.rglob('*'):
            if path.is_file():
                raw=path.read_bytes()
                assert '让地图路线服务角色目标'.encode() not in raw,path
                if path.suffix=='.sqlite3':assert not raw.startswith(b'SQLite format 3'),path
    report={'status':'passed','cold_seconds':cold,'preview':preview,'checks':['packaged_knowledge_routes','local_only_search_preview',
        'project_isolation','stable_folder_import','no_model_calls_for_local_intake','restart_reuse','backup_restore_keeps_history',
        'restored_watcher_paused','encrypted_knowledge_at_rest'],'real_model_called':False,'workspace':str(directory)}
    (directory.parent/(directory.name+'-knowledge-report.json')).write_text(json.dumps(report,ensure_ascii=False,indent=2),'utf-8')
    print(json.dumps(report,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
