"""Bounded Windows packaged-engine soak, using a fresh synthetic vault only.

Example: python tools/soak_packaged_engine.py artifacts/<release>/InkRealm --seconds 7200
Reports are evidence of the measured engine workload, not desktop or provider acceptance.
"""
import argparse
import base64
import ctypes
from ctypes import wintypes as w
import hashlib
import json
import math
import os
from pathlib import Path
import queue
import shutil
import subprocess
import threading
import time
import uuid

import httpx

ROOT = Path(__file__).resolve().parents[1]
PASSWORD = 'synthetic-soak-vault-2026'
MARKER = 'IR_SOAK_合成正文不会明文保存_'


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


class WindowsMemory:
    class Entry(ctypes.Structure):
        _fields_ = [('size', w.DWORD), ('usage', w.DWORD), ('pid', w.DWORD),
                    ('heap', ctypes.c_size_t), ('module', w.DWORD), ('threads', w.DWORD),
                    ('parent', w.DWORD), ('priority', w.LONG), ('flags', w.DWORD),
                    ('exe', w.WCHAR * 260)]

    class Counters(ctypes.Structure):
        _fields_ = [('cb', w.DWORD), ('faults', w.DWORD)] + [
            (name, ctypes.c_size_t) for name in ('peak_ws', 'ws', 'peak_pool', 'pool',
                                              'peak_nonpage', 'nonpage', 'pagefile',
                                              'peak_pagefile', 'private')]

    def __init__(self):
        self.kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        self.psapi = ctypes.WinDLL('psapi', use_last_error=True)
        signatures = [
            (self.kernel.CreateToolhelp32Snapshot, [w.DWORD, w.DWORD], w.HANDLE),
            (self.kernel.Process32FirstW, [w.HANDLE, ctypes.POINTER(self.Entry)], w.BOOL),
            (self.kernel.Process32NextW, [w.HANDLE, ctypes.POINTER(self.Entry)], w.BOOL),
            (self.kernel.OpenProcess, [w.DWORD, w.BOOL, w.DWORD], w.HANDLE),
            (self.kernel.CloseHandle, [w.HANDLE], w.BOOL),
            (self.psapi.GetProcessMemoryInfo,
             [w.HANDLE, ctypes.POINTER(self.Counters), w.DWORD], w.BOOL),
        ]
        for function, arguments, result in signatures:
            function.argtypes, function.restype = arguments, result

    def sample(self, process):
        require(process.poll() is None, 'Owned engine exited before memory sampling')
        snapshot = self.kernel.CreateToolhelp32Snapshot(2, 0)
        if snapshot == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        rows = []
        try:
            entry = self.Entry()
            entry.size = ctypes.sizeof(entry)
            ok = self.kernel.Process32FirstW(snapshot, ctypes.byref(entry))
            require(bool(ok), 'Could not enumerate processes')
            while ok:
                rows.append((entry.pid, entry.parent))
                ok = self.kernel.Process32NextW(snapshot, ctypes.byref(entry))
            require(ctypes.get_last_error() == 18, 'Process enumeration was incomplete')
        finally:
            self.kernel.CloseHandle(snapshot)
        ids = {process.pid}
        while True:
            expanded = ids | {pid for pid, parent in rows if parent in ids}
            if expanded == ids:
                break
            ids = expanded
        require(process.pid in {pid for pid, _ in rows}, 'Owned engine missing from snapshot')
        values = []
        for pid in sorted(ids):
            handle = self.kernel.OpenProcess(0x410, False, pid)
            if not handle:
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                counters = self.Counters()
                counters.cb = ctypes.sizeof(counters)
                if not self.psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                    raise ctypes.WinError(ctypes.get_last_error())
                values.append({'pid': pid, 'private': counters.private, 'working_set': counters.ws})
            finally:
                self.kernel.CloseHandle(handle)
        require(process.poll() is None, 'Owned engine exited during memory sampling')
        return {'private': sum(row['private'] for row in values),
                'working_set': sum(row['working_set'] for row in values), 'processes': values}


