"""Predeclared detector pairs attached to reading outcomes, never combined into a quality score."""
import json
from typing import Annotated

from pydantic import Field

from engine.detection_evidence import Contract
from engine.detection_attempts import DetectionAttempts
from engine.evaluation import EvaluationStore
from engine.library import LibraryError, RevisionConflict
from engine.memory_contract import Id
from engine.skill_registry import canonical, digest


class DetectionPair(Contract):
    request_id: Id
    outcome_id: Id
    original_group_id: Id
    candidate_group_id: Id
    note: Annotated[str, Field(min_length=1, max_length=4000)]
    confirmed: bool


class EvaluationDetection:
    def __init__(self, library, runtime):
        self.library, self.runtime = library, runtime
        self.evaluations=EvaluationStore(library,runtime)
        self.detection=DetectionAttempts(library)

    def bind(self, project, study_id, request):
        req=DetectionPair.model_validate(request);payload=req.model_dump()
        if not req.confirmed: raise LibraryError('请确认两份稿件在检测开始前固定配对。')
        if req.original_group_id==req.candidate_group_id: raise LibraryError('原稿与候选不能共用同一个检测计划。')
        # Same lock order as evaluation outcomes: runtime, then manuscript database.
        with self.runtime._transaction() as db, self.library.connection() as manuscript:
            manuscript.execute('BEGIN IMMEDIATE')
            study,events=self.evaluations._study(db,project,study_id)
            if self.evaluations._retry(events,payload): return {'id':req.request_id}
            outcome=next((e['detail'] for e in events if e['kind']=='evaluation_outcome' and e['detail']['request']['request_id']==req.outcome_id),None)
            if not outcome or outcome['request']['status']!='completed': raise LibraryError('检测对照须关联完整的原稿/候选阅读样本。')
            sample=next(s for s in study['request']['samples'] if s['id']==outcome['request']['sample_id'])
            sources=[study['sources'][sample['id']],outcome['candidate']]
            groups=[self.detection._group(manuscript,project,g) for g in (req.original_group_id,req.candidate_group_id)]
            for group,source,version in zip(groups,sources,(sample['version_id'],outcome['request']['candidate_version_id'])):
                plan=group['payload']
                if (plan['document_id']!=sample['document_id'] or plan['version_id']!=version or plan['source_hash']!=source['source_hash']):
                    raise LibraryError('检测计划与固定阅读样本的正文版本或 hash 不匹配。')
                if plan['scope']!='full_document': raise LibraryError('成对实验当前要求两份完整稿件，片段结果不能替代全文对照。')
                if manuscript.execute('SELECT 1 FROM detection_attempts WHERE group_id=?',(group['id'],)).fetchone():
                    raise LibraryError('检测已经登记开始，不能事后补选为预登记对照。')
            fields=('provider','endpoint','provider_version','goals','scope','max_attempts','max_cost_minor','currency')
            configuration={key:groups[0]['payload'][key] for key in fields}
            if configuration!={key:groups[1]['payload'][key] for key in fields}:
                raise LibraryError('两侧检测服务、指标口径、目标、次数或费用上限不一致。')
            key=digest(canonical([req.outcome_id,configuration['provider'],configuration['endpoint'],configuration['provider_version']]))
            if any(e['kind']=='evaluation_detection_pair' and e['detail']['pair_key']==key for e in events):
                raise RevisionConflict('该样本和服务已固定一组检测对照，不能换组挑选更好结果。')
            for row in db.execute("SELECT detail FROM lifecycle_events WHERE kind='evaluation_detection_pair'"):
                old=json.loads(row['detail'])['request']
                if {req.original_group_id,req.candidate_group_id}.intersection((old['original_group_id'],old['candidate_group_id'])):
                    raise LibraryError('同一检测计划不能重复充作独立对照。')
            self.runtime._event(db,'evaluation_detection_pair',study_id,{'request':payload,'pair_key':key,'configuration':configuration,
                'group_fingerprints':[g['fingerprint'] for g in groups]})
            return {'id':req.request_id}

    def options(self, project, study_id):
        with self.runtime._transaction() as db, self.library.connection() as manuscript:
            study,events=self.evaluations._study(db,project,study_id)
            versions={s['version_id'] for s in study['request']['samples']}
            versions.update(e['detail']['request']['candidate_version_id'] for e in events if e['kind']=='evaluation_outcome' and e['detail']['request']['status']=='completed')
            used_groups=set()
            for row in db.execute("SELECT detail FROM lifecycle_events WHERE kind='evaluation_detection_pair'"):
                binding=json.loads(row['detail'])['request']
                used_groups.update((binding['original_group_id'],binding['candidate_group_id']))
            result=[]
            for row in manuscript.execute('SELECT * FROM detection_groups WHERE project_id=? ORDER BY rowid DESC LIMIT 200',(project,)):
                p=json.loads(row['payload'])
                if p['version_id'] not in versions or row['id'] in used_groups: continue
                used=manuscript.execute('SELECT count(*) FROM detection_attempts WHERE group_id=?',(row['id'],)).fetchone()[0]
                result.append({'id':row['id'],'version_id':p['version_id'],'provider':p['provider'],'endpoint':p['endpoint'],
                    'scope':p['scope'],'attempts_started':used,'max_attempts':p['max_attempts']})
            return result

    def report(self, project, study_id):
        with self.runtime._transaction() as db, self.library.connection() as manuscript:
            manuscript.execute('BEGIN')
            _,events=self.evaluations._study(db,project,study_id)
            pairs=[]
            for event in events:
                if event['kind']!='evaluation_detection_pair': continue
                pair=event['detail'];request=pair['request'];arms={}
                for side,field in (('original','original_group_id'),('candidate','candidate_group_id')):
                    group=self.detection._group(manuscript,project,request[field])
                    state=self.detection._state(manuscript,project,group)
                    for attempt in state['attempts']:
                        attempt['reports']=[]
                        for report_id in (attempt['outcome'] or {}).get('report_ids',[]):
                            report=self.detection.reports._record(manuscript,project,report_id)
                            mapping=report['payload']['mapping'];current=report['current_result']
                            attempt['reports'].append({'id':report_id,'version_id':report['version_id'],'source_hash':report['source_hash'],
                                'metric':mapping['metric'],'field_path':mapping['field_path'],'unit':mapping['unit'],
                                'value':current.get('field_value'),'status':current['status'],'current_goal_result':current['goal_result']})
                    arms[side]={'group_id':group['id'],'counts':state['counts'],'total_attempts':state['total_attempts'],
                        'known_cost_minor':state['known_cost_minor'],'unknown_cost_attempts':state['unknown_cost_attempts'],
                        'attempts':state['attempts'],'can_start':state['can_start'],'stop_reason':state['stop_reason']}
                pairs.append({'id':request['request_id'],'outcome_id':request['outcome_id'],'note':request['note'],
                    'configuration':pair['configuration'],'arms':arms})
            return {'pairs':pairs,'service_verified':False,'affects_reading_verdict':False,
                'note':'全部尝试按固定版本和同一服务口径展示；检测目标是否匹配不代替阅读评价，不选择最低分，也不跨指标平均。'}
