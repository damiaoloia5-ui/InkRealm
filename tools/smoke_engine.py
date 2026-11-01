"""Exercise the packaged engine over HTTP, with temporary books and no remote calls."""
import json
import hashlib
from pathlib import Path
import subprocess
import tempfile
import time
import sys

import httpx


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from engine.skill_registry import SkillRegistry

EXPECTED_SKILLS = {(item.spec['id'], item.bundle_hash) for item in SkillRegistry(ROOT).skills}


def check_skills(payload):
    actual = {(row['skill_id'], row['bundle_hash']) for row in payload['versions']}
    assert actual == EXPECTED_SKILLS, 'Packaged Skill ids or bundle hashes differ from checkout'


EXE = ROOT / 'src-tauri/binaries/inkrealm-engine-x86_64-pc-windows-msvc.exe'


def start(directory):
    began = time.monotonic()
    process = subprocess.Popen([str(EXE), '--data-dir', str(directory)], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    handshake = json.loads(process.stdout.readline())
    client = httpx.Client(base_url=handshake['url'], headers={'Authorization': 'Bearer ' + handshake['token']}, timeout=5, trust_env=False)
    for _ in range(40):
        try:
            health=client.get('/health')
            if health.status_code == 200:
                value=health.json()
                if value.get('status')=='locked':
                    response=client.post('/storage/unlock',json={'password':'smoke-fixture-password-2026','create':not value['vault_exists']},timeout=30)
                    assert response.status_code==200,response.text
                return process, client, round(time.monotonic() - began, 3)
        except httpx.ConnectError:
            pass
        time.sleep(.1)
    raise RuntimeError('Engine did not become ready')


def stop(process, client):
    client.close()
    process.stdin.close()
    process.wait(timeout=12)
    assert process.returncode == 0, 'Engine did not exit cleanly'


def main():
    with tempfile.TemporaryDirectory(prefix='墨境 原型 ') as folder:
        directory = Path(folder) / '原工作区'
        directory.mkdir()
        process, client, cold = start(directory)
        try:
            assert client.get('/books', headers={'Origin': 'https://evil.invalid'}).status_code == 403
            assert client.get('/books', headers={'Authorization': ''}).status_code == 401
            book = client.post('/books', json={'title': '打包回读测试'}).json()['id']
            prose = '窗外下着雨。\n“明天再说。”她把信收回口袋。'
            saved = client.put(f'/books/{book}/draft', json={'base_revision': 0, 'content': prose})
            assert saved.status_code == 200 and saved.json()['revision'] == 1
            assert client.post('/workspace/initialize',json={'migrate':False}).status_code == 200
            project = client.post('/workspace/projects',json={'request_id':'a'*32,'title':'打包规划'}).json()
            plan_path = f"/workspace/projects/{project['id']}/branches/{project['branch_id']}/plans"
            plan = {'title':'打包规划','audience':'合成验收读者','directions':[{'id':'direction-a','title':'来信',
                'premise':'收到一封信','reader_promise':'追查来信','central_conflict':'是否回信','emotional_cost':'面对旧事'}],
                'chosen_direction_id':None,'arcs':[],'chapters':[],'protected_constraints':[],'unresolved':[]}
            created = client.post(plan_path,json={'version_id':'b'*32,'parent_id':None,'expected_plan_revision':0,
                'expected_manuscript_revision':0,'content':plan})
            assert created.status_code == 200, created.text
            studio = f"/workspace/studio/projects/{project['id']}"
            runtime = client.get(studio + '/runtime')
            assert runtime.status_code == 200, runtime.text
            check_skills(runtime.json())
            chapter = client.post(studio + '/chapters', json={'request_id':'c'*32,'title':'正式章节'}).json()
            chapter_path = studio + '/chapters/' + chapter['id']
            draft = client.post(chapter_path + '/drafts', json={'arguments': {
                'draft_id':'d'*32,'writer_session_id':'e'*32,'base_accepted_revision':0,'expected_current_version':None}})
            assert draft.status_code == 200, draft.text
            prose_hash = hashlib.sha256(prose.encode()).hexdigest()
            draft_path = chapter_path + '/drafts/' + 'd'*32
            formal_saved = client.put(draft_path, json={'content':prose,'content_hash':prose_hash,
                'writer_session_id':'e'*32,'base_accepted_revision':0,'edit_seq':1,'composition_pending':False})
            assert formal_saved.status_code == 200, formal_saved.text
            candidate = client.post(draft_path + '/recover',json={'arguments': {
                'edit_seq':1,'content_hash':prose_hash,'author_confirmed':True}})
            assert candidate.status_code == 200, candidate.text
            version_id = candidate.json()['version_id']
            accepted = client.post(chapter_path + '/versions/' + version_id + '/accept', json={'arguments': {
                'base_revision':0,'expected_current_version':None,'candidate_hash':prose_hash,
                'review':{'decision':'approved','reviewer':'author','reviewed_hash':prose_hash},
                'request_id':'f'*32,'author_confirmed':True}})
            assert accepted.status_code == 200, accepted.text
            article = client.post(studio + '/articles',json={'document_id':'1'*32,'title':'独立原稿','content':prose})
            assert article.status_code == 200, article.text
            anchor = {'chapter_id':chapter['id'],'version_id':version_id,'text_hash':prose_hash,
                      'start':0,'end':7,'exact_quote':prose[:7]}
            tracked = client.post(studio + '/foreshadowing', json={
                'request_id':'2'*32,'tracking_id':'3'*32,'parent_id':None,'base_revision':1,
                'title':'信的来源','status':'open','setups':[anchor],'payoffs':[],
                'first_chapter':None,'last_chapter':None,'reviewer':'合成验收','note':'打包证据',
                'confirmed':True})
            assert tracked.status_code == 200, tracked.text
            assert not tracked.json()['needs_review']
            second = subprocess.run([str(EXE), '--data-dir', str(directory)], input=b'', capture_output=True,
                                    timeout=20, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            assert second.returncode == 2, f'Second writer did not exit with lock status: {second.returncode}'
        finally:
            stop(process, client)
        process, client, warm = start(directory)
        try:
            assert client.get(f'/books/{book}/draft').json()['content'] == prose
            assert client.get(plan_path+'/'+'b'*32).json()['content'] == plan
            assert client.get(chapter_path + '/versions/' + version_id).json()['content'] == prose
            assert client.get(chapter_path).json()['acceptance']['current_version'] == version_id
            assert client.get(studio + '/state').json()['readiness']['status'] == 'dirty'
            assert client.get(studio + '/articles/' + '1'*32).json()['content'] == prose
            check_skills(client.get(studio + '/runtime').json())
            tracking = client.get(studio + '/foreshadowing/' + '3'*32)
            assert tracking.status_code == 200, tracking.text
            assert '信的来源' in tracking.text
            backup = Path(folder) / '完整备份'
            restored = Path(folder) / '恢复后的资料库'
            response = client.post('/workspace/backup',json={'target':str(backup),'confirmed':True})
            assert response.status_code == 200, response.text
            response = client.post('/workspace/verify-backup',json={'source':str(backup)})
            assert response.status_code == 200 and response.json()['verified'], response.text
            response = client.post('/workspace/restore-backup',json={'source':str(backup),'target':str(restored),'confirmed':True})
            assert response.status_code == 200, response.text
            with client.stream('POST', '/demo/stream') as response:
                first = next(response.iter_lines())
                assert json.loads(first)['source'] == 'local_fixture'
            assert client.get('/health').status_code == 200
        finally:
            stop(process, client)
        process, client, restored_ready = start(restored)
        try:
            assert client.get(chapter_path + '/versions/' + version_id).json()['content'] == prose
            assert client.get(studio + '/articles/' + '1'*32).json()['content'] == prose
            assert '信的来源' in client.get(studio + '/foreshadowing/' + '3'*32).text
            check_skills(client.get(studio + '/runtime').json())
        finally:
            stop(process, client)
        print(json.dumps({'status': 'passed', 'cold_ready_seconds': cold, 'restart_ready_seconds': warm,
                          'restored_ready_seconds': restored_ready, 'packaged_skill_count': len(EXPECTED_SKILLS),
                          'checks': ['packaged_no_python_command', 'chinese_space_path', 'auth_origin',
                                     'save_restart_readback', 'formal_plan_restart_readback', 'packaged_skill_ids_and_hashes',
                                     'formal_draft_accept_restart', 'acceptance_memory_dirty', 'article_original_restart',
                                     'second_writer_rejected', 'stream_cancel', 'stdin_exit',
                                     'foreshadowing_restart', 'full_backup_verify_restore_restart'],
                          'real_model_called': False}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
