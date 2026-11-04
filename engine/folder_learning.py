"""Opt-in local folder intake and checkpointed novel learning; no web collection."""
import asyncio
import base64
import hashlib
import json
import os
from pathlib import Path
import time
import uuid
from typing import Annotated

from pydantic import Field, model_validator
from engine.context_builder import ContextBudget
from engine.library import LibraryError, RevisionConflict
from engine.local_corpus import LocalCorpus
from engine.memory_contract import Contract, Id
from engine.research_cases import ResearchCases
from engine.research_intake import ResearchIntake
from engine.source_outlines import SourceOutlines
from engine.skill_registry import canonical, digest, SkillError
from engine.subscription import AuthFailure

TOPICS = {'technique': '叙事写法', 'dialogue': '对话设计', 'prose': '语句推进',
          'character': '人物与情绪', 'plot': '剧情设计', 'world': '世界设定',
          'map': '地图设计', 'dungeon': '副本设计'}
QUESTION = ('从当前原文和拆解提炼可复用的写作机制，而不是复制人物地名或原作剧情。'
            '检查这些方向：' + '；'.join(f'{k}={v}' for k, v in TOPICS.items()) + '。'
            '每条案例 id 用对应英文方向加连字符开头，例如 dialogue-a。每段最多八条，允许同一方向多条。'
            '没有依据的方向不生成，不强凑全分类。说明观察、机制、适用题材/条件、反例和未知；'
            '对话注意意图与信息变化，语句注意动作和因果衔接，地图注意空间关系/资源/路线，'
            '副本注意目标/规则/障碍/代价/奖励/退出及主线作用。引用必须位于当前选段。')
MAX_FILE_BYTES = 16 * 1024 * 1024
MAX_ENTRIES = 2000
LEASE_SECONDS = 600


class FolderPlan(Contract):
    enabled: bool = False
    directory: Annotated[str, Field(max_length=4000)] = ''
    analysis_allowed: bool = False
    remote_processing_allowed: bool = False
    model: Annotated[str, Field(max_length=200)] = ''
    max_calls: Annotated[int, Field(ge=1, le=1000)] = 30
    max_input_tokens: Annotated[int, Field(ge=1000, le=10000000)] = 1500000
    chunk_characters: Annotated[int, Field(ge=500, le=6000)] = 3000
    encoding: Annotated[str, Field(pattern='^(utf-8-sig|utf-16|gb18030)$')] = 'utf-8-sig'
    budget: ContextBudget = Field(default_factory=lambda: ContextBudget(window_tokens=64000, input_tokens=45000,
        output_tokens=10000, overhead_tokens=2000, safety_tokens=2000))

    @model_validator(mode='after')
    def permissions(self):
        if self.enabled and (not self.directory.strip() or not self.analysis_allowed):
            raise ValueError('请指定目录并确认可用于本地研究。')
        if self.remote_processing_allowed and (not self.analysis_allowed or not self.model.strip()):
            raise ValueError('自动分析需要选择模型并确认研究范围。')
        return self


class SaveFolderPlan(Contract):
    request_id: Id
    expected_revision: Annotated[int, Field(ge=0)]
    plan: FolderPlan
    confirmed: bool = False


class FolderControl(Contract):
    enabled: bool
    expected_revision: Annotated[int, Field(ge=0)]


def safe_directory(value):
    path = Path(value).absolute()
    if path.is_symlink() or path.is_junction() or not path.is_dir():
        raise LibraryError('请选择真实存在的普通文件夹，不能使用链接或目录联接。')
    return path.resolve()


