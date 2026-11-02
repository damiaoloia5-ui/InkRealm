"""Versioned author rules. Advice is scoped; no global literary word blacklist."""
import json
from typing import Annotated, Literal

from pydantic import Field, model_validator

from engine.library import LibraryError, RevisionConflict
from engine.memory_contract import Contract, Id, Text
from engine.skill_registry import canonical, digest

Stage = Literal['planning', 'title', 'synopsis', 'draft', 'review', 'revision']


class AuthorRule(Contract):
    key: Annotated[str, Field(pattern=r'^[a-z][a-z0-9_-]{0,63}$')]
    instruction: Annotated[str, Field(min_length=1, max_length=1000)]
    mode: Literal['prefer', 'require', 'avoid'] = 'prefer'
    stages: Annotated[list[Stage], Field(min_length=1, max_length=6)]
    genres: Annotated[list[Text], Field(max_length=16)] = Field(default_factory=list)
    opening_only: bool = False
    exception: Annotated[str, Field(max_length=1000)] = ''
    source: Annotated[str, Field(min_length=1, max_length=500)] = '作者自定义'

    @model_validator(mode='after')
    def distinct(self):
        if len(self.stages) != len(set(self.stages)) or len(self.genres) != len(set(self.genres)):
            raise ValueError('作用范围不能重复。')
        if not self.instruction.strip() or not self.source.strip():
            raise ValueError('规则和来源不能是空白。')
        return self


class RuleProfile(Contract):
    genre: Annotated[str, Field(min_length=1, max_length=100)]
    narrative_person: Literal['first', 'third'] = 'third'
    urban_opening: bool = False
    rules: Annotated[list[AuthorRule], Field(max_length=32)] = Field(default_factory=list)

    @model_validator(mode='after')
    def distinct(self):
        if len({r.key for r in self.rules}) != len(self.rules):
            raise ValueError('同一版本的规则标识不能重复。')
        if not self.genre.strip():
            raise ValueError('题材不能是空白。')
        if self.urban_opening and self.genre != '都市高武':
            raise ValueError('五百字开篇建议只适用于都市高武；其他题材请使用作品自定义规则。')
        return self


class SaveRules(Contract):
    request_id: Id
    expected_revision: Annotated[int, Field(ge=0)]
    profile: RuleProfile


class ResolveRules(Contract):
    version_id: Id | None = None
    stage: Stage
    chapter_position: Annotated[int, Field(ge=1)] | None = None
    author_constraints: Annotated[list[Annotated[str, Field(min_length=1, max_length=1000)]], Field(max_length=16)] = Field(default_factory=list)


COMMON = [
    ('purpose', '描写、动作和对话可服务事件、人物、关系、情绪、氛围或线索；不强迫每句推进新事件。', '安静场景、沉默和试探可以保留。', 'I02/I03；用户题材范围纠正'),
    ('repetition', '避免无意义重复；诊断须引用原文并解释重复的信息。', '有意回环、口吻和情绪递进允许保留。', 'I06'),
    ('causality', '守住前后信息与人物动机；缺资料标未知，不为填表补造事实。', '误信、谎言、倒叙须按人物和时间区分。', '用户要求；V1 事实契约'),
    ('expression', '避免没有作用的解释堆叠；正常关联词、修辞和长句不设全局禁令。', '因为、所以、但是等词按语境判断。', 'I08；用户题材范围纠正'),
]


def opening_window(text):
    """Unicode code points, whitespace excluded, punctuation included; no title."""
    visible = 0
    for index, char in enumerate(text):
        visible += not char.isspace()
        if visible == 500:
            return {'algorithm': 'visible_codepoints_v1', 'start': 0, 'end': index + 1, 'count': visible}
    return {'algorithm': 'visible_codepoints_v1', 'start': 0, 'end': len(text), 'count': visible}


