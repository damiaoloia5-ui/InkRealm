"""Copy an already signed release into the configured service as an unpublished draft."""
import argparse
from pathlib import Path
import sys
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from cloud.settings import Settings
from cloud.store import CloudStore
from cloud.releases import stage_release

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('archive',type=Path)
    parser.add_argument('manifest',type=Path)
    args=parser.parse_args()
    print(stage_release(CloudStore(Settings.from_environment()),args.archive,args.manifest,time.time()))
