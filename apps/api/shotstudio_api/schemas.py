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

