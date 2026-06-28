from sqlalchemy.orm import Session, selectinload

from shotstudio_api.models import Brief, Concept, Project, ProjectStatus, ReviewGate
from shotstudio_api.schemas import (
    CreateProjectDraftRequest,
    ProjectDraftResponse,
    ProjectTransitionState,
    ProjectWorkflowResponse,
    ReviewGateState,
)


REVIEW_GATES = [
    "Approve concept before script generation",
    "Approve script before video generation",
    "Approve final video before publishing",
]


def build_initial_concept(payload: CreateProjectDraftRequest) -> str:
    platform_list = ", ".join(payload.platforms)
    audience = as_sentence_fragment(payload.audience)
    purpose = as_sentence_fragment(payload.purpose)

    return (
        f"Create a short caption-led video for {platform_list}. "
        f"Open with a fast hook for {audience}. "
        f"Frame the purpose as: {purpose}. "
        f"Keep the tone {payload.tone}, then end with one direct CTA."
    )


def as_sentence_fragment(value: str) -> str:
    return value.strip().rstrip(".!?")


def create_project_draft(db: Session, payload: CreateProjectDraftRequest) -> ProjectDraftResponse:
    title = f"{payload.offer[:48].strip()} shot"
    concept_body = build_initial_concept(payload)

    project = Project(title=title, status=ProjectStatus.CONCEPT_READY)
    project.brief = Brief(
        purpose=payload.purpose,
        audience=payload.audience,
        offer=payload.offer,
        tone=payload.tone,
        platforms=payload.platforms,
    )
    project.concepts = [
        Concept(
            title="First recommended direction",
            body=concept_body,
            is_selected=True,
        )
    ]
    project.review_gates = [
        ReviewGate(sequence=index + 1, name=name) for index, name in enumerate(REVIEW_GATES)
    ]

    db.add(project)
    db.commit()
    db.refresh(project)

    return project_to_draft_response(project)


def get_project_draft(db: Session, project_id: str) -> ProjectDraftResponse | None:
    project = (
        db.query(Project)
        .options(selectinload(Project.concepts), selectinload(Project.review_gates))
        .filter(Project.id == project_id)
        .one_or_none()
    )

    if project is None:
        return None

    return project_to_draft_response(project)


def get_project_workflow(db: Session, project_id: str) -> ProjectWorkflowResponse | None:
    project = (
        db.query(Project)
        .options(selectinload(Project.review_gates), selectinload(Project.transitions))
        .filter(Project.id == project_id)
        .one_or_none()
    )

    if project is None:
        return None

    return project_to_workflow_response(project)


def project_to_draft_response(project: Project) -> ProjectDraftResponse:
    selected_concept = next(
        (concept for concept in project.concepts if concept.is_selected),
        project.concepts[0] if project.concepts else None,
    )
    review_gates = sorted(project.review_gates, key=lambda gate: gate.sequence)

    return ProjectDraftResponse(
        id=str(project.id),
        title=project.title,
        status=project.status.value,
        concept=selected_concept.body if selected_concept else "",
        review_gates=[gate.name for gate in review_gates],
    )


def project_to_workflow_response(project: Project) -> ProjectWorkflowResponse:
    review_gates = sorted(project.review_gates, key=lambda gate: gate.sequence)
    transitions = sorted(project.transitions, key=lambda transition: transition.created_at)

    return ProjectWorkflowResponse(
        id=str(project.id),
        title=project.title,
        status=project.status.value,
        review_gates=[
            ReviewGateState(
                name=gate.name,
                status=gate.status.value,
                sequence=gate.sequence,
            )
            for gate in review_gates
        ],
        transitions=[
            ProjectTransitionState(
                from_status=transition.from_status.value,
                to_status=transition.to_status.value,
                trigger=transition.trigger,
                actor=transition.actor,
            )
            for transition in transitions
        ],
    )
