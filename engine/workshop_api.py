"""Authenticated through the existing workspace router."""
from fastapi import APIRouter
from engine.memory_contract import Contract
from engine.workshop_contract import WorkshopTask, Key
from engine.story_workshop import StoryWorkshop, SaveWorkshop, AdoptUnit
from engine.world_store import WorldStore, SaveWorld, SelectWorld
from engine.world_contract import WorldView
from engine.workshop_reconcile import WorkshopReconcile,ReconcileRequest
from engine.atlas_store import AtlasStore,AtlasSave,raster
from engine.atlas_contract import AtlasDocument
from engine.world_exchange import WorldExchange,WorldImport,CommitImport,ImportAction,WorldExport
from engine.workshop_planning import WorkshopPlanning,MergeUnits,ChangeMapping,ApplyMapping
from engine.workshop_exchange import WorkshopExchange,ImportWorkshop,SaveImportedWorkshop
from pydantic import Field


class UnitPreview(Contract):
    unit_id: Key
    chapter_ids: list[Key] = []
    replace_existing: bool = False


class RasterInput(Contract):
    content_base64: str = Field(max_length=2800000)


def workshop_router(library, runtime, registry):
    router=APIRouter(prefix='/workshop')
    def service():return StoryWorkshop(library(),registry(),runtime())
    def exchange():return WorldExchange(library(),runtime())
    def planning():return WorkshopPlanning(library(),registry(),runtime())

    @router.post('/unit-import/preview')
    def unit_import_preview(project_id: str,request: ImportWorkshop):return WorkshopExchange(library(),registry(),runtime()).preview(project_id,request.model_dump())

    @router.post('/unit-import/save')
    def unit_import_save(project_id: str,request: SaveImportedWorkshop):return WorkshopExchange(library(),registry(),runtime()).save(project_id,request.model_dump())

    @router.get('/unit-package/{key}')
    def unit_package(project_id: str,key: str):return WorkshopExchange(library(),registry(),runtime()).export(project_id,key)

    @router.get('/planning-state')
    def planning_state(project_id: str):
        svc=planning();book=svc.workshop._project(project_id)
        return svc.plans.state(project_id,book['branch_id'])

    @router.post('/merge-preview')
    def merge_preview(project_id: str,request: MergeUnits):return planning().merge_preview(project_id,request.model_dump())

    @router.post('/mapping-preview')
    def mapping_preview(project_id: str,request: ChangeMapping):return planning().mapping_preview(project_id,request.model_dump())

    @router.post('/mapping')
    def mapping_apply(project_id: str,request: ApplyMapping):return planning().apply_mapping(project_id,request.model_dump())

    @router.post('/exchange/preview')
    def import_preview(project_id: str,request: WorldImport):return exchange().preview(project_id,request.model_dump())

    @router.post('/exchange/import')
    def import_save(project_id: str,request: CommitImport):return exchange().commit(project_id,request.model_dump())

    @router.get('/exchange/batches')
    def import_list(project_id: str):return exchange().list(project_id)

    @router.get('/exchange/batches/{key}')
    def import_read(project_id: str,key: str):return exchange().read(project_id,key)

    @router.post('/exchange/batches/{key}/settings')
    def import_settings(project_id: str,key: str,request: ImportAction):
        if not request.confirmed:
            from engine.library import LibraryError
            raise LibraryError('请确认生成待审设定版本。')
        return exchange().apply_settings(project_id,key)

    @router.post('/exchange/batches/{key}/originals')
    def import_originals(project_id: str,key: str,request: ImportAction):return exchange().import_originals(project_id,key,request.confirmed)

    @router.get('/exchange/batches/{key}/atlas-preview')
    def import_atlas(project_id: str,key: str):return exchange().atlas_preview(project_id,key)

    @router.post('/exchange/batches/{key}/research')
    def import_research(project_id: str,key: str,request: ImportAction):return exchange().research(project_id,key,request.model_dump())

    @router.post('/exchange/batches/{key}/withdraw')
    def import_withdraw(project_id: str,key: str,request: ImportAction):return exchange().withdraw(project_id,key,request.confirmed)

    @router.get('/exchange/batches/{key}/impact')
    def import_impact(project_id: str,key: str):return exchange().impact(project_id,key)

    @router.post('/exchange/export')
    def world_export(project_id: str,request: WorldExport):return exchange().export(project_id,request.model_dump())
    @router.get('/atlas/state')
    def atlas_state(project_id: str):return AtlasStore(library(),runtime()).state(project_id)

    @router.post('/atlas/image')
    def atlas_image(project_id: str,request: RasterInput):
        service()._project(project_id);return raster(request.content_base64)

    @router.post('/atlas/preview')
    def atlas_preview(project_id: str,request: AtlasDocument):return AtlasStore(library(),runtime()).preview(project_id,request.model_dump())

    @router.post('/atlas/save')
    def atlas_save(project_id: str,request: AtlasSave):return AtlasStore(library(),runtime()).save(project_id,request.model_dump())

    @router.post('/atlas/export')
    def atlas_export(project_id: str,request: WorldView):return AtlasStore(library(),runtime()).export(project_id,request.model_dump())
    @router.get('/actual/{unit_id}')
    def actual(project_id: str,unit_id: str):return WorkshopReconcile(library(),runtime()).history(project_id,unit_id)

    @router.get('/actual-archive/{unit_id}')
    def actual_archive(project_id: str,unit_id: str):return WorkshopReconcile(library(),runtime()).archive(project_id,unit_id)

    @router.post('/actual')
    def save_actual(project_id: str,request: ReconcileRequest):return WorkshopReconcile(library(),runtime()).save(project_id,request.model_dump())
    def world(project):
        lib=library()
        with lib.connection() as db:branch=lib.project(db,project)['branch_id']
        return WorldStore(lib),branch

    @router.get('/world/state')
    def world_state(project_id: str):
        store,branch=world(project_id);return store.state(project_id,branch)

    @router.get('/world/versions')
    def world_versions(project_id: str,offset: int=0):
        store,branch=world(project_id);return store.versions(project_id,branch,offset)

    @router.get('/world/versions/{version_id}')
    def world_read(project_id: str,version_id: str):
        store,branch=world(project_id);return store.read(project_id,branch,version_id)

    @router.post('/world/versions')
    def world_save(project_id: str,request: SaveWorld):
        store,branch=world(project_id);return store.save(project_id,branch,request.model_dump())

    @router.get('/world/preview')
    def world_preview(project_id: str,version_id: str | None=None):
        store,branch=world(project_id);return store.preview(project_id,branch,version_id)

    @router.post('/world/select')
    def world_select(project_id: str,request: SelectWorld):
        store,branch=world(project_id);return store.select(project_id,branch,request.model_dump())

    @router.post('/world/view')
    def world_view(project_id: str,request: WorldView):
        store,branch=world(project_id);return store.projection(project_id,branch,request.model_dump())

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
