"""Author-confirmed preferences as local data, separate from canon and Skills."""
from datetime import datetime, timezone
import hashlib
import json

from engine.library import LibraryError, RevisionConflict, IntegrityError


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _hash(value):
    return hashlib.sha256(_json(value).encode('utf-8')).hexdigest()


def _now():
    return datetime.now(timezone.utc).isoformat()


def _text(value, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise LibraryError(f'文字不能为空，最多 {limit} 字符。')
    return value.strip()


def _revision(value):
    if type(value) is not int or not 0 <= value <= 2**53 - 1:
        raise LibraryError('偏好修订号无效。')


def _labels(value):
    if not isinstance(value, list) or len(value) > 64:
        raise LibraryError('选择器必须是最多 64 项的列表。')
    labels = [_text(label, 200) for label in value]
    if len(set(labels)) != len(labels):
        raise LibraryError('选择器不能重复。')
    return sorted(labels)


def _context(value):
    if not isinstance(value, dict) or set(value) - {'entities', 'scenes', 'genres'}:
        raise LibraryError('偏好上下文只允许人物、场景、体裁选择器。')
    return {key: _labels(value.get(key, [])) for key in ('entities', 'scenes', 'genres')}


def _scope(value):
    if not isinstance(value, dict) or set(value) - {'level', 'entities', 'scenes', 'genres'}:
        raise LibraryError('偏好范围无效。')
    level = value.get('level', 'local')
    if level not in ('local', 'project'):
        raise LibraryError('当前仅支持作品内偏好，个人跨作品偏好集尚未开放。')
    selectors = _context({key: item for key, item in value.items() if key != 'level'})
    if level == 'local' and not (selectors['entities'] or selectors['scenes']):
        raise LibraryError('局部偏好必须指定人物或场景；全书范围需显式选择。')
    if level == 'project' and (selectors['entities'] or selectors['scenes']):
        raise LibraryError('人物或场景规则应使用 local 范围。')
    return {'level': level, **selectors}


class PreferenceStore:
    def __init__(self, library):
        self.library = library

    def _row(self, db, table, project_id, identifier):
        self.library.project(db, project_id)
        self.library.identifier(identifier)
        # table is selected only by internal methods, never by a caller or CLI payload.
        row = db.execute(f'SELECT * FROM {table} WHERE project_id=? AND id=?', (project_id, identifier)).fetchone()
        if row is None:
            raise LibraryError('偏好对象不属于该作品。')
        return row

    @staticmethod
    def _decode(row):
        value = dict(row)
        value['payload'] = json.loads(value['payload'])
        return value

    def _ids(self, values):
        if not isinstance(values, list) or len(values) > 64:
            raise LibraryError('引用必须是最多 64 项的列表。')
        for value in values:
            self.library.identifier(value)
        if len(set(values)) != len(values):
            raise LibraryError('引用不能重复。')
        return sorted(values)

    def _version(self, db, project, chapter, version):
        row = db.execute('SELECT content_hash FROM versions WHERE project_id=? AND chapter_id=? AND id=?',
                         (project, chapter, version)).fetchone()
        if row is None:
            raise LibraryError('来源正文版本不属于该章节。')
        return self.library.read_blob(project, row['content_hash'])

    def _anchor(self, db, project, chapter, anchor):
        if anchor is None:
            return None
        if not isinstance(anchor, dict) or set(anchor) != {'version_id', 'start', 'end', 'hash'}:
            raise LibraryError('正文跨度必须包含 version_id/start/end/hash。')
        self.library.identifier(anchor['version_id'])
        raw = self._version(db, project, chapter, anchor['version_id'])
        try:
            text = raw.decode('utf-8')
        except UnicodeError as exc:
            raise LibraryError('跨度仅支持 UTF-8 正文。') from exc
        start, end = anchor['start'], anchor['end']
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(text):
            raise LibraryError('正文跨度越界或为空。')
        if hashlib.sha256(text[start:end].encode('utf-8')).hexdigest() != anchor['hash']:
            raise IntegrityError('正文跨度 hash 不匹配。')
        return dict(anchor)

    def record_event(self, project_id, *, event_id, chapter_id, document_version, actor, action,
                     reason, before=None, after=None):
        self.library.identifier(event_id)
        if actor not in ('author', 'model', 'reader') or action not in ('accepted', 'rejected', 'edited', 'requested'):
            raise LibraryError('来源 actor 或 action 无效。')
        reason = _text(reason, 2000)
        with self.library.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            self.library.chapter(db, project_id, chapter_id)
            self._version(db, project_id, chapter_id, document_version)
            before = self._anchor(db, project_id, chapter_id, before)
            after = self._anchor(db, project_id, chapter_id, after)
            if before and before['version_id'] != document_version:
                raise LibraryError('before 必须锚定事件来源版本。')
            if action == 'edited' and (before is None or after is None):
                raise LibraryError('手改事件必须有 before 和 after 锚点。')
            payload = {'chapter_id': chapter_id, 'document_version': document_version, 'actor': actor,
                       'action': action, 'reason': reason, 'before': before, 'after': after}
            fingerprint = _hash(payload)
            old = db.execute('SELECT * FROM preference_events WHERE id=?', (event_id,)).fetchone()
            if old:
                if old['project_id'] != project_id or old['fingerprint'] != fingerprint:
                    raise RevisionConflict('事件 ID 已用于其他内容。')
                return self._decode(old)
            db.execute('INSERT INTO preference_events VALUES (?,?,?,?,?,?,?,?,?)',
                       (event_id, project_id, chapter_id, document_version, actor, action, _json(payload), fingerprint, _now()))
            result = self._decode(self._row(db, 'preference_events', project_id, event_id))
        return result

    def propose(self, project_id, *, preference_id, rule_text, scope, event_refs, proposed_by,
                positive_examples=None, negative_examples=None, conflicts_with=None):
        self.library.identifier(preference_id)
        if proposed_by not in ('author', 'model', 'reader'):
            raise LibraryError('规则提议来源无效。')
        event_refs = self._ids(event_refs)
        conflicts = self._ids([] if conflicts_with is None else conflicts_with)
        if not event_refs:
            raise LibraryError('规则必须有来源事件。')
        payload = {'rule_text': _text(rule_text, 4000), 'scope': _scope(scope), 'event_refs': event_refs,
                   'proposed_by': proposed_by, 'conflicts_with': conflicts}
        with self.library.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            events = {key: self._decode(self._row(db, 'preference_events', project_id, key)) for key in event_refs}
            for name, examples in (('positive_examples', positive_examples), ('negative_examples', negative_examples)):
                examples = [] if examples is None else examples
                if not isinstance(examples, list) or len(examples) > 64:
                    raise LibraryError('样例引用列表无效。')
                for example in examples:
                    if (not isinstance(example, dict) or set(example) != {'event_id', 'side'}
                            or not isinstance(example['event_id'], str) or example['event_id'] not in events
                            or example['side'] not in ('before', 'after')
                            or events[example['event_id']]['payload'][example['side']] is None):
                        raise LibraryError('样例必须引用本规则来源事件中的有效正文跨度。')
                payload[name] = examples
            for key in conflicts:
                self._row(db, 'style_preferences', project_id, key)
            fingerprint = _hash(payload)
            old = db.execute('SELECT * FROM style_preferences WHERE id=?', (preference_id,)).fetchone()
            if old:
                if old['project_id'] != project_id or old['fingerprint'] != fingerprint:
                    raise RevisionConflict('偏好 ID 已绑定其他规则或范围。')
                return self._decode(old)
            db.execute('INSERT INTO style_preferences (id,project_id,payload,fingerprint) VALUES (?,?,?,?)',
                       (preference_id, project_id, _json(payload), fingerprint))
            result = self._decode(self._row(db, 'style_preferences', project_id, preference_id))
        return result

    def _epoch(self, db, project_id):
        self.library.project(db, project_id)
        row = db.execute('SELECT revision FROM preference_heads WHERE project_id=?', (project_id,)).fetchone()
        return row['revision'] if row else 0

    def _check_sources(self, db, project_id, rule):
        for event_id in rule['event_refs']:
            event = self._decode(self._row(db, 'preference_events', project_id, event_id))
            self._version(db, project_id, event['chapter_id'], event['document_version'])
            for side in ('before', 'after'):
                self._anchor(db, project_id, event['chapter_id'], event['payload'][side])

    def change(self, project_id, *, preference_id, operation, expected_revision, proposal_hash,
               confirmed_scope, actor, reason, request_id, author_confirmed=False):
        if actor != 'author' or author_confirmed is not True:
            raise LibraryError('启用/撤回偏好必须由作者明确确认。')
        if operation not in ('activate', 'revoke'):
            raise LibraryError('偏好操作无效。')
        self.library.identifier(request_id)
        _revision(expected_revision)
        payload = {'preference_id': preference_id, 'operation': operation, 'expected_revision': expected_revision,
                   'proposal_hash': proposal_hash, 'confirmed_scope': _scope(confirmed_scope),
                   'actor': actor, 'reason': _text(reason, 2000)}
        fingerprint = _hash(payload)
        with self.library.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            preference = self._row(db, 'style_preferences', project_id, preference_id)
            old = db.execute('SELECT * FROM preference_changes WHERE project_id=? AND request_id=?',
                             (project_id, request_id)).fetchone()
            if old:
                if old['fingerprint'] != fingerprint:
                    raise RevisionConflict('请求 ID 已用于不同偏好操作。')
                return self._decode(old)
            epoch = self._epoch(db, project_id)
            if epoch != expected_revision or preference['fingerprint'] != proposal_hash:
                raise RevisionConflict('偏好修订或规则内容已变化，请重新审查。')
            rule = json.loads(preference['payload'])
            if rule['scope'] != payload['confirmed_scope']:
                raise RevisionConflict('确认范围与提议不一致。')
            if ((operation == 'activate' and preference['status'] != 'proposed')
                    or (operation == 'revoke' and preference['status'] == 'revoked')):
                raise RevisionConflict('该偏好状态不允许此操作；撤回后需新提议。')
            if operation == 'activate':
                self._check_sources(db, project_id, rule)
            status = 'active' if operation == 'activate' else 'revoked'
            db.execute('UPDATE style_preferences SET status=?,revision=revision+1,confirmed_by=? WHERE project_id=? AND id=?',
                       (status, actor, project_id, preference_id))
            db.execute('INSERT INTO preference_changes VALUES (?,?,?,?,?,?,?,?)',
                       (project_id, epoch + 1, request_id, preference_id, operation, _json(payload), fingerprint, _now()))
            db.execute('INSERT INTO preference_heads VALUES (?,?) ON CONFLICT(project_id) DO UPDATE SET revision=excluded.revision',
                       (project_id, epoch + 1))
            result = self._decode(db.execute('SELECT * FROM preference_changes WHERE project_id=? AND revision=?',
                                             (project_id, epoch + 1)).fetchone())
        return result

    def state(self, project_id):
        with self.library.connection() as db:
            db.execute('BEGIN')
            return {'revision': self._epoch(db, project_id),
                    'preferences': [self._decode(row) for row in db.execute(
                        'SELECT * FROM style_preferences WHERE project_id=? ORDER BY rowid', (project_id,))]}

    def events(self, project_id):
        with self.library.connection() as db:
            self.library.project(db, project_id)
            return [self._decode(row) for row in db.execute(
                'SELECT * FROM preference_events WHERE project_id=? ORDER BY rowid', (project_id,))]

    def recall(self, project_id, context):
        """Read-only bounded selection; local rules rank before project rules."""
        context=_context(context)
        with self.library.connection() as db:
            db.execute('BEGIN')
            epoch=self._epoch(db,project_id)
            rows=db.execute("SELECT * FROM style_preferences WHERE project_id=? AND status='active' ORDER BY id LIMIT 4097",
                            (project_id,)).fetchall()
            if len(rows)>4096: raise LibraryError('有效偏好过多，请按作品整理后再生成。')
            included=[]
            for row in rows:
                item=self._decode(row); scope=item['payload']['scope']
                if any(scope[key] and not set(scope[key]).intersection(context[key]) for key in ('entities','scenes','genres')):
                    continue
                self._check_sources(db,project_id,item['payload'])
                included.append(item)
            if len(included)>64: raise LibraryError('场景匹配偏好超过 64 条，请缩小作者确认范围。')
            selected={item['id'] for item in included}
            if any(selected.intersection(item['payload']['conflicts_with']) for item in included):
                raise RevisionConflict('匹配偏好存在登记冲突，须作者撤回或调整后再生成。')
            included.sort(key=lambda item:(item['payload']['scope']['level']!='local',
                -sum(bool(item['payload']['scope'][k]) for k in ('entities','scenes','genres')),item['id']))
            return {'project_id':project_id,'revision':epoch,'context':context,'included':included,
                    'priority':'local_before_project','conflict_policy':'explicit_conflicts_block',
                    'semantic_conflicts_verified':False}

    def release(self, project_id, *, release_id, preference_ids, context, expected_revision):
        self.library.identifier(release_id)
        _revision(expected_revision)
        ids, context = self._ids(preference_ids), _context(context)
        fingerprint = _hash({'ids': ids, 'context': context, 'revision': expected_revision})
        with self.library.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            epoch = self._epoch(db, project_id)
            old = db.execute('SELECT * FROM preference_releases WHERE id=?', (release_id,)).fetchone()
            if old:
                if old['project_id'] != project_id or old['fingerprint'] != fingerprint:
                    raise RevisionConflict('快照 ID 已绑定其他内容。')
                return self._release_result(old, epoch)
            if expected_revision != epoch:
                raise RevisionConflict('偏好已变化，请重新选择快照。')
            included, excluded = [], []
            for key in ids:
                preference = self._decode(self._row(db, 'style_preferences', project_id, key))
                scope = preference['payload']['scope']
                reason = 'inactive' if preference['status'] != 'active' else None
                if reason is None and any(scope[k] and not set(scope[k]).intersection(context[k])
                                          for k in ('entities', 'scenes', 'genres')):
                    reason = 'scope_mismatch'
                if reason:
                    excluded.append({'id': key, 'reason': reason})
                else:
                    self._check_sources(db, project_id, preference['payload'])
                    preference['inclusion_reason'] = 'active_and_scope_match'
                    included.append(preference)
            selected = {item['id'] for item in included}
            if any(selected.intersection(item['payload']['conflicts_with']) for item in included):
                raise RevisionConflict('所选偏好存在已登记冲突，需作者决定。')
            payload = {'context': context, 'requested_ids': ids, 'included': included, 'excluded': excluded}
            db.execute('INSERT INTO preference_releases VALUES (?,?,?,?,?,?)',
                       (release_id, project_id, epoch, _json(payload), fingerprint, _now()))
            result = self._release_result(self._row(db, 'preference_releases', project_id, release_id), epoch)
        return result

    def _release_result(self, row, epoch):
        return {**self._decode(row), 'current_revision': epoch, 'stale': row['revision'] != epoch}

    def release_state(self, project_id, release_id):
        with self.library.connection() as db:
            db.execute('BEGIN')
            row = self._row(db, 'preference_releases', project_id, release_id)
            return self._release_result(row, self._epoch(db, project_id))
