"""Formal writing routes. All mutations reuse the versioned domain services."""
from contextlib import aclosing
import asyncio
import base64
import inspect
import json
from pathlib import Path
from threading import RLock
from typing import Annotated, Literal
import uuid

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import Field

from engine.memory_contract import Contract, Id, Tick, Text
from engine.library import LibraryError, RevisionConflict
from engine.drafts import DraftStore
from engine.documents import DocumentStore
from engine.preferences import PreferenceStore
from engine.story_memory import MemoryStore
from engine.memory_readiness import MemoryReadiness
from engine.memory_replay import MemoryReplay
from engine.memory_release import MemoryRelease
from engine.rebuild_review import RebuildReview
from engine.memory_retirement import MemoryRetirement
from engine.skill_registry import SkillRegistry, SkillError, canonical, digest
from engine.skill_runtime import SkillRuntime
from engine.scene_runner import SceneRunner, SceneRunRequest
from engine.scene_revision import SceneRevision
from engine.scene_voice import SceneVoice
from engine.scene_candidates import SceneCandidates
from engine.context_builder import ContextBudget, ContextRequest
from engine.model_adapter import SubscriptionTextAdapter
from engine.subscription import AuthFailure
from engine.refinement_workflow import RefinementWorkflow
from engine.studio_auxiliary import StudioAuxiliary
from engine.detection_store import DetectionStore, ReportImport, SaveReport
from engine.detection_comparison import ComparisonRequest
from engine.detection_attempts import DetectionAttempts, CreateGroup, StartAttempt, FinishAttempt
from engine.evaluation import EvaluationStore, Study, Outcome, ReadingReview, EvaluationBinding
from engine.skill_publication import SkillPublication, PublicationDecision, WithdrawPublication
from engine.preference_comparison import (PreferenceComparison, PreferenceComparisonPlan, PreferenceComparisonBinding,
    PreferenceComparisonOutcome, PreferenceComparisonReview)
from engine.evaluation_detection import EvaluationDetection, DetectionPair
from engine.research_comparison import ResearchComparison, ResearchComparisonReview
from engine.research_analysis import ResearchAnalysis, SaveAnalysisPlan
from engine.hotspots import Hotspots, SaveHotspot, WithdrawHotspot
from engine.longform_batch import LongformBatch, BatchPlan, BatchEdit, BatchReview, BatchMove, BatchAccept
from engine.longform_refinement import LongformRefinement, ApplyBatchModel
from engine.memory_impact import MemoryImpact, ImpactRequest
from engine.memory_explorer import MemoryExplorer, ExploreRequest
from engine.foreshadowing import ForeshadowingStore, SaveForeshadowing
from engine.research_intake import ResearchIntake, SourceLocation, CaptureSource, WithdrawSource, ImportResearchFile
from engine.local_corpus import LocalCorpus, LocalSearch
from engine.folder_learning import FolderLearning, SaveFolderPlan, FolderControl
from engine.source_outlines import SourceOutlines, CreateOutline, OutlineTask, SaveOutline, OutlineStatus, ReuseOutline
from engine.research_contract import ResearchChoice
from engine.longform_evaluation import LongformEvaluation, FreezeStudy, QueryOutcome
from engine.longform_trials import LongformTrials, PhaseOutcome
from engine.research_schedule import ResearchSchedule, SaveCollectionPlan
from engine.research_cases import ResearchCases, CaseTask, AcceptCases, WithdrawCases
from engine.knowledge_reuse import KnowledgeReuse, KnowledgeSearch
from engine.copy_contract import CopyTask
from engine.book_copy import BookCopy
from engine.story_workshop import StoryWorkshop
from engine.workshop_contract import WorkshopTask


from engine.longform_phase_calls import LongformPhaseCalls, PhaseBinding


class PhaseConfirmation(Contract):
    confirmed: bool


class Command(Contract):
    arguments: dict


class ChapterInput(Contract):
    request_id: Id
    title: Annotated[str, Field(min_length=1, max_length=200)]


class SaveDraft(Contract):
    content: Annotated[str, Field(max_length=200000)]
    writer_session_id: Id
    base_accepted_revision: Tick
    edit_seq: Annotated[int, Field(ge=1)]
    content_hash: Annotated[str, Field(pattern=r'^[a-f0-9]{64}$')]
    composition_pending: bool = False


class ImportArticle(Contract):
    document_id: Id
    title: Annotated[str, Field(min_length=1, max_length=200)]
    content: Annotated[str, Field(min_length=1, max_length=200000)]
    filename: Annotated[str, Field(min_length=1, max_length=200)] = 'pasted.txt'


class Authorize(Contract):
    task_types: Annotated[list[str], Field(min_length=1, max_length=16)]
    model: Annotated[str, Field(min_length=1, max_length=128)]
    max_calls: Annotated[int, Field(ge=1, le=100)]
    max_input_tokens: Annotated[int, Field(ge=1, le=10000000)]
    confirmed: bool = False
    release_id: Id | None = None


class RunInput(Contract):
    stage: Literal['draft', 'voice', 'review', 'revision', 'refinement_review', 'refinement_revision', 'meaning_review', 'planning', 'memory', 'batch_review', 'batch_revision', 'batch_meaning_review', 'research', 'book_copy', 'source_outline', 'workshop']
    workshop_task: WorkshopTask | None = None
    copy_task: CopyTask | None = None
    writing_rules_id: Id | None = None
    research_task: CaseTask | None = None
    outline_task: OutlineTask | None = None
    research_choice: ResearchChoice | None = None
    model: Annotated[str, Field(min_length=1, max_length=128)]
    scene: SceneRunRequest | None = None
    parent_call_id: Id | None = None
    budget: ContextBudget
    selected_issue_codes: Annotated[list[str], Field(max_length=128)] = Field(default_factory=list)
    protected_spans: Annotated[list[dict], Field(max_length=128)] = Field(default_factory=list)
    job_id: Id | None = None
    batch_id: Id | None = None
    block_id: Id | None = None
    context_request: ContextRequest | None = None
    selected_patches: Annotated[list[int], Field(max_length=128)] = Field(default_factory=list)
    seed: Text | None = None
    audience: Text | None = None
    chapter_id: Id | None = None
    version_id: Id | None = None
    ranges: Annotated[list[dict], Field(max_length=32)] | None = None
    existing_ids: Annotated[list[Id], Field(max_length=128)] = Field(default_factory=list)


class Execute(RunInput):
    profile_id: Id
    request_key: Id
    scope_hash: Annotated[str, Field(pattern=r'^[a-f0-9]{64}$')]
    confirmed: bool = False
    evaluation_binding: EvaluationBinding | None = None
    preference_binding: PreferenceComparisonBinding | None = None
    research_binding: PreferenceComparisonBinding | None = None
    longform_binding: PhaseBinding | None = None


def invoke(method, *args, **kwargs):
    # Finite route-owned allowlists only; no client-selected attribute lookup.
    try:
        inspect.signature(method).bind(*args, **kwargs)
    except TypeError:
        raise LibraryError('操作字段缺失或包含不支持的字段。') from None
    return method(*args, **kwargs)