class Engine:
    def __init__(self, folder, create=False):
        self.client = None
        self.process = None
        temp = folder / 'UserData' / 'Temp'
        temp.mkdir(parents=True, exist_ok=True)
        self.log = (folder / 'engine-stderr.log').open('ab')
        try:
            self.process = subprocess.Popen(
                [str(folder / 'inkrealm-engine.exe')], stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=self.log, cwd=folder,
                env={**os.environ, 'TEMP': str(temp), 'TMP': str(temp)},
                creationflags=subprocess.CREATE_NO_WINDOW)
            handshakes = queue.Queue(maxsize=1)
            def read_handshake():
                try:
                    handshakes.put(self.process.stdout.readline(16385))
                except OSError:
                    handshakes.put(b'')
            threading.Thread(target=read_handshake, daemon=True).start()
            raw = handshakes.get(timeout=60)
            require(len(raw) <= 16384, 'Oversized engine handshake')
            handshake = json.loads(raw)
            url = httpx.URL(handshake['url'])
            require(url.scheme == 'http' and url.host == '127.0.0.1', 'Engine URL is not local')
            self.client = httpx.Client(base_url=url, headers={
                'Authorization': 'Bearer ' + handshake['token']}, timeout=30, trust_env=False)
            deadline = time.monotonic() + 30
            while True:
                try:
                    health = self.client.get('/health')
                    health.raise_for_status()
                    break
                except httpx.ConnectError:
                    require(time.monotonic() < deadline, 'Engine readiness timed out')
                    time.sleep(.1)
            require(Path(health.json()['data_directory']).resolve() ==
                    (folder / 'UserData' / 'workspace').resolve(), 'Unexpected data directory')
            require(health.json()['status'] == 'locked', 'Vault must start locked')
            self.client.post('/storage/unlock', json={'password': PASSWORD, 'create': create}).raise_for_status()
        except BaseException:
            self.close(force=True)
            raise

    def close(self, force=False):
        if self.client:
            self.client.close()
        try:
            if self.process:
                if self.process.stdin:
                    self.process.stdin.close()
                try:
                    code = self.process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait(timeout=15)
                    if not force:
                        raise RuntimeError('Engine did not exit after stdin closed') from None
                else:
                    if not force:
                        require(code == 0, 'Engine did not exit cleanly')
                finally:
                    self.process.stdout.close()
        finally:
            self.log.close()


def write_report(path, report):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    # Windows readers can briefly deny replacement. Keep the previous complete
    # report visible while retrying; persistent access errors must still fail.
    for attempt in range(11):
        try:
            temp.replace(path)
            return
        except PermissionError as error:
            if getattr(error, 'winerror', None) not in (5, 32) or attempt == 10:
                raise
            time.sleep(.1)


def scan_encrypted(folder):
    needles = [MARKER.encode(), MARKER.encode('utf-16le'), PASSWORD.encode()]
    overlap = max(map(len, needles)) - 1
    for path in (folder / 'UserData').rglob('*'):
        if not path.is_file() or path.name in ('engine.lock', 'connections.lock'):
            continue
        with path.open('rb') as stream:
            tail = b''
            while chunk := stream.read(1024 * 1024):
                data = tail + chunk
                require(not any(needle in data for needle in needles), 'Plaintext found in ' + str(path))
                require(not (not tail and path.suffix == '.sqlite3' and data.startswith(b'SQLite format 3')),
                        'Unencrypted SQLite found')
                tail = data[-overlap:]


