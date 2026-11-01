"""Packaged-engine relocation and abrupt-stop checks using synthetic data only."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid
import httpx

ROOT = Path(__file__).resolve().parents[1]
PASSWORD = 'synthetic-portable-check-2026'
SENTINEL = 'IR_SECRET_小说正文不可明文落盘_' + uuid.uuid4().hex


def start(folder):
    temp = folder / 'UserData' / 'Temp'
    temp.mkdir(parents=True, exist_ok=True)
    process = subprocess.Popen([str(folder / 'inkrealm-engine.exe')], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               env={**os.environ, 'TEMP': str(temp), 'TMP': str(temp)},
                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    handshake = json.loads(process.stdout.readline())
    client = httpx.Client(base_url=handshake['url'], headers={'Authorization': 'Bearer ' + handshake['token']},
                         timeout=30, trust_env=False)
    for _ in range(100):
        try:
            if client.get('/health').status_code == 200:
                return process, client
        except httpx.ConnectError:
            time.sleep(.1)
    raise AssertionError('engine not ready')


def stop(process, client):
    client.close()
    process.stdin.close()
    process.wait(timeout=15)
    assert process.returncode == 0


def scan(folder):
    for path in folder.rglob('*'):
        if path.is_file():
            if path.name in ('engine.lock', 'connections.lock'):
                assert path.stat().st_size <= 1
                continue  # Windows byte-range lock; contains no user data.
            data = path.read_bytes()
            assert SENTINEL.encode() not in data, str(path)
            assert SENTINEL.encode('utf-16le') not in data, str(path)
            assert PASSWORD.encode() not in data, str(path)
            if path.suffix == '.sqlite3':
                assert not data.startswith(b'SQLite format 3'), str(path)


def main(source):
    test = ROOT / '.cache' / ('portable-storage-' + uuid.uuid4().hex)
    first = test / '原文件夹'
    first.mkdir(parents=True)
    shutil.copyfile(Path(source) / 'inkrealm-engine.exe', first / 'inkrealm-engine.exe')
    process, client = start(first)
    try:
        health = client.get('/health').json()
        assert Path(health['data_directory']) == first / 'UserData' / 'workspace'
        assert client.get('/books').status_code == 423
        response = client.post('/storage/unlock', json={'password': PASSWORD, 'create': True})
        assert response.status_code == 200, response.text
        book = client.post('/books', json={'title': SENTINEL}).json()['id']
        assert client.put(f'/books/{book}/draft', json={'base_revision': 0, 'content': SENTINEL}).status_code == 200
        file = client.post('/storage/exports', json={'name': SENTINEL + '.txt', 'mime': 'text/plain',
                           'content': base64.b64encode(SENTINEL.encode()).decode()}).json()['id']
        scan(first)
    finally:
        stop(process, client)
    moved = test / '移动后的软件 中文 空格'
    first.rename(moved)
    process, client = start(moved)
    try:
        assert client.get('/books').status_code == 423
        header = moved / 'UserData/workspace/vault.json'
        before = hashlib.sha256(header.read_bytes()).hexdigest()
        assert client.post('/storage/unlock', json={'password': 'incorrect-password-2026'}).status_code == 409
        assert hashlib.sha256(header.read_bytes()).hexdigest() == before
        time.sleep(1.1)
        assert client.post('/storage/unlock', json={'password': PASSWORD}).status_code == 200
        assert client.get(f'/books/{book}/draft').json()['content'] == SENTINEL
        saved = client.get('/storage/exports/' + file).json()
        assert base64.b64decode(saved['content']).decode() == SENTINEL
        assert client.put(f'/books/{book}/draft', json={'base_revision': 1, 'content': SENTINEL + '\n已确认保存'}).status_code == 200
    finally:
        # Interrupt this owned fixture process after an acknowledged save.
        process.kill(); process.wait(timeout=15); client.close(); process.stdin.close()
    process, client = start(moved)
    try:
        assert client.post('/storage/unlock', json={'password': PASSWORD}).status_code == 200
        assert client.get(f'/books/{book}/draft').json()['content'] == SENTINEL + '\n已确认保存'
    finally:
        stop(process, client)
    scan(moved)
    print(json.dumps({'checks': ['default_portable_path', 'locked_until_password', 'encrypted_at_save',
                                 'folder_relocation', 'wrong_password_no_rewrite', 'export_readback',
                                 'acknowledged_save_survives_process_kill', 'utf8_utf16_plaintext_scan'],
                      'root': str(test), 'real_model_called': False}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('portable')
    main(parser.parse_args().portable)
