"""Offline signing utility. Reads an operator-provided key, never generates defaults."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from engine.update_protocol import canonical, Manifest, TrustPolicy


def main():
    parser=argparse.ArgumentParser(description='离线签署墨境更新清单或发布公钥策略')
    parser.add_argument('kind',choices=['manifest','trust','rules'])
    parser.add_argument('input',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--key-file',type=Path,required=True)
    parser.add_argument('--key-id',required=True)
    args=parser.parse_args()
    if args.output.exists():raise ValueError('签名输出必须是新文件。')
    value=json.loads(args.input.read_text('utf-8'))
    from engine.rule_protocol import RuleBundle
    {'manifest':Manifest,'trust':TrustPolicy,'rules':RuleBundle}[args.kind].model_validate(value)
    key=Ed25519PrivateKey.from_private_bytes(args.key_file.read_bytes())
    envelope={'signed':value,'signatures':{args.key_id:key.sign(canonical(value)).hex()}}
    with args.output.open('x',encoding='utf-8') as stream:json.dump(envelope,stream,ensure_ascii=False,indent=2)
    print('已创建签名文件；私钥未写入输出。')


if __name__=='__main__':main()
