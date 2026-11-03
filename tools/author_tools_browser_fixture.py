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
if '--next-tools' in sys.argv:
    # Explicit test-only mode: no live API credentials, provider traffic, or ranking claims.
    import base64
    import io
    import httpx
    from PIL import Image
    from engine.credential_vault import CredentialVault
    from engine.connections import ConnectionManager
    from engine.usage_policy import UsagePolicy
    from engine.secure_storage import protector_for
    import engine.image_jobs as image_jobs
    import engine.market_sources as market_sources
    manager = ConnectionManager(CredentialVault(root / 'connection-runtime', protector=protector_for(root)), 'http://127.0.0.1:53631/auth/callback')
    manager.add_api(provider_id='openai', api_key='fixture-image-browser-key', label='模拟绘图账户', request_id=str(uuid.uuid4()), confirmed=True)
    UsagePolicy(manager).configure(10, 100000, 'api', False, True)
    picture = io.BytesIO(); Image.new('RGB', (600, 900), '#24564a').save(picture, format='PNG')
    original_generate = image_jobs.generate_image
    def mock_generate(provider, model, prompt, key, **kwargs):
        transport = httpx.MockTransport(lambda request: httpx.Response(200, json={'data':[{'b64_json':base64.b64encode(picture.getvalue()).decode()}]}))
        return original_generate(provider, model, prompt, key, transport=transport)
    image_jobs.generate_image = mock_generate
    def mock_collect():
        return {'collected_at':'2026-11-03T09:00:00+00:00', 'sources':[
            {'id':'qidian','ok':False,'source':'起点月票榜','url':'https://www.qidian.com/rank/yuepiao/','message':'合成验收：此来源暂不可读'},
            {'id':'fanqie','ok':True,'source':'番茄排行榜','url':'https://fanqienovel.com/rank','fetched_at':'2026-11-03T09:00:00+00:00', 'entries':[{'title':'合成灯塔书目','url':'https://fanqienovel.com/page/1'}], 'ranked_entries':[{'rank':9,'title':'合成灯塔书目','genre':'未标注'}], 'rank_cards_seen':10}]}
    market_sources.collect_sources = mock_collect
from engine.secure_app import create_secure_app
uvicorn.run(create_secure_app(root, 'fixture-author-browser', 53631), host='127.0.0.1', port=53631, log_level='warning')
