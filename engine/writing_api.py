"""V2 writing settings, behind the existing workspace session boundary."""
from fastapi import APIRouter
from engine.writing_rules import WritingRules, SaveRules, ResolveRules
from engine.book_copy import BookCopy, SaveCopy, SelectCopy
from engine.copy_contract import CopyTask


def writing_router(library, runtime, registry):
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

    def copies():
        return BookCopy(library(), registry(), runtime())

    @router.post('/book-copy/basis')
    def basis(project_id: str, payload: CopyTask):
        return copies().basis(project_id, payload.model_dump())

    @router.get('/book-copy')
    def copy_list(project_id: str, offset: int = 0):
        return copies().list(project_id, offset)

    @router.post('/book-copy')
    def copy_save(project_id: str, payload: SaveCopy):
        return copies().save(project_id, payload.model_dump())

    @router.get('/book-copy/{version_id}')
    def copy_read(project_id: str, version_id: str):
        return copies().read(project_id, version_id)

    @router.post('/book-copy/selection/{kind}')
    def copy_select(project_id: str, kind: str, payload: SelectCopy):
        return copies().select(project_id, kind, payload.model_dump())

    return router
