"""Immutable candidate instruction snapshots. Reading a Skill never enables it."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator


class SkillError(ValueError):
    pass


def digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise SkillError('JSON 含重复字段。')
        result[key] = value
    return result


def read_asset(root, relative, limit):
    """Resolve each component; reject symlinks/junctions, even if they stay inside root."""
    target = root
    for part in Path(relative).parts:
        if part in ('..', '.', '') or ':' in part or '\\' in part:
            raise SkillError('Skill 资产路径无效。')
        target = target / part
        if target.is_symlink() or target.is_junction():
            raise SkillError('Skill 资产不允许符号链接或目录联接。')
    if not target.resolve().is_relative_to(root) or not target.is_file():
        raise SkillError('Skill 资产缺失或越界。')
    try:
        with target.open('rb') as source:
            raw = source.read(limit + 1)
        if len(raw) > limit:
            raise SkillError('Skill 资产超过大小上限。')
        text = raw.decode('utf-8').replace('\r\n', '\n').replace('\r', '\n')
        if '\x00' in text:
            raise SkillError('Skill 资产含无效字符。')
        return text
    except (OSError, UnicodeError):
        raise SkillError('Skill 资产不可读或不是 UTF-8。') from None


Name = Annotated[str, Field(pattern=r'^[a-z][a-z0-9_-]{0,63}$')]
Strings = Annotated[list[Name], Field(min_length=1, max_length=64)]


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class SkillSpec(Strict):
    id: Annotated[str, Field(pattern=r'^[a-z][a-z0-9-]{0,63}$')]
    version: Annotated[str, Field(pattern=r'^[0-9]+\.[0-9]+\.[0-9]+$')]
    path: Annotated[str, Field(pattern=r'^skills/[a-z][a-z0-9-]*/SKILL\.md$')]
    role: Literal['planner', 'reviewer', 'editor', 'evidence_reviewer', 'writer']
    stage: Literal['before_draft', 'after_draft', 'revision', 'after_detection', 'draft']
    required_inputs: Strings
    outputs: Strings
    allowed_tools: Annotated[list[str], Field(max_length=0)]
    max_calls_per_run: Annotated[int, Field(ge=1, le=2)]
    source_ids: Annotated[list[Annotated[str, Field(pattern=r'^S[0-9]+$')]], Field(min_length=1, max_length=64)]
    compatible_task_types: Strings
    writes_canon: Literal[False]

    @field_validator('writes_canon', mode='before')
    @classmethod
    def false_boolean_only(cls, value):
        if value is not False:
            raise ValueError('必须显式禁止改写正式稿。')
        return value

    @model_validator(mode='after')
    def coherent(self):
        for values in (self.required_inputs, self.outputs, self.source_ids, self.compatible_task_types):
            if len(set(values)) != len(values):
                raise ValueError('重复声明。')
        if self.path != f'skills/{self.id}/SKILL.md':
            raise ValueError('包路径与标识不匹配。')
        stages = {'planner':'before_draft', 'reviewer':'after_draft', 'editor':'revision', 'evidence_reviewer':'after_detection','writer':'draft'}
        if stages[self.role] != self.stage:
            raise ValueError('角色与阶段冲突。')
        return self


class CandidateCatalog(Strict):
    schema_version: Literal['0.1.0']
    release_status: Literal['candidate']
    runtime_status: Literal['not_implemented']
    evaluation_status: Literal['not_run']
    skills: Annotated[list[SkillSpec], Field(min_length=1, max_length=64)]


@dataclass(frozen=True)
class SkillSnapshot:
    specification: str
    instructions: str
    sha256: str
    specification_hash: str
    bundle_hash: str

    @property
    def spec(self):
        return json.loads(self.specification)

    def record(self):
        return {**self.spec, 'sha256': self.sha256, 'specification_hash': self.specification_hash,
                'bundle_hash': self.bundle_hash, 'instructions': self.instructions,
                'activation_state': 'candidate', 'evaluation_status': 'not_run', 'dispatch_allowed': False}


@dataclass(frozen=True)
class SkillContext:
    """Serialize the exact loaded instructions, inputs and hashes into a future Run."""
    encoded: str

    @property
    def record(self):
        return json.loads(self.encoded)

    @property
    def sha256(self):
        return digest(self.encoded)


class SkillRegistry:
    def __init__(self, root):
        self.root = Path(root).resolve()
        text = read_asset(self.root, 'skills/catalog.json', 256000)
        try:
            parsed = json.loads(text, object_pairs_hook=unique_keys)
            catalog = CandidateCatalog.model_validate(parsed)
            sources_text = read_asset(self.root, 'research/skill-sources.json', 1_000_000)
            sources = json.loads(sources_text, object_pairs_hook=unique_keys)['sources']
            source_ids = [item['id'] for item in sources]
            if len(set(source_ids)) != len(source_ids):
                raise SkillError('研究来源标识重复。')
        except (ValidationError, ValueError, KeyError, TypeError, RecursionError):
            raise SkillError('候选 Skill 注册表或来源契约无效；不会自动升级未知版本。') from None
        self.catalog_hash = digest(text)
        self.sources_hash = digest(sources_text)
        snapshots = []
        ids, paths = set(), set()
        for spec in catalog.skills:
            if spec.id in ids or spec.path in paths:
                raise SkillError('Skill 标识或路径冲突。')
            ids.add(spec.id)
            paths.add(spec.path)
            if not set(spec.source_ids).issubset(source_ids):
                raise SkillError('Skill 引用了未知研究来源。')
            instructions = read_asset(self.root, spec.path, 128000)
            front = re.match(r'\A---\n(.*?)\n---\n', instructions, re.DOTALL)
            if not front or re.findall(r'^name: (.+)$', front[1], re.MULTILINE) != [spec.id]:
                raise SkillError('Skill front matter 标识缺失或冲突。')
            if not re.search(r'^description: \S.+$', front[1], re.MULTILINE) or not instructions[front.end():].strip():
                raise SkillError('Skill 描述或正文缺失。')
            encoded = canonical(spec.model_dump())
            content_hash, specification_hash = digest(instructions), digest(encoded)
            snapshots.append(SkillSnapshot(encoded, instructions, content_hash, specification_hash,
                digest(canonical({'sha256':content_hash, 'specification_hash':specification_hash}))))
        self.skills = tuple(snapshots)

    def select(self, task_type):
        selected = tuple(skill for skill in self.skills if task_type in skill.spec['compatible_task_types'])
        if not selected:
            raise SkillError('没有适用于该任务的 Skill。')
        outputs = set()
        for skill in selected:
            for output in skill.spec['outputs']:
                key = (skill.spec['stage'], output)
                if key in outputs:
                    raise SkillError('同一阶段有多个 Skill 声明相同输出，需先消解冲突。')
                outputs.add(key)
        return selected

    def prepare(self, task_type, inputs, *, expected_pins=None):
        selected = self.select(task_type)
        if not isinstance(inputs, dict):
            raise SkillError('Skill 输入必须是结构化对象。')
        required = {key for skill in selected for key in skill.spec['required_inputs']}
        if not required.issubset(inputs) or any(inputs[key] is None for key in required):
            raise SkillError('Skill 必需输入缺失；不允许模型自行补齐。')
        pins = {skill.spec['id']: {'version':skill.spec['version'], 'sha256':skill.sha256,
                                 'bundle_hash':skill.bundle_hash} for skill in selected}
        if expected_pins is not None and pins != expected_pins:
            raise SkillError('Skill 版本、指令或权限契约已改变，旧快照不能继续使用。')
        try:
            encoded = canonical({'format_version':'0.1.0', 'task_type':task_type, 'catalog_hash':self.catalog_hash,
                'sources_hash':self.sources_hash, 'pins':pins, 'skills':[skill.record() for skill in selected],
                'inputs':inputs, 'dispatch_allowed':False})
        except (ValueError, TypeError, RecursionError):
            raise SkillError('Skill 输入无法规范化为有限 JSON。') from None
        if len(encoded.encode('utf-8')) > 2_000_000:
            raise SkillError('Skill 上下文超过上限，未截断必需输入。')
        return SkillContext(encoded)

    def verify_current(self, context):
        record = context.record
        fresh = SkillRegistry(self.root)
        if fresh.catalog_hash != record['catalog_hash'] or fresh.sources_hash != record['sources_hash']:
            raise SkillError('注册表或研究来源已变化，请重新准备运行上下文。')
        rebuilt = fresh.prepare(record['task_type'], record['inputs'], expected_pins=record['pins'])
        if rebuilt.sha256 != context.sha256:
            raise SkillError('Skill 上下文已变化或损坏。')
        return True

    def require_dispatch(self, context):
        self.verify_current(context)
        raise SkillError('候选 Skill 仅可读取与检查；需 IR-005c 的有效实验授权或正式发布记录。')

    def require_tool(self, context, tool):
        self.verify_current(context)
        raise SkillError('此候选 Skill 没有工具执行权限。')
