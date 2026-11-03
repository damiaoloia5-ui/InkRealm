"""Offline author-tool checks against the actual packaged engine; no provider calls."""
import argparse
import base64
import io
import json
from pathlib import Path
import uuid

from PIL import Image
from smoke_engine import start, stop
from smoke_v23 import request


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target', type=Path, help='New synthetic directory inside .cache')
    target = parser.parse_args().target.resolve()
    cache = Path(__file__).resolve().parents[1] / '.cache'
    if not target.is_relative_to(cache) or target.exists():
        raise ValueError('Use a new directory inside .cache; existing data is never overwritten')
    target.mkdir(parents=True)
    workspace = target / 'workspace'
    process, client, cold = start(workspace)
    sentinel = '合成验收私密文案_' + uuid.uuid4().hex
    try:
        request(client, 'POST', '/workspace/initialize', {'migrate': False})
        project = request(client, 'POST', '/workspace/projects', {
            'request_id': uuid.uuid4().hex, 'title': '潮汐来信 · 新包验收'})
        base = '/workspace/studio/projects/' + project['id']
        picture = io.BytesIO()
        Image.new('RGB', (600, 900), '#24564a').save(picture, format='PNG')
        export = request(client, 'POST', '/storage/exports', {
            'name': '合成封面背景.png', 'mime': 'image/png',
            'content': base64.b64encode(picture.getvalue()).decode()})
        contents = {
            'market': {'boards': [], 'references': [], 'idea': sentinel},
            'reading': {'marks': []},
            'relations': {'nodes': [
                {'id': 'a', 'name': '林晚', 'x': 180, 'y': 130},
                {'id': 'b', 'name': '沈舟', 'x': 580, 'y': 240}],
                'links': [{'id': 'ab', 'from': 'a', 'to': 'b', 'label': '表面合作，互相提防'}]},
            'design': {'title': '她要离开，他却寄来旧信', 'author': '合成验收',
                       'blurb': '潮水带来了旧日的承诺。', 'format': 'cover',
                       'palette': 'jade', 'background': export['id']},
            'image-design': {'prompt': '海边灯塔，不写文字', 'model': ''},
        }
        expected = {}
        for kind, content in contents.items():
            path = base + '/author-tools/' + kind
            body = {'request_id': uuid.uuid4().hex, 'revision': 0, 'content': content}
            expected[kind] = request(client, 'PUT', path, body)
            assert request(client, 'PUT', path, body) == expected[kind]
            rejected = client.put(path, json={**body, 'request_id': uuid.uuid4().hex})
            assert rejected.status_code == 409, rejected.text
        status = request(client, 'GET', base + '/image-generation')
        assert status['connection']['models'] == [], status
        assert client.get(base + '/author-tools/relations', headers={'Authorization': ''}).status_code == 401
        backup, restored = target / 'backup', target / 'restored'
        request(client, 'POST', '/workspace/backup', {'target': str(backup), 'confirmed': True})
        request(client, 'POST', '/workspace/restore-backup', {
            'source': str(backup), 'target': str(restored), 'confirmed': True})
    finally:
        stop(process, client)
    for directory in (workspace, restored):
        process, client, _ = start(directory)
        try:
            for kind, value in expected.items():
                assert request(client, 'GET', base + '/author-tools/' + kind) == value
            asset = request(client, 'GET', '/storage/exports/' + export['id'])
            assert base64.b64decode(asset['content']) == picture.getvalue()
            assert request(client, 'GET', base + '/image-generation')['connection']['models'] == []
        finally:
            stop(process, client)
        for path in directory.rglob('*'):
            if path.is_file():
                raw = path.read_bytes()
                assert sentinel.encode() not in raw, path
                assert sentinel.encode('utf-16le') not in raw, path
                if path.suffix == '.sqlite3':
                    assert not raw.startswith(b'SQLite format 3'), path
    report = {'status': 'passed', 'cold_seconds': cold, 'workspace': str(workspace),
              'checks': ['five_worksheet_routes', 'idempotent_save', 'stale_revision_rejected',
                         'auth_required', 'no_connection_no_image_models', 'restart_readback',
                         'backup_restore_readback', 'encrypted_asset_readback', 'plaintext_scan'],
              'real_model_called': False, 'native_ui_checked': False}
    (target / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), 'utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
