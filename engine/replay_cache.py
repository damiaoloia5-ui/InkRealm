"""Reuse pure structured-event components; never reuse source/author readiness checks."""
from collections import OrderedDict, defaultdict
import json
from threading import RLock

from engine.library import LibraryError
from engine.skill_registry import canonical, digest

_cache=OrderedDict()
_lock=RLock()
_bytes=0
MAX_BYTES=8*1024*1024
MAX_ENTRIES=4096
MAX_ISSUES=4096


def clear_replay_cache():
    global _bytes
    with _lock:_cache.clear();_bytes=0


def _component(records, evaluate, namespace, stats):
    global _bytes
    key=None
    if len(records)<=512:
        encoded=canonical(records)
        if len(encoded.encode('utf-8'))<=512000:key=(namespace,digest(encoded))
    if key is not None:
        with _lock:
            saved=_cache.get(key)
            if saved is not None:
                _cache.move_to_end(key);stats['reused_components']+=1
                return json.loads(saved)
    result=evaluate(records);stats['replayed_components']+=1
    result={k:result[k] for k in ('applied_events','closed_records','issues')}
    # These depend on the global timeline or are emitted once by the global pass.
    result['issues']=[i for i in result['issues'] if i['reason'] not in ('unknown_story_time','opposite_active_assertions','acquisition_event_not_applied')]
    saved=canonical(result).encode('utf-8')
    if key is not None and len(saved)<=512000:
        with _lock:
            if key in _cache:_bytes-=len(_cache.pop(key))
            _cache[key]=saved;_bytes+=len(saved)
            while len(_cache)>MAX_ENTRIES or _bytes>MAX_BYTES:
                _,old=_cache.popitem(last=False);_bytes-=len(old)
    # No caller can mutate a result retained by the cache.
    return json.loads(saved)


def incremental_replay(records, evaluate, *, namespace, stats=None):
    if len(records)>50000:raise LibraryError('重放记忆超过上限；未截断。')
    stats={} if stats is None else stats
    stats.update(reused_components=0,replayed_components=0)
    facts={key:r for key,r in records.items() if r['kind']=='assertion' and
           r['review_status']=='confirmed' and r['claim_mode'] in ('objective','author_setting')}
    events={key:r for key,r in records.items() if r['kind']=='event'}
    parent={key:key for key in events};size={key:1 for key in events}
    def root(key):
        while parent[key]!=key:
            parent[key]=parent[parent[key]];key=parent[key]
        return key
    def join(a,b):
        a,b=root(a),root(b)
        if a==b:return
        if size[a]<size[b]:a,b=b,a
        parent[b]=a;size[a]+=size[b]
    owners={};producers=defaultdict(set)
    for key,event in events.items():
        for prior in event['after_events']:
            if prior in events:join(key,prior)
        for target in event['preconditions']+event['additions']+event['closures']:
            if target in owners:join(key,owners[target])
            else:owners[target]=key
            if target in events:join(key,target)
        for target in event['additions']:producers[target].add(key)
    groups=defaultdict(set)
    for key,event in events.items():
        group=groups[root(key)];group.add(key)
        group.update(k for k in event['preconditions']+event['additions']+event['closures'] if k in records)
    issues=[];applied=set();closed=set()
    def issue(key,reason,related=None):
        issues.append({'record_id':key,'reason':reason,'related_id':related,'evidence':records[key].get('evidence')})
        if len(issues)>MAX_ISSUES:raise LibraryError('结构化重放问题超过 4096 项，请分批处置；未返回截断结论。')
    for key,record in records.items():
        if (record['kind'] in ('event','knowledge') or key in facts) and record['story']['start'] is None:
            issue(key,'unknown_story_time')
    for identifiers in groups.values():
        result=_component({key:records[key] for key in sorted(identifiers)},evaluate,namespace,stats)
        applied.update(result['applied_events']);closed.update(result['closed_records']);issues.extend(result['issues'])
        if len(issues)>MAX_ISSUES:raise LibraryError('结构化重放问题超过 4096 项，请分批处置；未返回截断结论。')
    for key,record in records.items():
        if record['kind']=='knowledge' and record['acquired_event'] not in applied:issue(key,'acquisition_event_not_applied',record['acquired_event'])
    watermarks={}
    for record in records.values():
        story=record.get('story')
        if story and story['start'] is not None:watermarks[story['axis']]=max(watermarks.get(story['axis'],0),story['start'])
    def active(key,axis,at):
        fact=facts[key]
        return (fact['story']['axis']==axis and fact['story']['start'] is not None and fact['story']['start']<=at and
                (fact['story']['end'] is None or at<fact['story']['end']) and key not in closed and
                (not producers[key] or producers[key].issubset(applied)))
    projection={axis:sorted(key for key in facts if active(key,axis,at)) for axis,at in sorted(watermarks.items())}
    for identifiers in projection.values():
        polarities={}
        for key in identifiers:
            fact=facts[key];signature=canonical([fact['subject_id'],fact['predicate'],fact['value'],fact['object_id'],fact['qualifiers']])
            if signature in polarities and polarities[signature][0]!=fact['polarity']:issue(key,'opposite_active_assertions',polarities[signature][1])
            polarities[signature]=(fact['polarity'],key)
    # Stable across cache hits, component order, and process restarts.
    issues.sort(key=lambda item:(item['record_id'],item['reason'],item['related_id'] or ''))
    return {'applied_events':sorted(applied),'closed_records':sorted(closed),'active_facts':projection,
            'story_watermarks':watermarks,'issues':issues,'semantic_consistency_verified':False,'scope':'author_structured_audit_only'}
