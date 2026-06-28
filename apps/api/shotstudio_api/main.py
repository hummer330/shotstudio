from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session

from shotstudio_api.config import get_settings
from shotstudio_api.database import check_database, get_db
from shotstudio_api.project_service import create_project_draft as create_project_draft_record
from shotstudio_api.project_service import get_project_draft
from shotstudio_api.schemas import (
    CreateProjectDraftRequest,
    HealthResponse,
    ProjectDraftResponse,
)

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


@app.get("/projects/{project_id}", response_model=ProjectDraftResponse)
def read_project(project_id: str, db: Session = Depends(get_db)) -> ProjectDraftResponse:
    project = get_project_draft(db, project_id)

    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")

    return project
