"""Local experiment admission ledger. Manuscript acceptance remains a separate owner."""
from contextlib import contextmanager
import json
from pathlib import Path
import re
from engine import database as sqlite3
import time
import uuid

from engine.skill_registry import SkillRegistry, SkillError, canonical, digest
from engine.skill_prompt import build_skill_request
from engine.skill_outputs import OUTPUT_CONTRACTS

APP_ID = 0x4952534b
DDL = [
    '''CREATE TABLE skill_versions (key TEXT PRIMARY KEY, skill_id TEXT NOT NULL, version TEXT NOT NULL,
       bundle_hash TEXT NOT NULL, contract_hash TEXT NOT NULL, snapshot TEXT NOT NULL,
       activation TEXT NOT NULL CHECK(activation IN ('candidate','experimental','default','disabled')),
       engineering TEXT NOT NULL, evaluation TEXT NOT NULL, epoch INTEGER NOT NULL)''',
    '''CREATE TABLE experiments (id TEXT PRIMARY KEY, project_id TEXT NOT NULL, configuration TEXT NOT NULL,
       active INTEGER NOT NULL, revision INTEGER NOT NULL, created REAL NOT NULL)''',
    '''CREATE TABLE skill_calls (id TEXT PRIMARY KEY, experiment_id TEXT NOT NULL REFERENCES experiments(id),
       request_key TEXT NOT NULL, run_id TEXT NOT NULL, skill_key TEXT NOT NULL REFERENCES skill_versions(key),
       binding TEXT NOT NULL, state TEXT NOT NULL, estimated_input INTEGER NOT NULL,
       actual_input INTEGER, admission TEXT NOT NULL, created REAL NOT NULL,
       UNIQUE(experiment_id,request_key))''',
    '''CREATE TABLE lifecycle_events (sequence INTEGER PRIMARY KEY AUTOINCREMENT,
       kind TEXT NOT NULL, entity TEXT NOT NULL, detail TEXT NOT NULL, created REAL NOT NULL)''',
    '''CREATE TRIGGER lifecycle_no_update BEFORE UPDATE ON lifecycle_events
       BEGIN SELECT RAISE(ABORT,'immutable lifecycle event'); END''',
    '''CREATE TRIGGER lifecycle_no_delete BEFORE DELETE ON lifecycle_events
       BEGIN SELECT RAISE(ABORT,'immutable lifecycle event'); END''',
]


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', value):
        raise SkillError('运行标识无效。')
    return value


def bounded_int(value, maximum):
    if type(value) is not int or not 1 <= value <= maximum:
        raise SkillError('实验预算必须为范围内的正整数。')
    return value


