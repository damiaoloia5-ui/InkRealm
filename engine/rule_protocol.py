"""Signed declarative writing advice. Remote content is never executable instructions."""
from typing import Literal
from pydantic import Field, StrictInt, StrictStr, model_validator
from engine.update_protocol import StrictModel, UpdateError, verify_envelope

ADVICE = {
    'title_conflict_review': {'name': '检查书名的矛盾与情绪', 'stages': ['title'], 'genres': [],
        'instruction': '核对书名是否写出有正文依据的矛盾与情绪；禁止具体数量，避免为了刺激读者捏造设定。'},
    'synopsis_promise_review': {'name': '检查简介的故事承诺', 'stages': ['synopsis'], 'genres': [],
        'instruction': '简介交代当前目标、阻碍与独特看点；不强制穿越、金手指、固定句数或排比，承诺必须与故事一致。'},
    'prose_goal_review': {'name': '检查场景目标与推进', 'stages': ['planning','draft','review','revision'], 'genres': [],
        'instruction': '检查场景中的人物诉求、变化和因果；描写可服务情绪、关系、氛围或线索，不机械删除安静场景。'},
    'urban_opening_focus': {'name': '都市高武开篇提醒', 'stages': ['draft','review','revision'], 'genres': ['都市高武'],
        'instruction': '仅在都市高武首章，尽早呈现当前阶段目标与处境；约五百字是检查提示，不能强行套用到其他题材。'},
    'repetition_review': {'name': '检查无意义重复', 'stages': ['planning','draft','review','revision'], 'genres': [],
        'instruction': '相邻场景重复解释同一信息时，引用具体文本并提出推进方案；保留有意回环、人物口吻与情绪递进。'},
    'plan_fact_guard': {'name': '区分方案与已发生剧情', 'stages': ['planning','draft','review','revision'], 'genres': [],
        'instruction': '候选和已采纳方案都不是已经发生的事实；人物认知、伤势与持有物只能依据已接受正文与作者明确确认。'},
}


class RuleBundle(StrictModel):
    protocol: Literal['inkrealm-writing-rules-1']
    id: StrictStr = Field(pattern=r'^[a-zA-Z0-9_-]{1,64}$')
    sequence: StrictInt = Field(ge=1)
    version: StrictStr = Field(pattern=r'^\d+\.\d+\.\d+$', max_length=50)
    engine_protocol: Literal[1]
    published_at: StrictInt = Field(ge=1)
    expires_at: StrictInt = Field(ge=1)
    improvement_id: StrictStr = Field(pattern=r'^[0-9a-f]{32}$')
    evaluation_id: StrictStr = Field(pattern=r'^[0-9a-f]{32}$')
    rule_ids: list[StrictStr] = Field(min_length=1, max_length=6)
    notes: StrictStr = Field(min_length=1, max_length=1000)

    @model_validator(mode='after')
    def valid(self):
        if (len(set(self.rule_ids)) != len(self.rule_ids) or not set(self.rule_ids).issubset(ADVICE)
                or self.expires_at <= self.published_at or self.expires_at - self.published_at > 30 * 86400):
            raise ValueError('写作建议编号或有效期无效。')
        return self


def verify_rules(envelope, policy, now, minimum_sequence=0):
    keys = {k:v for k,v in policy.keys.items() if k not in policy.revoked}
    try: value = RuleBundle.model_validate(verify_envelope(envelope, keys))
    except ValueError as exc: raise UpdateError('写作建议包无法验证。') from exc
    if value.published_at > now or value.expires_at <= now or value.expires_at > policy.expires_at or value.sequence < minimum_sequence:
        raise UpdateError('写作建议包已过期或发生回放。')
    return value
