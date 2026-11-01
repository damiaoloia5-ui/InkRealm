"""Fresh subprocess exits at each transaction boundary; synthetic fixtures only."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.portable_update_lab import UpdateLab, PROGRAMS, MARKER, MARKER_CONTENT


def files(prefix):
    return {n: (prefix + ':' + n).encode() for n in PROGRAMS}


def seed(root):
    root.mkdir(parents=True)
    (root / MARKER).write_bytes(MARKER_CONTENT)
    for name, value in files('old').items():
        (root / name).write_bytes(value)
    (root / 'UserData/workspace').mkdir(parents=True)
    (root / 'UserData/workspace/opaque.irdata').write_bytes(os.urandom(128))
    (root / 'user-note.txt').write_bytes(b'synthetic unrelated file')


def preserved(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in [root / 'UserData/workspace/opaque.irdata', root / 'user-note.txt']}


def worker(root, action, stop):
    def hook(label):
        if label == stop:
            os._exit(77)  # Deliberately bypass finally/lock cleanup in this child.
    lab = UpdateLab(root)
    if action == 'install':
        lab.prepare(files('new'), hook)
        lab.install(hook)
        lab.accept_health(hook)
    else:
        lab.recover(hook)


def main():
    folder = ROOT / '.cache' / ('update-lab-' + uuid.uuid4().hex)
    results = []
    install_points = ['prepared_file:' + n for n in PROGRAMS] + ['prepared']
    install_points += [p + ':' + n for n in PROGRAMS for p in ('before_replace', 'after_replace')]
    install_points += ['pending_health', 'before_commit', 'committed']
    recovery_points = [p + ':' + n for n in PROGRAMS for p in ('before_restore', 'after_restore')]
    recovery_points += ['rolled_back']
    for action, points in (('install', install_points), ('recover', recovery_points)):
        for index, point in enumerate(points):
            root = folder / (action + '-' + str(index)) / '墨境 目录'
            seed(root)
            original = preserved(root)
            if action == 'recover':
                lab = UpdateLab(root)
                lab.prepare(files('new'))
                lab.install()
            process = subprocess.run([sys.executable, '-X', 'utf8', __file__, '--worker', str(root), action, point],
                                     capture_output=True, timeout=20)
            assert process.returncode == 77, (point, process.stderr.decode('utf-8', errors='replace'))
            # Move the whole folder before recovery, proving the journal is relocatable.
            moved = root.with_name('移动后的 墨境')
            root.rename(moved)
            result = UpdateLab(moved).recover()
            expected = 'new' if point == 'committed' else 'old'
            assert all((moved / n).read_bytes() == value for n, value in files(expected).items()), point
            assert preserved(moved) == original, point
            assert UpdateLab(moved).recover() == result, point
            results.append({'action': action, 'stop': point, 'recovered': result, 'user_files_unchanged': True})
    report = {'status': 'passed', 'cases': results,
              'boundary': 'Synthetic files, real child-process abrupt exits and folder moves; not production updates or power-loss proof.'}
    (folder / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'status': 'passed', 'cases': len(results), 'report': str(folder / 'report.json')}, ensure_ascii=False))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--worker', nargs=3, metavar=('DIRECTORY', 'ACTION', 'CHECKPOINT'))
    args = parser.parse_args()
    if args.worker:
        worker(*args.worker)
    else:
        main()
