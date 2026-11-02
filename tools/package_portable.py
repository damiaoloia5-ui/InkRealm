"""Assemble a fresh portable release; never include a developer's UserData."""
import argparse
import hashlib
import importlib.metadata as metadata
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tomllib
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def package(target):
    sys.path.insert(0,str(ROOT))
    from engine.version import APP_VERSION
    versions=[json.loads((ROOT/name).read_text('utf-8'))['version'] for name in ('package.json','package-lock.json','src-tauri/tauri.conf.json')]
    versions.append(tomllib.loads((ROOT/'src-tauri/Cargo.toml').read_text('utf-8'))['package']['version'])
    if any(version!=APP_VERSION for version in versions):raise ValueError('Release source versions differ; stop packaging')
    engine_info=json.loads(subprocess.check_output([str(ROOT/'src-tauri/binaries/inkrealm-engine-x86_64-pc-windows-msvc.exe'),'--version'],text=True))
    if engine_info.get('app_version')!=APP_VERSION or engine_info.get('engine_protocol')!=1:raise ValueError('Built engine does not match release source')
    helper_version=subprocess.check_output([str(ROOT/'src-tauri/binaries/inkrealm-update.exe'),'--version'],text=True).strip()
    if helper_version!='1':raise ValueError('Built updater version mismatch')
    target = Path(target).resolve()
    if not target.is_relative_to(ROOT / 'artifacts') or target.exists():
        raise ValueError('Choose a new directory inside artifacts; existing packages are never overwritten')
    portable = target / 'InkRealm'
    portable.mkdir(parents=True)
    (portable/'portable.json').write_text(json.dumps({'product':'InkRealm','format':1}),'utf-8')
    for source, name in ((ROOT / 'src-tauri/target/release/inkrealm.exe', 'inkrealm.exe'),
                         (ROOT / 'src-tauri/binaries/inkrealm-engine-x86_64-pc-windows-msvc.exe', 'inkrealm-engine.exe'),
                         (ROOT / 'src-tauri/binaries/inkrealm-update.exe', 'inkrealm-update.exe')):
        shutil.copyfile(source, portable / name)
    shutil.copyfile(ROOT / 'docs/94-portable-quickstart.md', portable / '使用说明.txt')
    notices = portable / 'Licenses'
    notices.mkdir()
    for source in (ROOT / 'licenses').iterdir():
        if source.is_file():
            shutil.copyfile(source, notices / source.name)
    inventory = []

    def copy_license(source, group, relative):
        destination = notices / group / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)

    for dist in metadata.distributions():
        name = dist.metadata['Name']
        group = 'python/' + name + '-' + dist.version
        inventory.append({'kind': 'python', 'name': name, 'version': dist.version})
        for path in dist.files or []:
            if any(word in str(path).lower() for word in ('license', 'copying', 'notice')) and '.dist-info/' in str(path):
                copy_license(dist.locate_file(path), group, Path(path).name)
    packages = json.loads((ROOT / 'package-lock.json').read_text('utf-8'))['packages']
    for location, info in packages.items():
        if not location:
            continue
        directory = ROOT / location
        if not directory.is_dir():
            continue
        inventory.append({'kind': 'javascript', 'name': location, 'version': info.get('version'), 'license': info.get('license')})
        for source in directory.iterdir():
            if source.is_file() and source.name.lower().startswith(('license', 'copying', 'notice')):
                copy_license(source, 'javascript/' + location.replace('node_modules/', ''), source.name)
    cargo = json.loads(subprocess.check_output(['cargo', 'metadata', '--offline', '--filter-platform', 'x86_64-pc-windows-msvc', '--format-version', '1',
                                               '--manifest-path', str(ROOT / 'src-tauri/Cargo.toml')], cwd=ROOT))
    for dependency in cargo['packages']:
        inventory.append({'kind': 'rust', 'name': dependency['name'], 'version': dependency['version'], 'license': dependency.get('license')})
        directory = Path(dependency['manifest_path']).parent
        for source in directory.iterdir():
            if source.is_file() and source.name.lower().startswith(('license', 'copying', 'notice')):
                copy_license(source, 'rust/' + dependency['name'] + '-' + dependency['version'], source.name)
    (notices / 'inventory.json').write_text(json.dumps(inventory, ensure_ascii=False, indent=2), 'utf-8')
    hashes = {path.relative_to(portable).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
              for path in sorted(portable.rglob('*')) if path.is_file()}
    (portable / 'SHA256.json').write_text(json.dumps(hashes, ensure_ascii=False, indent=2), 'utf-8')
    archive = target / 'InkRealm-portable.zip'
    with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as bundle:
        for path in sorted(portable.rglob('*')):
            if path.is_file():
                bundle.write(path, path.relative_to(target))
    with zipfile.ZipFile(archive) as bundle:
        assert bundle.testzip() is None
        assert not any('/UserData/' in name for name in bundle.namelist())
    result = {'archive': str(archive), 'bytes': archive.stat().st_size,
              'sha256': hashlib.sha256(archive.read_bytes()).hexdigest(), 'user_data_included': False}
    (target / 'package.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), 'utf-8')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('target')
    package(parser.parse_args().target)
