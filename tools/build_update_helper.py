"""Build the independent updater; its offline root keys are compiled into the binary."""
from pathlib import Path
import argparse
import os
import subprocess
import sys

root=Path(__file__).resolve().parents[1]
from build_trust import resource
parser=argparse.ArgumentParser()
parser.add_argument('--trust-roots',type=Path)
parser.add_argument('--distpath',type=Path,default=root/'src-tauri'/'binaries')
args=parser.parse_args()
temp=root/'.cache'/'tmp';temp.mkdir(parents=True,exist_ok=True)
os.environ['TEMP']=os.environ['TMP']=str(temp)
subprocess.run([sys.executable,'-m','PyInstaller','--noconfirm','--onefile','--name','inkrealm-update',
                '--paths',str(root),'--distpath',str(args.distpath),
                '--workpath',str(root/'build'/'updater'),'--specpath',str(root/'build'),
                *resource(args.trust_roots,root/'build'/'updater-trust'),
                str(root/'engine'/'update_helper.py')],cwd=root,check=True)