class WritingRules:
    def __init__(self, library, runtime):
        self.library, self.runtime = library, runtime

    def _project(self, project):
        with self.library.connection() as db:
            self.library.project(db, project)

    def _versions(self, db, project):
        return db.execute("SELECT entity,detail FROM lifecycle_events WHERE kind='writing_rules_saved' "
                          "AND json_extract(detail,'$.project_id')=? ORDER BY sequence DESC", (project,)).fetchall()

    def _read(self, db, project, key):
        row = db.execute("SELECT detail FROM lifecycle_events WHERE kind='writing_rules_saved' AND entity=?", (key,)).fetchone()
        if not row:
            raise LibraryError('找不到规则版本。')
        value = json.loads(row['detail'])
        if value['project_id'] != project:
            raise LibraryError('规则版本不属于当前作品。')
        if digest(canonical(value['profile'])) != value['content_hash']:
            raise LibraryError('规则版本校验失败。')
        return value

    def state(self, project):
        self._project(project)
        with self.runtime._transaction() as db:
            rows = self._versions(db, project)
            current = self._read(db, project, rows[0]['entity']) if rows else None
            return {'revision': current['revision'] if current else 0, 'current': current,
                    'history': [{'id': r['entity'], 'revision': json.loads(r['detail'])['revision']} for r in rows],
                    'common': [{'key': k, 'instruction': i, 'exception': e, 'source': s} for k, i, e, s in COMMON]}

    def read(self, project, key):
        self._project(project)
        with self.runtime._transaction() as db:
            return self._read(db, project, key)

    def save(self, project, request):
        self._project(project)
        req = SaveRules.model_validate(request)
        payload = req.model_dump()
        with self.runtime._transaction() as db:
            old = db.execute("SELECT 1 FROM lifecycle_events WHERE kind='writing_rules_saved' AND entity=?", (req.request_id,)).fetchone()
            if old:
                value = self._read(db, project, req.request_id)
                if value['request'] != payload:
                    raise RevisionConflict('规则保存标识已用于其他内容。')
                return value
            rows = self._versions(db, project)
            previous = self._read(db, project, rows[0]['entity']) if rows else None
            revision = previous['revision'] if previous else 0
            if revision != req.expected_revision:
                raise RevisionConflict('规则已在别处更新，当前输入保留，请比较后重新保存。')
            value = {'id': req.request_id, 'project_id': project, 'revision': revision + 1,
                     'parent_id': previous['id'] if previous else None, 'profile': payload['profile'],
                     'content_hash': digest(canonical(payload['profile'])), 'request': payload}
            self.runtime._event(db, 'writing_rules_saved', req.request_id, value)
            return value

    def resolve(self, project, request):
        req = ResolveRules.model_validate(request)
        self._project(project)
        with self.runtime._transaction() as db:
            rows = self._versions(db, project) if req.version_id is None else []
            key = req.version_id or (rows[0]['entity'] if rows else None)
            value = self._read(db, project, key) if key else None
        if value is None:
            return None  # Preserve V1 behavior until an author saves a profile.
        profile = value['profile']
        included, excluded, conflicts = [], [], []
        prose = req.stage in ('planning', 'draft', 'review', 'revision')
        if prose:
            included = [{'key': k, 'instruction': i, 'exception': e, 'source': s, 'level': 'general', 'mode': 'prefer'} for k, i, e, s in COMMON]
        if req.stage == 'title':
            included.append({'key': 'title_promise', 'instruction': '书名写明有故事依据的矛盾和情绪，不出现具体数量，不虚构剧情。',
                             'exception': '非数量惯用词不机械误杀，边界表达明确解释。', 'source': '用户直接要求', 'level': 'author', 'mode': 'require'})
        if req.stage == 'synopsis':
            included.append({'key': 'synopsis_structure', 'instruction': '选择适合故事的简介写法；不强制八句、排比、穿越或金手指。',
                             'exception': '非第一人称作品默认第三人称。', 'source': 'I01；用户纠正', 'level': 'general', 'mode': 'prefer'})
        if profile['urban_opening'] and prose:
            rule = {'key': 'urban_opening', 'instruction': '在开篇约五百个可见非空白字符内呈现阶段目标、处境和诉求；超出只提示，不自动删改。',
                    'exception': '只检查首章开篇，心理可由行为表现。', 'source': 'I02/I03/I07；用户题材范围纠正', 'level': 'genre', 'mode': 'prefer'}
            if req.chapter_position == 1:
                included.append(rule)
            else:
                excluded.append({**rule, 'reason': '当前不是已明确的首章开篇'})
        from engine.rule_updates import advice_for
        trial_version, trial_rules = advice_for(self.library.directory, req.stage, profile['genre'], req.chapter_position)
        included.extend(trial_rules)
        for rule in profile['rules']:
            reason = ('任务类型不适用' if req.stage not in rule['stages'] else
                      '题材不适用' if rule['genres'] and profile['genre'] not in rule['genres'] else
                      '仅限首章开篇' if rule['opening_only'] and req.chapter_position != 1 else None)
            if reason:
                excluded.append({**rule, 'reason': reason})
                continue
            included.append({**rule, 'level': 'project'})
        for i, rule in enumerate(included):
            for other in included[:i]:
                if rule['instruction'] == other['instruction'] and {rule['mode'], other['mode']} == {'require', 'avoid'}:
                    conflicts.append({'keys': [other['key'], rule['key']], 'reason': '相同要求同时被设为必须和禁止，请作者消解。'})
        return {**({'trial_version': trial_version} if trial_version else {}),
                'version_id': value['id'], 'revision': value['revision'], 'content_hash': value['content_hash'],
                'genre': profile['genre'], 'narrative_person': profile['narrative_person'], 'stage': req.stage,
                'chapter_position': req.chapter_position, 'included': included, 'excluded': excluded, 'conflicts': conflicts,
                'author_constraints': req.author_constraints,
                'precedence': ['当前作者指令与保护事实', '作品自定义', '适用题材建议', '通用原则'],
                'semantic_conflicts': 'requires_author_review', 'opening_counter': 'visible_codepoints_v1'}


def rule_constraints(snapshot):
    if snapshot is None:
        return []
    if snapshot['conflicts']:
        raise LibraryError('写作规则存在明确冲突，请先查看并修改。')
    return ['规则优先级：当前作者指令与保护事实优先，题材建议不能覆盖它们；有语义冲突时说明，不静默改写。',
            *[f"[{r['level']}/{r['mode']}] {r['instruction']} 例外：{r['exception']}" for r in snapshot['included']],
            *snapshot['author_constraints']]
