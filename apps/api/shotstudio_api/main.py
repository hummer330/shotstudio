from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session

from shotstudio_api.config import get_settings
from shotstudio_api.database import check_database, get_db
from shotstudio_api.generation_service import get_script_provider
from shotstudio_api.pipeline_service import run_pipeline
from shotstudio_api.project_service import create_project_draft as create_project_draft_record
from shotstudio_api.project_service import (
    get_project_detail,
    get_project_draft,
    list_projects,
    project_to_workflow_response,
    regenerate_concept,
)
from shotstudio_api.schemas import ProjectDetailResponse, ProjectSummary, RejectGateRequest, RunPipelineRequest
from shotstudio_api.schemas import (
    ApproveGateRequest,
    CreateProjectDraftRequest,
    HealthResponse,
    ProjectDraftResponse,
    ProjectWorkflowResponse,
)
from shotstudio_api.generation_service import (
    generate_script_for_project,
    generate_shot_plan_for_project,
)
from shotstudio_api.export_service import export_project as export_project_record
from shotstudio_api.schemas import WorkflowActionRequest
from shotstudio_api.video_service import generate_video_for_project, get_video_provider
from shotstudio_api.voice_service import get_voice_provider
from shotstudio_api.workflow_service import (
    ProjectNotFoundError,
    WorkflowError,
    approve_review_gate,
    reject_review_gate,
)


def workflow_http_exception(error: WorkflowError) -> HTTPException:
    status_code = 404 if isinstance(error, ProjectNotFoundError) else 409
    return HTTPException(status_code=status_code, detail=str(error))

settings = get_settings()

app = FastAPI(
    title="ShotStudio API",
    description="Backend API for AI-assisted shot production workflows.",
    version="0.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Durable generated artifacts (stitched videos) served back to the web client.
media_dir = Path(settings.media_dir)
media_dir.mkdir(parents=True, exist_ok=True)
app.mount("/media", StaticFiles(directory=media_dir), name="media")


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    database_status = "online" if check_database() else "offline"

    return HealthResponse(
        status="ok",
        service="shotstudio-api",
        database=database_status,
    )


@app.post("/projects/drafts", response_model=ProjectDraftResponse)
def create_project_draft(
    payload: CreateProjectDraftRequest,
    db: Session = Depends(get_db),
) -> ProjectDraftResponse:
    return create_project_draft_record(db, payload)


@app.get("/projects", response_model=list[ProjectSummary])
def read_projects(db: Session = Depends(get_db)) -> list[ProjectSummary]:
    return list_projects(db)


@app.get("/projects/{project_id}", response_model=ProjectDraftResponse)
def read_project(project_id: str, db: Session = Depends(get_db)) -> ProjectDraftResponse:
    project = get_project_draft(db, project_id)

    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")

    return project


@app.get("/projects/{project_id}/detail", response_model=ProjectDetailResponse)
def read_project_detail(project_id: str, db: Session = Depends(get_db)) -> ProjectDetailResponse:
    project = get_project_detail(db, project_id)

    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")

    return project


@app.post("/projects/{project_id}/review-gates/approve", response_model=ProjectWorkflowResponse)
def approve_project_review_gate(
    project_id: str,
    payload: ApproveGateRequest,
    db: Session = Depends(get_db),
) -> ProjectWorkflowResponse:
    try:
        project = approve_review_gate(db, project_id, payload.gate, actor=payload.actor)
    except WorkflowError as error:
        raise workflow_http_exception(error) from error

    return project_to_workflow_response(project)


@app.post("/projects/{project_id}/review-gates/reject", response_model=ProjectWorkflowResponse)
def reject_project_review_gate(
    project_id: str,
    payload: RejectGateRequest,
    db: Session = Depends(get_db),
) -> ProjectWorkflowResponse:
    try:
        project = reject_review_gate(
            db, project_id, payload.gate, actor=payload.actor, reason=payload.reason
        )
    except WorkflowError as error:
        raise workflow_http_exception(error) from error

    return project_to_workflow_response(project)


@app.post("/projects/{project_id}/concept/regenerate", response_model=ProjectWorkflowResponse)
def regenerate_project_concept(
    project_id: str,
    payload: WorkflowActionRequest,
    db: Session = Depends(get_db),
) -> ProjectWorkflowResponse:
    try:
        project = regenerate_concept(db, project_id, actor=payload.actor)
    except WorkflowError as error:
        raise workflow_http_exception(error) from error

    return project_to_workflow_response(project)


@app.post("/projects/{project_id}/script/generate", response_model=ProjectWorkflowResponse)
def generate_project_script(
    project_id: str,
    payload: WorkflowActionRequest,
    db: Session = Depends(get_db),
) -> ProjectWorkflowResponse:
    try:
        provider = get_script_provider(payload.provider)
        project = generate_script_for_project(db, project_id, actor=payload.actor, provider=provider)
    except WorkflowError as error:
        raise workflow_http_exception(error) from error

    return project_to_workflow_response(project)


@app.post("/projects/{project_id}/shot-plan/generate", response_model=ProjectWorkflowResponse)
def generate_project_shot_plan(
    project_id: str,
    payload: WorkflowActionRequest,
    db: Session = Depends(get_db),
) -> ProjectWorkflowResponse:
    try:
        project = generate_shot_plan_for_project(db, project_id, actor=payload.actor)
    except WorkflowError as error:
        raise workflow_http_exception(error) from error

    return project_to_workflow_response(project)


@app.post("/projects/{project_id}/video/generate", response_model=ProjectWorkflowResponse)
def generate_project_video(
    project_id: str,
    payload: WorkflowActionRequest,
    db: Session = Depends(get_db),
) -> ProjectWorkflowResponse:
    try:
        provider_name = "mock" if payload.provider == "template" else payload.provider
        provider = get_video_provider(
            provider_name,
            purpose=payload.purpose,
            reference_image_url=payload.reference_image_url,
        )
        project = generate_video_for_project(db, project_id, actor=payload.actor, provider=provider)
    except WorkflowError as error:
        raise workflow_http_exception(error) from error

    return project_to_workflow_response(project)


@app.post("/projects/{project_id}/export")
def export_project(
    project_id: str,
    payload: WorkflowActionRequest,
    db: Session = Depends(get_db),
) -> dict:
    try:
        project = export_project_record(db, project_id, actor=payload.actor)
    except WorkflowError as error:
        raise workflow_http_exception(error) from error

    latest_export = sorted(project.exports, key=lambda export: export.created_at)[-1]
    return latest_export.content


@app.post("/projects/{project_id}/run-pipeline")
def run_project_pipeline(
    project_id: str,
    payload: RunPipelineRequest,
    db: Session = Depends(get_db),
) -> dict:
    try:
        report = run_pipeline(
            db,
            project_id,
            auto_approve=payload.auto_approve,
            script_provider=get_script_provider(payload.script_provider),
            video_provider=get_video_provider(payload.video_provider),
            per_shot=payload.per_shot,
            audio=payload.audio,
            audio_provider=get_voice_provider(payload.audio_provider),
            mix=payload.mix,
            actor=payload.actor,
        )
    except WorkflowError as error:
        raise workflow_http_exception(error) from error

    return report