def main(args):
    require(os.name == 'nt', 'This acceptance tool requires Windows')
    require(math.isfinite(args.seconds) and 1 <= args.seconds <= 86400, 'seconds must be 1..86400')
    require(math.isfinite(args.interval) and .1 <= args.interval <= 60, 'interval must be 0.1..60')
    require(64 <= args.max_private_mib <= 8192, 'memory ceiling must be 64..8192 MiB')
    source = Path(args.portable).resolve() / 'inkrealm-engine.exe'
    require(source.is_file(), 'Packaged engine not found')
    folder = ROOT / '.cache' / ('engine-soak-' + uuid.uuid4().hex)
    folder.mkdir(parents=True)
    shutil.copyfile(source, folder / source.name)
    report = {'status': 'running', 'root': str(folder), 'requested_seconds': args.seconds,
              'interval_seconds': args.interval, 'engine_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
              'cycles': 0, 'requests': 0, 'request_max_seconds': 0, 'real_model_called': False,
              'memory_scope': 'owned packaged engine process tree; excludes desktop and WebView',
              'memory_ceiling_mib': args.max_private_mib, 'memory_samples': 0}
    destination = folder / 'report.json'
    write_report(destination, report)
    print(json.dumps({'report': str(destination)}), flush=True)
    engine = None
    began = None
    try:
        memory = WindowsMemory()
        engine = Engine(folder, create=True)
        def request(method, path, expected=200, **kwargs):
            started = time.monotonic()
            response = engine.client.request(method, path, **kwargs)
            elapsed = time.monotonic() - started
            report['requests'] += 1
            report['request_max_seconds'] = max(report['request_max_seconds'], elapsed)
            require(response.status_code == expected, f'{method} {path}: expected {expected}, got {response.status_code}')
            return response.json()
        request('POST', '/workspace/initialize', json={'migrate': False})
        project = request('POST', '/workspace/projects', json={'request_id': uuid.uuid4().hex, 'title': '连续运行合成验收'})
        studio = '/workspace/studio/projects/' + project['id']
        chapter = request('POST', studio + '/chapters', json={'request_id': uuid.uuid4().hex, 'title': '反复编辑'})
        chapter_path = studio + '/chapters/' + chapter['id']
        draft_id, writer = uuid.uuid4().hex, uuid.uuid4().hex
        request('POST', chapter_path + '/drafts', json={'arguments': {'draft_id': draft_id,
            'writer_session_id': writer, 'base_accepted_revision': 0, 'expected_current_version': None}})
        draft_path = chapter_path + '/drafts/' + draft_id
        export_content = (MARKER + '雨停了。📖\n' * 1000).encode()
        files = [request('POST', '/storage/exports', json={'name': f'合成资料-{index}.txt',
                 'mime': 'text/plain', 'content': base64.b64encode(export_content).decode()})['id'] for index in range(55)]
        began = time.monotonic()
        next_sample = began
        with (folder / 'memory.jsonl').open('w', encoding='utf-8') as samples:
            while time.monotonic() - began < args.seconds:
                cycle_start = time.monotonic()
                seq = report['cycles'] + 1
                require(seq <= 10000, 'Synthetic snapshot limit reached; increase interval for longer runs')
                content = MARKER + str(seq) + '\n' + '她收起信件，走向雨后的街道。📖\n' * 1200
                payload = {'content': content, 'content_hash': hashlib.sha256(content.encode()).hexdigest(),
                           'writer_session_id': writer, 'base_accepted_revision': 0,
                           'edit_seq': seq, 'composition_pending': False}
                saved = request('PUT', draft_path, json=payload)
                require(saved['ack']['ack_seq'] == seq and saved['ack']['content_hash'] == payload['content_hash'],
                        'Save receipt mismatch')
                replay = request('PUT', draft_path, json=payload)
                require(replay == saved, 'Repeated save changed its receipt')
                conflict = {**payload, 'content': 'conflicting duplicate',
                            'content_hash': hashlib.sha256(b'conflicting duplicate').hexdigest()}
                request('PUT', draft_path, expected=409, json=conflict)
                require(request('GET', draft_path, params={'edit_seq': seq})['content'] == content, 'Draft readback mismatch')
                pages = [request('GET', '/storage/exports', params={'paged': 'true', 'offset': offset, 'limit': 50})
                         for offset in (0, 50)]
                actual = [item['id'] for page in pages for item in page['items']]
                require(all(page['total'] == 55 for page in pages) and len(actual) == 55 and set(actual) == set(files),
                        'Shelf paging lost or duplicated entries')
                exported = request('GET', '/storage/exports/' + files[seq % len(files)])
                require(base64.b64decode(exported['content'], validate=True) == export_content, 'Export readback mismatch')
                if seq % 10 == 0:
                    with engine.client.stream('POST', '/demo/stream') as response:
                        response.raise_for_status()
                        require(json.loads(next(response.iter_lines()))['source'] == 'local_fixture', 'Unexpected stream source')
                    report['cancelled_local_streams'] = report.get('cancelled_local_streams', 0) + 1
                request('GET', '/health', timeout=5)
                report['cycles'] = seq
                report['elapsed_seconds'] = time.monotonic() - began
                if time.monotonic() >= next_sample:
                    row = {'elapsed_seconds': report['elapsed_seconds'], **memory.sample(engine.process)}
                    samples.write(json.dumps(row) + '\n')
                    samples.flush()
                    report['memory_samples'] += 1
                    report.setdefault('first_private_bytes', row['private'])
                    report['last_private_bytes'] = row['private']
                    report['peak_private_bytes'] = max(report.get('peak_private_bytes', 0), row['private'])
                    require(row['private'] <= args.max_private_mib * 1024 * 1024, 'Engine exceeded memory ceiling')
                    write_report(destination, report)
                    print(json.dumps({key: report[key] for key in ('cycles', 'elapsed_seconds', 'last_private_bytes')}), flush=True)
                    next_sample = time.monotonic() + 10
                time.sleep(max(0, args.interval - (time.monotonic() - cycle_start)))
        report['elapsed_seconds'] = time.monotonic() - began
        require(report['cycles'] > 0, 'No workload cycles executed')
        report['draft_utf8_bytes'] = len(content.encode())
        report['checks'] = ['repeated_save', 'same_receipt_retry', 'conflicting_duplicate_rejected',
                            'exact_draft_readback', '55_files_pagination', 'exact_export_readback', 'health']
        if report.get('cancelled_local_streams'):
            report['checks'].append('local_stream_disconnect')
        engine.close()
        engine = None
        scan_encrypted(folder)
        engine = Engine(folder)
        require(request('GET', draft_path, params={'edit_seq': seq})['content'] == content, 'Restart lost saved draft')
        recovered = request('POST', draft_path + '/recover', json={'arguments': {
            'edit_seq': seq, 'content_hash': payload['content_hash'], 'author_confirmed': True}})
        require(request('GET', chapter_path + '/versions/' + recovered['version_id'])['content'] == content,
                'Recovered candidate differs from saved draft')
        require(base64.b64decode(request('GET', '/storage/exports/' + files[-1])['content']) == export_content,
                'Restart lost exported file')
        engine.close()
        engine = None
        scan_encrypted(folder)
        report['checks'] += ['clean_exit', 'restart_draft_readback', 'candidate_recovery', 'restart_export_readback',
                             'utf8_utf16_plaintext_scan']
        report['status'] = 'passed'
    except BaseException as error:
        report['status'] = 'failed'
        report['failure'] = type(error).__name__ + ': ' + str(error)
        raise
    finally:
        try:
            if engine:
                engine.close(force=True)
        finally:
            write_report(destination, report)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('portable')
    parser.add_argument('--seconds', type=float, default=600)
    parser.add_argument('--interval', type=float, default=1)
    parser.add_argument('--max-private-mib', type=int, default=1024)
    main(parser.parse_args())
