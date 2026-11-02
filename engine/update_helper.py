"""Independent portable recovery executable. Accepts no download URL or target path."""
import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from engine.portable_update import PortableUpdate, file_lock, safe
from engine.update_protocol import UpdateError
from engine import update_trust


def wait_parent(pid,seconds=45):
    if os.name!='nt':raise UpdateError('此更新助手仅用于 Windows。')
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.OpenProcess.argtypes=[ctypes.c_ulong,ctypes.c_bool,ctypes.c_ulong];kernel.OpenProcess.restype=ctypes.c_void_p
    kernel.WaitForSingleObject.argtypes=[ctypes.c_void_p,ctypes.c_ulong];kernel.WaitForSingleObject.restype=ctypes.c_ulong
    kernel.CloseHandle.argtypes=[ctypes.c_void_p]
    handle=kernel.OpenProcess(0x00100000,False,pid)
    if not handle:
        if ctypes.get_last_error()==87:return
        raise UpdateError('无法确认软件已退出。')
    try:
        if kernel.WaitForSingleObject(handle,int(seconds*1000))!=0:raise UpdateError('软件尚未退出，未开始替换。')
    finally:kernel.CloseHandle(handle)


def engine_idle(root):
    directory=safe(root/'UserData')
    if not directory.exists():return True
    for path in directory.rglob('engine.lock'):
        try:
            with file_lock(safe(path)):pass
        except (UpdateError,OSError):return False
    return True


def launch(root,release_id=None):
    environment=os.environ.copy()
    if release_id:environment['INKREALM_UPDATE_TRIAL']=release_id
    else:environment.pop('INKREALM_UPDATE_TRIAL',None)
    subprocess.Popen([str(root/'inkrealm.exe')],cwd=root,env=environment,
                     stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--version',action='version',version=str(update_trust.UPDATER_VERSION))
    parser.add_argument('--install',action='store_true')
    parser.add_argument('--guard-start',action='store_true')
    parser.add_argument('--parent',type=int)
    args=parser.parse_args()
    if not getattr(sys,'frozen',False):raise UpdateError('请使用软件文件夹内打包好的更新助手。')
    root=safe(Path(sys.executable).parent)
    updater=PortableUpdate(root,update_trust.ROOT_KEYS,update_trust.ROOT_THRESHOLD)
    state=updater.state()
    if not state:
        if args.guard_start:print('ready',flush=True)
        return 0
    if args.guard_start:
        if state['state'] in ('committed','rolled_back'):
            updater.recover();print('ready',flush=True);return 0
        if state['state']=='pending_health' and os.environ.get('INKREALM_UPDATE_TRIAL')==state['manifest']['signed']['release_id']:
            print('ready',flush=True);return 0
        if not engine_idle(root):
            print('ready',flush=True);return 0  # A second launch must not recover over a running writer.
        if state['state']=='prepared':
            from engine.update_protocol import sha256_file,PROGRAMS
            if all(sha256_file(safe(root/name))==state['old'][name] for name in PROGRAMS):
                print('ready',flush=True);return 0
        if not args.parent:raise UpdateError('缺少启动恢复进程信息。')
        print('recovering',flush=True)
        wait_parent(args.parent)
        if not engine_idle(root):raise UpdateError('写作服务仍在运行，未恢复程序。')
        updater.recover();launch(root);return 0
    if args.install:
        if not args.parent or state['state']!='prepared':raise UpdateError('没有可安装的更新。')
        ticket=sys.stdin.readline(100).strip()
        path=safe(updater.area/'restart-ticket.json')
        record=json.loads(path.read_bytes())
        if (not ticket or record['expires']<time.time() or record['expires']>time.time()+100
                or record['digest']!=hashlib.sha256(ticket.encode()).hexdigest()
                or record['release_id']!=state['manifest']['signed']['release_id']):
            raise UpdateError('更新许可已失效，请回到软件重试。')
        path.unlink()
        print('ready',flush=True)
        wait_parent(args.parent)
        for _ in range(100):
            if engine_idle(root):break
            time.sleep(.1)
        if not engine_idle(root):raise UpdateError('写作服务仍在保存，未开始替换。')
        try:release_id=updater.install()
        except (UpdateError,OSError):
            updater.recover();launch(root);raise
        launch(root,release_id)
        # The new window acknowledges only after unlock and successful local reads.
        # Do not kill a running writer or claim success while its vault is locked.
        return 0
    if not engine_idle(root):raise UpdateError('请先关闭墨境，再运行恢复助手。')
    result=updater.recover()
    if result=='rolled_back':launch(root)
    return 0


if __name__=='__main__':
    try:raise SystemExit(main())
    except (UpdateError,OSError,ValueError,KeyError):
        if os.name=='nt':ctypes.windll.user32.MessageBoxW(None,'更新或恢复未能完成。原作品未被覆盖。请保留整个软件文件夹，重新打开墨境；若仍不能打开，请使用官方完整包和原 UserData 恢复。','墨境更新助手',0x10)
        raise SystemExit(1)
