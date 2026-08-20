"""One-click pipeline orchestration with review-gate pauses.

`run_pipeline` advances a project from its current status through every
subsequent stage — concept, script, shot plan, video, optional voiceover/mix,
export — pausing at each human review gate unless `auto_approve` is on. It is
safely re-callable: already-done stages are skipped (idempotent resume), and a
finished project is a no-op. Gate transitions always go through
`workflow_service.approve_review_gate`; statuses are never mutated directly
and the orchestrator never rejects — rejection/rollback stays a human action.
"""

from typing import Any

from sqlalchemy.orm import Session

from shotstudio_api.editing_service import mix_audio_for_project
from shotstudio_api.export_service import export_project
from shotstudio_api.generation_service import (
    ScriptProvider,
    generate_script_for_project,
    generate_shot_plan_for_project,
)
from shotstudio_api.models import Project, ProjectStatus, ReviewGateStatus
from shotstudio_api.project_service import regenerate_concept
from shotstudio_api.video_service import VideoProvider, generate_video_for_project
from shotstudio_api.voice_service import VoiceProvider, generate_voiceover_for_project
from shotstudio_api.workflow_service import (
    approve_review_gate,
    find_gate,
    load_project_for_workflow,
)


def run_pipeline(
    db: Session,
    project_id: str,
    *,
    auto_approve: bool = False,
    script_provider: ScriptProvider | None = None,
    video_provider: VideoProvider | None = None,
    per_shot: bool = False,
    audio: bool = False,
    audio_provider: VoiceProvider | None = None,
    mix: bool = False,
    actor: str = "system",
) -> dict[str, Any]:
    """Advance the project until a gate needs a human or the pipeline is done.

    Returns a machine-readable report:
    {project_id, final_status, steps: [{stage, action, result}],
     stopped_at_gate: <gate name or null>}.
    """
    steps: list[dict[str, str]] = []
    project = load_project_for_workflow(db, project_id)

    if project.status == ProjectStatus.DRAFT:
        project = regenerate_concept(db, project_id, actor=actor)
        steps.append(_step("concept", "generate", project))

    if project.status == ProjectStatus.CONCEPT_READY:
        if not auto_approve:
            return _report(project, steps, stopped_at_gate="concept")
        project = approve_review_gate(db, project_id, "concept", actor=actor)
        steps.append(_step("concept_gate", "approve", project))

    if project.status == ProjectStatus.CONCEPT_APPROVED:
        project = generate_script_for_project(
            db, project_id, actor=actor, provider=script_provider
        )
        steps.append(_step("script", "generate", project))

    if project.status == ProjectStatus.SCRIPT_READY:
        if not auto_approve:
            return _report(project, steps, stopped_at_gate="script")
        project = approve_review_gate(db, project_id, "script", actor=actor)
        steps.append(_step("script_gate", "approve", project))

    if project.status == ProjectStatus.SCRIPT_APPROVED:
        if _shot_plan_is_current(project):
            # Resume path: a current plan already exists (e.g. generated from
            # the UI), so don't pay for a duplicate.
            steps.append(_step("shot_plan", "reuse_existing", project))
        else:
            project = generate_shot_plan_for_project(db, project_id, actor=actor)
            steps.append(_step("shot_plan", "generate", project))
        project = generate_video_for_project(
            db, project_id, actor=actor, provider=video_provider, per_shot=per_shot
        )
        steps.append(_step("video", "generate", project))

    if project.status == ProjectStatus.VIDEO_READY:
        if not auto_approve:
            return _report(project, steps, stopped_at_gate="final_video")
        project = approve_review_gate(db, project_id, "final_video", actor=actor)
        steps.append(_step("final_video_gate", "approve", project))

    if project.status == ProjectStatus.APPROVED_FOR_PUBLISH:
        if audio:
            project = generate_voiceover_for_project(
                db, project_id, actor=actor, provider=audio_provider
            )
            steps.append(_step("voiceover", "generate", project))
            if mix:
                project = mix_audio_for_project(db, project_id, actor=actor)
                steps.append(_step("audio_mix", "mix", project))
        if not project.exports:
            project = export_project(db, project_id, actor=actor)
            steps.append(_step("export", "export", project))

    return _report(project, steps, stopped_at_gate=None)


def _shot_plan_is_current(project: Project) -> bool:
    """Mirror generation_service's duplicate guard: a plan is current when it
    is newer than the latest script and the final video was not rejected."""
    if not project.shot_plans or not project.scripts:
        return False
    final_gate = find_gate(project, "final_video")
    if final_gate is not None and final_gate.status == ReviewGateStatus.REJECTED:
        return False
    latest_plan = sorted(project.shot_plans, key=lambda plan: plan.created_at)[-1]
    latest_script = sorted(project.scripts, key=lambda script: script.created_at)[-1]
    return latest_plan.created_at >= latest_script.created_at


def _step(stage: str, action: str, project: Project) -> dict[str, str]:
    return {"stage": stage, "action": action, "result": project.status.value}


def _report(
    project: Project,
    steps: list[dict[str, str]],
    stopped_at_gate: str | None,
) -> dict[str, Any]:
    return {
        "project_id": str(project.id),
        "final_status": project.status.value,
        "steps": steps,
        "stopped_at_gate": stopped_at_gate,
    }
