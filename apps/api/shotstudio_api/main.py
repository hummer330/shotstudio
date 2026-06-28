from uuid import uuid4

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from shotstudio_api.config import get_settings
from shotstudio_api.database import check_database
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
def create_project_draft(payload: CreateProjectDraftRequest) -> ProjectDraftResponse:
    platform_list = ", ".join(payload.platforms)
    title = f"{payload.offer[:48].strip()} shot"

    concept = (
        f"Create a short caption-led video for {platform_list}. "
        f"Open with a fast hook for {payload.audience}. "
        f"Frame the purpose as: {payload.purpose}. "
        f"Keep the tone {payload.tone}, then end with one direct CTA."
    )

    return ProjectDraftResponse(
        id=str(uuid4()),
        title=title,
        status="concept_ready",
        concept=concept,
        review_gates=[
            "Approve concept before script generation",
            "Approve script before video generation",
            "Approve final video before publishing",
        ],
    )

