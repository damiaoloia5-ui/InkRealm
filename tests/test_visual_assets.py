import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from tools.verify_visual_assets import verify


class VisualAssetTests(unittest.TestCase):
    def fixture(self, root):
        (root / 'src/visual').mkdir(parents=True)
        (root / 'image.svg').write_bytes(b'<svg/>\r\n')
        return {'version': 1, 'assets': [{
            'id': 'test', 'origin': 'local', 'author': 'test', 'distribution': 'fixture',
            'parameters': 'SVG', 'fallback': 'text',
            'files': [{'path': 'image.svg', 'encoding': 'utf8_lf',
                       'sha256': hashlib.sha256(b'<svg/>\n').hexdigest()}],
        }]}

    def run_fixture(self, change, error=None):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = self.fixture(root)
            change(manifest)
            (root / 'src/visual/assets.json').write_text(json.dumps(manifest), 'utf-8')
            if error:
                with self.assertRaisesRegex(ValueError, error):
                    verify(root)
            else:
                self.assertEqual(verify(root)['files'], 1)

    def test_inventory_and_cross_platform_text_hash(self):
        self.assertEqual(verify()['assets'], 4)
        self.run_fixture(lambda value: None)

    def test_reject_changed_source(self):
        self.run_fixture(lambda value: value['assets'][0]['files'][0].update(sha256='0' * 64), 'hash mismatch')

    def test_reject_path_escape(self):
        self.run_fixture(lambda value: value['assets'][0]['files'][0].update(path='../image.svg'), 'outside workspace')

    def test_reject_missing_provenance(self):
        self.run_fixture(lambda value: value['assets'][0].update(origin=''), 'metadata')


if __name__ == '__main__':
    unittest.main()
