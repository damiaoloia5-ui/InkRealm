"""Manual, source-bound memory. No extraction, model context, or ready watermark."""
from datetime import datetime, timezone
import hashlib
import json

from pydantic import ValidationError
from engine.library import LibraryError, IntegrityError, RevisionConflict
from engine.memory_contract import MemoryDelta, MemoryQuery
from engine.readiness_schema import invalidate
from engine.retirement_schema import retired_ids

MAX_QUERY_RECORDS = 4096


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _validate(model, value):
    try:
        return model.model_validate(value)
    except ValidationError as exc:
        locations = ', '.join('.'.join(map(str, item['loc'])) for item in exc.errors(include_input=False))
        raise LibraryError('记忆契约字段无效：' + locations) from exc


def _position(record):
    return record['narrative']['chapter'], record['narrative']['scene']


def _time_reason(story, axis, at):
    if story['start'] is None or story['axis'] != axis:
        return 'unknown_or_incomparable_time'
    if at < story['start'] or (story['end'] is not None and at >= story['end']):
        return 'outside_story_interval'
    return None


class MemoryStore:
    def __init__(self, library):
        self.library = library

    def _branch(self, db, project_id, branch_id):
        project = self.library.project(db, project_id)
        self.library.identifier(branch_id)
        if project['branch_id'] != branch_id:
            raise LibraryError('分支不属于作品当前分支；分支创建/切换尚未开放。')
        return project

    @staticmethod
    def _revision(db, project_id, branch_id):
        row = db.execute('SELECT revision FROM memory_heads WHERE project_id=? AND branch_id=?',
                         (project_id, branch_id)).fetchone()
        return row['revision'] if row else 0

    def state(self, project_id, branch_id):
        with self.library.connection() as db:
            db.execute('BEGIN')
            project = self._branch(db, project_id, branch_id)
            counts = {row['kind']: row['n'] for row in db.execute(
                'SELECT kind,count(*) AS n FROM memory_records WHERE project_id=? AND branch_id=? GROUP BY kind',
                (project_id, branch_id))}
            return {'base_revision': project['active_revision'], 'memory_revision': self._revision(db, project_id, branch_id),
                    'counts': counts, 'generation_ready': False}

    def _evidence(self, db, project_id, record, base_revision, *, require_accepted=True, cache=None):
        if record['kind'] == 'entity':
            return
        evidence = record['evidence']
        chapter = self.library.chapter(db, project_id, evidence['chapter_id'])
        row = db.execute('SELECT content_hash FROM versions WHERE project_id=? AND chapter_id=? AND id=?',
                         (project_id, evidence['chapter_id'], evidence['version_id'])).fetchone()
        if row is None or row['content_hash'] != evidence['text_hash']:
            raise IntegrityError('来源版本/hash 不属于声明的正文。')
        cache = {} if cache is None else cache
        try:
            if row['content_hash'] not in cache:
                cache[row['content_hash']] = self.library.read_blob(project_id, row['content_hash']).decode('utf-8')
            text = cache[row['content_hash']]
        except UnicodeError as exc:
            raise LibraryError('记忆来源必须是 UTF-8 章节版本。') from exc
        start, end = evidence['start'], evidence['end']
        if not 0 <= start < end <= len(text) or text[start:end] != evidence['exact_quote']:
            raise IntegrityError('记忆原文锚点不匹配。')
        if record['narrative']['chapter'] != chapter['position']:
            raise LibraryError('叙述章节位置与来源章节不一致。')
        if require_accepted:
            head = db.execute('SELECT version_id FROM acceptance_events WHERE project_id=? AND chapter_id=? '
                              'AND revision<=? ORDER BY revision DESC LIMIT 1',
                              (project_id, evidence['chapter_id'], base_revision)).fetchone()
            if head is None or head['version_id'] != evidence['version_id']:
                raise RevisionConflict('来源不是该正文修订下的正式版本。')

    @staticmethod
    def _references(record):
        kind = record['kind']
        if kind == 'alias':
            return [('entity_id', record['entity_id'], ('entity',)), ('speaker_id', record['speaker_id'], ('entity',))]
        if kind == 'assertion':
            return [('subject_id', record['subject_id'], ('entity',)), ('object_id', record['object_id'], ('entity',))]
        if kind == 'knowledge':
            return [('character_id', record['character_id'], ('entity',)),
                    ('assertion_id', record['assertion_id'], ('assertion',)),
                    ('acquired_event', record['acquired_event'], ('event',)),
                    ('transmission_source', record['transmission_source'], ('entity',))]
        if kind == 'event':
            kinds = {'affected_entities': ('entity',), 'preconditions': ('assertion',),
                     'additions': ('assertion',), 'closures': ('assertion', 'knowledge'), 'after_events': ('event',)}
            return [(name, target, allowed) for name, allowed in kinds.items() for target in record[name]]
        return []

    def apply_delta(self, project_id, branch_id, request, *, author_confirmed=False, _db=None):
        if author_confirmed is not True:
            raise LibraryError('手工记忆差量须作者明确确认；模型不可自行提交。')
        delta = _validate(MemoryDelta, request)
        payload = delta.model_dump()
        fingerprint = hashlib.sha256(_json(payload).encode()).hexdigest()
        from contextlib import nullcontext
        with (nullcontext(_db) if _db is not None else self.library.connection()) as db:
            if _db is None: db.execute('BEGIN IMMEDIATE')
            project = self._branch(db, project_id, branch_id)
            old = db.execute('SELECT * FROM memory_batches WHERE project_id=? AND branch_id=? AND request_id=?',
                             (project_id, branch_id, delta.request_id)).fetchone()
            if old:
                if old['fingerprint'] != fingerprint:
                    raise RevisionConflict('请求 ID 已用于不同记忆差量。')
                return dict(old)  # Historical receipt; never a current readiness assertion.
            revision = self._revision(db, project_id, branch_id)
            if delta.base_revision != project['active_revision'] or delta.expected_memory_revision != revision:
                raise RevisionConflict('正文或记忆修订已变化，请重新审查。')
            new = {record['id']: record for record in payload['records']}
            retired = retired_ids(db,project_id,branch_id)
            existing = {}
            def target(identifier):
                if identifier in retired: raise LibraryError('已撤回记忆不能作为新记录的依赖。')
                if identifier in new:
                    return new[identifier]
                if identifier not in existing:
                    row = db.execute('SELECT payload FROM memory_records WHERE project_id=? AND branch_id=? AND id=?',
                                     (project_id, branch_id, identifier)).fetchone()
                    if row is None:
                        raise LibraryError('记忆引用不属于该作品/分支。')
                    existing[identifier] = json.loads(row['payload'])
                return existing[identifier]
            links = []
            for record in new.values():
                if db.execute('SELECT 1 FROM memory_records WHERE id=?', (record['id'],)).fetchone():
                    raise RevisionConflict('记忆 ID 已存在；历史内容不能覆盖。')
                proposed = record['kind'] == 'assertion' and record['review_status'] == 'proposed'
                self._evidence(db, project_id, record, delta.base_revision, require_accepted=not proposed)
                for relation, identifier, allowed in self._references(record):
                    if identifier is None:
                        continue
                    referenced = target(identifier)
                    if referenced['kind'] not in allowed:
                        raise LibraryError('记忆引用类型不匹配。')
                    if relation in ('character_id', 'speaker_id') and referenced['entity_type'] != 'character':
                        raise LibraryError('人物认知或称呼说话人必须是角色实体。')
                    if relation in ('closures', 'after_events') and identifier in new:
                        raise LibraryError('结束记录与先行事件必须来自之前的记忆修订。')
                    links.append((project_id, branch_id, record['id'], identifier, relation))
                if record['kind'] == 'event':
                    if len(links) != len(set(links)):
                        raise LibraryError('事件引用不能重复。')
                    if set(record['additions']).intersection(record['closures']):
                        raise LibraryError('同一事件不能同时新增和结束同一声明。')
                    for identifier in record['closures']:
                        closed = target(identifier)
                        if (record['story']['start'] is not None and closed['story']['start'] is not None
                                and (record['story']['axis'] != closed['story']['axis']
                                     or record['story']['start'] < closed['story']['start'])):
                            raise LibraryError('结束事件早于目标生效或时间轴不可比。')
                    for identifier in record['after_events']:
                        prior = target(identifier)
                        a, b = record['story'], prior['story']
                        if a['axis'] == b['axis'] and a['start'] is not None and b['start'] is not None and a['start'] < b['start']:
                            raise LibraryError('明确故事顺序违背已登记先行事件。')
                if record['kind'] == 'knowledge':
                    assertion, event = target(record['assertion_id']), target(record['acquired_event'])
                    if record['mode'] == 'known' and (assertion['review_status'] != 'confirmed'
                                                     or assertion['claim_mode'] not in ('objective', 'author_setting')):
                        raise LibraryError('传闻、信念、推断和规划不能记作已知客观事实。')
                    if _position(event) > _position(record):
                        raise LibraryError('认知获取事件的叙述位置晚于认知记录。')
                    a, b = record['story'], event['story']
                    if a['start'] is not None and (b['start'] is None or a['axis'] != b['axis'] or a['start'] < b['start']):
                        raise LibraryError('认知时间不能早于获取事件或假定未知事件时间。')
                    fact_time = assertion['story']
                    if record['mode'] == 'known' and a['start'] is not None and (
                            fact_time['start'] is None or a['axis'] != fact_time['axis'] or a['start'] < fact_time['start']):
                        raise LibraryError('不能在事实成立之前或时间不可比时登记为已知事实；预测应记录为信念或怀疑。')
                    self._evidence(db, project_id, event, delta.base_revision)
                    self._evidence(db, project_id, assertion, delta.base_revision,
                                   require_accepted=assertion['review_status'] == 'confirmed')
            db.execute('INSERT INTO memory_batches VALUES (?,?,?,?,?,?,?)',
                       (project_id, branch_id, revision + 1, delta.base_revision, delta.request_id,
                        fingerprint, datetime.now(timezone.utc).isoformat()))
            for record in new.values():
                evidence = record.get('evidence', {})
                db.execute('INSERT INTO memory_records VALUES (?,?,?,?,?,?,?,?)',
                           (record['id'], project_id, branch_id, revision + 1, record['kind'],
                            evidence.get('chapter_id'), evidence.get('version_id'), _json(record)))
            db.executemany('INSERT INTO memory_links VALUES (?,?,?,?,?)', links)
            db.execute('INSERT INTO memory_heads VALUES (?,?,?) ON CONFLICT(project_id,branch_id) '
                       'DO UPDATE SET revision=excluded.revision', (project_id, branch_id, revision + 1))
            invalidate(db, project_id, branch_id, revision=delta.base_revision, memory_revision=revision + 1,
                       dirty_from=1, cause='memory_delta', source_ref=delta.request_id)
            return dict(db.execute('SELECT * FROM memory_batches WHERE project_id=? AND branch_id=? AND revision=?',
                                   (project_id, branch_id, revision + 1)).fetchone())

    def record(self, project_id, branch_id, identifier):
        """Author inspector, not a character/model-facing endpoint."""
        with self.library.connection() as db:
            self._branch(db, project_id, branch_id)
            self.library.identifier(identifier)
            row = db.execute('SELECT * FROM memory_records WHERE project_id=? AND branch_id=? AND id=?',
                             (project_id, branch_id, identifier)).fetchone()
            if row is None:
                raise LibraryError('记忆记录不属于该作品/分支。')
            withdrawal=db.execute('SELECT revision,reason FROM memory_retirements WHERE project_id=? AND branch_id=? AND record_id=?',
                                  (project_id,branch_id,identifier)).fetchone()
            return {**dict(row), 'payload': json.loads(row['payload']),
                    'withdrawal':dict(withdrawal) if withdrawal else None}

    def _snapshot(self, db, project_id, branch_id, query, *, alias_name=None, speaker_id=None, include_events=False):
        project = self._branch(db, project_id, branch_id)
        if query.base_revision > project['active_revision'] or query.memory_revision > self._revision(db, project_id, branch_id):
            raise RevisionConflict('查询修订尚不存在。')
        rows = db.execute('SELECT r.payload FROM memory_records r JOIN memory_batches b '
                          'ON b.project_id=r.project_id AND b.branch_id=r.branch_id AND b.revision=r.revision '
                          'WHERE r.project_id=? AND r.branch_id=? AND r.revision<=? AND b.base_revision<=? ORDER BY r.rowid',
                          (project_id, branch_id, query.memory_revision, query.base_revision))
        records = {item['id']: item for item in (json.loads(row['payload']) for row in rows)}
        retired = retired_ids(db,project_id,branch_id,memory_revision=query.memory_revision,base_revision=query.base_revision)
        records = {key:value for key,value in records.items() if key not in retired}
        scope = set(query.entity_ids) if query.policy == 'author_audit' else {query.character_id}
        if speaker_id is not None:
            scope.add(speaker_id)
        for identifier in scope:
            if identifier not in records or records[identifier]['kind'] != 'entity':
                raise LibraryError('查询实体不属于当前历史快照。')
        selected = set(scope)
        for record in records.values():
            if alias_name is not None:
                matches = record['kind'] == 'alias' and record['name'] == alias_name and record['entity_id'] in scope
            elif query.policy == 'character':
                matches = record['kind'] == 'knowledge' and record['character_id'] == query.character_id
            else:
                matches = ((record['kind'] == 'assertion' and record['subject_id'] in scope)
                           or (record['kind'] == 'knowledge' and record['character_id'] in scope)
                           or (include_events and record['kind'] == 'event' and scope.intersection(record['affected_entities'])))
            if matches:
                selected.add(record['id'])
        # Only read prose for the selected objects, dependencies, and events that close them.
        changed = True
        while changed:
            before = len(selected)
            for identifier in list(selected):
                if identifier in records:
                    selected.update(ref for _, ref, _ in self._references(records[identifier]) if ref is not None)
            for event in records.values():
                if event['kind'] == 'event' and selected.intersection(event['closures']):
                    selected.add(event['id'])
            if len(selected) > MAX_QUERY_RECORDS:
                raise LibraryError(f'关联记忆超过首版单次 {MAX_QUERY_RECORDS} 项上限，请缩小实体范围或等待分层查询；未截断必需记录。')
            changed = before != len(selected)
        records = {key: value for key, value in records.items() if key in selected}
        invalid = {}
        source_cache = {}
        for record in records.values():
            try:
                proposed = record['kind'] == 'assertion' and record['review_status'] == 'proposed'
                self._evidence(db, project_id, record, query.base_revision, require_accepted=not proposed, cache=source_cache)
            except (LibraryError, OSError):
                invalid[record['id']] = 'source_unavailable_or_not_current'
        # Propagate source invalidity through explicit dependencies, including acquisition events.
        changed = True
        while changed:
            changed = False
            for record in records.values():
                if record['id'] in invalid:
                    continue
                if any(identifier is not None and (identifier not in records or identifier in invalid)
                       for _, identifier, _ in self._references(record)):
                    invalid[record['id']] = 'dependency_unavailable'
                    changed = True
        return records, invalid

    def query(self, project_id, branch_id, request, *, _db=None):
        query = _validate(MemoryQuery, request)
        from contextlib import nullcontext
        with (nullcontext(_db) if _db is not None else self.library.connection()) as db:
            if _db is None: db.execute('BEGIN')
            records, invalid = self._snapshot(db, project_id, branch_id, query)
            if query.character_id is not None:
                character = records.get(query.character_id)
                if not character or character['kind'] != 'entity' or character['entity_type'] != 'character':
                    raise LibraryError('该历史快照中没有指定角色。')
            closed, uncertain = set(), set()
            position = query.narrative.chapter, query.narrative.scene
            for event in records.values():
                if event['kind'] != 'event':
                    continue
                if query.policy == 'character' and _position(event) > position:
                    continue
                story = event['story']
                if story['axis'] == query.story_axis and story['start'] is not None and story['start'] > query.story_at:
                    continue
                if event['id'] in invalid or story['start'] is None or story['axis'] != query.story_axis:
                    uncertain.update(event['closures'])
                elif story['start'] <= query.story_at:
                    closed.update(event['closures'])
            facts, claims, knowledge, unresolved = [], [], [], []
            for record in records.values():
                if record['kind'] not in ('assertion', 'knowledge'):
                    continue
                if query.policy == 'author_audit' and (
                        (record['kind'] == 'assertion' and record['subject_id'] not in query.entity_ids)
                        or (record['kind'] == 'knowledge' and record['character_id'] not in query.entity_ids)):
                    continue
                if query.policy == 'character' and (record['kind'] != 'knowledge' or record['character_id'] != query.character_id):
                    continue
                reason = invalid.get(record['id'])
                reason = reason or ('closure_unresolved' if record['id'] in uncertain else None)
                reason = reason or _time_reason(record['story'], query.story_axis, query.story_at)
                if query.policy == 'character' and _position(record) > position:
                    continue
                if reason:
                    if reason != 'outside_story_interval':
                        unresolved.append({'id': record['id'], 'reason': reason})
                    continue
                if record['id'] in closed:
                    continue
                if record['kind'] == 'assertion':
                    (facts if record['review_status'] == 'confirmed' and record['claim_mode'] in ('objective', 'author_setting')
                     else claims).append(record)
                elif query.policy == 'author_audit':
                    knowledge.append(record)
                else:
                    assertion = records[record['assertion_id']]
                    # Do not send the author's source quotation, claim classification, or event payload.
                    knowledge.append({'id': record['id'], 'character_id': record['character_id'], 'mode': record['mode'],
                                      'assertion_id': assertion['id'], 'statement': {key: assertion[key] for key in
                                      ('subject_id', 'predicate', 'value', 'object_id', 'qualifiers', 'polarity')},
                                      'story': record['story'], 'narrative': record['narrative']})
            return {'query': query.model_dump(), 'facts': facts, 'claims': claims, 'knowledge': knowledge,
                    'unresolved': unresolved, 'generation_ready': False, 'absence_means': 'unknown_not_false'}

    def resolve_alias(self, project_id, branch_id, request, *, name, speaker_id=None):
        query = _validate(MemoryQuery, request)
        if query.policy != 'author_audit':
            raise LibraryError('别名解析仅供作者检查；人物上下文须另经认知授权。')
        name = self.library.title(name)
        with self.library.connection() as db:
            db.execute('BEGIN')
            records, invalid = self._snapshot(db, project_id, branch_id, query, alias_name=name, speaker_id=speaker_id)
            if speaker_id is not None:
                speaker = records.get(speaker_id)
                if not speaker or speaker['kind'] != 'entity' or speaker['entity_type'] != 'character':
                    raise LibraryError('说话人不属于当前历史快照。')
            matches, unresolved = [], []
            for alias in records.values():
                if alias['kind'] != 'alias' or alias['name'] != name or alias['entity_id'] not in query.entity_ids:
                    continue
                if _position(alias) > (query.narrative.chapter, query.narrative.scene):
                    continue
                if alias['speaker_id'] is not None and alias['speaker_id'] != speaker_id:
                    if speaker_id is None:
                        unresolved.append(alias['id'])
                    continue
                reason = invalid.get(alias['id']) or _time_reason(alias['story'], query.story_axis, query.story_at)
                if reason:
                    if reason != 'outside_story_interval':
                        unresolved.append(alias['id'])
                    continue
                matches.append({'alias_id': alias['id'], 'entity_id': alias['entity_id']})
            unique = {item['entity_id'] for item in matches}
            return {'matches': matches, 'unresolved': unresolved,
                    'status': 'unknown' if not unique else 'ambiguous' if len(unique) > 1 or unresolved else 'resolved'}
