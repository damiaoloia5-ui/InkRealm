"""Boot handshake on stdout, parent lifetime on stdin, never log session secrets."""
import argparse
import json
import os
from pathlib import Path
import secrets
import socket
import sys
import threading

import uvicorn
from engine.secure_app import create_secure_app


def main():
    parser = argparse.ArgumentParser()
    from engine.version import APP_VERSION
    from engine.update_trust import ENGINE_PROTOCOL, DATA_SCHEMA
    parser.add_argument('--version',action='version',version=json.dumps({'app_version':APP_VERSION,'engine_protocol':ENGINE_PROTOCOL,'data_schema':DATA_SCHEMA}))
    parser.add_argument('--data-dir', type=Path)
    args = parser.parse_args()
    home=Path(sys.executable).parent if getattr(sys,'frozen',False) else Path(__file__).resolve().parents[1]
    directory = args.data_dir or home / 'UserData' / 'workspace'
    from engine.workspace_backup import guard_workspace
    guard_workspace(directory)
    directory.mkdir(parents=True, exist_ok=True)
    lock = open(directory / 'engine.lock', 'a+b')
    if os.fstat(lock.fileno()).st_size == 0:
        lock.write(b'0')
        lock.flush()
    lock.seek(0)
    try:
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print('InkRealm data directory already in use.', file=sys.stderr)
        return 2
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(('127.0.0.1', 0))
    port = sock.getsockname()[1]
    token = secrets.token_urlsafe(32)
    server = uvicorn.Server(uvicorn.Config(create_secure_app(directory, token, port),
                                         log_level='critical', access_log=False))

    def watch_parent():
        sys.stdin.buffer.read()
        server.should_exit = True

    threading.Thread(target=watch_parent, daemon=True).start()
    print(json.dumps({'url': f'http://127.0.0.1:{port}', 'token': token}), flush=True)
    try:
        server.run(sockets=[sock])
    finally:
        sock.close()
        lock.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
