from fastapi import APIRouter
from pydantic import Field
from typing import Annotated
from engine.memory_contract import Contract, Id, Text
from engine.longform_execution import LongformExecution, QueryRun, ExecuteQuery


class QueryConfiguration(Contract):
    model: Text
    output_tokens: Annotated[int, Field(ge=1, le=100000)]


class AcknowledgeQuery(Contract):
    query_id: Id
    confirmed: bool


def longform_execution_router(library, runtime, policy):
    router=APIRouter(prefix='/longform-execution')
    def service(): return LongformExecution(library(),runtime(),policy)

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
