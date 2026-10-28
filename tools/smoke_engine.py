"""Exercise the packaged engine over HTTP, with temporary books and no remote calls."""
import json
from pathlib import Path
import subprocess
import tempfile
import time

import httpx


ROOT = Path(__file__).resolve().parents[1]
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
            if client.get('/health').status_code == 200:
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
        directory = Path(folder)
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
            second = subprocess.run([str(EXE), '--data-dir', str(directory)], input=b'', capture_output=True,
                                    timeout=20, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            assert second.returncode == 2, f'Second writer did not exit with lock status: {second.returncode}'
        finally:
            stop(process, client)
        process, client, warm = start(directory)
        try:
            assert client.get(f'/books/{book}/draft').json()['content'] == prose
            assert client.get(plan_path+'/'+'b'*32).json()['content'] == plan
            with client.stream('POST', '/demo/stream') as response:
                first = next(response.iter_lines())
                assert json.loads(first)['source'] == 'local_fixture'
            assert client.get('/health').status_code == 200
        finally:
            stop(process, client)
        print(json.dumps({'status': 'passed', 'cold_ready_seconds': cold, 'restart_ready_seconds': warm,
                          'checks': ['packaged_no_python_command', 'chinese_space_path', 'auth_origin',
                                     'save_restart_readback', 'formal_plan_restart_readback', 'second_writer_rejected', 'stream_cancel', 'stdin_exit'],
                          'real_model_called': False}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
