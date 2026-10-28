"""Validate the checked-in visual inventory; does not license external assets or load them."""
import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def verify(root=ROOT):
    manifest = json.loads((root / 'src/visual/assets.json').read_text('utf-8'))
    if manifest['version'] != 1:
        raise ValueError('Unsupported visual manifest version')
    ids = set()
    count = 0
    for asset in manifest['assets']:
        if asset['id'] in ids:
            raise ValueError('Duplicate asset id')
        ids.add(asset['id'])
        for field in ('origin', 'author', 'distribution', 'parameters', 'fallback'):
            if not asset.get(field):
                raise ValueError(f'Missing asset metadata: {field}')
        for source in asset['files']:
            relative = Path(source['path'])
            if relative.is_absolute() or '..' in relative.parts:
                raise ValueError('Asset path outside workspace')
            path = (root / relative).resolve()
            if not path.is_relative_to(root.resolve()):
                raise ValueError('Asset path outside workspace')
            data = path.read_bytes()
            if source['encoding'] == 'utf8_lf':
                data = data.decode('utf-8').replace('\r\n', '\n').encode('utf-8')
            elif source['encoding'] != 'binary':
                raise ValueError('Unknown asset encoding')
            if hashlib.sha256(data).hexdigest() != source['sha256']:
                raise ValueError(f'Asset hash mismatch: {relative}')
            count += 1
    return {'status': 'passed', 'assets': len(ids), 'files': count,
            'boundary': 'Inventory integrity only; no runtime asset loader or hardware certification.'}


if __name__ == '__main__':
    print(json.dumps(verify(), ensure_ascii=False, indent=2))
