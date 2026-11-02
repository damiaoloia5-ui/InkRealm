"""Create a fresh full-program update archive, excluding every user-owned file."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import time
import zipfile
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from engine.update_protocol import PROGRAMS, Manifest, sha256_file
from engine.version import APP_VERSION


def build(source,target,release_id,sequence,channel,notes,expires_days=7):
    source=Path(source).resolve();target=Path(target).resolve()
    if target.exists() or source==target:raise ValueError('输出必须是新目录。')
    target.mkdir(parents=True)
    files={name:{'size':(source/name).stat().st_size,'sha256':sha256_file(source/name)} for name in PROGRAMS}
    archive=target/'update.zip'
    with zipfile.ZipFile(archive,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as bundle:
        for name in PROGRAMS:bundle.write(source/name,name)
    now=int(time.time())
    value={'protocol':'inkrealm-update-1','sequence':sequence,'release_id':release_id,'version':APP_VERSION,'channel':channel,
           'platform':'windows-x86_64','package_kind':'portable','size':archive.stat().st_size,'sha256':sha256_file(archive),
           'files':files,'published_at':now,'expires_at':now+expires_days*86400,'min_updater':1,'engine_protocol':1,
           'data_schema_min':1,'data_schema_max':1,'notes':notes}
    Manifest.model_validate(value)
    (target/'manifest-unsigned.json').write_text(json.dumps(value,ensure_ascii=False,indent=2),'utf-8')
    return target


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('source',type=Path);parser.add_argument('target',type=Path)
    parser.add_argument('--release-id',required=True);parser.add_argument('--sequence',type=int,required=True)
    parser.add_argument('--channel',choices=['stable','preview'],default='preview');parser.add_argument('--notes-file',type=Path,required=True)
    args=parser.parse_args();print(build(args.source,args.target,args.release_id,args.sequence,args.channel,args.notes_file.read_text('utf-8')))
