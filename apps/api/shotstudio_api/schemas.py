from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    status: str
    service: str
    database: str


class CreateProjectDraftRequest(BaseModel):
    purpose: str = Field(min_length=3)
    audience: str = Field(min_length=3)
    offer: str = Field(min_length=3)
    platforms: list[str] = Field(min_length=1)
    tone: str = Field(min_length=3)


class ProjectDraftResponse(BaseModel):
    id: str
    title: str
    status: str
    concept: str
    review_gates: list[str]


class ApproveGateRequest(BaseModel):
    gate: str = Field(min_length=3)
    actor: str = "system"


class RejectGateRequest(BaseModel):
    gate: str = Field(min_length=3)
    actor: str = "system"
    reason: str = ""


class WorkflowActionRequest(BaseModel):
    actor: str = "system"
    provider: str = "template"
    purpose: str = "final"
    # Optional product image (URL or base64 data URI) used as the first frame
    # for Seedance image-to-video, so the real product/logo is rendered.
    reference_image_url: str | None = None


class RunPipelineRequest(BaseModel):
    actor: str = "system"
    auto_approve: bool = False
    script_provider: str = "template"
    video_provider: str = "mock"
    per_shot: bool = False
    audio: bool = False
    audio_provider: str = "mock"
    mix: bool = False


class ReviewGateState(BaseModel):
    name: str
    status: str
    sequence: int


class ProjectTransitionState(BaseModel):
    from_status: str
    to_status: str
    trigger: str
    actor: str


class ProjectWorkflowResponse(BaseModel):
    id: str
    title: str
    status: str
    review_gates: list[ReviewGateState]
    transitions: list[ProjectTransitionState]


class CostRecordState(BaseModel):
    provider: str
    model: str
    units: int
    unit_name: str
    estimated_cost_usd: float
    actual_cost_usd: float | None


class ProjectCosts(BaseModel):
    total_estimated_usd: float
    records: list[CostRecordState]


class ProjectDetailResponse(BaseModel):
    id: str
    title: str
    status: str
    concept: str
    review_gates: list[ReviewGateState]
    transitions: list[ProjectTransitionState]
    script: dict | None
    shot_plan: dict | None
    video: dict | None
    export: dict | None
    costs: ProjectCosts


class ProjectSummary(BaseModel):
    id: str
    title: str
    status: str
    created_at: str
