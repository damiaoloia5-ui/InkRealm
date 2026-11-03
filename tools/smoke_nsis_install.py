"""Exercise generated NSIS logic with a unique test identity and real payloads.

Windows only. This is NOT clean-machine acceptance: WebView2 is preinstalled.
The generated script changes only product/manufacturer/bundle identity and the
output filename. It never installs or uninstalls the real InkRealm identity.
Run prepare, inspect the installed desktop, close it, then run finish <root>.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import uuid

ROOT = Path(__file__).resolve().parents[1]
PREFIX = 'nsis-acceptance-'


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def run(args, root):
    temporary = root / 'temp'
    temporary.mkdir(exist_ok=True)
    return subprocess.run([str(arg) for arg in args], cwd=root, check=True,
                          timeout=180, creationflags=subprocess.CREATE_NO_WINDOW,
                          env={**os.environ, 'TEMP': str(temporary), 'TMP': str(temporary)})


def registry_keys(product):
    return [rf'Software\Microsoft\Windows\CurrentVersion\Uninstall\{product}',
            rf'Software\{product}\{product}']


def absent(key):
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY):
            return False
    except FileNotFoundError:
        return True


def require_webview2():
    import winreg
    key = r'Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}'
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(hive, key, 0, winreg.KEY_READ | view) as handle:
                    version, _ = winreg.QueryValueEx(handle, 'pv')
                if isinstance(version, str) and re.fullmatch(r'[1-9][0-9]*(?:\.[0-9]+)+', version):
                    return
            except FileNotFoundError:
                continue
    raise RuntimeError('Preinstalled WebView2 required; this isolated test will not install a system runtime')


def verify_programs(root, expected):
    installed = root / 'installed'
    for name, value in expected.items():
        if digest(installed / name) != value:
            raise AssertionError(f'Installed payload differs: {name}')


def prepare():
    require_webview2()
    source = ROOT / 'src-tauri/target/release/nsis/x64'
    original = (source / 'installer.nsi').read_text('utf-8')
    if not re.search(r'^!define INSTALLMODE "currentUser"$', original, flags=re.M):
        raise RuntimeError('Only the current-user installer can be tested by this harness')
    identity = uuid.uuid4().hex
    product = 'InkRealmAcceptance' + identity
    if any(not absent(key) for key in registry_keys(product)):
        raise RuntimeError('Test identity already exists')
    root = ROOT / '.cache' / (PREFIX + identity)
    root.mkdir()
    replacements = {'MANUFACTURER': product, 'PRODUCTNAME': product,
                    'BUNDLEID': 'studio.inkrealm.acceptance.' + identity,
                    'OUTFILE': str(root / 'test-installer.exe')}
    script = original
    for key, value in replacements.items():
        script, count = re.subn(r'^!define ' + key + r' ".*"$',
                               lambda _: f'!define {key} "{value}"', script, flags=re.M)
        if count != 1:
            raise RuntimeError(f'Unexpected NSIS definition: {key}')
    # No installer logic, install mode, resource or payload changes.
    for path in source.glob('*.nsh'):
        shutil.copyfile(path, root / path.name)
    (root / 'installer.nsi').write_text(script, 'utf-8')
    expected = {
        'inkrealm.exe': digest(ROOT / 'src-tauri/target/release/inkrealm.exe'),
        'inkrealm-engine.exe': digest(ROOT / 'src-tauri/binaries/inkrealm-engine-x86_64-pc-windows-msvc.exe'),
    }
    state = {'format': 1, 'identity': identity, 'product': product,
             'original_script_sha256': digest(source / 'installer.nsi'),
             'expected': expected, 'state': 'prepared', 'clean_machine': False}
    marker = root / 'acceptance.json'
    marker.write_text(json.dumps(state, indent=2), 'utf-8')
    run([ROOT / 'src-tauri/target/.tauri/NSIS/makensis.exe', '/V2', root / 'installer.nsi'], root)
    run([root / 'test-installer.exe', '/S', '/NS', '/D=' + str(root / 'installed')], root)
    verify_programs(root, expected)
    if absent(registry_keys(product)[0]):
        raise AssertionError('Installer registration missing')
    state.update(state='installed', installer_sha256=digest(root / 'test-installer.exe'),
                 uninstaller_sha256=digest(root / 'installed/uninstall.exe'))
    marker.write_text(json.dumps(state, indent=2), 'utf-8')
    print(json.dumps({'root': str(root), 'desktop': str(root / 'installed/inkrealm.exe'),
                      'payload_hashes_match': True, 'real_product_identity_used': False}), flush=True)


def finish(folder):
    import winreg
    root = Path(folder).resolve()
    identity = root.name.removeprefix(PREFIX)
    if root.parent != (ROOT / '.cache').resolve() or not re.fullmatch('[0-9a-f]{32}', identity):
        raise ValueError('Only an owned acceptance directory is allowed')
    state = json.loads((root / 'acceptance.json').read_text('utf-8'))
    product = 'InkRealmAcceptance' + identity
    if state['identity'] != identity or state['product'] != product or state['state'] != 'installed':
        raise ValueError('Invalid test ownership or phase')
    installed = root / 'installed'
    if installed.is_symlink() or installed.resolve().parent != root:
        raise ValueError('Installer target must stay inside the owned test directory')
    if digest(root / 'test-installer.exe') != state['installer_sha256']:
        raise ValueError('Test installer changed')
    if digest(installed / 'uninstall.exe') != state['uninstaller_sha256']:
        raise ValueError('Test uninstaller changed')
    # NSIS silent mode can force-close a running executable. Refuse before
    # invoking it if Windows still holds either installed program for execution.
    for name in state['expected']:
        try:
            with (installed / name).open('r+b'):
                pass
        except PermissionError as error:
            raise RuntimeError('Close the installed test desktop and engine first') from error
    data = installed / 'UserData'
    before = {p.relative_to(data).as_posix(): digest(p) for p in data.rglob('*') if p.is_file()}
    if not (data / 'workspace/vault.json').is_file():
        raise ValueError('Inspect the desktop and create a synthetic encrypted vault first')
    require_webview2()
    run([root / 'test-installer.exe', '/S', '/NS', '/D=' + str(installed)], root)
    verify_programs(root, state['expected'])
    after = {p.relative_to(data).as_posix(): digest(p) for p in data.rglob('*') if p.is_file()}
    if before != after:
        raise AssertionError('Reinstall changed test UserData')
    # _?= keeps this owned uninstaller synchronous and uses the checked path.
    run([installed / 'uninstall.exe', '/S', '_?=' + str(installed)], root)
    if any((installed / name).exists() for name in state['expected']):
        raise AssertionError('Uninstall left program files')
    after = {p.relative_to(data).as_posix(): digest(p) for p in data.rglob('*') if p.is_file()}
    if before != after:
        raise AssertionError('Uninstall changed test UserData')
    if not absent(registry_keys(product)[0]):
        raise AssertionError('Uninstall registration remains')
    # NSIS intentionally remembers install location. Remove only our unique
    # leaf keys; DeleteKeyEx fails on unexpected subkeys instead of recursing.
    for key in [registry_keys(product)[1], rf'Software\{product}']:
        if not absent(key):
            winreg.DeleteKeyEx(winreg.HKEY_CURRENT_USER, key, winreg.KEY_WOW64_64KEY)
    state.update(state='verified', same_version_reinstall=True, uninstall=True,
                 userdata_unchanged=True, userdata_files=len(before),
                 registry_cleaned=True, desktop_ui_evidence='record separately')
    (root / 'acceptance.json').write_text(json.dumps(state, indent=2), 'utf-8')
    print(json.dumps(state, indent=2))


if __name__ == '__main__':
    if os.name != 'nt':
        raise SystemExit('Windows required')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=['prepare', 'finish'])
    parser.add_argument('root', nargs='?')
    args = parser.parse_args()
    if args.phase == 'prepare':
        prepare()
    elif args.root:
        finish(args.root)
    else:
        parser.error('finish requires the owned test root')
