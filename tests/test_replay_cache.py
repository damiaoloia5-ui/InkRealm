import copy
from concurrent.futures import ThreadPoolExecutor
import random
import unittest
from unittest.mock import patch

from engine.library import LibraryError
from engine.memory_replay import replay_records
from engine.replay_cache import incremental_replay, clear_replay_cache
from engine import replay_cache
from tests import test_memory_release as fixtures


def identifier(n):return f'{n:032x}'


def fact(n,**changes):
    return {'id':identifier(n),'kind':'assertion','review_status':'confirmed','claim_mode':'objective',
            'story':{'axis':'main','start':1,'end':None},'subject_id':identifier(999),'predicate':'持有',
            'value':str(n),'object_id':None,'qualifiers':[],'polarity':'positive',**changes}


def event(n,**changes):
    return {'id':identifier(n),'kind':'event','story':{'axis':'main','start':2,'end':None},
            'after_events':[],'preconditions':[],'additions':[],'closures':[],**changes}


def records(*items):return {i['id']:i for i in items}


def normalized(value):
    value=copy.deepcopy(value)
    value['issues'].sort(key=lambda i:(i['record_id'],i['reason'],i['related_id'] or ''))
    return value


class ReplayCacheTests(unittest.TestCase):
    def setUp(self):clear_replay_cache();self.addCleanup(clear_replay_cache)

    def run_replay(self,items,namespace='fixture'):
        stats={};result=incremental_replay(items,replay_records,namespace=namespace,stats=stats)
        self.assertEqual(result,normalized(replay_records(dict(sorted(items.items())))))
        return result,stats

    def islands(self):
        return records(fact(1),event(11,preconditions=[identifier(1)]),fact(2),event(12,preconditions=[identifier(2)]))

    def test_reuses_only_unchanged_independent_components(self):
        data=self.islands();first,stats=self.run_replay(data)
        self.assertEqual(stats,{'reused_components':0,'replayed_components':2})
        warm,stats=self.run_replay(data);self.assertEqual(warm,first)
        self.assertEqual(stats,{'reused_components':2,'replayed_components':0})
        data[identifier(1)]['story']['end']=2
        changed,stats=self.run_replay(data)
        self.assertEqual(stats,{'reused_components':1,'replayed_components':1})
        self.assertNotIn(identifier(11),changed['applied_events']);self.assertIn(identifier(12),changed['applied_events'])

    def test_join_split_and_shared_producers_invalidate_components(self):
        data=self.islands();self.run_replay(data)
        data[identifier(12)]['after_events']=[identifier(11)]
        _,stats=self.run_replay(data);self.assertEqual(stats['replayed_components'],1)
        data[identifier(12)]['after_events']=[]
        _,stats=self.run_replay(data);self.assertEqual(stats['reused_components'],2)
        data[identifier(12)]['additions']=[identifier(1)]
        result,stats=self.run_replay(data);self.assertEqual(stats['replayed_components'],1)
        self.assertTrue(result['issues'])

    def test_global_watermarks_and_opposite_facts_are_not_cached_locally(self):
        a=fact(1,story={'axis':'main','start':1,'end':10});data=records(a,event(11,preconditions=[a['id']]))
        self.run_replay(data)
        data[identifier(2)]={**fact(2),'value':'1','polarity':'negative'}
        result,stats=self.run_replay(data);self.assertEqual(stats['reused_components'],1)
        self.assertIn('opposite_active_assertions',{i['reason'] for i in result['issues']})
        data[identifier(12)]=event(12,story={'axis':'main','start':20,'end':None})
        result,stats=self.run_replay(data);self.assertEqual(stats['reused_components'],1)
        self.assertNotIn(a['id'],result['active_facts']['main'])
        self.assertNotIn('opposite_active_assertions',{i['reason'] for i in result['issues']})

    def test_missing_acquisition_and_unknown_time_stay_blocking(self):
        data=records(fact(1,story={'axis':None,'start':None,'end':None}),
                     {'id':identifier(3),'kind':'knowledge','story':{'axis':'main','start':3,'end':None},'acquired_event':identifier(10)})
        result,stats=self.run_replay(data);self.assertEqual(stats['replayed_components'],0)
        self.assertEqual({i['reason'] for i in result['issues']},{'unknown_story_time','acquisition_event_not_applied'})

    def test_differential_random_graphs_and_same_time_conflict_index(self):
        for seed in range(60):
            rng=random.Random(seed);data={identifier(i):fact(i) for i in range(1,8)}
            for i in range(10,30):
                refs=[identifier(rng.randrange(1,8))]
                data[identifier(i)]=event(i,story={'axis':'main','start':rng.randrange(1,5),'end':None},
                    preconditions=refs if rng.randrange(2) else [],closures=refs if rng.randrange(3)==0 else [],
                    additions=refs if rng.randrange(5)==0 else [],after_events=[identifier(rng.randrange(10,32))] if rng.randrange(3)==0 else [])
            self.run_replay(data)
            events=[r for r in data.values() if r['kind']=='event'];expected=set()
            for n,a in enumerate(events):
                for b in events[n+1:]:
                    touch=(set(a['closures']+a['additions'])&set(b['preconditions']+b['closures']+b['additions']) or set(b['closures']+b['additions'])&set(a['preconditions']))
                    if a['story']==b['story'] and touch and a['id'] not in b['after_events'] and b['id'] not in a['after_events']:expected.add((b['id'],a['id']))
            actual={(i['record_id'],i['related_id']) for i in replay_records(data)['issues'] if i['reason']=='same_time_order_needs_review'}
            self.assertEqual(actual,expected)

    def test_namespace_restart_mutation_and_concurrent_readers(self):
        data=self.islands();expected,_=self.run_replay(data,'a')
        _,stats=self.run_replay(data,'b');self.assertEqual(stats['replayed_components'],2)
        with ThreadPoolExecutor(max_workers=4) as pool:
            results=list(pool.map(lambda _:incremental_replay(data,replay_records,namespace='a'),range(12)))
        self.assertTrue(all(r==expected for r in results));results[0]['applied_events'].clear()
        self.assertEqual(self.run_replay(data,'a')[0],expected)
        clear_replay_cache();self.assertEqual(self.run_replay(data,'a')[0],expected)

    def test_eviction_limits_do_not_change_result(self):
        data=self.islands()
        with patch.object(replay_cache,'MAX_ENTRIES',1),patch.object(replay_cache,'MAX_BYTES',180):
            self.run_replay(data);self.run_replay(data)
            self.assertLessEqual(len(replay_cache._cache),1);self.assertLessEqual(replay_cache._bytes,180)

    def test_twelve_thousand_events_and_large_same_time_read_only_group(self):
        data={identifier(n):event(n,after_events=[identifier(n-1)] if n else [],story={'axis':'main','start':n,'end':None}) for n in range(12000)}
        result,stats=self.run_replay(data);self.assertEqual(len(result['applied_events']),12000)
        self.assertEqual(stats['replayed_components'],1)
        data={identifier(n):event(n,preconditions=[identifier(30000)]) for n in range(12000)};data[identifier(30000)]=fact(30000)
        result,_=self.run_replay(data);self.assertEqual(len(result['applied_events']),12000);self.assertEqual(result['issues'],[])

    def test_oversized_or_excess_issues_never_return_partial_success(self):
        data={identifier(n):{'id':identifier(n),'kind':'entity'} for n in range(50001)}
        for method in (replay_records,lambda d:incremental_replay(d,replay_records,namespace='fixture')):
            with self.assertRaises(LibraryError):method(data)
            bad={identifier(n):fact(n,story={'axis':None,'start':None,'end':None}) for n in range(4097)}
            with self.assertRaises(LibraryError):method(bad)

    def test_warm_cache_cannot_clear_changed_prose_or_bypass_author_review(self):
        f=fixtures.ReleaseTests();f.setUp();self.addCleanup(f.doCleanups)
        self.assertFalse(f.replay.run(f.p,f.b,epoch=f.epoch())['publishable'])
        f.reviewed();cold=f.replay.run(f.p,f.b,epoch=f.epoch());warm=f.replay.run(f.p,f.b,epoch=f.epoch())
        self.assertEqual(cold['replay_hash'],warm['replay_hash']);self.assertTrue(warm['publishable'])
        v=f.lib.add_version(f.p,f.f.c,'甲已没有铜符。'.encode());state=f.lib.acceptance_state(f.p,f.f.c)
        f.lib.accept(f.p,f.f.c,v['id'],base_revision=state['base_revision'],expected_current_version=state['current_version'],candidate_hash=v['content_hash'],review={'reviewer':'author','decision':'approved','reviewed_hash':v['content_hash']},request_id=fixtures.uid(),author_confirmed=True)
        with patch('engine.memory_replay.replay_records',wraps=replay_records) as evaluate:
            result=f.replay.run(f.p,f.b,epoch=f.epoch());self.assertEqual(evaluate.call_count,0)
        self.assertFalse(result['publishable']);self.assertTrue(result['source_findings']);self.assertFalse(f.gate.state(f.p,f.b)['memory_ready'])
        with self.assertRaises(LibraryError):f.publish()
