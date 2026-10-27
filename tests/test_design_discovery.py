from pathlib import Path
import tempfile
import unittest

from tools.verify_design import authored_markdown


class DesignDiscoveryTests(unittest.TestCase):
    def test_installed_dependencies_are_not_project_docs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ['README.md', 'docs/plan.md', 'skills/example/SKILL.md',
                         'node_modules/vendor/README.md', '.cache/cargo/README.md',
                         'src-tauri/target/README.md', '.venv/README.md']:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('fixture', encoding='utf-8')
            self.assertEqual({str(p.relative_to(root)).replace('\\', '/') for p in authored_markdown(root)},
                             {'README.md', 'docs/plan.md', 'skills/example/SKILL.md'})
