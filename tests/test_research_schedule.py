from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import unittest
from unittest.mock import patch

from engine.research_schedule import ResearchSchedule, latest_due
from engine.library import LibraryError, RevisionConflict
from integrations.novel_source import SourceError
from integrations.opennovel import OpenNovelAdapter
from tests import test_research_intake as fixtures


class ResearchScheduleTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.ResearchIntakeTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.now=datetime(2026,10,26,0,0,tzinfo=timezone.utc).timestamp()
        self.s=ResearchSchedule(self.f.lib,self.f.runtime,clock=lambda:self.now);self.p=self.f.p
        self.book={k:v for k,v in self.f.request().items() if k not in ('request_id','confirmed')}

    def save(self,**changes):
        status=self.s.status(self.p)
        return self.s.save(self.p,{'request_id':fixtures.uid(),'expected_revision':status['revision'],
            'confirmed':True,'plan':{**status['plan'],'enabled':True,'books':[self.book],**changes}})

    def run_state(self):return self.s.status(self.p)['runs'][0]

    def test_disabled_default_and_strict_confirmation_conflicts(self):
        self.assertFalse(self.s.status(self.p)['plan']['enabled']);self.assertIsNone(self.s.claim(self.p))
        with self.assertRaises(LibraryError):self.s.save(self.p,{'request_id':fixtures.uid(),'expected_revision':0,'plan':{}})
        req={'request_id':fixtures.uid(),'expected_revision':0,'confirmed':True,'plan':{'enabled':True,'books':[self.book]}}
        first=self.s.save(self.p,req);self.assertEqual(self.s.save(self.p,req),first)
        with self.assertRaises(RevisionConflict):self.s.save(self.f.other,req)
        with self.assertRaises(RevisionConflict):self.s.save(self.p,{**req,'request_id':fixtures.uid()})
        with self.assertRaises(ValueError):self.save(max_retries=4)

    def test_latest_due_before_boundary_and_cross_year_no_backlog(self):
        self.save();plan=self.s.status(self.p)['plan']
        before=datetime(2027,1,4,2,59,tzinfo=timezone.utc).timestamp()-8*3600
        due=latest_due(plan,before)
        self.assertEqual(due.isoformat(),'2026-12-28T03:00:00+08:00')
        self.assertEqual(latest_due(plan,before+60).isoformat(),'2027-01-04T03:00:00+08:00')
        self.now=before+60;self.s.tick(self.p);self.assertEqual(len(self.s.status(self.p)['runs']),1)

    def test_read_snapshot_and_cursor_commit_once_and_resume_after_restart(self):
        self.save();self.s.tick(self.p);run=self.run_state()
        self.assertEqual(run['state'],'collected');self.assertEqual(run['new_chapters'],2);self.assertGreater(run['input_bytes'],0)
        self.assertEqual(run['model_calls'],0);self.assertEqual(run['items'][0]['coverage'],'partial')
        restored=ResearchSchedule(self.f.lib,self.f.runtime,clock=lambda:self.now)
        self.assertFalse(restored.tick(self.p)['worked']);self.assertEqual(self.f.service.list(self.p)['total'],1)
        self.now+=7*86400;restored.tick(self.p);run=self.run_state()
        self.assertEqual(run['new_chapters'],0);self.assertTrue(run['items'][0]['reused']);self.assertEqual(self.f.service.list(self.p)['total'],1)

    def test_two_workers_have_single_lease_and_stale_owner_cannot_publish(self):
        self.save()
        with ThreadPoolExecutor(max_workers=2) as pool:claims=list(pool.map(lambda _:self.s.claim(self.p),range(2)))
        claimed=next(c for c in claims if c);self.assertEqual(sum(c is not None for c in claims),1)
        snapshot=OpenNovelAdapter(**self.book).export_snapshot()
        self.now+=61;self.assertIsNone(self.s.claim(self.p))
        self.now+=60;new=self.s.claim(self.p);self.assertIsNotNone(new)
        with self.assertRaises(RevisionConflict):self.s._finish(claimed,snapshot)
        self.assertEqual(self.f.service.list(self.p)['total'],0)
        self.s._finish(new,snapshot);self.assertEqual(self.run_state()['items'][0]['attempts'],2)

    def test_byte_budget_checked_before_body_fetch_and_configuration_cannot_reset_week(self):
        self.save(max_input_bytes=1)
        self.s.tick(self.p);run=self.run_state()
        self.assertEqual(run['state'],'paused_budget');self.assertEqual(run['input_bytes'],0)
        self.assertEqual(self.f.service.list(self.p)['total'],0)
        self.save(max_input_bytes=100000);self.assertFalse(self.s.tick(self.p)['worked'])
        self.assertEqual(self.run_state()['plan']['max_input_bytes'],1)

    def test_chapter_budget_keeps_read_cost_without_snapshot_and_clock_budget(self):
        self.save(max_new_chapters=1);self.s.tick(self.p)
        self.assertEqual(self.run_state()['state'],'paused_budget');self.assertGreater(self.run_state()['input_bytes'],0)
        self.assertEqual(self.f.service.list(self.p)['total'],0)
        self.now+=7*86400;self.save(max_new_chapters=100);self.s.claim(self.p);self.now+=901;self.s.claim(self.p)
        self.assertEqual(self.run_state()['state'],'paused_budget')

    def test_failure_isolated_retry_bounded_and_read_reservation_not_refunded(self):
        missing={**self.book,'local_book_id':'missing'};self.save(books=[missing,self.book])
        self.s.tick(self.p);self.s.tick(self.p)
        run=self.run_state();self.assertEqual(run['state'],'partial');self.assertEqual([i['state'] for i in run['items']],['failed','collected'])
        self.now+=7*86400;self.save(books=[self.book],max_retries=1)
        def fail(*_a,**kw):kw['reserve_read'](10);raise SourceError('network_error','受控临时失败',retryable=True)
        with patch('engine.research_schedule.OpenNovelAdapter',side_effect=fail):
            self.s.tick(self.p);self.assertFalse(self.s.tick(self.p)['worked']);self.now+=60;self.s.tick(self.p)
        run=self.run_state();self.assertEqual(run['items'][0]['attempts'],2);self.assertEqual(run['input_bytes'],20)
        self.assertEqual(run['state'],'partial');self.assertEqual(len(run['items'][0]['errors']),2)

    def test_disable_fences_inflight_and_foreground_has_priority(self):
        self.save();self.assertIsNone(self.s.claim(self.p,foreground_busy=True));claimed=self.s.claim(self.p)
        self.save(enabled=False)
        with self.assertRaises(RevisionConflict):self.s._finish(claimed,OpenNovelAdapter(**self.book).export_snapshot())
        self.assertEqual(self.f.service.list(self.p)['total'],0);self.assertEqual(self.s.projects(),[])

    def test_snapshot_and_checkpoint_roll_back_together(self):
        self.save();claimed=self.s.claim(self.p);snapshot=OpenNovelAdapter(**self.book).export_snapshot()
        with patch.object(self.s,'_write',side_effect=RuntimeError('受控落盘失败')):
            with self.assertRaises(RuntimeError):self.s._finish(claimed,snapshot)
        self.assertEqual(self.f.service.list(self.p)['total'],0);self.assertIsNotNone(self.run_state()['lease'])

    def test_new_chapter_hashes_and_book_budget(self):
        self.save(books=[self.book,{**self.book,'local_book_id':'unselected'}],max_books=1);self.s.tick(self.p)
        self.assertEqual(self.run_state()['unselected_books'],1)
        with self.f.f.database() as db:db.execute('UPDATE chapters SET paragraphs=? WHERE chapter_id=?',('["改稿"]','a'))
        self.now+=7*86400;self.s.tick(self.p)
        self.assertEqual(self.run_state()['new_chapters'],1);self.assertEqual(self.run_state()['items'][0]['reused_chapters'],1)

    def test_authenticated_routes_and_engine_lifecycle_collect_without_open_page(self):
        import time
        from fastapi.testclient import TestClient
        from engine.app import create_app
        self.save()
        app=create_app(self.f.root,'fixture-session',12345)
        headers={'Authorization':'Bearer fixture-session','Origin':'http://tauri.localhost'}
        base=f'/workspace/studio/projects/{self.p}/research-schedule'
        with TestClient(app,base_url='http://127.0.0.1:12345',headers=headers) as client:
            deadline=time.monotonic()+5
            while time.monotonic()<deadline:
                state=client.get(base).json()
                if state['runs'] and state['runs'][0]['state']=='collected':break
                time.sleep(0.02)
            self.assertEqual(state['runs'][0]['state'],'collected')
            self.assertEqual(client.get(base,headers={'Authorization':''}).status_code,401)
            self.assertFalse(client.post(base+'/check-due').json()['worked'])
            req={'request_id':fixtures.uid(),'expected_revision':1,'confirmed':True,'plan':{**state['plan'],'enabled':False}}
            self.assertEqual(client.put(base,json=req).status_code,200)
            self.assertEqual(client.put(base,json={**req,'expected_revision':99}).status_code,409)


if __name__=='__main__':unittest.main()
