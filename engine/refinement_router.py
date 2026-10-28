"""Explicit genre routing and cheap change signals, never semantic equivalence proof."""
import re

from engine.skill_registry import SkillError

TEXT_TYPES = ('novel','essay','commentary','exposition')


def refinement_task_type(text_type, operation):
    if text_type not in TEXT_TYPES or operation not in ('review','revision','meaning_review'):
        raise SkillError('请选择支持的体裁和精修步骤。')
    if operation=='meaning_review':
        return 'meaning_review'
    if text_type=='novel':
        return {'review':'review','revision':'local_revision'}[operation]
    return {'review':'article_review','revision':'article_local_revision'}[operation]


def meaning_signals(before, after):
    """Bounded linear scans; no all-book diff or edit-distance search."""
    if not isinstance(before,str) or not isinstance(after,str) or max(len(before),len(after)) > 500000:
        raise SkillError('原意变化信号仅支持各 50 万字符内的已选文本。')
    patterns = {
        'number_or_unit':r'[-+]?\d+(?:\.\d+)?(?:[%％]|(?:亿|万|千)?(?:毫克|公斤|千米|公里|厘米|元|人|次|天|年|岁|米|克|吨|秒|小时))?',
        'negation':r'并非|没有|不必|未必|不能|不得|未曾|不|没|无|未',
        'condition_or_strength':r'如果|只有|除非|仅在|即使|只要|可能|大概|通常|必然|一定|必须|所有|部分|最多|至少|至多|超过|不少于',
        'attribution_cue':r'据|表示|认为|说|称|指出|声称',
        'quotation_mark':r'[“”「」『』《》]',
    }
    signals = []
    for category, pattern in patterns.items():
        left = [(match.group(),match.start(),match.end()) for match in re.finditer(pattern,before)]
        right = [(match.group(),match.start(),match.end()) for match in re.finditer(pattern,after)]
        if [item[0] for item in left] != [item[0] for item in right]:
            if len(left)+len(right)>10000:
                raise SkillError('变化信号过多，请缩小比较范围；未静默截断。')
            signals.append({'category':category,'before':left,'after':right,'interpretation':'needs_review'})
    return {'signals':signals,'semantic_equivalence':'not_verified','scope':'lexical_cues_only',
            'changed_text':before!=after,'review_required':before!=after}
