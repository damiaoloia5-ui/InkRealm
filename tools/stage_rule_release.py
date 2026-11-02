"""Offline operator entry; keys and input files never come from a public request."""
import argparse
import json
from pathlib import Path
import sys
import time
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cloud.settings import Settings
from cloud.store import CloudStore
from cloud.improvement import stage_rules

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='暂存已签名并完成独立评测的写作建议包')
    parser.add_argument('envelope', type=Path)
    args = parser.parse_args()
    print(stage_rules(CloudStore(Settings.from_environment()), json.loads(args.envelope.read_text('utf-8')), time.time()))