class FolderLearning:
    def __init__(self, library, runtime, registry, *, clock=time.time):
        self.library, self.runtime, self.registry, self.clock = library, runtime, registry, clock
        self.intake = ResearchIntake(library, runtime)
        self.outlines = SourceOutlines(library, registry, runtime)
        self.cases = ResearchCases(library, registry, runtime)

    def _last(self, db, kind, key):
        row = db.execute('SELECT detail FROM lifecycle_events WHERE kind=? AND entity=? ORDER BY sequence DESC LIMIT 1', (kind, key)).fetchone()
        return json.loads(row['detail']) if row else None

    def _config(self, db, project):
        return self._last(db, 'folder_learning_config', project) or {'revision': 0, 'plan': FolderPlan().model_dump(), 'profile_id': None}

    def save(self, project, request, policy=None):
        self.intake._project(project)
        req = SaveFolderPlan.model_validate(request)
        if not req.confirmed:
            raise LibraryError('请确认指定目录的使用范围与自动分析额度。')
        payload = req.model_dump()
        with self.runtime._transaction() as db:
            old = self._last(db, 'folder_learning_save', req.request_id)
            if old:
                if old['project'] != project or old['request'] != payload:
                    raise RevisionConflict('保存标识已经用于其他内容。')
                return old['receipt']
            previous = self._config(db, project)
        if previous['revision'] != req.expected_revision:
            raise RevisionConflict('学习设置已经变化，请刷新。')
        plan = req.plan.model_dump()
        if plan['directory']:
            plan['directory'] = str(safe_directory(plan['directory']))
        config = {'revision': previous['revision'] + 1, 'plan': plan, 'profile_id': None,
                  'connection_id': None, 'connection_revision': None}
        if plan['remote_processing_allowed']:
            if policy is None:
                raise LibraryError('请先连接模型并设置账户用量上限。')
            connection = policy.connections.status()
            if plan['model'] not in [m['id'] for m in connection.get('models', [])]:
                raise LibraryError('所选模型不属于当前连接，请重新选择。')
            config.update(connection_id=connection['id'], connection_revision=connection['revision'])
        signature = digest(canonical({**plan, 'enabled': False, 'connection_id': config['connection_id'],
                                      'connection_revision': config['connection_revision'], 'learning_prompt': digest(QUESTION),
                                      'skills': [s.bundle_hash for s in self.registry.skills if s.spec['id'] in
                                                 ('source-outline-extract', 'source-continuity-track', 'corpus-research')]}))
        config['settings_hash'] = signature
        if plan['remote_processing_allowed']:
            with self.runtime._transaction() as db:
                active = db.execute('SELECT active FROM experiments WHERE id=?', (previous.get('profile_id'),)).fetchone()
            if previous.get('settings_hash') == signature and active and active['active']:
                config['profile_id'] = previous['profile_id']
            else:
                rows = self.runtime.register(self.registry)
                config['profile_id'] = self.runtime.authorize(self.registry, project_id=project,
                    task_types=['source_outline', 'source_continuity', 'corpus_research'], models=[plan['model']],
                    skill_keys=[r['key'] for r in rows if r['skill_id'] in ('source-outline-extract', 'source-continuity-track', 'corpus-research')],
                    max_calls=plan['max_calls'], max_input_tokens=plan['max_input_tokens'], confirmed=True)
        # Adding a new allowance must continue the existing book, not re-read it from page one.
        workflow = {k: v for k, v in plan.items() if k not in ('enabled', 'max_calls', 'max_input_tokens')}
        config['signature'] = digest(canonical([workflow, config['connection_id'], config['connection_revision'], digest(QUESTION),
            [s.bundle_hash for s in self.registry.skills if s.spec['id'] in ('source-outline-extract', 'source-continuity-track', 'corpus-research')]]))
        with self.runtime._transaction() as db:
            if self._config(db, project)['revision'] != previous['revision']:
                raise RevisionConflict('学习设置已被另一操作修改。')
            self.runtime._event(db, 'folder_learning_config', project, config)
            self.runtime._event(db, 'folder_learning_save', req.request_id, {'project': project, 'request': payload, 'receipt': config})
        return config

    def control(self, project, request):
        self.intake._project(project)
        req = FolderControl.model_validate(request)
        with self.runtime._transaction() as db:
            config = self._config(db, project)
            if config['revision'] != req.expected_revision:
                raise RevisionConflict('学习设置已变化。')
            if req.enabled and not config['plan']['directory']:
                raise LibraryError('请先保存学习目录。')
            if req.enabled and config['profile_id']:
                active = db.execute('SELECT active FROM experiments WHERE id=?', (config['profile_id'],)).fetchone()
                if not active or not active['active']:
                    raise LibraryError('原学习授权已停用，请重新确认并保存设置。')
            FolderPlan.model_validate({**config['plan'], 'enabled': req.enabled})
            config['revision'] += 1
            config['plan']['enabled'] = req.enabled
            self.runtime._event(db, 'folder_learning_config', project, config)
            return config

    def projects(self):
        with self.runtime._transaction() as db:
            rows = db.execute("SELECT entity FROM lifecycle_events WHERE kind='folder_learning_config' GROUP BY entity").fetchall()
            return [r['entity'] for r in rows if self._config(db, r['entity'])['plan']['enabled']]

    def _jobs(self, db, project, limit=50):
        rows = db.execute("SELECT entity FROM lifecycle_events WHERE kind='folder_learning_job' AND json_extract(detail,'$.project')=? GROUP BY entity ORDER BY max(sequence) DESC LIMIT ?", (project, limit)).fetchall()
        return [self._last(db, 'folder_learning_job', r['entity']) for r in rows]

    def _pending_jobs(self, db, project, signature):
        # Filter latest state before bounding the batch, so history cannot hide queued books.
        rows = db.execute("""SELECT detail FROM lifecycle_events WHERE sequence IN
            (SELECT max(sequence) FROM lifecycle_events WHERE kind='folder_learning_job'
             AND json_extract(detail,'$.project')=? GROUP BY entity)
            AND json_extract(detail,'$.signature')=?
            AND json_extract(detail,'$.state') NOT IN ('completed','unknown','failed','stale')
            AND coalesce(json_extract(detail,'$.next_check'),0)<=?
            ORDER BY sequence LIMIT 50""", (project, signature, self.clock())).fetchall()
        return [json.loads(row['detail']) for row in rows]

    def status(self, project):
        self.intake._project(project)
        with self.runtime._transaction() as db:
            config = self._config(db, project)
            jobs = self._jobs(db, project)
            calls = db.execute('SELECT count(*),coalesce(sum(estimated_input),0) FROM skill_calls WHERE experiment_id=?', (config['profile_id'],)).fetchone()
            scan = self._last(db, 'folder_learning_scan', project)
        return {**config, 'jobs': jobs, 'scan': scan, 'topics': TOPICS, 'calls': calls[0], 'estimated_input': calls[1],
                'automatic_acceptance': False, 'requires_open_unlocked_app': True}

    def _enqueue(self, db, project, config, seen):
        key = digest(canonical([project, seen['content_hash'], config['signature']]))[:32]
        if not self._last(db, 'folder_learning_job', key):
            self.runtime._event(db, 'folder_learning_job', key, {'id': key, 'project': project,
                'snapshot_id': seen['snapshot_id'], 'title': seen['title'], 'signature': config['signature'],
                'state': 'queued' if config['plan']['remote_processing_allowed'] else 'local_only',
                'outline_job_id': None, 'outline_completed': 0, 'outline_total': 0,
                'learned_passages': 0, 'total_passages': 0, 'reason': '', 'content_hash': seen['content_hash']})

    def scan(self, project):
        self.intake._project(project)
        with self.runtime._transaction() as db:
            config = self._config(db, project)
            if not config['plan']['enabled']:
                return {'worked': False}
            previous = self._last(db, 'folder_learning_scan', project) or {}
            if previous.get('expires', 0) > self.clock():
                return {'worked': False}
            lease = {'id': uuid.uuid4().hex, 'expires': self.clock() + LEASE_SECONDS, 'at': self.clock(), 'reason': ''}
            self.runtime._event(db, 'folder_learning_scan', project, lease)
        imported = 0
        reads = 0
        try:
            plan = config['plan']
            directory = safe_directory(plan['directory'])
            if str(directory) != plan['directory']:
                raise LibraryError('目录位置已变化，请重新选择。')
            with os.scandir(directory) as entries:
                paths = []
                for i, entry in enumerate(entries):
                    if i >= MAX_ENTRIES:
                        raise LibraryError('目录超过两千个条目，请分文件夹处理。')
                    if entry.name.lower().endswith(('.txt', '.epub')):
                        paths.append(Path(entry.path))
            for path in sorted(paths):
                if reads >= 3:
                    break
                if path.is_symlink() or path.is_junction() or path.resolve().parent != directory or not path.is_file():
                    continue
                try:
                    stat = path.stat()
                except OSError:
                    lease['reason'] = '部分文件暂时无法读取，稍后重试。'
                    continue
                if stat.st_size > MAX_FILE_BYTES:
                    lease['reason'] = '部分文件超过 16 MiB，未导入；请分卷。'
                    continue
                key = digest(canonical([project, str(path)]))
                stamp = [stat.st_size, stat.st_mtime_ns, config['signature']]
                with self.runtime._transaction() as db:
                    if self._config(db, project) != config:
                        raise RevisionConflict('目录学习设置已变化，本次扫描停止。')
                    if self._last(db, 'folder_learning_scan', project)['id'] != lease['id'] or lease['expires'] <= self.clock():
                        raise RevisionConflict('扫描已过期，停止当前扫描。')
                    seen = self._last(db, 'folder_learning_file', key)
                    if not seen or seen['stamp'] != stamp:
                        self.runtime._event(db, 'folder_learning_file', key, {'stamp': stamp, 'observed': self.clock()})
                        continue
                    if seen.get('snapshot_id'):
                        self._enqueue(db, project, config, seen)
                        continue
                    if self.clock() - seen['observed'] < 2:
                        continue
                    if seen.get('error') and seen.get('retry_after', float('inf')) > self.clock():
                        lease['reason'] = seen['error']
                        continue
                try:
                    reads += 1
                    with path.open('rb') as stream:
                        opened = os.fstat(stream.fileno())
                        if (opened.st_ino, opened.st_dev) != (stat.st_ino, stat.st_dev):
                            continue
                        data = stream.read(MAX_FILE_BYTES + 1)
                    after = path.stat()
                    if len(data) > MAX_FILE_BYTES or (after.st_size, after.st_mtime_ns) != (stat.st_size, stat.st_mtime_ns):
                        continue
                    if path.is_symlink() or path.is_junction() or path.resolve().parent != directory:
                        raise LibraryError('文件路径发生变化，未导入。')
                    content_hash = hashlib.sha256(data).hexdigest()
                    with self.runtime._transaction() as db:
                        duplicate = self._last(db, 'folder_learning_content', digest(canonical([project, content_hash, config['signature']])))
                        if self._config(db, project) != config:
                            raise RevisionConflict('学习设置已变化。')
                    if duplicate:
                        seen.update(duplicate)
                    else:
                        request_id = digest(canonical([key, content_hash, config['signature']]))[:32]
                        receipt = self.intake.import_file(project, {'request_id': request_id, 'filename': path.name,
                            'content_base64': base64.b64encode(data).decode('ascii'), 'title': path.stem,
                            'source_key': 'folder-' + key, 'encoding': plan['encoding'], 'analysis_allowed': True,
                            'remote_processing_allowed': plan['remote_processing_allowed'], 'confirmed': True})
                        LocalCorpus(self.library, self.runtime).build(project, receipt['id'])
                        seen.update(snapshot_id=receipt['id'], title=path.stem, content_hash=content_hash)
                    with self.runtime._transaction() as db:
                        if self._config(db, project) != config:
                            raise RevisionConflict('学习设置已变化，未启动自动分析。')
                        if self._last(db, 'folder_learning_scan', project)['id'] != lease['id'] or lease['expires'] <= self.clock():
                            raise RevisionConflict('扫描已过期，保留已导入原件，不启动新任务。')
                        self.runtime._event(db, 'folder_learning_file', key, seen)
                        self.runtime._event(db, 'folder_learning_content', digest(canonical([project, content_hash, config['signature']])),
                            {k: seen[k] for k in ('snapshot_id', 'title', 'content_hash')})
                        self._enqueue(db, project, config, seen)
                    imported += 1
                except RevisionConflict:
                    raise
                except (LibraryError, ValueError, OSError) as exc:
                    seen['error'] = str(exc)[:500]
                    if isinstance(exc, OSError):
                        seen['retry_after'] = self.clock() + 60
                    with self.runtime._transaction() as db:
                        self.runtime._event(db, 'folder_learning_file', key, seen)
                    lease['reason'] = seen['error']
        except (LibraryError, ValueError, OSError) as exc:
            lease['reason'] = str(exc)[:500]
        finally:
            lease.update(expires=0, imported=imported)
            with self.runtime._transaction() as db:
                if self._last(db, 'folder_learning_scan', project)['id'] == lease['id']:
                    self.runtime._event(db, 'folder_learning_scan', project, lease)
        return {'worked': imported > 0, **lease}

    def _guard(self, project, config, policy, *, pending=True):
        with self.runtime._transaction() as db:
            current = self._config(db, project)
        if not current['plan']['enabled'] or current['signature'] != config['signature'] or current['profile_id'] != config['profile_id']:
            raise LibraryError('学习已暂停或设置已变化。')
        if policy is None:
            raise LibraryError('请先连接模型。')
        connection = policy.connections.status()
        if (connection.get('id'), connection.get('revision')) != (config['connection_id'], config['connection_revision']):
            raise LibraryError('模型连接已变化，请重新确认学习设置。')
        if pending and policy.status().get('pending'):
            raise LibraryError('账户有未结束请求，暂停新分析。')

    def _write_job(self, job):
        with self.runtime._transaction() as db:
            self.runtime._event(db, 'folder_learning_job', job['id'], job)

    def _learning_task(self, job, unit, state):
        nodes = state['checkpoints'][unit['id']]['output']['nodes']
        selected = []
        ranges = {}
        for node in nodes[:8]:
            candidate = {k: dict(v) for k, v in ranges.items()}
            for e in node['evidence']:
                span = candidate.setdefault(e['chapter_id'], {'chapter_id': e['chapter_id'], 'start': e['start'], 'end': e['end']})
                span['start'] = min(span['start'], e['start'])
                span['end'] = max(span['end'], e['end'])
            if len(candidate) <= 8 and sum(r['end'] - r['start'] for r in candidate.values()) <= 12000:
                ranges = candidate
                selected.append(node['id'])
        if unit['stage'] == 'extract':
            span = unit['scope'][0]
            ranges = {span['chapter_id']: {k: span[k] for k in ('chapter_id', 'start', 'end')}}
        if not ranges:
            span = unit['scope'][0]
            ranges = {span['chapter_id']: {'chapter_id': span['chapter_id'], 'start': span['start'], 'end': min(span['end'], span['start'] + 1000)}}
        task = {'snapshot_id': job['snapshot_id'], 'question': QUESTION + (' 本次是跨章总纲的有限证据复核，重点比较剧情、地图与副本的衔接；不可宣称覆盖未提供原文。' if unit['stage'] != 'extract' else ''),
                'ranges': list(ranges.values())}
        if selected:
            task['outline_reference'] = {'job_id': job['outline_job_id'], 'checkpoint_id': unit['checkpoint_id'], 'node_ids': selected}
        return task

    async def tick(self, project, policy, adapter):
        self.scan(project)
        with self.runtime._transaction() as db:
            config = self._config(db, project)
            if not config['plan']['enabled'] or not config['plan']['remote_processing_allowed']:
                return {'worked': False}
            jobs = self._pending_jobs(db, project, config['signature'])
        for job in jobs:
            if job['signature'] != config['signature'] or job['state'] in ('completed', 'unknown', 'failed', 'stale'):
                continue
            if job.get('next_check', 0) > self.clock():
                continue
            try:
                self._guard(project, config, policy)
                with self.runtime._transaction() as db:
                    if not LocalCorpus(self.library, self.runtime)._latest(db, project, job['snapshot_id']):
                        job.update(state='stale', reason='原文已有新版本；历史保留，新版另行学习。')
                if job['state'] == 'stale':
                    self._write_job(job)
                    continue
                if not job['outline_job_id']:
                    manifest, _ = self.intake.require_analysis(project, job['snapshot_id'], remote=True)
                    created = self.outlines.create(project, {'request_id': job['id'], 'snapshot_id': job['snapshot_id'],
                        'chapter_ids': [c.chapter_id for c in manifest.chapters], 'chunk_characters': config['plan']['chunk_characters'],
                        'model': config['plan']['model'], 'budget': config['plan']['budget'], 'confirmed': True})
                    job['outline_job_id'] = created['id']
                state = self.outlines.state(project, job['outline_job_id'])
                leaves = [t for t in state['tasks'] if t['stage'] == 'extract']
                root = next(t for t in state['tasks'] if t['id'] == state['root_unit'])
                study_units = [*leaves, root]
                with self.runtime._transaction() as db:
                    studied = {t['id'] for t in study_units if self._last(db, 'folder_learning_notes', digest(canonical([job['id'], t['id']]))) }
                unit = next((t for t in study_units if t['current'] and t['id'] not in studied), None)
                learning = unit is not None
                if unit is None:
                    unit = next((t for t in state['tasks'] if t['ready']), None)
                job.update(outline_completed=state['completed_units'], outline_total=state['total_units'],
                           learned_passages=len(studied), total_passages=len(study_units))
                if unit is None:
                    job.update(state='completed' if state['processing_complete'] and len(studied) == len(study_units) else 'waiting',
                               reason='已处理全部导入范围；自动知识仍待核对。' if state['processing_complete'] else '等待下层结果或来源复查。')
                    self._write_job(job)
                    continue
                operation = digest(canonical([job['id'], unit['id'], 'learning' if learning else 'outline']))
                with self.runtime._transaction() as db:
                    old = self._last(db, 'folder_learning_operation', operation)
                    if old:
                        if old['state'] == 'running' and old['expires'] > self.clock():
                            return {'worked': False}
                        job.update(state='unknown' if old['state'] == 'running' else 'failed', reason='该步骤已有执行记录，未自动重发；请在模型记录中核对。')
                        self.runtime._event(db, 'folder_learning_job', job['id'], job)
                        continue
                service = self.cases if learning else self.outlines
                if learning:
                    task = self._learning_task(job, unit, state)
                else:
                    task = {'job_id': job['outline_job_id'], 'unit_id': unit['id']}
                scope = service.prepare(project, task=task, model=config['plan']['model'], budget=config['plan']['budget'])
                with self.runtime._transaction() as db:
                    count, used = db.execute('SELECT count(*),coalesce(sum(max(estimated_input,coalesce(actual_input,0))),0) FROM skill_calls WHERE experiment_id=?', (config['profile_id'],)).fetchone()
                if count >= config['plan']['max_calls'] or used + scope.record['estimated_input_tokens'] > config['plan']['max_input_tokens']:
                    raise LibraryError('本轮学习额度已到上限，已完成结果保留；调整额度并重新确认后可开始新一轮。')
                operation_record = {'state': 'running', 'expires': self.clock() + LEASE_SECONDS, 'call_id': None}
                with self.runtime._transaction() as db:
                    if self._last(db, 'folder_learning_operation', operation):
                        return {'worked': False}
                    self.runtime._event(db, 'folder_learning_operation', operation, operation_record)
                try:
                    self._guard(project, config, policy)
                    execution = service.execution(scope, self.runtime, policy, adapter, profile_id=config['profile_id'], request_key=operation)
                    original_check = execution.scope_check
                    def guard():
                        self._guard(project, config, policy, pending=False)
                        original_check()
                    execution.scope_check = guard
                    operation_record['call_id'] = execution.call['id']
                    with self.runtime._transaction() as db:
                        self.runtime._event(db, 'folder_learning_operation', operation, operation_record)
                    async def consume():
                        final = None
                        async for event in execution.stream():
                            final = event
                        return final
                    final = await asyncio.wait_for(consume(), timeout=240)
                    if not final or not final.get('experiment_eligible'):
                        raise LibraryError('这一步未得到完整有效的结果，未自动重试。')
                    self._guard(project, config, policy, pending=False)
                    _, result = service.result(project, execution.call['id'])
                    if learning:
                        with self.runtime._transaction() as db:
                            self.runtime._event(db, 'folder_learning_notes', digest(canonical([job['id'], unit['id']])),
                                {'project': project, 'job_id': job['id'], 'snapshot_id': job['snapshot_id'], 'unit_id': unit['id'],
                                 'call_id': execution.call['id'], 'title': job['title'], 'quality_status': 'candidate'})
                    else:
                        self.outlines.save(project, job['outline_job_id'], {'request_id': operation[:32], 'unit_id': unit['id'],
                            'expected_previous': unit['checkpoint_id'], 'call_id': execution.call['id'], 'output': result['output'],
                            'note': '自动保存的研究候选，未经作者回读确认。', 'confirmed': True})
                    operation_record['state'] = 'completed'
                    job.update(state='processing', reason='已保存一个片段，等待下一步。', next_check=0)
                except (LibraryError, SkillError, AuthFailure, ValueError, TimeoutError) as exc:
                    operation_record['state'] = 'unknown' if operation_record['call_id'] else 'failed'
                    job.update(state='unknown' if operation_record['call_id'] else 'failed', reason=str(exc)[:500])
                finally:
                    with self.runtime._transaction() as db:
                        self.runtime._event(db, 'folder_learning_operation', operation, operation_record)
                self._write_job(job)
                return {'worked': True}
            except (LibraryError, SkillError, AuthFailure, ValueError) as exc:
                job.update(state='waiting', reason=str(exc)[:500], next_check=self.clock() + 60)
                self._write_job(job)
        return {'worked': False}

    def knowledge(self, project, offset=0, topic='all'):
        self.intake._project(project)
        if offset < 0 or topic not in ('all', 'other', *TOPICS):
            raise LibraryError('知识筛选范围无效。')
        with self.runtime._transaction() as db:
            rows = db.execute("SELECT detail FROM lifecycle_events WHERE kind='folder_learning_notes' AND json_extract(detail,'$.project')=? ORDER BY sequence DESC LIMIT 20 OFFSET ?", (project, offset)).fetchall()
            total = db.execute("SELECT count(*) FROM lifecycle_events WHERE kind='folder_learning_notes' AND json_extract(detail,'$.project')=?", (project,)).fetchone()[0]
        items = []
        for row in rows:
            note = json.loads(row['detail'])
            _, output = self.cases.result(project, note['call_id'], current=False)
            active = True
            try:
                self.cases.result(project, note['call_id'])
                with self.runtime._transaction() as db:
                    active = LocalCorpus(self.library, self.runtime)._latest(db, project, note['snapshot_id'])
            except (LibraryError, SkillError, ValueError):
                active = False
            for case in output['output']['cases']:
                category = case['id'].split('-', 1)[0]
                category = category if category in TOPICS else 'other'
                if topic in ('all', category):
                    items.append({**note, 'active': active, 'topic': category, 'case': case})
        return {'items': items, 'total_groups': total, 'offset': offset, 'page_size': 20}
