"""Build the fixed Windows sidecar; no system Python needed after packaging."""
from pathlib import Path
import os
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
temp = root / '.cache' / 'tmp'
temp.mkdir(parents=True, exist_ok=True)
os.environ['TEMP'] = os.environ['TMP'] = str(temp)
triple = subprocess.check_output(['rustc', '-vV'], text=True).split('host: ')[1].splitlines()[0]
subprocess.run([sys.executable, '-m', 'PyInstaller', '--noconfirm', '--onefile',
                '--name', f'inkrealm-engine-{triple}', '--paths', str(root),
                '--add-data', str(root / 'skills') + ';skills',
                '--add-data', str(root / 'research' / 'skill-sources.json') + ';research',
                '--distpath', str(root / 'src-tauri' / 'binaries'),
                '--workpath', str(root / 'build' / 'engine'),
                '--specpath', str(root / 'build'), str(root / 'engine' / 'main.py')],
               cwd=root, check=True)
