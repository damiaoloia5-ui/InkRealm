"""Explicit local experiment administration; never performs inference."""
import argparse
import json
from pathlib import Path
import sqlite3
import sys

from engine.skill_registry import SkillError, SkillRegistry, unique_keys
from engine.skill_runtime import SkillRuntime


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description='墨境 Skill 实验配置；不会调用模型')
    parser.add_argument('--directory', type=Path, required=True)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    commands = parser.add_subparsers(dest='command',required=True)
    commands.add_parser('versions')
    commands.add_parser('register')
    execution = commands.add_parser('execution')
    execution.add_argument('id')
    authorize = commands.add_parser('authorize')
    authorize.add_argument('file',type=Path)
    authorize.add_argument('--confirm-author',action='store_true')
    for name in ('disable','reinstate','stop','acknowledge'):
        command = commands.add_parser(name)
        command.add_argument('id')
        if name in ('reinstate','acknowledge'):
            command.add_argument('--confirm-author',action='store_true')
    args = parser.parse_args()
    try:
        runtime = SkillRuntime(args.directory)
        if args.command == 'versions':
            result = runtime.versions()
        elif args.command == 'register':
            result = runtime.register(SkillRegistry(args.root))
        elif args.command == 'execution':
            result = runtime.execution_record(args.id)
        elif args.command == 'authorize':
            with args.file.open('rb') as source:
                raw = source.read(64001)
            if len(raw) > 64000:
                raise SkillError('配置文件超过上限。')
            data = json.loads(raw,object_pairs_hook=unique_keys)
            expected = {'project_id','task_types','models','skill_keys','max_calls','max_input_tokens'}
            if not isinstance(data,dict) or set(data) != expected:
                raise SkillError('实验配置字段无效。')
            result = {'experiment_profile_id':runtime.authorize(SkillRegistry(args.root),**data,confirmed=args.confirm_author)}
        elif args.command == 'disable':
            runtime.disable(args.id)
            result = {'state':'disabled'}
        elif args.command == 'reinstate':
            runtime.reinstate_candidate(SkillRegistry(args.root),args.id,confirmed=args.confirm_author)
            result = {'state':'candidate','previous_authorizations':'invalidated'}
        elif args.command == 'stop':
            runtime.stop_experiment(args.id)
            result = {'state':'stopped'}
        else:
            runtime.acknowledge_interrupted(args.id,confirmed=args.confirm_author)
            result = {'state':'acknowledged','automatic_replay':False}
        print(json.dumps(result,ensure_ascii=False,indent=2))
    except (SkillError, OSError, sqlite3.Error, ValueError, TypeError, RecursionError):
        print(json.dumps({'error':'Skill 配置无效、状态不允许或运行库不可用；未派发模型。'},ensure_ascii=False))
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
