from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import copy
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid

from engine.library import Library, LibraryError, RevisionConflict, IntegrityError, SchemaError, SCHEMA_VERSION, DDL, ACCEPTANCE_DDL, DRAFT_DDL
from engine.preference_schema import PREFERENCE_DDL
from engine.document_schema import DOCUMENT_DDL
from engine.story_memory import MemoryStore
from engine.library_backup import create_backup, verify_backup, restore_backup


def uid():
    return uuid.uuid4().hex


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.lib = Library(self.root / '故事资料')
        self.p = self.lib.create_project('测试小说')
        self.branch = self.lib.list_projects()[0]['branch_id']
        self.store = MemoryStore(self.lib)
        self.chapter = self.lib.create_chapter(self.p, '开篇')
        self.text = '\ufeff他以为父亲死了。\r\n师父给他一枚铜符。'
        self.version = self.lib.add_version(self.p, self.chapter, self.text.encode())
        self.accept(self.version)
        self.hero = dict(id=uid(), kind='entity', entity_type='character', name='甲')
        self.father = dict(id=uid(), kind='entity', entity_type='character', name='父亲')
        self.item = dict(id=uid(), kind='entity', entity_type='object', name='铜符')
        self.apply([self.hero, self.father, self.item])

    def accept(self, version):
        state = self.lib.acceptance_state(self.p, version['chapter_id'])
        return self.lib.accept(self.p, version['chapter_id'], version['id'], base_revision=state['base_revision'],
                               expected_current_version=state['current_version'], candidate_hash=version['content_hash'],
                               review={'reviewer': 'author', 'decision': 'approved', 'reviewed_hash': version['content_hash']},
                               request_id=uid(), author_confirmed=True)

    def story(self, start=1, end=None, axis='main'):
        return dict(axis=axis, start=start, end=end, label='作者指定相对顺序')

    def sourced(self, **changes):
        result = dict(id=uid(), story=self.story(), narrative={'chapter': 1, 'scene': 1},
                      evidence={'chapter_id': self.chapter, 'version_id': self.version['id'],
                                'text_hash': self.version['content_hash'], 'start': 1, 'end': 9,
                                'exact_quote': self.text[1:9]})
        result.update(changes)
        return result

    def assertion(self, **changes):
        value = self.sourced(kind='assertion', subject_id=self.father['id'], predicate='生死', value='死亡',
                             object_id=None, qualifiers=[], polarity='positive', claim_mode='belief', review_status='confirmed')
        value.update(changes)
        return value

    def event(self, **changes):
        value = self.sourced(kind='event', description='人物获取信息', affected_entities=[self.hero['id']],
                             preconditions=[], additions=[], closures=[], after_events=[])
        value.update(changes)
        return value

    def knowledge(self, assertion, event, **changes):
        value = self.sourced(kind='knowledge', character_id=self.hero['id'], assertion_id=assertion['id'],
                             mode='believed', acquired_event=event['id'], transmission_source=None)
        value.update(changes)
        return value

    def request(self, records):
        state = self.store.state(self.p, self.branch)
        return dict(schema_version='0.1.0', request_id=uid(), base_revision=state['base_revision'],
                    expected_memory_revision=state['memory_revision'], records=records)

    def apply(self, records):
        return self.store.apply_delta(self.p, self.branch, self.request(records), author_confirmed=True)

    def query_args(self, **changes):
        state = self.store.state(self.p, self.branch)
        value = dict(memory_revision=state['memory_revision'], base_revision=state['base_revision'],
                     story_axis='main', story_at=20, narrative={'chapter': 1, 'scene': 1},
                     policy='author_audit', character_id=None, entity_ids=[self.hero['id'], self.father['id'], self.item['id']])
        value.update(changes)
        if value['policy'] == 'character':
            value['entity_ids'] = []
        return value

    def query(self, **changes):
        return self.store.query(self.p, self.branch, self.query_args(**changes))

    def test_belief_report_inference_and_plan_never_become_objective(self):
        belief = self.assertion()
        records = [belief, self.assertion(claim_mode='reported'),
                   self.assertion(claim_mode='inference', review_status='proposed'),
                   self.assertion(claim_mode='plan', review_status='proposed')]
        self.apply(records)
        result = self.query()
        self.assertEqual(result['facts'], [])
        self.assertEqual(len(result['claims']), 4)
        for mode in ('inference', 'plan'):
            with self.assertRaises(LibraryError):
                self.apply([self.assertion(claim_mode=mode)])
        self.assertFalse(result['generation_ready'])

    def test_character_belief_does_not_receive_author_truth_or_source_payload(self):
        belief, truth, event = self.assertion(), self.assertion(claim_mode='objective', value='活着'), self.event()
        knowledge = self.knowledge(belief, event)
        self.apply([belief, truth, event, knowledge])
        result = self.query(policy='character', character_id=self.hero['id'])
        self.assertEqual(result['facts'], [])
        self.assertEqual(result['claims'], [])
        self.assertEqual(result['knowledge'][0]['mode'], 'believed')
        self.assertEqual(result['knowledge'][0]['statement']['value'], '死亡')
        encoded = json.dumps(result, ensure_ascii=False)
        self.assertNotIn('活着', encoded)
        self.assertNotIn('exact_quote', encoded)
        self.assertNotIn('claim_mode', encoded)
        with self.assertRaises(LibraryError):
            self.apply([self.knowledge(belief, event, mode='known')])

    def test_late_reveal_and_flashback_use_acquisition_time_and_narrative(self):
        chapter = self.lib.create_chapter(self.p, '后文揭晓')
        version = self.lib.add_version(self.p, chapter, '父亲一直活着，他此时才得知。'.encode())
        self.accept(version)
        source = dict(evidence={'chapter_id': chapter, 'version_id': version['id'], 'text_hash': version['content_hash'],
                                'start': 0, 'end': 7, 'exact_quote': '父亲一直活着，'}, narrative={'chapter': 2, 'scene': 1})
        truth = self.assertion(claim_mode='objective', value='活着', **source)
        event = self.event(story=self.story(50), **source)
        knowledge = self.knowledge(truth, event, mode='known', story=self.story(50), **source)
        self.apply([truth, event, knowledge])
        self.assertEqual(self.query(story_at=1)['facts'][0]['value'], '活着')
        self.assertEqual(self.query(policy='character', character_id=self.hero['id'], story_at=51)['knowledge'], [])
        self.assertEqual(self.query(policy='character', character_id=self.hero['id'], story_at=49,
                                    narrative={'chapter': 2, 'scene': 1})['knowledge'], [])
        seen = self.query(policy='character', character_id=self.hero['id'], story_at=50, narrative={'chapter': 2, 'scene': 1})
        self.assertEqual(len(seen['knowledge']), 1)

    def test_unknown_time_and_other_axes_are_unresolved_not_fabricated(self):
        self.apply([self.assertion(claim_mode='objective', story=self.story(None, axis=None)),
                    self.assertion(claim_mode='objective', story=self.story(1, axis='dream'))])
        result = self.query()
        self.assertEqual(result['facts'], [])
        self.assertEqual(len(result['unresolved']), 2)
        self.assertEqual(result['absence_means'], 'unknown_not_false')

    def test_closure_preserves_history_and_does_not_rewrite_past(self):
        active = self.assertion(claim_mode='objective', subject_id=self.item['id'], predicate='可用', value='是', story=self.story(17))
        self.apply([active])
        before = self.store.state(self.p, self.branch)['memory_revision']
        spent = self.assertion(claim_mode='objective', subject_id=self.item['id'], predicate='可用', value='否', story=self.story(86))
        event = self.event(story=self.story(86), additions=[spent['id']], closures=[active['id']])
        self.apply([event, spent])
        self.assertEqual([r['value'] for r in self.query(story_at=85)['facts']], ['是'])
        self.assertEqual([r['value'] for r in self.query(story_at=86)['facts']], ['否'])
        self.assertEqual([r['value'] for r in self.query(story_at=420, memory_revision=before)['facts']], ['是'])
        self.assertEqual(self.store.record(self.p, self.branch, active['id'])['payload'], active)

    def test_opposite_claims_preserved_without_last_write_wins(self):
        first = self.assertion(claim_mode='objective')
        second = self.assertion(claim_mode='objective', polarity='negative')
        self.apply([first])
        self.apply([second])
        self.assertCountEqual([r['id'] for r in self.query()['facts']], [first['id'], second['id']])

    def test_unknown_closure_prevents_unqualified_current_state(self):
        assertion = self.assertion(claim_mode='objective')
        self.apply([assertion])
        self.apply([self.event(story=self.story(None, axis=None), closures=[assertion['id']])])
        result = self.query()
        self.assertEqual(result['facts'], [])
        self.assertEqual(result['unresolved'][0]['reason'], 'closure_unresolved')

    def test_belief_persists_after_objective_closure_until_knowledge_changes(self):
        fact, event = self.assertion(claim_mode='objective'), self.event()
        known = self.knowledge(fact, event, mode='known')
        self.apply([fact, event, known])
        self.apply([self.event(story=self.story(10), closures=[fact['id']])])
        self.assertEqual(self.query()['facts'], [])
        self.assertEqual(len(self.query(policy='character', character_id=self.hero['id'])['knowledge']), 1)
        self.apply([self.event(story=self.story(15), closures=[known['id']])])
        self.assertEqual(self.query(policy='character', character_id=self.hero['id'])['knowledge'], [])

    def test_scoped_aliases_ambiguity_speaker_and_history(self):
        other = dict(id=uid(), kind='entity', entity_type='character', name='另一个甲')
        one = self.sourced(kind='alias', entity_id=self.hero['id'], name='甲', speaker_id=None)
        two = self.sourced(kind='alias', entity_id=other['id'], name='甲', speaker_id=None, story=self.story(10))
        teacher = self.sourced(kind='alias', entity_id=self.father['id'], name='师父', speaker_id=self.hero['id'])
        self.apply([other, one, two, teacher])
        entities = [self.hero['id'], self.father['id'], self.item['id'], other['id']]
        resolve = lambda name, **kw: self.store.resolve_alias(self.p, self.branch, self.query_args(entity_ids=entities), name=name, **kw)
        self.assertEqual(resolve('甲')['status'], 'ambiguous')
        self.assertEqual(resolve('师父')['status'], 'unknown')
        self.assertEqual(resolve('师父', speaker_id=self.hero['id'])['matches'][0]['entity_id'], self.father['id'])
        earlier = self.store.resolve_alias(self.p, self.branch, self.query_args(story_at=5), name='甲')
        self.assertEqual(earlier['status'], 'resolved')
        with self.assertRaises(LibraryError):
            self.store.resolve_alias(self.p, self.branch, self.query_args(policy='character', character_id=self.hero['id']), name='甲')

    def test_author_confirmation_and_contract_guards(self):
        request = self.request([self.assertion()])
        with self.assertRaises(LibraryError):
            self.store.apply_delta(self.p, self.branch, request)
        for mutation in (dict(author_confirmed=True), dict(base_revision=True), dict(expected_memory_revision=-1)):
            with self.assertRaises(LibraryError):
                self.store.apply_delta(self.p, self.branch, {**request, **mutation}, author_confirmed=True)
        self.assertEqual(self.store.state(self.p, self.branch)['memory_revision'], 1)

    def test_bad_anchors_narrative_position_and_nonaccepted_source_rejected(self):
        record = self.assertion()
        for change in (dict(start=0), dict(text_hash='f' * 64), dict(end=999), dict(exact_quote='不匹配')):
            with self.assertRaises(LibraryError):
                self.apply([{**record, 'evidence': {**record['evidence'], **change}}])
        with self.assertRaises(LibraryError):
            self.apply([{**record, 'narrative': {'chapter': 99, 'scene': 1}}])
        candidate = self.lib.add_version(self.p, self.chapter, self.text.encode())
        proposed = self.assertion(claim_mode='inference', review_status='proposed',
                                  evidence={**record['evidence'], 'version_id': candidate['id']})
        self.apply([proposed])
        with self.assertRaises(LibraryError):
            self.apply([{**proposed, 'id': uid(), 'claim_mode': 'objective', 'review_status': 'confirmed'}])

    def test_cross_project_branch_references_and_types_rejected(self):
        other = self.lib.create_project('另一部书')
        branch = next(p['branch_id'] for p in self.lib.list_projects() if p['id'] == other)
        with self.assertRaises(LibraryError):
            self.store.state(self.p, branch)
        with self.assertRaises(LibraryError):
            self.store.record(other, branch, self.hero['id'])
        with self.assertRaises(LibraryError):
            self.apply([self.assertion(subject_id=uid())])
        fact, event = self.assertion(), self.event()
        with self.assertRaises(LibraryError):
            self.apply([fact, event, self.knowledge(fact, event, character_id=self.item['id'])])

    def test_reference_cycles_repeated_edges_and_impossible_event_time_rejected(self):
        one = self.event(story=self.story(10))
        self.apply([one])
        for record in (self.event(after_events=[one['id']], story=self.story(5)),
                       self.event(after_events=[one['id'], one['id']])):
            with self.assertRaises(LibraryError):
                self.apply([record])
        two, three = self.event(), self.event()
        two['after_events'], three['after_events'] = [three['id']], [two['id']]
        with self.assertRaises(LibraryError):
            self.apply([two, three])
        fact = self.assertion(story=self.story(20))
        self.apply([fact])
        with self.assertRaises(LibraryError):
            self.apply([self.event(story=self.story(10), closures=[fact['id']])])

    def test_knowledge_cannot_precede_acquisition_or_fake_unknown_time(self):
        fact = self.assertion()
        for event in (self.event(story=self.story(10)), self.event(story=self.story(None, axis=None)),
                      self.event(narrative={'chapter': 1, 'scene': 2})):
            with self.assertRaises(LibraryError):
                self.apply([fact, event, self.knowledge(fact, event)])

    def test_known_state_cannot_predate_fact_but_prediction_can_be_believed(self):
        event = self.event()
        future = self.assertion(claim_mode='objective', story=self.story(50), predicate='能力', value='学会飞行')
        with self.assertRaises(LibraryError):
            self.apply([future, event, self.knowledge(future, event, mode='known')])
        self.apply([future, event, self.knowledge(future, event, mode='believed')])
        self.assertEqual(self.query(story_at=5)['facts'], [])
        seen = self.query(story_at=5, policy='character', character_id=self.hero['id'])
        self.assertEqual(seen['knowledge'][0]['mode'], 'believed')

    def test_invalid_late_delta_rolls_back_all_new_records(self):
        entity = dict(id=uid(), kind='entity', entity_type='character', name='未提交人物')
        bad = self.assertion(subject_id=entity['id'], object_id=uid())
        with self.assertRaises(LibraryError):
            self.apply([entity, bad])
        with self.assertRaises(LibraryError):
            self.store.record(self.p, self.branch, entity['id'])
        self.assertEqual(self.store.state(self.p, self.branch)['memory_revision'], 1)

    def test_changed_closure_source_is_unknown_only_from_its_effective_time(self):
        fact = self.assertion(claim_mode='objective')
        self.apply([fact])
        chapter = self.lib.create_chapter(self.p, '状态结束')
        version = self.lib.add_version(self.p, chapter, '铜符耗尽。'.encode())
        self.accept(version)
        event = self.event(story=self.story(50), closures=[fact['id']], narrative={'chapter': 2, 'scene': 1},
                           evidence={'chapter_id': chapter, 'version_id': version['id'], 'text_hash': version['content_hash'],
                                     'start': 0, 'end': 5, 'exact_quote': '铜符耗尽。'})
        self.apply([event])
        self.accept(self.lib.add_version(self.p, chapter, '没有耗尽。'.encode()))
        self.assertEqual(self.query(story_at=20)['facts'][0]['id'], fact['id'])
        later = self.query(story_at=60)
        self.assertEqual(later['facts'], [])
        self.assertEqual(later['unresolved'][0]['reason'], 'closure_unresolved')

    def test_idempotent_receipt_and_stale_memory_or_canon_revision(self):
        request = self.request([self.assertion()])
        receipt = self.store.apply_delta(self.p, self.branch, request, author_confirmed=True)
        self.apply([self.event()])
        self.assertEqual(self.store.apply_delta(self.p, self.branch, request, author_confirmed=True), receipt)
        changed = copy.deepcopy(request)
        changed['records'][0]['value'] = '不同内容'
        with self.assertRaises(RevisionConflict):
            self.store.apply_delta(self.p, self.branch, changed, author_confirmed=True)
        stale = {**self.request([self.assertion()]), 'expected_memory_revision': 0}
        with self.assertRaises(RevisionConflict):
            self.store.apply_delta(self.p, self.branch, stale, author_confirmed=True)
        stale = {**self.request([self.assertion()]), 'base_revision': 0}
        with self.assertRaises(RevisionConflict):
            self.store.apply_delta(self.p, self.branch, stale, author_confirmed=True)

    def test_concurrent_same_memory_revision_only_one_commit(self):
        requests = [self.request([self.assertion()]), self.request([self.assertion()])]
        barrier = threading.Barrier(2)
        def worker(request):
            barrier.wait()
            try:
                return self.store.apply_delta(self.p, self.branch, request, author_confirmed=True)['revision']
            except RevisionConflict:
                return 'conflict'
        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(list(pool.map(worker, requests)), [2, 'conflict'])

    def test_failed_head_update_rolls_back_batch_records_and_edges(self):
        with self.lib.connection() as db:
            db.execute("CREATE TRIGGER fail_memory BEFORE UPDATE ON memory_heads BEGIN SELECT RAISE(ABORT,'injected'); END")
        fact = self.assertion()
        with self.assertRaises(sqlite3.Error):
            self.apply([fact])
        self.assertEqual(self.store.state(self.p, self.branch)['memory_revision'], 1)
        with self.lib.connection() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM memory_batches').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT count(*) FROM memory_records').fetchone()[0], 3)
            self.assertEqual(db.execute('SELECT count(*) FROM memory_links').fetchone()[0], 0)

    def test_replaced_source_excludes_dependencies_but_historical_snapshot_survives(self):
        fact, event = self.assertion(claim_mode='objective'), self.event()
        knowledge = self.knowledge(fact, event, mode='known')
        self.apply([fact, event, knowledge])
        original_query = self.query_args()
        newer = self.lib.add_version(self.p, self.chapter, '新稿不再这样叙述。'.encode())
        self.accept(newer)
        live = self.query()
        self.assertEqual(live['facts'], [])
        self.assertGreater(len(live['unresolved']), 0)
        self.assertEqual(self.query(policy='character', character_id=self.hero['id'])['knowledge'], [])
        historical = self.store.query(self.p, self.branch, original_query)
        self.assertEqual(historical['facts'][0]['id'], fact['id'])

    def test_damaged_source_blocks_writes_and_returns_query_unknown(self):
        self.apply([self.assertion(claim_mode='objective')])
        self.lib.blob_path(self.p, self.version['content_hash']).write_bytes(b'bad')
        with self.assertRaises(IntegrityError):
            self.apply([self.assertion()])
        result = self.query()
        self.assertEqual(result['facts'], [])
        self.assertEqual(result['unresolved'][0]['reason'], 'source_unavailable_or_not_current')

    def test_scoped_query_reads_only_related_prose_once_per_hash(self):
        self.apply([self.assertion(claim_mode='objective'), self.assertion(claim_mode='objective', polarity='negative')])
        chapter = self.lib.create_chapter(self.p, '无关远章')
        version = self.lib.add_version(self.p, chapter, '远方城池。'.encode())
        self.accept(version)
        entity = dict(id=uid(), kind='entity', entity_type='place', name='远城')
        remote = self.assertion(subject_id=entity['id'], claim_mode='objective',
                                narrative={'chapter': 2, 'scene': 1},
                                evidence={'chapter_id': chapter, 'version_id': version['id'], 'text_hash': version['content_hash'],
                                          'start': 0, 'end': 5, 'exact_quote': '远方城池。'})
        self.apply([entity, remote])
        self.lib.blob_path(self.p, version['content_hash']).write_bytes(b'damaged unrelated chapter')
        with patch.object(self.lib, 'read_blob', wraps=self.lib.read_blob) as read:
            result = self.query(entity_ids=[self.father['id']])
        self.assertEqual(len(result['facts']), 2)
        read.assert_called_once_with(self.p, self.version['content_hash'])

    def test_query_limit_and_invalid_scopes_fail_without_truncation(self):
        self.apply([self.assertion()])
        with patch('engine.story_memory.MAX_QUERY_RECORDS', 3):
            with self.assertRaises(LibraryError):
                self.query()
        for scope in ([], [uid()], [self.hero['id'], self.hero['id']]):
            with self.assertRaises(LibraryError):
                self.query(entity_ids=scope)

    def test_immutable_history_and_no_formal_revision_change(self):
        revision = self.lib.list_projects()[0]['active_revision']
        self.apply([self.assertion()])
        for table, column in (('memory_batches', 'fingerprint'), ('memory_records', 'payload'), ('memory_links', 'relation')):
            for sql in (f"UPDATE {table} SET {column}='bad'", f'DELETE FROM {table}'):
                with self.assertRaises(sqlite3.Error), self.lib.connection() as db:
                    db.execute(sql)
        self.assertEqual(self.lib.list_projects()[0]['active_revision'], revision)

    def test_backup_restore_preserves_memory_and_original_sources(self):
        self.apply([self.assertion()])
        backup, restored = self.root / 'backup', self.root / 'restore'
        create_backup(self.lib.directory, backup)
        manifest = verify_backup(backup)
        self.assertEqual((manifest['schema_version'], manifest['memory_records'], manifest['memory_batches']), (SCHEMA_VERSION, 4, 2))
        restore_backup(backup, restored)
        memory = MemoryStore(Library(restored))
        self.assertEqual(memory.query(self.p, self.branch, self.query_args()), self.query())
        self.assertEqual(memory.state(self.p, self.branch), self.store.state(self.p, self.branch))

    def test_v5_migration_full_backup_and_failure_rollback(self):
        old = self.root / 'v5'
        old.mkdir()
        with closing(sqlite3.connect(old / 'library.sqlite3')) as db:
            for sql in DDL + ACCEPTANCE_DDL + DRAFT_DDL + PREFERENCE_DDL + DOCUMENT_DDL:
                db.execute(sql)
            db.execute('INSERT INTO projects VALUES (?,?,?,0)', (self.p, 'old', self.branch))
            db.execute('PRAGMA user_version=5')
            db.commit()
        with self.assertRaises(SchemaError):
            Library(old)
        with patch('engine.library.MEMORY_DDL', ['CREATE TABLE partial(id)', 'INVALID SQL']):
            with self.assertRaises(sqlite3.Error):
                Library(old, upgrade=True)
        with closing(sqlite3.connect(old / 'library.sqlite3')) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 5)
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='partial'").fetchone())
        package = next((old / 'schema-backups').iterdir())
        self.assertEqual(verify_backup(package)['schema_version'], 5)
        self.assertTrue(restore_backup(package, self.root / 'restored-old')['requires_migration'])
        self.assertEqual(MemoryStore(Library(old, upgrade=True)).state(self.p, self.branch)['memory_revision'], 0)

    def test_cli_confirmation_query_record_and_alias(self):
        config = self.root / 'request.json'
        def run(command, payload=None, *extra, expected=0):
            args = [sys.executable, '-m', 'engine.library_cli', '--directory', str(self.lib.directory), command, self.p, self.branch]
            if payload is not None:
                config.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8-sig')
                args.append(str(config))
            result = subprocess.run(args + list(extra), capture_output=True, timeout=15)
            self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
            return json.loads(result.stdout)
        alias = self.sourced(kind='alias', entity_id=self.hero['id'], name='甲', speaker_id=None)
        request = self.request([self.assertion(), alias])
        run('memory-apply', request, expected=1)
        run('memory-apply', request, '--confirm-author')
        self.assertEqual(run('memory-state')['memory_revision'], 2)
        self.assertEqual(len(run('memory-query', self.query_args())['claims']), 1)
        self.assertEqual(run('memory-record', None, alias['id'])['payload'], alias)
        self.assertEqual(run('memory-alias', self.query_args(), '--name', '甲')['status'], 'resolved')
