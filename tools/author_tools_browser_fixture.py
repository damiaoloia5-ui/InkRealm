from pathlib import Path
import sys
import uuid
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uvicorn
from fastapi.testclient import TestClient
from engine.secure_storage import create_vault
from engine.app import create_app
from engine.skill_registry import digest
from tests.test_plans import fixture_plan

root = Path('.cache/author-browser-' + uuid.uuid4().hex).resolve()
create_vault(root, 'fixture-only-author-browser-password')
app = create_app(root, 'fixture-author-browser', 53631)
with TestClient(app, base_url='http://127.0.0.1:53631', headers={'Authorization':'Bearer fixture-author-browser'}) as client:
    def post(path, payload):
        result = client.post(path, json=payload)
        result.raise_for_status()
        return result.json()
    post('/workspace/initialize', {'migrate':False})
    book = post('/workspace/projects', {'request_id':uuid.uuid4().hex, 'title':'潮汐来信 · 作者工具验收'})
    base = '/workspace/studio/projects/' + book['id']
    plans = f"/workspace/projects/{book['id']}/branches/{book['branch_id']}"
    plan = post(plans + '/plans', {'version_id':uuid.uuid4().hex,'parent_id':None,'expected_plan_revision':0,'expected_manuscript_revision':0,'content':fixture_plan()})
    post(plans + '/plan-selection', {'version_id':plan['id'],'expected_plan_revision':0,'expected_current_version':None,'expected_manuscript_revision':0,'request_id':uuid.uuid4().hex,'author_confirmed':True})
    for i in range(1, 4):
        chapter = post(base + '/chapters', {'request_id':uuid.uuid4().hex, 'title':f'第 {i} 章 潮声'})
        path = base + '/chapters/' + chapter['id']
        revision = client.get(path).json()['acceptance']['base_revision']
        draft = post(path + '/drafts', {'arguments':{'draft_id':uuid.uuid4().hex,'writer_session_id':uuid.uuid4().hex,'base_accepted_revision':revision,'expected_current_version':None}})
        text = f'第{i}封信寄到了海边。\n她站在门前，没有推门。\n“你终于来了。”门内的人说。\n她握紧那封信，听见潮声漫过石阶。'
        body = {'content':text,'content_hash':digest(text),'edit_seq':1,'writer_session_id':draft['writer_session_id'],'base_accepted_revision':revision,'composition_pending':False}
        client.put(path + '/drafts/' + draft['id'], json=body).raise_for_status()
        version = post(path + '/drafts/' + draft['id'] + '/recover', {'arguments':{'edit_seq':1,'content_hash':digest(text),'author_confirmed':True}})['version_id']
        post(path + '/versions/' + version + '/accept', {'arguments':{'base_revision':revision,'expected_current_version':None,'candidate_hash':digest(text),'review':{'decision':'approved','reviewer':'author','reviewed_hash':digest(text)},'request_id':uuid.uuid4().hex,'author_confirmed':True}})
print('Author tool fixture ready', flush=True)
from engine.secure_app import create_secure_app
uvicorn.run(create_secure_app(root, 'fixture-author-browser', 53631), host='127.0.0.1', port=53631, log_level='warning')
