from sqlalchemy.orm import Session, selectinload

from shotstudio_api.models import (
    Brief,
    Concept,
    GenerationJob,
    GenerationJobStatus,
    Project,
    ProjectStatus,
    ReviewGate,
    ReviewGateStatus,
)
from shotstudio_api.schemas import (
    CostRecordState,
    CreateProjectDraftRequest,
    ProjectCosts,
    ProjectDetailResponse,
    ProjectDraftResponse,
    ProjectSummary,
    ProjectTransitionState,
    ProjectWorkflowResponse,
    ReviewGateState,
)
from shotstudio_api.workflow_service import (
    find_gate,
    load_project_for_workflow,
    require_status,
    reset_review_gate,
    transition_project,
)


REVIEW_GATES = [
    "Approve concept before script generation",
    "Approve script before video generation",
    "Approve final video before publishing",
]


def build_initial_concept(payload: CreateProjectDraftRequest | Brief) -> str:
    """Template concept from anything exposing purpose/audience/tone/platforms."""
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


def truncate_at_word(value: str, limit: int) -> str:
    value = value.strip()
    if len(value) <= limit:
        return value

    cut = value[:limit]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(",;:")


def create_project_draft(db: Session, payload: CreateProjectDraftRequest) -> ProjectDraftResponse:
    title = f"{truncate_at_word(payload.offer, 48)} shot"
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


def regenerate_concept(db: Session, project_id: str, actor: str = "system") -> Project:
    project = load_project_for_workflow(db, project_id)
    require_status(project, ProjectStatus.DRAFT, "regenerate concept")

    for concept in project.concepts:
        concept.is_selected = False

    attempt = len(project.concepts) + 1
    project.concepts.append(
        Concept(
            title=f"Recommended direction (take {attempt})",
            body=build_initial_concept(project.brief),
            is_selected=True,
        )
    )
    reset_review_gate(project, "concept")

    transition_project(
        db,
        project,
        to_status=ProjectStatus.CONCEPT_READY,
        trigger="regenerate_concept",
        actor=actor,
        metadata={"attempt": attempt},
    )

    db.commit()
    db.refresh(project)
    return load_project_for_workflow(db, str(project.id))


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


def get_project_detail(db: Session, project_id: str) -> ProjectDetailResponse | None:
    project = (
        db.query(Project)
        .options(
            selectinload(Project.concepts),
            selectinload(Project.review_gates),
            selectinload(Project.transitions),
            selectinload(Project.scripts),
            selectinload(Project.shot_plans),
            selectinload(Project.generation_jobs).selectinload(GenerationJob.cost_records),
            selectinload(Project.exports),
        )
        .filter(Project.id == project_id)
        .one_or_none()
    )

    if project is None:
        return None

    workflow = project_to_workflow_response(project)
    selected_concept = next(
        (concept for concept in project.concepts if concept.is_selected),
        project.concepts[0] if project.concepts else None,
    )
    # A rejected artifact is no longer current — hide it until regenerated
    # (regeneration resets the gate back to pending).
    script_gate = find_gate(project, "script")
    final_gate = find_gate(project, "final_video")
    script_rejected = script_gate is not None and script_gate.status == ReviewGateStatus.REJECTED
    video_rejected = final_gate is not None and final_gate.status == ReviewGateStatus.REJECTED

    latest_script = None if script_rejected else latest_by_created(project.scripts)
    latest_shot_plan = latest_by_created(project.shot_plans)
    latest_export = latest_by_created(project.exports)
    video_jobs = [
        job
        for job in project.generation_jobs
        if job.status == GenerationJobStatus.SUCCEEDED
        and job.result_payload
        and job.result_payload.get("video_uri")
    ]
    latest_video_job = None if video_rejected else latest_by_created(video_jobs)
    cost_records = sorted(
        (record for job in project.generation_jobs for record in job.cost_records),
        key=lambda record: record.created_at,
    )
    costs = ProjectCosts(
        total_estimated_usd=float(sum(record.estimated_cost_usd for record in cost_records)),
        records=[
            CostRecordState(
                provider=record.provider,
                model=record.model,
                units=record.units,
                unit_name=record.unit_name,
                estimated_cost_usd=float(record.estimated_cost_usd),
                actual_cost_usd=(
                    float(record.actual_cost_usd) if record.actual_cost_usd is not None else None
                ),
            )
            for record in cost_records
        ],
    )

    return ProjectDetailResponse(
        id=workflow.id,
        title=workflow.title,
        status=workflow.status,
        concept=selected_concept.body if selected_concept else "",
        review_gates=workflow.review_gates,
        transitions=workflow.transitions,
        script=latest_script.content if latest_script else None,
        shot_plan=latest_shot_plan.content if latest_shot_plan else None,
        video=(
            latest_video_job.result_payload | {"provider": latest_video_job.provider}
            if latest_video_job
            else None
        ),
        export=latest_export.content if latest_export else None,
        costs=costs,
    )


def list_projects(db: Session, limit: int = 50) -> list[ProjectSummary]:
    projects = (
        db.query(Project).order_by(Project.created_at.desc()).limit(limit).all()
    )
    return [
        ProjectSummary(
            id=str(project.id),
            title=project.title,
            status=project.status.value,
            created_at=project.created_at.isoformat(),
        )
        for project in projects
    ]


def latest_by_created(items):
    if not items:
        return None
    return sorted(items, key=lambda item: item.created_at)[-1]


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
