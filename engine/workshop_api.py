"""Authenticated through the existing workspace router."""
from fastapi import APIRouter
from engine.memory_contract import Contract
from engine.workshop_contract import WorkshopTask, Key
from engine.story_workshop import StoryWorkshop, SaveWorkshop, AdoptUnit


class UnitPreview(Contract):
    unit_id: Key
    chapter_ids: list[Key] = []
    replace_existing: bool = False


def workshop_router(library, runtime, registry):
    router=APIRouter(prefix='/workshop')
    def service():return StoryWorkshop(library(),registry(),runtime())

    @router.get('')
    def versions(project_id: str, offset: int = 0):return service().list(project_id,offset)

    @router.post('/basis')
    def basis(project_id: str, request: WorkshopTask):return service().basis(project_id,request.model_dump())

    @router.post('')
    def save(project_id: str, request: SaveWorkshop):return service().save(project_id,request.model_dump())

    @router.get('/{version_id}')
    def read(project_id: str, version_id: str):return service().read(project_id,version_id)

    @router.get('/{version_id}/export')
    def export(project_id: str, version_id: str):return service().export(project_id,version_id)

    @router.post('/{version_id}/preview')
    def preview(project_id: str, version_id: str, request: UnitPreview):
        return service().adoption_preview(project_id,version_id,request.unit_id,request.chapter_ids,request.replace_existing)

    @router.post('/{version_id}/adopt')
    def adopt(project_id: str, version_id: str, request: AdoptUnit):return service().adopt(project_id,version_id,request.model_dump())
    return router