class SkillRuntime:
    def __init__(self, directory):
        self.directory = Path(directory).resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / 'skill-runtime.sqlite3'
        with self._transaction(initialize=True) as db:
            app_id = db.execute('PRAGMA application_id').fetchone()[0]
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if app_id == 0 and version == 0 and not db.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone():
                for sql in DDL:
                    db.execute(sql)
                db.execute(f'PRAGMA application_id={APP_ID}')
                db.execute('PRAGMA user_version=1')
            elif app_id != APP_ID or version != 1:
                raise SkillError('Skill 运行库格式不受支持；未自动改写或迁移。')

    @contextmanager
    def _transaction(self, initialize=False):
        if not initialize and not self.path.is_file():
            raise SkillError('Skill 运行库已丢失，不能静默重建授权。')
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute('PRAGMA foreign_keys=ON')
            db.execute('PRAGMA synchronous=FULL')
            db.execute('PRAGMA trusted_schema=OFF')
            db.execute('BEGIN IMMEDIATE')
            if not initialize and (db.execute('PRAGMA application_id').fetchone()[0] != APP_ID or db.execute('PRAGMA user_version').fetchone()[0] != 1):
                raise SkillError('Skill 运行库版本已变化。')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def _event(self, db, kind, entity, detail):
        db.execute('INSERT INTO lifecycle_events(kind,entity,detail,created) VALUES (?,?,?,?)',
                   (kind, entity, canonical(detail), time.time()))

    def register(self, registry):
        # Re-read current package files. Static validation never changes evaluation status.
        fresh = SkillRegistry(registry.root)
        records = []
        for skill in fresh.skills:
            spec = skill.spec
            inputs = {key:[] if key == 'author_constraints' else 'engineering-check' for key in spec['required_inputs']}
            if spec['id']=='story-workshop':
                from engine.workshop_contract import engineering_input
                inputs=engineering_input()
            if 'text_type' in inputs:
                inputs['text_type']='essay'
            if spec['id'] in ('title-generate','synopsis-generate'):
                from engine.copy_contract import engineering_input
                inputs=engineering_input(spec['id'].removesuffix('-generate'))
            if spec['id']=='scene-draft':
                from engine.scene_draft import engineering_input
                inputs=engineering_input()
            if spec['id']=='corpus-research':
                from engine.research_contract import engineering_input
                inputs=engineering_input()
            if spec['id'] in ('source-outline-extract','source-continuity-track'):
                from engine.outline_contract import engineering_input
                inputs=engineering_input()
            context = fresh.prepare(spec['compatible_task_types'][0], inputs)
            build_skill_request(fresh, context, 'engineering-check')
            contract_hash = digest(canonical(OUTPUT_CONTRACTS[spec['id']].model_json_schema()))
            key = digest(canonical({'bundle_hash':skill.bundle_hash,'contract_hash':contract_hash,'runtime_version':'0.1.0'}))
            records.append((key, skill, contract_hash))
        with self._transaction() as db:
            for key, skill, contract_hash in records:
                if db.execute('SELECT 1 FROM skill_versions WHERE key=?', (key,)).fetchone():
                    continue
                db.execute('INSERT INTO skill_versions VALUES (?,?,?,?,?,?,?,?,?,?)',
                    (key, skill.spec['id'], skill.spec['version'], skill.bundle_hash, contract_hash,
                     canonical(skill.record()), 'candidate', 'passed_static_checks', 'not_run', 0))
                self._event(db, 'candidate_imported', key, {'origin_catalog':'0.1.0','catalog_hash':fresh.catalog_hash})
        return self.versions()

    def versions(self):
        with self._transaction() as db:
            return [dict(row) for row in db.execute('SELECT key,skill_id,version,bundle_hash,contract_hash,activation,engineering,evaluation,epoch FROM skill_versions ORDER BY skill_id,key')]

    def authorize(self, registry, *, project_id, task_types, models, skill_keys, max_calls, max_input_tokens, confirmed=False, release_id=None):
        if confirmed is not True:
            raise SkillError('实验配置需要作者明确选择一次。')
        identifier(project_id)
        for values in (task_types, models, skill_keys):
            if not isinstance(values, list) or not 1 <= len(values) <= 64:
                raise SkillError('实验范围必须为非空、不重复的列表。')
            for value in values:
                identifier(value)
            if len(set(values)) != len(values):
                raise SkillError('实验范围不允许重复。')
        bounded_int(max_calls, 1000)
        bounded_int(max_input_tokens, 10000000)
        registered = self.register(registry)
        fresh = SkillRegistry(registry.root)
        selected = [row for row in registered if row['key'] in skill_keys]
        current_bundles = {skill.bundle_hash for skill in fresh.skills}
        if len(selected) != len(skill_keys) or any(row['bundle_hash'] not in current_bundles for row in selected):
            raise SkillError('实验引用的 Skill 版本不属于当前已检查资产。')
        selected_ids = {row['skill_id'] for row in selected}
        for task in task_types:
            if not {skill.spec['id'] for skill in fresh.select(task)}.issubset(selected_ids):
                raise SkillError('实验任务未覆盖全部所需 Skill。')
        with self._transaction() as db:
            release = self._release(db, release_id) if release_id else None
            if release:
                scope = release['scope']
                if (scope['project_id'] != project_id or task_types != [scope['task_type']] or models != [scope['model']] or
                    skill_keys != [scope['skill_key']] or scope['catalog_hash'] != fresh.catalog_hash or scope['sources_hash'] != fresh.sources_hash):
                    raise SkillError('默认授权不能超出已发布的作品、技能、任务和模型范围。')
            epochs = {}
            for key in skill_keys:
                row = db.execute('SELECT * FROM skill_versions WHERE key=?', (key,)).fetchone()
                if row['activation'] == 'disabled':
                    raise SkillError('已停用包须显式重新检查恢复为候选，再建立新授权。')
                if row['activation'] == 'candidate':
                    db.execute("UPDATE skill_versions SET activation='experimental',epoch=epoch+1 WHERE key=?", (key,))
                    self._event(db, 'experimental_enabled', key, {'evaluation':'not_run'})
                epochs[key] = db.execute('SELECT epoch FROM skill_versions WHERE key=?',(key,)).fetchone()[0]
            profile_id = uuid.uuid4().hex
            configuration = {'task_types':task_types,'models':models,'skill_keys':skill_keys,'skill_epochs':epochs,
                'max_calls':max_calls,'max_input_tokens':max_input_tokens,'allowed_tools':[],
                'catalog_hash':fresh.catalog_hash,'sources_hash':fresh.sources_hash}
            if release_id: configuration['release_id'] = release_id
            db.execute('INSERT INTO experiments VALUES (?,?,?,?,?,?)', (profile_id,project_id,canonical(configuration),1,0,time.time()))
            self._event(db, 'experiment_authorized', profile_id, {'project_id':project_id,'configuration':configuration})
        return profile_id

    def disable(self, key):
        with self._transaction() as db:
            row = db.execute('SELECT * FROM skill_versions WHERE key=?',(key,)).fetchone()
            if not row:
                raise SkillError('Skill 版本不存在。')
            if row['activation'] != 'disabled':
                db.execute("UPDATE skill_versions SET activation='disabled',epoch=epoch+1 WHERE key=?",(key,))
                self._event(db,'skill_disabled',key,{})

    def reinstate_candidate(self, registry, key, *, confirmed=False):
        if confirmed is not True:
            raise SkillError('恢复 Skill 需明确确认。')
        rows = self.register(registry)
        current = {skill.bundle_hash for skill in SkillRegistry(registry.root).skills}
        if not any(row['key']==key and row['bundle_hash'] in current for row in rows):
            raise SkillError('原 Skill 内容或契约已变化。')
        with self._transaction() as db:
            row = db.execute('SELECT activation FROM skill_versions WHERE key=?',(key,)).fetchone()
            if row['activation'] != 'disabled':
                raise SkillError('只允许从已停用状态重新检查。')
            db.execute("UPDATE skill_versions SET activation='candidate',epoch=epoch+1 WHERE key=?",(key,))
            self._event(db,'candidate_reinstated',key,{'previous_authorizations':'invalidated'})

    def stop_experiment(self, profile_id):
        with self._transaction() as db:
            if not db.execute('SELECT 1 FROM experiments WHERE id=?',(profile_id,)).fetchone():
                raise SkillError('实验配置不存在。')
            db.execute('UPDATE experiments SET active=0,revision=revision+1 WHERE id=?',(profile_id,))
            self._event(db,'experiment_stopped',profile_id,{})

    def _admission(self, db, profile_id, key, project_id, task_type, model):
        profile = db.execute('SELECT * FROM experiments WHERE id=?',(profile_id,)).fetchone()
        skill = db.execute('SELECT * FROM skill_versions WHERE key=?',(key,)).fetchone()
        if not profile or not skill or not profile['active'] or profile['project_id'] != project_id:
            raise SkillError('实验授权不存在、已停用或作品不匹配。')
        config = json.loads(profile['configuration'])
        if (key not in config['skill_keys'] or task_type not in config['task_types'] or model not in config['models'] or
                skill['activation'] not in ('experimental','default') or skill['engineering'] != 'passed_static_checks' or
                config['skill_epochs'][key] != skill['epoch']):
            raise SkillError('Skill 状态、版本或任务/模型超出实验授权。')
        if config.get('release_id'):
            scope = self._release(db, config['release_id'])['scope']
            if (scope['project_id'],scope['skill_key'],scope['task_type'],scope['model']) != (project_id,key,task_type,model):
                raise SkillError('任务超出默认发布范围。')
        return profile, skill, config

    def _release(self, db, release_id, *, required=True):
        row = db.execute("SELECT detail FROM lifecycle_events WHERE entity=? AND kind='skill_default_published'",(release_id,)).fetchone()
        if row and not db.execute("SELECT 1 FROM lifecycle_events WHERE entity=? AND kind='skill_default_withdrawn'",(release_id,)).fetchone():
            release = json.loads(row['detail']); scope = release['scope']
            version = db.execute('SELECT activation,epoch,engineering FROM skill_versions WHERE key=?',(scope['skill_key'],)).fetchone()
            if version and version['activation']=='default' and version['epoch']==scope['skill_epoch'] and version['engineering']=='passed_static_checks':
                return release
        if required: raise SkillError('默认发布不存在、已撤回或技能版本已失效。')
        return None

    def _release_context(self, db, config, context):
        if config.get('release_id'):
            scope = self._release(db, config['release_id'])['scope']
            compatible=(context.record['inputs'].get('plan_version_id') in scope.get('plan_version_ids',[]) if scope['task_type']=='scene_draft'
                else context.record['inputs'].get('text_type') in scope['text_types'])
            if (not compatible or
                context.record['catalog_hash'] != scope['catalog_hash'] or context.record['sources_hash'] != scope['sources_hash']):
                raise SkillError('规划版本、体裁或技能资产不在这份默认发布证据范围内。')

    def reserve(self, registry, context, *, profile_id, project_id, model, run_id, request_key, estimated_input):
        registry.verify_current(context)
        identifier(run_id); identifier(request_key); identifier(project_id); identifier(model)
        bounded_int(estimated_input,10000000)
        record = context.record
        request = build_skill_request(registry,context,model)
        if len(record['skills']) != 1:
            raise SkillError('一个角色调用只能选择一个 Skill。')
        snapshot = record['skills'][0]
        contract_hash = digest(canonical(OUTPUT_CONTRACTS[snapshot['id']].model_json_schema()))
        key = digest(canonical({'bundle_hash':snapshot['bundle_hash'],'contract_hash':contract_hash,'runtime_version':'0.1.0'}))
        binding = digest(canonical([context.sha256,request.fingerprint,project_id,model,run_id,estimated_input]))
        with self._transaction() as db:
            profile, skill, config = self._admission(db,profile_id,key,project_id,record['task_type'],model)
            self._release_context(db,config,context)
            if config['catalog_hash'] != record['catalog_hash'] or config['sources_hash'] != record['sources_hash']:
                raise SkillError('注册表或来源变化，实验授权需重新建立。')
            old = db.execute('SELECT * FROM skill_calls WHERE experiment_id=? AND request_key=?',(profile_id,request_key)).fetchone()
            if old:
                if old['binding'] != binding:
                    raise SkillError('重复请求标识的输入发生变化。')
                return dict(old)
            calls = db.execute("SELECT * FROM skill_calls WHERE experiment_id=? AND state!='cancelled_before_dispatch'",(profile_id,)).fetchall()
            if any(row['state'] in ('reserved','preparing','dispatched','outcome_unknown') for row in calls):
                raise SkillError('实验还有未结束/未知调用，需先处理。')
            if len(calls) >= config['max_calls'] or sum(max(row['estimated_input'],row['actual_input'] or 0) for row in calls)+estimated_input > config['max_input_tokens']:
                raise SkillError('实验总调用或输入预算已用尽。')
            run_calls = db.execute("""SELECT count(*) FROM skill_calls c JOIN experiments e ON c.experiment_id=e.id
                WHERE e.project_id=? AND c.run_id=? AND c.skill_key=? AND c.state!='cancelled_before_dispatch'""",
                (project_id,run_id,key)).fetchone()[0]
            if run_calls >= snapshot['max_calls_per_run']:
                raise SkillError('本轮 Skill 调用已达到包声明的上限。')
            admission = {'project_id':project_id,'task_type':record['task_type'],'model':model,
                         'profile_revision':profile['revision'],'skill_epoch':skill['epoch'],
                         'context_hash':context.sha256, 'request_hash':request.fingerprint}
            if config.get('release_id'): admission['release_id'] = config['release_id']
            call_id = uuid.uuid4().hex
            db.execute('INSERT INTO skill_calls VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                (call_id,profile_id,request_key,run_id,key,binding,'reserved',estimated_input,None,canonical(admission),time.time()))
            self._event(db,'call_reserved',call_id,admission)
            return dict(db.execute('SELECT * FROM skill_calls WHERE id=?',(call_id,)).fetchone())

    def claim_execution(self, registry, context, call_id, request_hash):
        registry.verify_current(context)
        with self._transaction() as db:
            call = db.execute('SELECT * FROM skill_calls WHERE id=?',(call_id,)).fetchone()
            if not call or call['state'] != 'reserved':
                raise SkillError('该预留已被消费，不能启动另一个执行器。')
            admission = json.loads(call['admission'])
            if admission['context_hash'] != context.sha256 or admission['request_hash'] != request_hash:
                raise SkillError('执行输入与预留不一致。')
            owner = uuid.uuid4().hex
            admission['execution_owner'] = owner
            db.execute("UPDATE skill_calls SET state='preparing',admission=? WHERE id=?",(canonical(admission),call_id))
            self._event(db,'execution_prepared',call_id,{'context':context.record,'request_hash':request_hash})
            return owner

    def dispatch(self, registry, context, call_id, *, owner=None):
        registry.verify_current(context)
        with self._transaction() as db:
            call = db.execute('SELECT * FROM skill_calls WHERE id=?',(call_id,)).fetchone()
            if not call or call['state'] not in ('reserved','preparing'):
                raise SkillError('Skill 调用不是可派发预留。')
            admission = json.loads(call['admission'])
            if call['state']=='preparing' and admission.get('execution_owner') != owner:
                raise SkillError('调用预留属于另一个执行器。')
            profile, skill, config = self._admission(db,call['experiment_id'],call['skill_key'],
                admission['project_id'],admission['task_type'],admission['model'])
            self._release_context(db,config,context)
            if (context.sha256 != admission['context_hash'] or profile['revision'] != admission['profile_revision'] or
                    skill['epoch'] != admission['skill_epoch']):
                raise SkillError('预留之后上下文或授权已变化。')
            db.execute("UPDATE skill_calls SET state='dispatched' WHERE id=?",(call_id,))
            self._event(db,'call_dispatched',call_id,{})

    def finish(self, call_id, outcome, *, actual_input=None):
        if outcome not in ('completed','failed','incomplete','outcome_unknown','cancelled_before_dispatch'):
            raise SkillError('未知 Skill 调用终态。')
        if actual_input is not None and (type(actual_input) is not int or actual_input < 0):
            raise SkillError('实际输入用量必须为非负整数或未知。')
        with self._transaction() as db:
            call = db.execute('SELECT * FROM skill_calls WHERE id=?',(call_id,)).fetchone()
            if not call or call['state'] not in ('reserved','preparing','dispatched') or ((call['state'] in ('reserved','preparing')) != (outcome=='cancelled_before_dispatch')):
                raise SkillError('Skill 调用状态与终态不匹配。')
            db.execute('UPDATE skill_calls SET state=?,actual_input=? WHERE id=?',(outcome,actual_input,call_id))
            self._event(db,'call_finished',call_id,{'outcome':outcome,'actual_input':actual_input})

    def acknowledge_interrupted(self, call_id, *, confirmed=False):
        if confirmed is not True:
            raise SkillError('需明确确认中断结果和用量未知，不会重发。')
        with self._transaction() as db:
            call = db.execute('SELECT state FROM skill_calls WHERE id=?',(call_id,)).fetchone()
            if not call or call['state'] not in ('reserved','preparing','dispatched','outcome_unknown'):
                raise SkillError('不存在可确认的中断调用。')
            state = 'cancelled_before_dispatch' if call['state'] in ('reserved','preparing') else 'unknown_acknowledged'
            db.execute('UPDATE skill_calls SET state=? WHERE id=?',(state,call_id))
            self._event(db,'interruption_acknowledged',call_id,{'state':state})

    def result_eligible(self, registry, context, call_id):
        registry.verify_current(context)
        with self._transaction() as db:
            call = db.execute('SELECT * FROM skill_calls WHERE id=?',(call_id,)).fetchone()
            if not call or call['state'] != 'completed':
                return False
            if db.execute("SELECT 1 FROM lifecycle_events WHERE entity=? AND kind='workflow_stale' LIMIT 1",(call_id,)).fetchone():
                return False
            admission = json.loads(call['admission'])
            try:
                profile, skill, _ = self._admission(db,call['experiment_id'],call['skill_key'],
                    admission['project_id'],admission['task_type'],admission['model'])
            except SkillError:
                return False
            return (context.sha256 == admission['context_hash'] and profile['revision'] == admission['profile_revision'] and
                    skill['epoch'] == admission['skill_epoch'])

    def publish_default(self, *args, **kwargs):
        raise SkillError('默认发布必须使用 SkillPublication 的完整证据事务；直接声明评价通过或模型自评不能替代。')

    def checkpoint(self, call_id, *, owner, kind, payload):
        if kind not in ('output_chunk','output_checked','output_rejected','execution_link','workflow_scope','workflow_stale'):
            raise SkillError('未知执行记录种类。')
        encoded = canonical(payload)
        if len(encoded.encode('utf-8')) > 2_000_000:
            raise SkillError('执行记录超出上限。')
        with self._transaction() as db:
            call = db.execute('SELECT * FROM skill_calls WHERE id=?',(call_id,)).fetchone()
            if not call or json.loads(call['admission']).get('execution_owner') != owner:
                raise SkillError('执行记录归属不匹配。')
            self._event(db,kind,call_id,payload)

    def execution_record(self, call_id):
        with self._transaction() as db:
            call = db.execute('SELECT * FROM skill_calls WHERE id=?',(call_id,)).fetchone()
            if not call:
                raise SkillError('执行记录不存在。')
            events = [{'kind':row['kind'],'detail':json.loads(row['detail'])} for row in
                db.execute('SELECT kind,detail FROM lifecycle_events WHERE entity=? ORDER BY sequence',(call_id,))]
            return {'call':dict(call), 'events':events, 'automatic_replay':False, 'acceptance_allowed':False}
