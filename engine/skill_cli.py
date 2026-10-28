"""Read-only Skill inspection, with no model, tool, or manuscript writes."""
import argparse
import json
from pathlib import Path
import sys

from engine.skill_registry import SkillRegistry, SkillError, unique_keys


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description='墨境候选 Skill 静态检查；不会启用或派发')
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--task')
    parser.add_argument('--inputs', type=Path)
    args = parser.parse_args()
    try:
        registry = SkillRegistry(args.root)
        if args.inputs and not args.task:
            raise SkillError('提供输入文件时必须指定 task。')
        if args.inputs:
            with args.inputs.open('rb') as source:
                raw = source.read(2_000_001)
            if len(raw) > 2_000_000:
                raise SkillError('输入文件超过当前上限。')
            context = registry.prepare(args.task, json.loads(raw, object_pairs_hook=unique_keys))
            result = {'context_hash':context.sha256, 'context':context.record}
        else:
            selected = registry.select(args.task) if args.task else registry.skills
            result = {'catalog_hash':registry.catalog_hash, 'sources_hash':registry.sources_hash,
                'dispatch_allowed':False, 'skills':[skill.record() for skill in selected]}
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (SkillError, OSError, ValueError, RecursionError):
        print(json.dumps({'error':'Skill 注册表/输入不合法或不可读；未执行任何模型或工具。'}, ensure_ascii=False))
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
