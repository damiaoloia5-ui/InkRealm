"""Portable candidate designs; never restore foreign runtime authority or canon."""
import base64
import hashlib
import json
from typing import Annotated
from pydantic import Field
from engine.memory_contract import Contract,Id,Text
from engine.library import LibraryError,RevisionConflict
from engine.skill_registry import canonical,digest
from engine.workshop_contract import WorkshopTask,WorkshopOutput
from engine.story_workshop import StoryWorkshop
from engine.world_exchange import bounded_json
from engine.retirement_schema import retired_ids


class ImportWorkshop(Contract):
    filename: Annotated[str,Field(min_length=1,max_length=200)]
    source_namespace: Annotated[str,Field(min_length=1,max_length=200)]
    content_base64: Annotated[str,Field(max_length=2800000)]
    entity_mapping: Annotated[dict[Id,Id],Field(max_length=256)] = {}


class SaveImportedWorkshop(ImportWorkshop):
    request_id: Id
    preview_hash: Annotated[str,Field(pattern='^[a-f0-9]{64}$')]
    confirmed: bool=False
    note: Text


class WorkshopExchange:
    def __init__(self,library,registry,runtime):
        self.library,self.runtime=library,runtime;self.workshop=StoryWorkshop(library,registry,runtime)

    def export(self,project,key):
        value=self.workshop.read(project,key)
        payload={'goal':value['request']['task']['goal'],'audience':value['request']['task']['audience'],
            'semantic_locks':value['request']['task']['semantic_locks'],'locked_fields':value['request']['task']['locked_fields'],
            'output':value['output'],'source_version_id':key}
        package={'protocol':'inkrealm-story-unit-v1','payload':payload,'sha256':digest(canonical(payload)),
            'boundary':'作者方案包，可能含作者秘密；没有凭据、研究原件、接受正文或运行授权。导入后仍为待审候选。'}
        if len(canonical(package).encode('utf-8'))>2_000_000:raise LibraryError('副本包超过两 MB；请按单元分别保存导出，完整迁移使用工作区备份。')
        return package

    def preview(self,project,request):
        req=ImportWorkshop.model_validate(request);book=self.workshop._project(project)
        try:raw=base64.b64decode(req.content_base64,validate=True)
        except ValueError as exc:raise LibraryError('副本包编码无效。') from exc
        if len(raw)>2_000_000:raise LibraryError('副本包最多两 MB。')
        package=bounded_json(raw)
        if not isinstance(package,dict) or package.get('protocol')!='inkrealm-story-unit-v1':raise LibraryError('仅支持 inkrealm-story-unit-v1 方案包。')
        payload=package.get('payload')
        if not isinstance(payload,dict) or set(payload)!={'goal','audience','semantic_locks','locked_fields','output','source_version_id'} or package.get('sha256')!=digest(canonical(payload)):
            raise LibraryError('副本包字段或内容哈希不符。')
        output=WorkshopOutput.model_validate(payload['output']).model_dump();source_hash=hashlib.sha256(raw).hexdigest()
        with self.library.connection() as db:
            known={r['id'] for r in db.execute("SELECT id FROM memory_records WHERE project_id=? AND branch_id=? AND kind='entity'",(project,book['branch_id']))}
            known-=retired_ids(db,project,book['branch_id'])
        if set(req.entity_mapping.values())-known:raise LibraryError('映射目标必须是本作已有实体。')
        missing=set();mapping={}
        for unit in output['candidates']:
            old=unit['id'];unit['id']='import-'+digest(canonical([project,req.source_namespace,old]))[:24];mapping[old]=unit['id']
            gaps=[]
            for change in unit['expected_changes']:
                source_ids=change['entity_ids'];unmapped=set(source_ids)-set(req.entity_mapping)
                missing|=unmapped
                if unmapped:gaps.append(change['id'])
                change['entity_ids']=[req.entity_mapping[k] for k in source_ids if k in req.entity_mapping]
            if gaps:
                if len(unit['unresolved'])>=32:raise LibraryError('原单元待解决项已满，请明确实体映射后再导入。')
                unit['unresolved'].append('导入后的预期变化尚未重新绑定本作实体：'+', '.join(gaps))
        task=WorkshopTask(mode='free',goal=payload['goal'],audience=payload['audience'],candidate_count=max(1,len(output['candidates'])),
            semantic_locks=payload['semantic_locks'],locked_fields=payload['locked_fields'],allow_assumptions=True).model_dump()
        basis=self.workshop.basis(project,task)
        output['basis_hash']=basis['basis_hash'];output['possible_steps']=[]
        # Imported simulation is not silently converted into an adoptable result.
        if payload['output'].get('possible_steps'):
            for unit in output['candidates']:
                if len(unit['unresolved'])>=32:raise LibraryError('预演导入需要增加待复核标记，请先整理原方案。')
                unit['unresolved'].append('来源含后果预演，需重新核对其前提；预演步骤仅保留在导入原件。')
        output['warnings']=(output['warnings'][:30]+['导入方案只作作者候选，原有实体、认知、运行权限和接受状态不随包迁入。','来源内容 SHA256：'+source_hash])
        result={'task':task,'basis':basis,'output':output,'source_hash':source_hash,'unit_mapping':mapping,'unmapped_entities':sorted(missing),
            'boundary':'导入时生成独立单元身份；缺失实体关联列为待解决，不自动采用。'}
        return result|{'preview_hash':digest(canonical(result))}

    def save(self,project,request):
        req=SaveImportedWorkshop.model_validate(request);payload=req.model_dump();self.workshop._project(project)
        if not req.confirmed:raise LibraryError('请确认这是可供本作使用的作者方案，并核对引用和缺口。')
        with self.runtime._transaction() as db:
            row=db.execute("SELECT detail FROM lifecycle_events WHERE kind='workshop_import_source' AND entity=?",(req.request_id,)).fetchone()
            old=json.loads(row['detail']) if row else None
            if old and (old['project_id']!=project or old['request']!=payload):raise RevisionConflict('导入请求标识冲突。')
        if old:prepared=old['prepared']
        else:
            prepared=self.preview(project,req.model_dump(include=set(ImportWorkshop.model_fields)))
            if prepared['preview_hash']!=req.preview_hash:raise RevisionConflict('当前故事或导入预览已变化。')
            record={'project_id':project,'request':payload,'prepared':prepared}
            with self.runtime._transaction() as db:
                row=db.execute("SELECT detail FROM lifecycle_events WHERE kind='workshop_import_source' AND entity=?",(req.request_id,)).fetchone()
                if row and json.loads(row['detail'])!=record:raise RevisionConflict('导入请求并发冲突。')
                if not row:self.runtime._event(db,'workshop_import_source',req.request_id,record)
        return self.workshop.save(project,{'request_id':req.request_id,'task':prepared['task'],'basis_hash':prepared['basis']['basis_hash'],
            'output':prepared['output'],'note':req.note})
