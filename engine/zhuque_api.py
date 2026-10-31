from fastapi import APIRouter
from engine.zhuque_gateway import ZhuqueGateway, GatewayConfig, GatewayPlan, GatewaySend, GatewayArchive, GatewayConfirm


def zhuque_router(directory,library,runtime):
    router=APIRouter(prefix='/detection/gateway')
    def service():return ZhuqueGateway(library(),runtime(),directory)

    @router.get('')
    def status(project_id:str):return service().status(project_id)

    @router.post('/connection')
    def configure(project_id:str,request:GatewayConfig):return service().configure(project_id,request.model_dump())

    @router.post('/disconnect')
    def disconnect(project_id:str,request:GatewayConfirm):return service().disconnect(project_id,request.confirmed)

    @router.post('/plans')
    def prepare(project_id:str,request:GatewayPlan):return service().prepare(project_id,request.model_dump())

    @router.post('/send')
    async def send(project_id:str,request:GatewaySend):return await service().send(project_id,request.model_dump())

    @router.get('/jobs/{job_id}')
    def preview(project_id:str,job_id:str):return service().preview(project_id,job_id)

    @router.post('/jobs/{job_id}/archive')
    def archive(project_id:str,job_id:str,request:GatewayArchive):return service().archive(project_id,job_id,request.model_dump())

    @router.post('/jobs/{job_id}/acknowledge')
    def acknowledge(project_id:str,job_id:str,request:GatewayConfirm):return service().acknowledge_unknown(project_id,job_id,request.confirmed)

    return router
