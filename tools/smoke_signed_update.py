"""Build a synthetic-key helper and exercise real Windows executable replacement.

Every target is newly created under .cache; the desktop and actual UserData are
never selected. Dummy UI programs are explicitly not a real desktop acceptance.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid
import zipfile
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from engine.portable_update import PortableUpdate,atomic
from engine.update_protocol import canonical,sha256_file
from tests.test_portable_update import UpdateFixture,envelope

ROOT=Path(__file__).resolve().parents[1]


def wait_for(predicate,seconds=45):
    end=time.monotonic()+seconds
    while time.monotonic()<end:
        if predicate():return
        time.sleep(.1)
    raise RuntimeError('Synthetic updater scenario timed out')


def main():
    if os.name!='nt':raise RuntimeError('Windows verification required')
    folder=ROOT/'.cache'/('signed-update-smoke-'+uuid.uuid4().hex);folder.mkdir(parents=True)
    fixture=UpdateFixture(folder/'portable')
    roots_file=folder/'test-public-roots.json';roots_file.write_bytes(canonical({'keys':fixture.roots,'threshold':1}))
    environment=os.environ.copy();temporary=folder/'temp';temporary.mkdir()
    environment['TEMP']=environment['TMP']=str(temporary)
    log=folder/'build.log'
    with log.open('wb') as stream:
        subprocess.run([sys.executable,str(ROOT/'tools/build_update_helper.py'),'--trust-roots',str(roots_file),'--distpath',str(folder/'helper')],
                       cwd=ROOT,env=environment,stdout=stream,stderr=subprocess.STDOUT,check=True)
    code_old='''#![windows_subsystem="windows"]
fn main(){let root=std::env::current_exe().unwrap().parent().unwrap().to_path_buf();std::fs::write(root.join(".updates/launched.txt"),"old").unwrap();}'''
    code_new='''#![windows_subsystem="windows"]
use std::io::{BufRead,BufReader};
use std::process::{Command,Stdio};
use std::os::windows::process::CommandExt;
fn main(){let root=std::env::current_exe().unwrap().parent().unwrap().to_path_buf();
if std::env::var("INKREALM_UPDATE_TRIAL").is_err(){
let mut child=Command::new(root.join("inkrealm-update.exe")).arg("--guard-start").arg("--parent").arg(std::process::id().to_string()).stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::null()).creation_flags(0x08000000).spawn().unwrap();
let mut line=String::new();BufReader::new(child.stdout.take().unwrap()).read_line(&mut line).unwrap();if line.trim()!="ready"{return;}}
std::fs::write(root.join(".updates/launched.txt"),"new").unwrap();}'''
    for name,source in [('old',code_old),('new',code_new)]:
        source_path=folder/(name+'.rs');source_path.write_text(source,'utf-8')
        subprocess.run(['rustc','--edition','2021',str(source_path),'-o',str(folder/(name+'.exe'))],check=True,env=environment)
    fixture.old['inkrealm.exe']=(folder/'old.exe').read_bytes()
    fixture.new['inkrealm.exe']=(folder/'new.exe').read_bytes()
    for name,raw in fixture.old.items():(fixture.root/name).write_bytes(raw)
    shutil.copyfile(folder/'helper/inkrealm-update.exe',fixture.root/'inkrealm-update.exe')
    with zipfile.ZipFile(fixture.archive,'w') as bundle:
        for name,raw in fixture.new.items():bundle.writestr(name,raw)
    fixture.value.update(size=fixture.archive.stat().st_size,sha256=sha256_file(fixture.archive),
        files={name:{'size':len(raw),'sha256':hashlib.sha256(raw).hexdigest()} for name,raw in fixture.new.items()})
    fixture.manifest=envelope(fixture.value,fixture.key,'release');fixture.prepare()
    ticket='synthetic-'+uuid.uuid4().hex
    atomic(fixture.updater.area/'restart-ticket.json',canonical({'digest':hashlib.sha256(ticket.encode()).hexdigest(),
        'expires':int(time.time())+90,'release_id':'test-release'}))
    coordinator=folder/'coordinator.py'
    coordinator.write_text('''import os,subprocess,sys
p=subprocess.Popen([sys.argv[1],"--install","--parent",str(os.getpid())],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,creationflags=0x08000000)
p.stdin.write((sys.argv[2]+"\\n").encode());p.stdin.close()
line=p.stdout.readline().decode().strip()
if line!="ready":raise RuntimeError("helper did not become ready")
''','utf-8')
    subprocess.run([sys.executable,str(coordinator),str(fixture.root/'inkrealm-update.exe'),ticket],env=environment,timeout=30,check=True)
    marker=fixture.root/'.updates/launched.txt'
    wait_for(lambda:marker.exists() and marker.read_text()=='new')
    assert fixture.updater.state()['state']=='pending_health'
    assert (fixture.root/'UserData/private.enc').read_bytes()==fixture.private
    print('PASS real parent exit, signed executable pair replacement, new program launch, pending health',flush=True)
    # Launch the new executable without the trial token. It remains file-locked
    # until it has handed recovery to the independent helper and exited.
    subprocess.run([str(fixture.root/'inkrealm.exe')],env=environment,timeout=30,check=True)
    wait_for(lambda:marker.read_text()=='old')
    assert fixture.updater.state()['state']=='rolled_back'
    assert (fixture.root/'UserData/private.enc').read_bytes()==fixture.private
    print('PASS recovery waits for its own locked executable to exit, restores both files, launches old program',flush=True)
    completed=[]
    for index,point in enumerate(['before_replace:inkrealm.exe','after_replace:inkrealm.exe',
                                  'before_replace:inkrealm-engine.exe','after_replace:inkrealm-engine.exe','pending_health']):
        case=UpdateFixture(folder/('crash-'+str(index)));case.prepare()
        public=folder/('roots-'+str(index)+'.json');public.write_bytes(canonical(case.roots))
        script='''import json,os,sys
from pathlib import Path
from engine.portable_update import PortableUpdate
u=PortableUpdate(Path(sys.argv[1]),json.loads(Path(sys.argv[2]).read_bytes()))
u.install(hook=lambda name:os._exit(73) if name==sys.argv[3] else None)
'''
        result=subprocess.run([sys.executable,'-c',script,str(case.root),str(public),point],cwd=ROOT,env=environment,timeout=30)
        assert result.returncode==73
        assert case.updater.recover()=='rolled_back'
        assert (case.root/'UserData/private.enc').read_bytes()==case.private
        completed.append(point)
    report={'synthetic_only':True,'real_desktop_health_verified':False,'packaged_helper_test_key_only':True,
            'native_process_scenarios':2,'abrupt_exit_points':completed,'user_data_unchanged':True}
    (folder/'report.json').write_text(json.dumps(report,indent=2),'utf-8')
    print(json.dumps({'report':str(folder/'report.json'),'passed':7}),flush=True)


if __name__=='__main__':main()
