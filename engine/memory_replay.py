"""Conservative structured-event replay. No prose generation or semantic inference."""
from collections import defaultdict
import heapq
import json

from engine.library import LibraryError
from engine.memory_readiness import MemoryReadiness
from engine.rebuild_review import RebuildReview
from engine.retirement_schema import retired_ids
from engine.skill_registry import canonical, digest
from engine.replay_cache import incremental_replay


def replay_records(records):
    issues=[]; closed=set(); applied=set(); rejected=set()
    facts={key:r for key,r in records.items() if r['kind']=='assertion' and
           r['review_status']=='confirmed' and r['claim_mode'] in ('objective','author_setting')}
    events={key:r for key,r in records.items() if r['kind']=='event'}
    if len(records)>50000: raise LibraryError('重放记忆超过五万条；未截断。')
    def issue(key,reason,related=None):
        issues.append({'record_id':key,'reason':reason,'related_id':related,
                       'evidence':records[key].get('evidence')})
        if len(issues)>4096:raise LibraryError('结构化重放问题超过 4096 项，请分批处置；未返回截断结论。')
    producers=defaultdict(set)
    for key,event in events.items():
        for target in event['additions']: producers[target].add(key)
    for key,record in records.items():
        if record['kind'] in ('event','knowledge') or key in facts:
            if record['story']['start'] is None: issue(key,'unknown_story_time')
    def active(key,axis,at):
        fact=facts.get(key)
        return bool(fact and fact['story']['axis']==axis and fact['story']['start'] is not None and
                    fact['story']['start']<=at and (fact['story']['end'] is None or at<fact['story']['end']) and
                    key not in closed and (not producers[key] or producers[key].issubset(applied)))
    dependents=defaultdict(list); degree={key:0 for key in events}; heap=[]
    for key,event in events.items():
        for prior in event['after_events']:
            if prior not in events:
                issue(key,'missing_prior_event',prior); rejected.add(key)
            else:
                degree[key]+=1; dependents[prior].append(key)
                a,b=event['story'],events[prior]['story']
                if a['axis']!=b['axis'] or a['start'] is None or b['start'] is None or a['start']<b['start']:
                    issue(key,'incomparable_or_reversed_event_order',prior); rejected.add(key)
    def order(key):
        time=events[key]['story']
        return (time['axis'] or '',time['start'] if time['start'] is not None else -1,key)
    groups=defaultdict(list)
    for key,event in events.items(): groups[(event['story']['axis'],event['story']['start'])].append(key)
    for group in groups.values():
        touches=defaultdict(set);effects=defaultdict(set)
        for index,key in enumerate(group):
            event=events[key]
            for target in event['preconditions']+event['closures']+event['additions']:touches[target].add(index)
            for target in event['closures']+event['additions']:effects[target].add(index)
        for offset,left in enumerate(group):
            a=events[left]
            candidates=set()
            for target in a['closures']+a['additions']:candidates.update(touches[target])
            for target in a['preconditions']:candidates.update(effects[target])
            for index in sorted(i for i in candidates if i>offset):
                right=group[index]
                b=events[right]
                if left not in b['after_events'] and right not in a['after_events']:
                    issue(right,'same_time_order_needs_review',left); rejected.update((left,right))
    for key,count in degree.items():
        if count==0: heapq.heappush(heap,order(key))
    traversed=set()
    while heap:
        _,_,key=heapq.heappop(heap); event=events[key]; traversed.add(key)
        axis,at=event['story']['axis'],event['story']['start']
        if at is None: rejected.add(key)
        for prior in event['after_events']:
            if prior not in applied: issue(key,'prior_event_not_applied',prior); rejected.add(key)
        if at is not None:
            for premise in event['preconditions']:
                if not active(premise,axis,at): issue(key,'precondition_not_active',premise); rejected.add(key)
            for added in event['additions']:
                fact=facts.get(added)
                if not fact or fact['story']['axis']!=axis or fact['story']['start']!=at:
                    issue(key,'addition_not_confirmed_at_event',added); rejected.add(key)
        if key not in rejected:
            closed.update(event['closures']); applied.add(key)
        for target in dependents[key]:
            degree[target]-=1
            if degree[target]==0: heapq.heappush(heap,order(target))
    for key in sorted(set(events)-traversed): issue(key,'event_dependency_cycle')
    for key,record in records.items():
        if record['kind']=='knowledge' and record['acquired_event'] not in applied:
            issue(key,'acquisition_event_not_applied',record['acquired_event'])
    watermarks={}
    for record in records.values():
        story=record.get('story')
        if story and story['start'] is not None:
            watermarks[story['axis']]=max(watermarks.get(story['axis'],0),story['start'])
    projection={axis:sorted(key for key in facts if active(key,axis,at)) for axis,at in sorted(watermarks.items())}
    for axis,identifiers in projection.items():
        polarities={}
        for key in identifiers:
            fact=facts[key]; signature=canonical([fact['subject_id'],fact['predicate'],fact['value'],fact['object_id'],fact['qualifiers']])
            if signature in polarities and polarities[signature][0]!=fact['polarity']:
                issue(key,'opposite_active_assertions',polarities[signature][1])
            polarities[signature]=(fact['polarity'],key)
    return {'applied_events':sorted(applied),'closed_records':sorted(closed),'active_facts':projection,
            'story_watermarks':watermarks,'issues':issues,'semantic_consistency_verified':False,
            'scope':'author_structured_audit_only'}


class MemoryReplay:
    def __init__(self,library): self.library=library

    def run(self,project_id,branch_id,*,epoch):
        report=RebuildReview(self.library).report(project_id,branch_id,epoch=epoch)
        with self.library.connection() as db:
            db.execute('BEGIN')
            state=MemoryReadiness(self.library)._state(db,project_id,branch_id)
            if state!=report['snapshot']: raise LibraryError('重放目标变化，请重试。')
            rows=db.execute('SELECT id,payload FROM memory_records WHERE project_id=? AND branch_id=? ORDER BY id LIMIT 50001',
                            (project_id,branch_id)).fetchall()
            if len(rows)>50000: raise LibraryError('重放记忆超过上限；未截断。')
            retired=retired_ids(db,project_id,branch_id)
            records={row['id']:json.loads(row['payload']) for row in rows if row['id'] not in retired}
            result=incremental_replay(records,replay_records,namespace=(str(self.library.directory),project_id,branch_id))
        MemoryReadiness(self.library).recheck(state)
        body={'snapshot':state,'review_manifest_hash':report['review_manifest_hash'],
              'coverage_complete':report['coverage_complete'],'source_findings':report['source_findings'],
              'author_issues':report['author_issues'],**result,'generation_ready':False}
        body['publishable']=bool(body['coverage_complete'] and not body['source_findings'] and not body['author_issues'] and not body['issues'])
        return {**body,'replay_hash':digest(canonical(body))}
