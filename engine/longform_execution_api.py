from fastapi import APIRouter
from pydantic import Field
from typing import Annotated
from engine.memory_contract import Contract, Id, Text
from engine.longform_execution import LongformExecution, QueryRun, ExecuteQuery
from engine.longform_workspaces import LongformWorkspaces, CreateWorkspace, CopyWorkspace
from engine.longform_selectors import LongformSelectors, QuerySelection
from engine.longform_case_memory import LongformCaseMemory, PrepareCaseMemory, CopyCaseMemory
from engine.longform_changes import LongformChanges, ApplyCaseChange


class QueryConfiguration(Contract):
    model: Text
    output_tokens: Annotated[int, Field(ge=1, le=100000)]


class AcknowledgeQuery(Contract):
    query_id: Id
    confirmed: bool


def longform_execution_router(library, runtime, policy):
    router=APIRouter(prefix='/longform-execution')
    def service(): return LongformExecution(library(),runtime(),policy)

    @router.get('/{study_id}/options/{query_id}')
    def query_options(project_id:str,study_id:str,query_id:str,memory_project_id:str|None=None):
        return LongformSelectors(service()).options(project_id,study_id,query_id,memory_project_id)

    @router.post('/{study_id}/selection')
    def prepare_selection(project_id:str,study_id:str,request:QuerySelection):
        return LongformSelectors(service()).prepare(project_id,study_id,request.model_dump())

    @router.get('/{study_id}/workspaces')
    def workspaces(project_id:str,study_id:str):
        return LongformWorkspaces(library(),runtime()).list(project_id,study_id)

    @router.get('/{study_id}/case-memory')
    def case_memories(project_id:str,study_id:str):
        return LongformCaseMemory(library(),runtime()).list(project_id,study_id)

    @router.post('/{study_id}/changes/{preparation_id}/preview')
    def preview_change(project_id:str,study_id:str,preparation_id:str):
        return LongformChanges(library(),runtime()).preview(project_id,study_id,preparation_id)

    @router.post('/{study_id}/changes')
    def apply_change(project_id:str,study_id:str,request:ApplyCaseChange):
        return LongformChanges(library(),runtime()).apply(project_id,study_id,request.model_dump())

    @router.get('/{study_id}/changes')
    def change_results(project_id:str,study_id:str):
        return LongformChanges(library(),runtime()).report(project_id,study_id)

    @router.post('/{study_id}/case-memory')
    def prepare_case_memory(project_id:str,study_id:str,request:PrepareCaseMemory):
        return LongformCaseMemory(library(),runtime()).prepare(project_id,study_id,request.model_dump())

    @router.post('/{study_id}/case-memory/{copy_id}/step')
    def copy_case_memory(project_id:str,study_id:str,copy_id:str,request:CopyCaseMemory):
        return LongformCaseMemory(library(),runtime()).step(project_id,study_id,copy_id,request.model_dump())

    @router.post('/{study_id}/workspaces')
    def create_workspace(project_id:str,study_id:str,request:CreateWorkspace):
        return LongformWorkspaces(library(),runtime()).create(project_id,study_id,request.model_dump())

    @router.post('/{study_id}/workspaces/{workspace_id}/step')
    def copy_workspace(project_id:str,study_id:str,workspace_id:str,request:CopyWorkspace):
        return LongformWorkspaces(library(),runtime()).step(project_id,study_id,workspace_id,request.model_dump())

    @router.post('/configuration')
    def configuration(project_id:str, request:QueryConfiguration):
        with library().connection() as db: library().project(db,project_id)
        return service().configuration(request.model,request.output_tokens)

    @router.post('/{study_id}/prepare')
    def prepare(project_id:str,study_id:str,request:QueryRun):
        return service().prepare(project_id,study_id,request.model_dump())[0]

    @router.post('/{study_id}/execute')
    async def execute(project_id:str,study_id:str,request:ExecuteQuery):
        return await service().execute(project_id,study_id,request.model_dump())

    @router.get('/{study_id}')
    def report(project_id:str,study_id:str): return service().report(project_id,study_id)

    @router.post('/{study_id}/acknowledge')
    def acknowledge(project_id:str,study_id:str,request:AcknowledgeQuery):
        return service().acknowledge(project_id,study_id,request.query_id,request.confirmed)

    return router
