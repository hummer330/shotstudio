from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session, selectinload

from shotstudio_api.models import Project, ProjectStatus, ProjectTransition, ReviewGateStatus


class WorkflowError(ValueError):
    pass


class ProjectNotFoundError(WorkflowError):
    pass


GATE_TRANSITIONS = {
    "concept": (ProjectStatus.CONCEPT_READY, ProjectStatus.CONCEPT_APPROVED),
    "script": (ProjectStatus.SCRIPT_READY, ProjectStatus.SCRIPT_APPROVED),
    "final_video": (ProjectStatus.VIDEO_READY, ProjectStatus.APPROVED_FOR_PUBLISH),
}

# Rejection rolls the project back to the status where the rejected artifact
# can be regenerated. The expected status may be a tuple of allowed statuses:
# an approved script can still be rejected to regenerate it (e.g. to pick up
# writer-prompt improvements).
GATE_REJECTIONS = {
    "concept": (ProjectStatus.CONCEPT_READY, ProjectStatus.DRAFT),
    "script": (
        (ProjectStatus.SCRIPT_READY, ProjectStatus.SCRIPT_APPROVED),
        ProjectStatus.CONCEPT_APPROVED,
    ),
    "final_video": (ProjectStatus.VIDEO_READY, ProjectStatus.SCRIPT_APPROVED),
}


def approve_review_gate(
    db: Session,
    project_id: str,
    gate: str,
    actor: str = "system",
) -> Project:
    normalized_gate = normalize_gate(gate)
    expected_status, next_status = GATE_TRANSITIONS[normalized_gate]
    project = load_project_for_workflow(db, project_id)

    if project.status != expected_status:
        raise WorkflowError(
            f"Cannot approve {normalized_gate} gate when project is {project.status.value}; "
            f"expected {expected_status.value}."
        )

    review_gate = find_gate(project, normalized_gate)
    if review_gate is None:
        raise WorkflowError(f"Review gate not found: {normalized_gate}")

    review_gate.status = ReviewGateStatus.APPROVED
    review_gate.reviewed_at = datetime.now(timezone.utc)
    transition_project(
        db,
        project,
        to_status=next_status,
        trigger=f"approve_gate:{normalized_gate}",
        actor=actor,
        metadata={"gate": normalized_gate, "review_gate_id": str(review_gate.id)},
    )

    db.commit()
    db.refresh(project)
    return load_project_for_workflow(db, str(project.id))


def reject_review_gate(
    db: Session,
    project_id: str,
    gate: str,
    actor: str = "system",
    reason: str = "",
) -> Project:
    normalized_gate = normalize_gate(gate)
    if normalized_gate not in GATE_REJECTIONS:
        raise WorkflowError(f"Gate cannot be rejected: {normalized_gate}")
    expected_statuses, rollback_status = GATE_REJECTIONS[normalized_gate]
    if isinstance(expected_statuses, ProjectStatus):
        expected_statuses = (expected_statuses,)
    project = load_project_for_workflow(db, project_id)

    if project.status not in expected_statuses:
        expected = " or ".join(status.value for status in expected_statuses)
        raise WorkflowError(
            f"Cannot reject {normalized_gate} gate when project is {project.status.value}; "
            f"expected {expected}."
        )

    review_gate = find_gate(project, normalized_gate)
    if review_gate is None:
        raise WorkflowError(f"Review gate not found: {normalized_gate}")

    review_gate.status = ReviewGateStatus.REJECTED
    review_gate.reviewed_at = datetime.now(timezone.utc)
    transition_project(
        db,
        project,
        to_status=rollback_status,
        trigger=f"reject_gate:{normalized_gate}",
        actor=actor,
        metadata={
            "gate": normalized_gate,
            "review_gate_id": str(review_gate.id),
            "reason": reason,
        },
    )

    db.commit()
    db.refresh(project)
    return load_project_for_workflow(db, str(project.id))


def require_status(project: Project, required_status: ProjectStatus, action: str) -> None:
    if project.status != required_status:
        raise WorkflowError(
            f"Cannot {action} while project is {project.status.value}; "
            f"expected {required_status.value}."
        )


def reset_review_gate(project: Project, gate: str) -> None:
    review_gate = find_gate(project, normalize_gate(gate))
    if review_gate is None:
        raise WorkflowError(f"Review gate not found: {gate}")

    review_gate.status = ReviewGateStatus.PENDING
    review_gate.reviewed_at = None


def transition_project(
    db: Session,
    project: Project,
    to_status: ProjectStatus,
    trigger: str,
    actor: str = "system",
    metadata: dict[str, Any] | None = None,
) -> None:
    from_status = project.status
    project.status = to_status
    db.add(
        ProjectTransition(
            project_id=project.id,
            from_status=from_status,
            to_status=to_status,
            trigger=trigger,
            actor=actor,
            metadata_=metadata or {},
        )
    )


def load_project_for_workflow(db: Session, project_id: str) -> Project:
    project = (
        db.query(Project)
        .options(
            selectinload(Project.review_gates),
            selectinload(Project.transitions),
            selectinload(Project.concepts),
            selectinload(Project.brief),
        )
        .filter(Project.id == project_id)
        .one_or_none()
    )

    if project is None:
        raise ProjectNotFoundError(f"Project not found: {project_id}")

    return project


def normalize_gate(gate: str) -> str:
    normalized = gate.strip().lower().replace("-", "_")
    aliases = {
        "concept_review": "concept",
        "script_review": "script",
        "video": "final_video",
        "final": "final_video",
    }
    normalized = aliases.get(normalized, normalized)

    if normalized not in GATE_TRANSITIONS:
        raise WorkflowError(f"Unknown review gate: {gate}")

    return normalized


# Gate identity is positional: gates are created in this fixed order.
GATE_SEQUENCES = {
    "concept": 1,
    "script": 2,
    "final_video": 3,
}


def find_gate(project: Project, normalized_gate: str):
    sequence = GATE_SEQUENCES.get(normalized_gate)
    if sequence is None:
        return None

    return next((gate for gate in project.review_gates if gate.sequence == sequence), None)
