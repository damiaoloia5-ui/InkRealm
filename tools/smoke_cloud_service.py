"""Start a real loopback cloud service against disposable encrypted synthetic data."""
import json
import os
from pathlib import Path
import socket
import sys
import threading
import time
import uuid

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import httpx
import uvicorn
from cloud.app import create_app
from cloud.settings import Settings
from cryptography.hazmat.primitives.twofactor.totp import TOTP
from cryptography.hazmat.primitives.hashes import SHA1


def main():
    folder=ROOT/'.cache'/('cloud-smoke-'+uuid.uuid4().hex)
    sock=socket.socket()
    sock.bind(('127.0.0.1',0))
    port=sock.getsockname()[1]
    origin='http://127.0.0.1:'+str(port)
    now=1793577600
    app=create_app(Settings(folder,os.urandom(32),'test',origin),clock=lambda:now)
    password='synthetic-http-only-'+uuid.uuid4().hex
    app.state.identity.bootstrap_admin('admin@example.invalid',password,['administrator'])
    server=uvicorn.Server(uvicorn.Config(app,host='127.0.0.1',port=port,access_log=False,log_level='critical'))
    thread=threading.Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True)
    thread.start()
    try:
        for _ in range(200):
            if server.started:break
            if not thread.is_alive():raise RuntimeError('fixture server stopped')
            time.sleep(.05)
        assert server.started
        with httpx.Client(base_url=origin,timeout=10) as client:
            assert client.get('/health').status_code==200
            assert client.get('/admin/').status_code==200
            assert client.get('/admin/app.js').status_code==200
            response=client.post('/v1/accounts/login',json={'email':'admin@example.invalid','password':password})
            assert response.status_code==200
            headers={'Authorization':'Bearer '+response.json()['token']}
            assert client.get('/v1/admin/audit',headers=headers).status_code==403
            with app.state.store.transaction() as db:
                secret=db.execute('SELECT totp_secret FROM accounts').fetchone()[0]
            code=TOTP(secret,6,SHA1(),30).generate(now).decode()
            assert client.post('/v1/me/mfa',headers=headers,json={'code':code}).status_code==200
            assert client.get('/v1/admin/audit',headers=headers).status_code==200
            assert client.post('/v1/admin/backups',headers=headers).status_code==201
        print(json.dumps({'status':'passed','checks':8,'boundary':'Real loopback HTTP, encrypted synthetic data; no email, public deployment or real users.'}))
    finally:
        server.should_exit=True
        thread.join(timeout=10)
        sock.close()
        if thread.is_alive():raise RuntimeError('fixture server did not stop')


if __name__=='__main__':main()
