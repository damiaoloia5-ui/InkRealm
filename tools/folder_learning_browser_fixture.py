"""Synthetic completed learning workspace. No provider account or network generation."""
import asyncio
import json
from pathlib import Path
import sys
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import httpx
import uvicorn
from engine.folder_learning import FolderLearning, FolderPlan
from engine.library import Library
from engine.model_adapter import SubscriptionTextAdapter
from engine.secure_storage import create_vault
from engine.skill_registry import SkillRegistry, canonical
from engine.skill_runtime import SkillRuntime
from tests.test_skill_execution import SubscriptionPolicyFixture, StreamFixture
from tests.test_source_outlines import output

root = Path('.cache/folder-learning-fixture-' + uuid.uuid4().hex).resolve()
source = Path('.cache/folder-learning-source-' + uuid.uuid4().hex).resolve()
source.mkdir()
(source/'地图与副本合成样例.txt').write_text('第一章 山门\n她把地图摊开，指向山门。\n第二章 副本\n门内的规则是交出信件才能通行。', encoding='utf-8')
create_vault(root, 'smoke-fixture-password-2026' if '--seed-only' in sys.argv else 'fixture-only-author-browser-password')
library = Library(root/'formal-library'); project = library.create_project('文件夹学习 · 合成验收')
runtime = SkillRuntime(root/'formal-runtime'); registry = SkillRegistry(Path(__file__).resolve().parents[1])
now = [time.time()]
service = FolderLearning(library, runtime, registry, clock=lambda: now[0])
policy = SubscriptionPolicyFixture()
policy.status = lambda: {'id': 'fixture-account', 'revision': 1, 'models': [{'id': 'fixture-model'}]}
plan = FolderPlan(enabled=True, directory=str(source), analysis_allowed=True, remote_processing_allowed=True, model='fixture-model').model_dump()
service.save(project, {'request_id':uuid.uuid4().hex, 'expected_revision':0, 'plan':plan, 'confirmed':True}, policy)
service.scan(project); now[0] += 3; service.scan(project)
basis = {}
def capture(method):
    def prepare(*args, **kwargs):
        value = method(*args, **kwargs); basis['inputs'] = value.record['inputs']; return value
    return prepare
service.outlines.prepare = capture(service.outlines.prepare)
service.cases.prepare = capture(service.cases.prepare)
def send(request):
    inputs = basis['inputs']
    if 'unit_id' in inputs:
        result = output(inputs)
    else:
        e = inputs['excerpts'][0]; quote = e['text'][:60]
        result = {'snapshot_id':inputs['snapshot_id'], 'coverage':'selected_excerpts_only', 'cases':[
            {'id':topic+'-fixture', 'observation':'角色面对明确的空间或通行条件。', 'interpretation':'合成验收结论，不代表真实文学分析。',
             'mechanism':mechanism, 'applicable_context':['存在通行目标与障碍的场景'], 'genre_scope':['合成样例'],
             'counterexample':'没有目标或代价的场景不应强套。', 'unknowns':['未验证读者体验'],
             'evidence':[{'chapter_id':e['chapter_id'],'chapter_hash':e['chapter_hash'],'start':e['start'],'end':e['start']+len(quote),'exact_quote':quote}]}
            for topic,mechanism in [('map','让地图路线服务角色目标'),('dungeon','以通行规则连接目标与代价')]]}
    return httpx.Response(200, headers={'content-type':'text/event-stream'}, stream=StreamFixture(canonical(result)))
adapter = SubscriptionTextAdapter(transport=httpx.MockTransport(send))
for _ in range(20):
    asyncio.run(service.tick(project, policy, adapter))
    if service.status(project)['jobs'][0]['state'] == 'completed': break
if service.status(project)['jobs'][0]['state'] != 'completed': raise RuntimeError(service.status(project)['jobs'])
service.control(project, {'expected_revision':service.status(project)['revision'], 'enabled':False})
if '--reviewed' in sys.argv:
    note = service.knowledge(project, topic='map')['items'][0]
    service.cases.accept(project, {'request_id':uuid.uuid4().hex, 'call_id':note['call_id'],
        'selected_ids':[note['case']['id']], 'review_note':'合成验收的人工回读示例', 'confirmed':True})
Path('.cache/folder-learning-fixture.json').write_text(json.dumps({'root':str(root),'source':str(source),'project':project}),encoding='utf-8')
print('Synthetic learning candidates ready; no real provider used.', flush=True)
if '--seed-only' in sys.argv:
    raise SystemExit(0)
from engine.secure_app import create_secure_app
uvicorn.run(create_secure_app(root, 'fixture-author-browser', 53632), host='127.0.0.1', port=53632, log_level='warning')