def studio_router(directory, library, policy, background_ticks=None):
    router = APIRouter(prefix='/studio/projects/{project_id}')
    runtime_lock = RLock()
    cached_runtime = None
    active_calls = set()

    def runtime():
        nonlocal cached_runtime
        with runtime_lock:
            if cached_runtime is None:
                cached_runtime = SkillRuntime(directory / 'formal-runtime')
            return cached_runtime

    def registry(): return SkillRegistry(Path(__file__).resolve().parents[1])

    def phase_calls():return LongformPhaseCalls(library(),runtime(),registry(),policy)

    @router.get('/longform-phase-options')
    def phase_options(project_id:str,stage:str):
        project(project_id)
        return phase_calls().options(project_id,stage)

    @router.post('/longform-evaluations/{study_id}/execution-configuration')
    def freeze_phase_configuration(project_id:str,study_id:str,payload:PhaseConfirmation):
        if policy is None:raise LibraryError('请先检查账户连接。')
        return phase_calls().freeze(project_id,study_id,payload.confirmed)

    @router.get('/longform-evaluations/{study_id}/executions')
    def phase_executions(project_id:str,study_id:str):return phase_calls().report(project_id,study_id)

    from engine.zhuque_api import zhuque_router
    router.include_router(zhuque_router(directory,library,runtime))
    from engine.longform_execution_api import longform_execution_router
    router.include_router(longform_execution_router(library,runtime,policy))
    from engine.writing_api import writing_router
    router.include_router(writing_router(library,runtime,lambda: registry()))
    from engine.workshop_api import workshop_router
    router.include_router(workshop_router(library,runtime,lambda: registry()))
    from engine.author_tools import author_tools_router
    router.include_router(author_tools_router(directory, lambda key: project(key)))
    from engine.image_jobs import image_router
    router.include_router(image_router(directory, policy, lambda key: project(key)))

    def research(project_id):
        project(project_id)
        return ResearchIntake(library(),runtime())

    def collection():return ResearchSchedule(library(),runtime())

    def hotspots(project_id):
        project(project_id)
        return Hotspots(library(),runtime())

    @router.get('/hotspots')
    def hotspot_list(project_id: str, offset: int = 0):
        return hotspots(project_id).list(project_id,offset)

    @router.post('/hotspots')
    def hotspot_save(project_id: str, request: SaveHotspot):
        return hotspots(project_id).save(project_id,request.model_dump())

    @router.post('/hotspots/{hotspot_id}/withdraw')
    def hotspot_withdraw(project_id: str, hotspot_id: str, request: WithdrawHotspot):
        return hotspots(project_id).withdraw(project_id,hotspot_id,request.model_dump())

    def analysis():return ResearchAnalysis(library(),runtime(),registry())

    def analysis_tick(project_id):
        marker='analysis:'+project_id
        with runtime_lock:
            if active_calls:return {'worked':False}
            active_calls.add(marker)
        try:return asyncio.run(analysis().tick(project_id,policy,SubscriptionTextAdapter()))
        finally:
            with runtime_lock:active_calls.discard(marker)

    @router.get('/research-analysis')
    def analysis_status(project_id: str):
        project(project_id)
        return analysis().status(project_id)

    @router.put('/research-analysis')
    def analysis_save(project_id: str, request: SaveAnalysisPlan):
        project(project_id)
        return analysis().save(project_id,request.model_dump())

    @router.post('/research-analysis/check')
    def analysis_check(project_id: str):
        project(project_id)
        return analysis_tick(project_id)

    def research_cases(project_id):
        project(project_id)
        return ResearchCases(library(),registry(),runtime())

    @router.post('/knowledge/search')
    def knowledge_search(project_id:str,request:KnowledgeSearch):
        return KnowledgeReuse(research_cases(project_id)).search(project_id,request.model_dump())

    @router.post('/knowledge/preview')
    def knowledge_preview(project_id:str,request:ResearchChoice):
        return KnowledgeReuse(research_cases(project_id)).preview(project_id,request.model_dump())

    @router.get('/research-cases')
    def case_list(project_id: str, offset: int = 0):
        return research_cases(project_id).list(project_id,offset)

    @router.post('/research-cases')
    def case_accept(project_id: str, request: AcceptCases):
        return research_cases(project_id).accept(project_id,request.model_dump())

    @router.get('/research-cases/{release_id}')
    def case_read(project_id: str, release_id: str):
        return research_cases(project_id).read(project_id,release_id)

    @router.post('/research-cases/{release_id}/withdraw')
    def case_withdraw(project_id: str, release_id: str, request: WithdrawCases):
        return research_cases(project_id).withdraw(project_id,release_id,request.model_dump())

    @router.get('/research-schedule')
    def collection_status(project_id: str):
        project(project_id)
        return collection().status(project_id)

    @router.put('/research-schedule')
    def collection_save(project_id: str, request: SaveCollectionPlan):
        project(project_id)
        return collection().save(project_id,request.model_dump())

    @router.post('/research-schedule/check-due')
    def collection_check(project_id: str):
        project(project_id)
        with runtime_lock:busy=bool(active_calls)
        return collection().tick(project_id,foreground_busy=busy)

    background_cursor=0
    def collection_tick():
        nonlocal background_cursor
        # No implicit library/runtime creation or migration at application startup.
        if not (directory/'formal-library'/'library.sqlite3').is_file() or not (directory/'formal-runtime'/'skill-runtime.sqlite3').is_file():return
        with runtime_lock:
            if active_calls:return
        service=collection();projects=service.projects()
        if projects:
            project_id=projects[background_cursor%len(projects)];background_cursor+=1
            service.tick(project_id)
            analysis_tick(project_id)

    if background_ticks is not None:background_ticks.append(collection_tick)

    def folder_service():return FolderLearning(library(),runtime(),registry())

    def folder_tick(project_id):
        marker='folder-learning:'+project_id
        with runtime_lock:
            if active_calls:return {'worked':False}
            active_calls.add(marker)
        try:return asyncio.run(folder_service().tick(project_id,policy,SubscriptionTextAdapter()))
        finally:
            with runtime_lock:active_calls.discard(marker)

    folder_cursor=0
    def folder_background():
        nonlocal folder_cursor
        if not (directory/'formal-library'/'library.sqlite3').is_file() or not (directory/'formal-runtime'/'skill-runtime.sqlite3').is_file():return
        projects=folder_service().projects()
        if projects:
            folder_tick(projects[folder_cursor%len(projects)])
            folder_cursor+=1

    if background_ticks is not None:background_ticks.append(folder_background)

    @router.get('/folder-learning')
    def folder_status(project_id:str):return folder_service().status(project_id)

    @router.put('/folder-learning')
    def folder_save(project_id:str,request:SaveFolderPlan):return folder_service().save(project_id,request.model_dump(),policy)

    @router.put('/folder-learning/control')
    def folder_control(project_id:str,request:FolderControl):return folder_service().control(project_id,request.model_dump())

    @router.post('/folder-learning/check')
    def folder_check(project_id:str):
        project(project_id)
        return folder_tick(project_id)

    @router.get('/folder-learning/knowledge')
    def folder_knowledge(project_id:str,offset:int=0,topic:str='all'):return folder_service().knowledge(project_id,offset,topic)

    def longform_evaluations(project_id):
        project(project_id)
        return LongformEvaluation(library(),runtime())

    @router.get('/longform-evaluations')
    def longform_evaluation_list(project_id: str):
        return longform_evaluations(project_id).list(project_id)

    @router.post('/longform-evaluations/preview')
    def longform_evaluation_preview(project_id: str, request: FreezeStudy):
        return longform_evaluations(project_id).prepare(project_id,request.model_dump())[1]

    @router.post('/longform-evaluations')
    def longform_evaluation_freeze(project_id: str, request: FreezeStudy):
        return longform_evaluations(project_id).freeze(project_id,request.model_dump())

    @router.get('/longform-evaluations/{study_id}')
    def longform_evaluation_report(project_id: str, study_id: str):
        return longform_evaluations(project_id).report(project_id,study_id)

    @router.get('/longform-evaluations/{study_id}/labels')
    def longform_evaluation_labels(project_id: str, study_id: str):
        return longform_evaluations(project_id).labels(project_id,study_id)

    @router.get('/longform-evaluations/{study_id}/phases')
    def longform_phase_report(project_id: str, study_id: str):
        project(project_id)
        return LongformTrials(library(),runtime()).report(project_id,study_id)

    @router.post('/longform-evaluations/{study_id}/phases')
    def longform_phase_outcome(project_id: str, study_id: str, request: PhaseOutcome):
        project(project_id)
        return LongformTrials(library(),runtime()).record(project_id,study_id,request.model_dump())

    @router.get('/longform-evaluations/{study_id}/tasks/{query_id}')
    def longform_evaluation_task(project_id: str, study_id: str, query_id: str):
        return longform_evaluations(project_id).task(project_id,study_id,query_id)

    @router.post('/longform-evaluations/{study_id}/outcomes')
    def longform_evaluation_outcome(project_id: str, study_id: str, request: QueryOutcome):
        return longform_evaluations(project_id).outcome(project_id,study_id,request.model_dump())

    @router.post('/research/opennovel/books')
    def research_books(project_id: str, request: SourceLocation):
        return research(project_id).books(project_id,request.database)

    @router.post('/research/opennovel/capture')
    def research_capture(project_id: str, request: CaptureSource):
        return research(project_id).capture(project_id,request.model_dump())

    @router.post('/research/files')
    def research_file(project_id: str, request: ImportResearchFile):
        return research(project_id).import_file(project_id, request.model_dump())

    @router.post('/research/files/preview')
    def research_file_preview(project_id: str, request: ImportResearchFile):
        return research(project_id).preview_file(project_id, request.model_dump())

    @router.get('/source-outlines')
    def outline_jobs(project_id: str):
        return SourceOutlines(library(), registry(), runtime()).list(project_id)

    @router.post('/source-outlines')
    def outline_create(project_id: str, request: CreateOutline):
        return SourceOutlines(library(), registry(), runtime()).create(project_id, request.model_dump())

    @router.get('/source-outlines/{job_id}')
    def outline_state(project_id: str, job_id: str):
        return SourceOutlines(library(), registry(), runtime()).state(project_id, job_id)

    @router.post('/source-outlines/{job_id}/checkpoints')
    def outline_save(project_id: str, job_id: str, request: SaveOutline):
        return SourceOutlines(library(), registry(), runtime()).save(project_id, job_id, request.model_dump())

    @router.get('/source-outlines/{job_id}/checkpoints/{checkpoint_id}')
    def outline_history(project_id: str, job_id: str, checkpoint_id: str):
        return SourceOutlines(library(), registry(), runtime()).checkpoint(project_id, job_id, checkpoint_id)

    @router.put('/source-outlines/{job_id}/status')
    def outline_control(project_id: str, job_id: str, request: OutlineStatus):
        return SourceOutlines(library(), registry(), runtime()).control(project_id, job_id, request.model_dump())

    @router.get('/source-outlines/{job_id}/export')
    def outline_export(project_id: str, job_id: str):
        return SourceOutlines(library(), registry(), runtime()).export(project_id, job_id)

    @router.get('/source-outlines/{job_id}/reuse-plan/{source_job_id}')
    def outline_reuse_plan(project_id: str, job_id: str, source_job_id: str):
        return SourceOutlines(library(), registry(), runtime()).reuse_plan(project_id, job_id, source_job_id)

    @router.post('/source-outlines/{job_id}/reuse')
    def outline_reuse(project_id: str, job_id: str, request: ReuseOutline):
        return SourceOutlines(library(), registry(), runtime()).reuse(project_id, job_id, request.model_dump())

    @router.get('/research/snapshots')
    def research_list(project_id: str, offset: int = 0, limit: int = 50):
        return research(project_id).list(project_id,offset,limit)

    @router.get('/research/local')
    def local_research_status(project_id: str):
        project(project_id)
        return LocalCorpus(library(),runtime()).status(project_id)

    @router.post('/research/local/search')
    def local_research_search(project_id: str, request: LocalSearch):
        project(project_id)
        return LocalCorpus(library(),runtime()).search(project_id,request.model_dump())

    @router.post('/research/snapshots/{snapshot_id}/organize')
    def local_research_organize(project_id: str, snapshot_id: str):
        project(project_id)
        return LocalCorpus(library(),runtime()).build(project_id,snapshot_id)

    @router.get('/research/snapshots/{snapshot_id}')
    def research_read(project_id: str, snapshot_id: str):
        return research(project_id).read(project_id,snapshot_id)

    @router.get('/research/snapshots/{snapshot_id}/chapter')
    def research_chapter(project_id: str, snapshot_id: str, chapter_id: str, start: int = 0, limit: int = 20000):
        return research(project_id).chapter(project_id,snapshot_id,chapter_id,start,limit)

    @router.get('/research/snapshots/{snapshot_id}/export')
    def research_export(project_id: str, snapshot_id: str):
        return research(project_id).export(project_id,snapshot_id)

    @router.post('/research/snapshots/{snapshot_id}/withdraw')
    def research_withdraw(project_id: str, snapshot_id: str, request: WithdrawSource):
        return research(project_id).withdraw(project_id,snapshot_id,request.model_dump())

    def evaluations(project_id):
        project(project_id)
        return EvaluationStore(library(),runtime())

    @router.get('/evaluations')
    def evaluation_list(project_id: str):
        return evaluations(project_id).list(project_id)

    @router.post('/evaluations')
    def evaluation_create(project_id: str, request: Study):
        return evaluations(project_id).create(project_id,request.model_dump())

    @router.get('/evaluations/{study_id}')
    def evaluation_report(project_id: str, study_id: str):
        return evaluations(project_id).report(project_id,study_id)

    @router.post('/evaluations/{study_id}/outcomes')
    def evaluation_outcome(project_id: str, study_id: str, request: Outcome):
        return evaluations(project_id).record_outcome(project_id,study_id,request.model_dump())

    @router.get('/evaluations/{study_id}/pairs/{outcome_id}')
    def evaluation_pair(project_id: str, study_id: str, outcome_id: str):
        return evaluations(project_id).pair(project_id,study_id,outcome_id)

    @router.post('/evaluations/{study_id}/reviews')
    def evaluation_review(project_id: str, study_id: str, request: ReadingReview):
        return evaluations(project_id).review(project_id,study_id,request.model_dump())

    def project(project_id):
        with library().connection() as db:
            return dict(library().project(db, project_id))

    def owned_call(project_id, call_id):
        project(project_id)
        with runtime()._transaction() as db:
            row = db.execute('SELECT c.id FROM skill_calls c JOIN experiments e ON e.id=c.experiment_id '
                             'WHERE c.id=? AND e.project_id=?', (call_id, project_id)).fetchone()
            if not row: raise LibraryError('运行不属于当前作品。')
        return runtime().execution_record(call_id)

    @router.get('/detection/sources')
    def detection_sources(project_id: str):
        return DetectionStore(library()).sources(project_id)

    @router.get('/detection/groups')
    def detection_groups(project_id: str):
        return DetectionAttempts(library()).list(project_id)

    @router.post('/detection/groups')
    def detection_group_create(project_id: str, payload: CreateGroup):
        return DetectionAttempts(library()).create(project_id, payload.model_dump())

    @router.get('/detection/groups/{group_id}')
    def detection_group_get(project_id: str, group_id: str):
        return DetectionAttempts(library()).get(project_id, group_id)

    @router.post('/detection/groups/{group_id}/attempts')
    def detection_attempt_start(project_id: str, group_id: str, payload: StartAttempt):
        return DetectionAttempts(library()).start(project_id, group_id, payload.model_dump())

    @router.post('/detection/groups/{group_id}/attempts/{attempt_id}/outcome')
    def detection_attempt_finish(project_id: str, group_id: str, attempt_id: str, payload: FinishAttempt):
        return DetectionAttempts(library()).finish(project_id, group_id, attempt_id, payload.model_dump())

    @router.post('/detection/comparison')
    def detection_comparison(project_id: str, payload: ComparisonRequest):
        return DetectionStore(library()).compare(project_id, payload.model_dump())

    @router.get('/detection/source/{document_id}/{version_id}')
    def detection_source(project_id: str, document_id: str, version_id: str):
        return DetectionStore(library()).source(project_id, document_id, version_id)

    @router.post('/detection/preview')
    def detection_preview(project_id: str, payload: ReportImport):
        return DetectionStore(library()).prepare(project_id, payload.model_dump())

    @router.post('/detection/reports')
    def detection_save(project_id: str, payload: SaveReport):
        return DetectionStore(library()).save(project_id, payload.model_dump())

    @router.get('/detection/reports')
    def detection_list(project_id: str, offset: int = 0):
        return DetectionStore(library()).list(project_id, offset)

    @router.get('/detection/reports/{report_id}')
    def detection_get(project_id: str, report_id: str):
        return DetectionStore(library()).get(project_id, report_id)

    @router.get('/detection/reports/{report_id}/original')
    def detection_original(project_id: str, report_id: str):
        lib = library(); record = DetectionStore(lib).get(project_id, report_id)
        return {'base64': base64.b64encode(lib.read_blob(project_id, record['report_hash'])).decode('ascii'),
                'format': record['payload']['format'], 'sha256': record['report_hash']}

    @router.get('/detection/reports/{report_id}/evidence')
    def detection_export(project_id: str, report_id: str):
        return DetectionStore(library()).export(project_id, report_id)

    @router.get('/state')
    def state(project_id: str):
        book = project(project_id); lib = library(); branch = book['branch_id']
        return {'project': book, 'chapters': lib.list_chapters(project_id),
                'memory': MemoryStore(lib).state(project_id, branch),
                'readiness': MemoryReadiness(lib).state(project_id, branch),
                'jobs': MemoryReadiness(lib).jobs(project_id, branch),
                'preferences': PreferenceStore(lib).state(project_id),
                'documents': DocumentStore(lib).list_documents(project_id)}

    @router.post('/chapters')
    def chapter(project_id: str, payload: ChapterInput):
        lib = library(); title = lib.title(payload.title)
        with lib.connection() as db:
            db.execute('BEGIN IMMEDIATE'); lib.project(db, project_id)
            old = db.execute('SELECT * FROM chapters WHERE id=?', (payload.request_id,)).fetchone()
            if old:
                if old['project_id'] != project_id or old['title'] != title:
                    raise RevisionConflict('章节请求已绑定其他内容。')
                return dict(old)
            position = db.execute('SELECT coalesce(max(position),0)+1 FROM chapters WHERE project_id=?', (project_id,)).fetchone()[0]
            db.execute('INSERT INTO chapters VALUES (?,?,?,?,?)', (payload.request_id, project_id, uuid.uuid4().hex, title, position))
            return dict(db.execute('SELECT * FROM chapters WHERE id=?', (payload.request_id,)).fetchone())

    @router.get('/entities')
    def entities(project_id: str):
        from engine.retirement_schema import retired_ids
        branch = project(project_id)['branch_id']
        with library().connection() as db:
            retired = retired_ids(db, project_id, branch)
            rows = db.execute("SELECT payload FROM memory_records WHERE project_id=? AND branch_id=? AND kind='entity' LIMIT 4097", (project_id, branch)).fetchall()
            if len(rows) > 4096: raise LibraryError('实体过多，请缩小工作区范围。')
            return [value for row in rows if (value := json.loads(row['payload']))['id'] not in retired]

    @router.get('/chapters/{chapter_id}')
    def chapter_state(project_id: str, chapter_id: str):
        lib = library()
        with lib.connection() as db:
            lib.chapter(db, project_id, chapter_id)
            provenance = [dict(row) for row in db.execute('SELECT version_id,call_id,payload FROM scene_candidates WHERE project_id=? AND chapter_id=?', (project_id, chapter_id))]
        return {'versions': lib.list_versions(project_id, chapter_id),
                'acceptance': lib.acceptance_state(project_id, chapter_id),
                'drafts': DraftStore(lib).list(project_id, chapter_id),
                'provenance': [{**row, 'payload': json.loads(row['payload'])} for row in provenance]}

    @router.get('/chapters/{chapter_id}/versions/{version_id}')
    def version(project_id: str, chapter_id: str, version_id: str):
        return {'content': library().read_version(project_id, chapter_id, version_id).decode('utf-8')}

    @router.post('/chapters/{chapter_id}/drafts')
    def create_draft(project_id: str, chapter_id: str, payload: Command):
        if 'writer_kind' in payload.arguments: raise LibraryError('工作台草稿写者由服务端固定为作者。')
        return invoke(DraftStore(library()).create, project_id, chapter_id, **payload.arguments, writer_kind='author')

    @router.put('/chapters/{chapter_id}/drafts/{draft_id}')
    def save_draft(project_id: str, chapter_id: str, draft_id: str, payload: SaveDraft):
        fields = payload.model_dump(); content = fields.pop('content')
        return DraftStore(library()).save(project_id, chapter_id, draft_id, content.encode('utf-8'), writer_kind='author', **fields)

    @router.get('/chapters/{chapter_id}/drafts/{draft_id}')
    def preview_draft(project_id: str, chapter_id: str, draft_id: str, edit_seq: int):
        return {'content': DraftStore(library()).preview(project_id, chapter_id, draft_id, edit_seq=edit_seq).decode('utf-8')}

    @router.post('/chapters/{chapter_id}/drafts/{draft_id}/recover')
    def recover_draft(project_id: str, chapter_id: str, draft_id: str, payload: Command):
        return invoke(DraftStore(library()).recover, project_id, chapter_id, draft_id, **payload.arguments)

    @router.post('/chapters/{chapter_id}/versions/{version_id}/accept')
    def accept(project_id: str, chapter_id: str, version_id: str, payload: Command):
        lib = library()
        with lib.connection() as db:
            bound = db.execute('SELECT 1 FROM scene_candidates WHERE project_id=? AND chapter_id=? AND version_id=?', (project_id, chapter_id, version_id)).fetchone()
            refined = lib.refinement_ancestor(db, project_id, chapter_id, version_id)
        method = (RefinementWorkflow(lib, registry(), runtime()).accept_chapter if refined else
                  SceneCandidates(lib, registry(), runtime()).accept if bound else lib.accept)
        return invoke(method, project_id, chapter_id, version_id, **payload.arguments)

    @router.post('/chapters/{chapter_id}/withdraw')
    def withdraw(project_id: str, chapter_id: str, payload: Command):
        return invoke(library().withdraw, project_id, chapter_id, **payload.arguments)

    @router.post('/chapters/{chapter_id}/candidates/{call_id}')
    def candidate(project_id: str, chapter_id: str, call_id: str, payload: Command):
        owned_call(project_id, call_id)
        return invoke(SceneCandidates(library(), registry(), runtime()).save, project_id, chapter_id, call_id, **payload.arguments)

    @router.post('/articles')
    def import_article(project_id: str, payload: ImportArticle):
        fields = payload.model_dump(); content = fields.pop('content')
        return DocumentStore(library()).import_article(project_id, **fields, data=content.encode('utf-8'))

    @router.get('/articles/{document_id}')
    def article(project_id: str, document_id: str):
        store = DocumentStore(library())
        return {**store.article(project_id, document_id), 'content': store.read_article(project_id, document_id).decode('utf-8')}

    @router.post('/refinement-jobs')
    def refinement_job(project_id: str, payload: Command):
        return DocumentStore(library()).create_job(project_id, payload.arguments)

    @router.get('/documents/{document_id}/source')
    def document_source(project_id: str, document_id: str, version_id: str | None = None):
        lib = library(); store = DocumentStore(lib)
        if version_id is not None:
            return {**store.source(project_id,document_id,version_id),'document_id':document_id,'version_id':version_id}
        with lib.connection() as db:
            lib.project(db, project_id)
            chapter = db.execute('SELECT id FROM chapters WHERE project_id=? AND document_id=?', (project_id, document_id)).fetchone()
        if chapter:
            version_id = lib.acceptance_state(project_id, chapter['id'])['current_version']
            if not version_id: raise LibraryError('章节还没有已接受正文。')
        else:
            with lib.connection() as db:version_id=store.current_article(db,project_id,document_id)
        return {**store.source(project_id, document_id, version_id), 'document_id': document_id, 'version_id': version_id}

    @router.get('/documents/{document_id}/article-versions')
    def article_versions(project_id: str, document_id: str):
        return DocumentStore(library()).article_versions(project_id,document_id)

    @router.get('/refinement-jobs/{job_id}')
    def refinement_job_state(project_id: str, job_id: str):
        return DocumentStore(library()).job(project_id, job_id)

    @router.get('/refinement-candidates')
    def refinement_candidates(project_id: str):
        project(project_id)
        with library().connection() as db:
            return [dict(row) for row in db.execute('SELECT id,job_id,call_id,content_hash,chapter_id,created_at FROM refinement_candidates WHERE project_id=? ORDER BY rowid DESC', (project_id,))]

    @router.get('/refinement-candidates/{candidate_id}')
    def refinement_candidate(project_id: str, candidate_id: str):
        return RefinementWorkflow(library(), registry(), runtime()).candidate(project_id, candidate_id)

    @router.post('/refinement-candidates/{call_id}')
    def save_refinement(project_id: str, call_id: str, payload: Command):
        owned_call(project_id, call_id)
        return invoke(RefinementWorkflow(library(), registry(), runtime()).save, project_id, call_id, **payload.arguments)

    @router.post('/refinement-candidates/{candidate_id}/accept')
    def accept_refinement(project_id: str, candidate_id: str, payload: Command):
        return invoke(RefinementWorkflow(library(), registry(), runtime()).accept, project_id, candidate_id, **payload.arguments)

    @router.post('/refinement-selection/{call_id}')
    def selection(project_id: str, call_id: str, payload: Command):
        owned_call(project_id, call_id)
        return invoke(RefinementWorkflow(library(), registry(), runtime()).selection, call_id, **payload.arguments)

    @router.post('/memory/{operation}')
    def memory(project_id: str, operation: str, payload: Command):
        lib = library(); branch = project(project_id)['branch_id']
        methods = {'query': MemoryStore(lib).query, 'delta': MemoryStore(lib).apply_delta,
                   'review-prepare': RebuildReview(lib).prepare, 'review-submit': RebuildReview(lib).submit,
                   'review-report': RebuildReview(lib).report, 'review-history': RebuildReview(lib).history,
                   'replay': MemoryReplay(lib).run, 'publish': MemoryRelease(lib).publish,
                   'checkpoint': MemoryReadiness(lib).checkpoint,
                   'withdraw-preview': MemoryRetirement(lib).preview, 'withdraw': MemoryRetirement(lib).withdraw}
        if operation not in methods: raise HTTPException(404, '未知记忆操作。')
        return invoke(methods[operation], project_id, branch, **payload.arguments)

    @router.post('/preferences/{operation}')
    def preference(project_id: str, operation: str, payload: Command):
        store = PreferenceStore(library())
        methods = {'event': store.record_event, 'propose': store.propose, 'change': store.change, 'recall': store.recall}
        if operation not in methods: raise HTTPException(404, '未知偏好操作。')
        return invoke(methods[operation], project_id, **payload.arguments)

    @router.get('/runtime')
    def runtime_state(project_id: str):
        project(project_id); reg = registry(); rt = runtime(); versions = rt.register(reg)
        with rt._transaction() as db:
            experiments = [{**dict(row), 'configuration': json.loads(row['configuration'])} for row in db.execute('SELECT * FROM experiments WHERE project_id=? ORDER BY created DESC', (project_id,))]
            calls = [dict(row) for row in db.execute('SELECT c.id,c.state,c.created,c.experiment_id,c.estimated_input,c.actual_input,v.skill_id '
                'FROM skill_calls c JOIN experiments e ON c.experiment_id=e.id JOIN skill_versions v ON c.skill_key=v.key '
                'WHERE e.project_id=? ORDER BY c.created DESC LIMIT 200', (project_id,))]
        return {'versions': versions, 'experiments': experiments, 'calls': calls,
                'tasks': sorted({task for skill in reg.skills for task in skill.spec['compatible_task_types']})}

    @router.post('/experiments')
    def authorize(project_id: str, payload: Authorize):
        project(project_id); reg = registry(); rt = runtime(); versions = rt.register(reg)
        ids = {skill.spec['id'] for task in payload.task_types for skill in reg.select(task)}
        current = {skill.bundle_hash for skill in reg.skills}
        keys = [row['key'] for row in versions if row['skill_id'] in ids and row['bundle_hash'] in current]
        return {'profile_id': rt.authorize(reg, project_id=project_id, task_types=payload.task_types, models=[payload.model],
            skill_keys=keys, max_calls=payload.max_calls, max_input_tokens=payload.max_input_tokens, confirmed=payload.confirmed,
            release_id=payload.release_id)}

    def publications(project_id):
        project(project_id)
        return SkillPublication(library(), runtime(), registry())

    def preference_comparisons(project_id):
        project(project_id)
        return PreferenceComparison(library(), runtime(), registry())

    def research_comparisons(project_id):
        project(project_id)
        return ResearchComparison(library(), runtime(), registry())

    def evaluation_detection(project_id):
        project(project_id)
        return EvaluationDetection(library(), runtime())

    @router.get('/memory-impact-options')
    def memory_impact_options(project_id: str, offset: int=0, query: str=''):
        return MemoryImpact(library()).options(project_id,project(project_id)['branch_id'],offset=offset,query=query)

    @router.get('/foreshadowing')
    def foreshadowing_list(project_id: str, search: str = '', offset: int = 0):
        project(project_id)
        return ForeshadowingStore(library(),runtime()).list(project_id,search=search,offset=offset)

    @router.post('/foreshadowing')
    def foreshadowing_save(project_id: str, request: SaveForeshadowing):
        project(project_id)
        return ForeshadowingStore(library(),runtime()).save(project_id,request.model_dump())

    @router.get('/foreshadowing/{tracking_id}')
    def foreshadowing_detail(project_id: str, tracking_id: str, offset: int = 0):
        project(project_id)
        return ForeshadowingStore(library(),runtime()).detail(project_id,tracking_id,offset=offset)

    @router.get('/memory-explorer-options')
    def explorer_options(project_id: str, search: str = '', offset: int = 0):
        return MemoryExplorer(library()).options(project_id,project(project_id)['branch_id'],search=search,offset=offset)

    @router.post('/memory-explorer')
    def explorer(project_id: str, payload: ExploreRequest):
        return MemoryExplorer(library()).explore(project_id,project(project_id)['branch_id'],payload.model_dump())

    @router.post('/memory-impact')
    def memory_impact(project_id: str, payload: ImpactRequest):
        return MemoryImpact(library()).preview(project_id,project(project_id)['branch_id'],payload.model_dump())

    @router.get('/longform-sources')
    def longform_sources(project_id: str):
        return LongformBatch(library()).source_options(project_id)

    @router.get('/longform-batches')
    def longform_list(project_id: str):
        return LongformBatch(library()).list(project_id)

    @router.post('/longform-batches')
    def longform_create(project_id: str, payload: BatchPlan):
        return LongformBatch(library()).create(project_id,payload.model_dump())

    @router.get('/longform-batches/{batch_id}')
    def longform_state(project_id: str, batch_id: str):
        return LongformBatch(library()).get(project_id,batch_id)

    @router.get('/longform-batches/{batch_id}/blocks/{block_id}')
    def longform_block(project_id: str, batch_id: str, block_id: str):
        return LongformBatch(library()).block(project_id,batch_id,block_id)

    @router.post('/longform-batches/{batch_id}/edits')
    def longform_edit(project_id: str, batch_id: str, payload: BatchEdit):
        return LongformBatch(library()).edit(project_id,batch_id,payload.model_dump())

    @router.post('/longform-batches/{batch_id}/reviews')
    def longform_review(project_id: str, batch_id: str, payload: BatchReview):
        return LongformBatch(library()).review(project_id,batch_id,payload.model_dump())

    @router.post('/longform-batches/{batch_id}/moves')
    def longform_move(project_id: str, batch_id: str, payload: BatchMove):
        return LongformBatch(library()).move(project_id,batch_id,payload.model_dump())

    @router.get('/longform-batches/{batch_id}/export')
    def longform_export(project_id: str, batch_id: str):
        return LongformBatch(library()).export(project_id,batch_id)

    @router.post('/longform-batches/{batch_id}/accept')
    def longform_accept(project_id: str, batch_id: str, payload: BatchAccept):
        service=LongformRefinement(library(),registry(),runtime(),batch_id)
        with runtime_lock:
            return service.batches.accept(project_id,batch_id,payload.model_dump(),model_guard=service.acceptance_guard)

    @router.post('/longform-batches/{batch_id}/model-candidate')
    def longform_model_candidate(project_id: str, batch_id: str, payload: ApplyBatchModel):
        receipt=owned_call(project_id,payload.revision_call_id)
        scopes=[e['detail'] for e in receipt['events'] if e['kind']=='workflow_scope']
        if len(scopes)!=1 or scopes[0].get('kind')!='longform_refinement_v1':
            raise LibraryError('请选择本批次的模型修订结果。')
        service=LongformRefinement(library(),registry(),runtime(),batch_id,scopes[0]['basis']['context_request'])
        with runtime_lock:
            return service.apply(project_id,batch_id,payload.model_dump())

    @router.get('/evaluations/{study_id}/detection-pairs/options')
    def detection_pair_options(project_id: str, study_id: str):
        return evaluation_detection(project_id).options(project_id, study_id)

    @router.get('/evaluations/{study_id}/detection-pairs')
    def detection_pair_report(project_id: str, study_id: str):
        return evaluation_detection(project_id).report(project_id, study_id)

    @router.post('/evaluations/{study_id}/detection-pairs')
    def bind_detection_pair(project_id: str, study_id: str, payload: DetectionPair):
        return evaluation_detection(project_id).bind(project_id, study_id, payload.model_dump())

    @router.get('/preference-comparisons')
    def comparison_list(project_id: str):
        return preference_comparisons(project_id).list(project_id)

    @router.post('/preference-comparisons')
    def comparison_create(project_id: str, payload: PreferenceComparisonPlan):
        return preference_comparisons(project_id).create(project_id, payload.model_dump())

    @router.get('/preference-comparisons/{comparison_id}')
    def comparison_report(project_id: str, comparison_id: str):
        return preference_comparisons(project_id).report(project_id, comparison_id)

    @router.get('/preference-comparisons/{comparison_id}/pair')
    def comparison_pair(project_id: str, comparison_id: str):
        return preference_comparisons(project_id).pair(project_id, comparison_id)

    @router.post('/preference-comparisons/{comparison_id}/outcomes')
    def comparison_outcome(project_id: str, comparison_id: str, payload: PreferenceComparisonOutcome):
        return preference_comparisons(project_id).outcome(project_id, comparison_id, payload.model_dump())

    @router.post('/preference-comparisons/{comparison_id}/review')
    def comparison_review(project_id: str, comparison_id: str, payload: PreferenceComparisonReview):
        return preference_comparisons(project_id).review(project_id, comparison_id, payload.model_dump())

    @router.get('/research-comparisons')
    def research_comparison_list(project_id: str):
        return research_comparisons(project_id).list(project_id)

    @router.post('/research-comparisons')
    def research_comparison_create(project_id: str, payload: PreferenceComparisonPlan):
        return research_comparisons(project_id).create(project_id,payload.model_dump())

    @router.get('/research-comparisons/{comparison_id}')
    def research_comparison_report(project_id: str, comparison_id: str):
        return research_comparisons(project_id).report(project_id,comparison_id)

    @router.get('/research-comparisons/{comparison_id}/pair')
    def research_comparison_pair(project_id: str, comparison_id: str):
        return research_comparisons(project_id).pair(project_id,comparison_id)

    @router.post('/research-comparisons/{comparison_id}/outcomes')
    def research_comparison_outcome(project_id: str, comparison_id: str, payload: PreferenceComparisonOutcome):
        return research_comparisons(project_id).outcome(project_id,comparison_id,payload.model_dump())

    @router.post('/research-comparisons/{comparison_id}/review')
    def research_comparison_review(project_id: str, comparison_id: str, payload: ResearchComparisonReview):
        return research_comparisons(project_id).review(project_id,comparison_id,payload.model_dump())

    @router.get('/evaluations/{study_id}/publication')
    def publication_status(project_id: str, study_id: str):
        return publications(project_id).status(project_id, study_id)

    @router.post('/evaluations/{study_id}/publication')
    def publication_decision(project_id: str, study_id: str, payload: PublicationDecision):
        return publications(project_id).decide(project_id, study_id, payload.model_dump())

    @router.get('/default-releases')
    def default_releases(project_id: str):
        return publications(project_id).list(project_id)

    @router.post('/default-releases/{release_id}/withdraw')
    def withdraw_release(project_id: str, release_id: str, payload: WithdrawPublication):
        return publications(project_id).withdraw(project_id, release_id, payload.model_dump())

    @router.post('/experiments/{profile_id}/stop')
    def stop_experiment(project_id: str, profile_id: str):
        project(project_id)
        with runtime()._transaction() as db:
            if not db.execute('SELECT 1 FROM experiments WHERE id=? AND project_id=?', (profile_id, project_id)).fetchone():
                raise LibraryError('实验不属于当前作品。')
        runtime().stop_experiment(profile_id)
        return {'stopped': True}

    @router.get('/runs/{call_id}')
    def run_result(project_id: str, call_id: str):
        receipt = owned_call(project_id, call_id)
        scopes = [event['detail'] for event in receipt['events'] if event['kind'] == 'workflow_scope']
        kind = scopes[0].get('kind') if len(scopes) == 1 else None
        if kind == 'scene_draft_run_v1': return SceneRunner(library(), registry(), runtime()).result(runtime(), call_id)
        if kind == 'scene_edit_run_v1': return SceneRevision(library(), registry()).result(runtime(), call_id)
        if kind in ('refinement_run_v1','longform_refinement_v1'):
            checked = [e['detail'] for e in receipt['events'] if e['kind'] == 'output_checked']
            current = False
            try:
                service=(LongformRefinement(library(),registry(),runtime(),scopes[0]['basis']['batch_id'],scopes[0]['basis']['context_request'])
                    if kind=='longform_refinement_v1' else RefinementWorkflow(library(),registry(),runtime()))
                service.node(call_id); current = True
            except (LibraryError, SkillError): pass
            return {**receipt, 'workflow_current': current, 'proposal': checked[0] if len(checked) == 1 else None}
        if kind == 'studio_auxiliary_v1':
            checked = [e['detail'] for e in receipt['events'] if e['kind'] == 'output_checked']
            current = False
            try: StudioAuxiliary(library(), registry(), runtime()).result(project_id, call_id); current = True
            except (LibraryError, SkillError): pass
            return {**receipt, 'workflow_current': current, 'proposal': checked[0] if len(checked) == 1 else None}
        if kind == 'story_workshop_v3':
            checked=[e['detail'] for e in receipt['events'] if e['kind']=='output_checked']; current=False
            try:StoryWorkshop(library(),registry(),runtime()).result(project_id,call_id); current=True
            except (LibraryError,SkillError):pass
            return {**receipt,'workflow_current':current,'proposal':checked[0] if len(checked)==1 else None,'workshop_basis':scopes[0]['basis']}
        if kind == 'book_copy_v2':
            checked = [e['detail'] for e in receipt['events'] if e['kind'] == 'output_checked']
            current = False
            try: BookCopy(library(),registry(),runtime()).result(project_id,call_id); current=True
            except (LibraryError,SkillError): pass
            return {**receipt,'workflow_current':current,'proposal':checked[0] if len(checked)==1 else None,
                    'copy_basis':scopes[0]['basis']}
        if kind == 'source_outline_v2':
            checked = [e['detail'] for e in receipt['events'] if e['kind']=='output_checked']
            current = False
            try: SourceOutlines(library(),registry(),runtime()).result(project_id,call_id); current=True
            except (LibraryError,SkillError): pass
            return {**receipt,'workflow_current':current,'proposal':checked[0] if len(checked)==1 else None,
                    'outline_basis':scopes[0]['basis']}
        if kind == 'corpus_research_v1':
            checked=[e['detail'] for e in receipt['events'] if e['kind']=='output_checked']
            current=False
            try:research_cases(project_id).result(project_id,call_id);current=True
            except (LibraryError,SkillError):pass
            return {**receipt,'workflow_current':current,'proposal':checked[0] if len(checked)==1 else None,
                'research_source':scopes[0]['options']['task']}
        return receipt

    @router.post('/runs/{call_id}/plan-candidate')
    def save_plan_candidate(project_id: str, call_id: str, payload: Command):
        owned_call(project_id, call_id)
        return invoke(StudioAuxiliary(library(), registry(), runtime()).save_plan, project_id, call_id, **payload.arguments)

    @router.post('/runs/{call_id}/memory-acceptance')
    def accept_memory_candidate(project_id: str, call_id: str, payload: Command):
        owned_call(project_id, call_id)
        return invoke(StudioAuxiliary(library(), registry(), runtime()).accept_memory, project_id, call_id, **payload.arguments)

    @router.post('/runs/{call_id}/acknowledge')
    def acknowledge(project_id: str, call_id: str, payload: Command):
        owned_call(project_id, call_id)
        with runtime_lock:
            if call_id in active_calls: raise LibraryError('调用仍在当前引擎执行，请先停止流，不能直接确认中断。')
        return invoke(runtime().acknowledge_interrupted, call_id, **payload.arguments)

    def prepare(project_id, payload):
        if payload.stage=='workshop':
            if payload.workshop_task is None:raise LibraryError('请先填写事件与副本任务。')
            service=StoryWorkshop(library(),registry(),runtime())
            return service,service.prepare(project_id,task=payload.workshop_task.model_dump(),model=payload.model,budget=payload.budget.model_dump())
        if payload.stage == 'source_outline':
            if payload.outline_task is None: raise LibraryError('请选择拆书任务与处理单元。')
            service=SourceOutlines(library(),registry(),runtime())
            return service,service.prepare(project_id,task=payload.outline_task.model_dump(),model=payload.model,budget=payload.budget.model_dump())
        book = project(project_id); reg = registry(); rt = runtime()
        if payload.stage=='book_copy':
            if payload.copy_task is None:raise LibraryError('请准备书名或简介的故事依据。')
            service=BookCopy(library(),reg,rt)
            return service,service.prepare(project_id,task=payload.copy_task.model_dump(),model=payload.model,budget=payload.budget.model_dump())
        if payload.stage=='research':
            if payload.research_task is None:raise LibraryError('请选择固定资料和研究范围。')
            service=ResearchCases(library(),reg,rt)
            return service,service.prepare(project_id,task=payload.research_task.model_dump(),model=payload.model,budget=payload.budget.model_dump())
        if payload.stage in ('batch_review','batch_revision','batch_meaning_review'):
            if not payload.batch_id or not payload.block_id: raise LibraryError('请选择固定工作分支与当前块。')
            if payload.parent_call_id: owned_call(project_id,payload.parent_call_id)
            service=LongformRefinement(library(),reg,rt,payload.batch_id,payload.context_request)
            return service,service.prepare(project_id,payload.block_id,stage=payload.stage.removeprefix('batch_'),
                model=payload.model,budget=payload.budget.model_dump(),parent_call_id=payload.parent_call_id,
                selected_issue_codes=payload.selected_issue_codes,selected_patches=payload.selected_patches,
                writing_rules_id=payload.writing_rules_id)
        if payload.stage in ('planning', 'memory'):
            service = StudioAuxiliary(library(), reg, rt)
            return service, service.prepare(project_id, book['branch_id'], stage=payload.stage, model=payload.model,
                budget=payload.budget.model_dump(), seed=payload.seed, audience=payload.audience, chapter_id=payload.chapter_id,
                version_id=payload.version_id, ranges=payload.ranges, existing_ids=payload.existing_ids,
                writing_rules_id=payload.writing_rules_id,
                research_choice=payload.research_choice.model_dump() if payload.research_choice else None)
        if payload.stage in ('refinement_review', 'refinement_revision', 'meaning_review'):
            if not payload.job_id: raise LibraryError('请先建立固定来源精修任务。')
            if payload.parent_call_id: owned_call(project_id, payload.parent_call_id)
            service = RefinementWorkflow(library(), reg, rt)
            stage = {'refinement_review': 'review', 'refinement_revision': 'revision', 'meaning_review': 'meaning_review'}[payload.stage]
            return service, service.prepare(project_id, payload.job_id, stage=stage, model=payload.model,
                budget=payload.budget.model_dump(), parent_call_id=payload.parent_call_id,
                selected_issue_codes=payload.selected_issue_codes, selected_patches=payload.selected_patches,
                writing_rules_id=payload.writing_rules_id)
        if payload.stage in ('draft', 'voice'):
            if payload.scene is None: raise LibraryError('请先选择章纲与场景依据。')
            scenes = SceneRunner(library(), reg, rt)
            scope = scenes.prepare(project_id, book['branch_id'], payload.scene.model_dump(), model=payload.model)
            if payload.stage == 'voice':
                service = SceneVoice(library(), reg, rt)
                return service, service.prepare(scope, model=payload.model, budget=payload.budget.model_dump())
            return scenes, scope
        if payload.parent_call_id is None: raise LibraryError('诊断和修订需要已保存的父调用。')
        owned_call(project_id, payload.parent_call_id)
        service = SceneRevision(library(), reg)
        return service, service.prepare(rt, payload.parent_call_id, stage=payload.stage, model=payload.model,
            budget=payload.budget.model_dump(), selected_issue_codes=payload.selected_issue_codes, protected_spans=payload.protected_spans)

    @router.post('/runs/prepare')
    def prepare_run(project_id: str, payload: RunInput):
        _, scope = prepare(project_id, payload)
        return {'scope_hash': digest(scope.encoded), 'scope': scope.record, 'dispatched': False}

    @router.post('/runs/execute')
    def execute_run(project_id: str, payload: Execute):
        if not payload.confirmed: raise LibraryError('调用会使用连接账户的额度，请明确开始。')
        if sum(v is not None for v in (payload.evaluation_binding,payload.preference_binding,payload.research_binding,payload.longform_binding))>1:
            raise LibraryError('同一次调用不能重复归入多种评估。')
        if policy is None: raise LibraryError('账户凭据存储不可用；请先检查连接。')
        service, scope = prepare(project_id, payload)
        if digest(scope.encoded) != payload.scope_hash: raise RevisionConflict('准备依据已变化，请重新准备。')
        rt = runtime(); adapter = SubscriptionTextAdapter()
        kwargs = {'profile_id': payload.profile_id, 'request_key': payload.request_key}
        with runtime_lock:
            with rt._transaction() as db:
                existed=db.execute('SELECT 1 FROM skill_calls WHERE experiment_id=? AND request_key=?',(payload.profile_id,payload.request_key)).fetchone() is not None
            if payload.stage == 'draft':
                execution = service.execution(scope, rt, policy, adapter, run_id='scene-' + payload.scope_hash, **kwargs)
            elif payload.stage in ('voice', 'refinement_review', 'refinement_revision', 'meaning_review', 'planning', 'memory','batch_review','batch_revision','batch_meaning_review','research','book_copy','source_outline','workshop'):
                execution = service.execution(scope, rt, policy, adapter, **kwargs)
            else: execution = service.execution(rt, scope, policy, adapter, **kwargs)
            with rt._transaction() as db:
                bound_kinds={row['kind'] for row in db.execute("SELECT kind FROM lifecycle_events WHERE kind IN ('longform_phase_bound','evaluation_bound','preference_compare_bound','research_compare_bound') AND json_extract(detail,'$.call_id')=?",(execution.call['id'],))}
            expected_kind=('longform_phase_bound' if payload.longform_binding else 'evaluation_bound' if payload.evaluation_binding
                else 'preference_compare_bound' if payload.preference_binding else 'research_compare_bound' if payload.research_binding else None)
            if bound_kinds-{expected_kind}:
                raise LibraryError('此调用已归入固定评估，重试不能移除或替换其归属及执行约束。')
            phase_bound = None
            if payload.evaluation_binding or payload.preference_binding or payload.research_binding or payload.longform_binding:
                try:
                    if payload.longform_binding:
                        phase_bound=phase_calls().bind(payload.longform_binding.model_dump(),execution,scope.record)
                    elif payload.evaluation_binding:
                        evaluations(project_id).bind_generation(project_id,payload.evaluation_binding.model_dump(),execution.call['id'],scope.record)
                    elif payload.research_binding:
                        research_comparisons(project_id).bind(project_id,payload.research_binding.model_dump(),execution.call['id'],scope.record)
                    else:
                        preference_comparisons(project_id).bind(project_id,payload.preference_binding.model_dump(),execution.call['id'],scope.record)
                except (LibraryError, SkillError, ValueError):
                    if not existed and execution.call['state']=='reserved':
                        rt.finish(execution.call['id'],'cancelled_before_dispatch')
                    raise
        async def events():
            # Reusing a request never starts the paid request a second time.
            if execution.call['state'] != 'reserved':
                yield canonical({'type': 'incomplete', 'skill_call_id': execution.call['id'], 'message': '已有调用记录，请从运行历史恢复；不会自动重放。'}) + '\n'
                return
            with runtime_lock:
                if execution.call['id'] in active_calls:
                    raise LibraryError('调用已经在当前引擎执行。')
                active_calls.add(execution.call['id'])
            try:
                yield canonical({'type': 'started', 'skill_call_id': execution.call['id']}) + '\n'
                source=phase_calls().stream(phase_bound,execution,scope.record) if phase_bound else execution.stream()
                async with aclosing(source) as stream:
                    async for item in stream: yield canonical(item) + '\n'
            except TimeoutError:
                yield canonical({'type':'incomplete','skill_call_id':execution.call['id'],'message':'已达长稿阶段时间上限；保留当前结果和未知用量，不重发。'})+'\n'
            except (LibraryError, SkillError, AuthFailure) as exc:
                yield canonical({'type': 'failed', 'skill_call_id': execution.call['id'], 'message': str(exc)}) + '\n'
            finally:
                with runtime_lock: active_calls.discard(execution.call['id'])
                if not execution.started: rt.finish(execution.call['id'], 'cancelled_before_dispatch')
        return StreamingResponse(events(), media_type='application/x-ndjson')

    return router
