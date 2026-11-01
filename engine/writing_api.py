"""V2 writing settings, behind the existing workspace session boundary."""
from fastapi import APIRouter
from engine.writing_rules import WritingRules, SaveRules, ResolveRules


def writing_router(library, runtime):
    router = APIRouter()

    def rules():
        return WritingRules(library(), runtime())

    @router.get('/writing-rules')
    def state(project_id: str):
        return rules().state(project_id)

    @router.put('/writing-rules')
    def save(project_id: str, payload: SaveRules):
        return rules().save(project_id, payload.model_dump())

    @router.get('/writing-rules/versions/{version_id}')
    def read(project_id: str, version_id: str):
        return rules().read(project_id, version_id)

    @router.post('/writing-rules/resolve')
    def resolve(project_id: str, payload: ResolveRules):
        return {'snapshot': rules().resolve(project_id, payload.model_dump())}

    return router
