import re
from decimal import Decimal
from typing import Any, Protocol

from sqlalchemy.orm import Session

from shotstudio_api.models import (
    GenerationJob,
    GenerationJobStatus,
    Project,
    ProjectStatus,
    ProviderCostRecord,
    ShotPlan,
)
from shotstudio_api.workflow_service import (
    WorkflowError,
    load_project_for_workflow,
    require_status,
    reset_review_gate,
    transition_project,
)


class VideoProvider(Protocol):
    name: str
    model: str
    cost_per_second_usd: Decimal

    def generate_video(self, shot_plan: ShotPlan) -> dict[str, Any]: ...


class MockVideoProvider:
    """Deterministic video provider used for local development and evals.

    Real providers (Runway first) must implement the same interface, return the
    same result structure, and report cost through ProviderCostRecord rows.
    """

    name = "mock"
    model = "mock-video-v1"
    cost_per_second_usd = Decimal("0.05")

    def generate_video(self, shot_plan: ShotPlan) -> dict[str, Any]:
        duration = shot_plan.content.get("total_duration_seconds", 0)

        return {
            "video_uri": f"mock://videos/{shot_plan.id}.mp4",
            "duration_seconds": duration,
            "aspect_ratio": shot_plan.content.get("aspect_ratio", "9:16"),
            "shot_count": len(shot_plan.content.get("shots", [])),
        }


def get_video_provider(
    name: str, purpose: str = "final", reference_image_url: str | None = None
) -> VideoProvider:
    normalized = name.strip().lower()
    if normalized in {"mock", "template"}:
        return MockVideoProvider()
    if normalized == "kling":
        from shotstudio_api.kling_video import KlingVideoProvider

        return KlingVideoProvider(purpose=purpose)
    if normalized == "seedance":
        from shotstudio_api.seedance_video import SeedanceVideoProvider

        return SeedanceVideoProvider(
            purpose=purpose, reference_image_url=reference_image_url
        )
    if normalized == "fal":
        from shotstudio_api.fal_video import FalVideoProvider

        return FalVideoProvider(purpose=purpose)
    raise WorkflowError(f"Unknown video provider: {name}")


def pick_clip_duration(shot_plan: ShotPlan, minimum: int, maximum: int) -> int:
    """Clamp the plan's total duration into a provider's clip-length range.

    Providers generate one 3-15s clip per call; multi-shot plans longer than
    the maximum get compressed into one clip until per-shot stitching lands.
    """
    total = int(shot_plan.content.get("total_duration_seconds", maximum) or maximum)
    return max(minimum, min(maximum, total))


def _shot_visual(shot: dict) -> str:
    """Pull the visual description from a shot, tolerant of schema drift."""
    raw = (
        shot.get("prompt")
        or shot.get("visual_direction")
        or shot.get("description")
        or ""
    )
    # Strip per-shot boilerplate that repeats across every shot and the
    # on-screen caption directive (we render one continuous clip, no overlays).
    cleaned = re.sub(r'On-screen caption:\s*"[^"]*"\.?', "", raw)
    cleaned = re.sub(r"On-screen caption:.*", "", cleaned)
    cleaned = re.sub(r"Vertical 9:16[.,]?\s*", "", cleaned)
    cleaned = re.sub(r"tone:[^.]*\.?", "", cleaned, flags=re.IGNORECASE)
    return " ".join(cleaned.split()).rstrip(". ")


def build_clip_prompt(shot_plan: ShotPlan) -> str:
    shots = shot_plan.content.get("shots", [])
    beats = " Then ".join(
        visual for shot in shots[:4] if (visual := _shot_visual(shot))
    )
    if not beats:
        beats = "A clean, product-focused short-form advertisement"
    return (
        f"Vertical 9:16 short-form video. {beats}. "
        "Fast-paced, high production value, no text overlays."
    )


def get_default_video_provider() -> VideoProvider:
    return MockVideoProvider()


def generate_video_for_project(
    db: Session,
    project_id: str,
    actor: str = "system",
    provider: VideoProvider | None = None,
) -> Project:
    provider = provider or get_default_video_provider()
    project = load_project_for_workflow(db, project_id)
    require_status(project, ProjectStatus.SCRIPT_APPROVED, "generate video")

    shot_plan = select_latest_shot_plan(project)
    job = GenerationJob(
        project_id=project.id,
        provider=provider.name,
        status=GenerationJobStatus.RUNNING,
        request_payload={"shot_plan_id": str(shot_plan.id)},
    )
    db.add(job)
    db.flush()

    transition_project(
        db,
        project,
        to_status=ProjectStatus.VIDEO_GENERATING,
        trigger="start_video_generation",
        actor=actor,
        metadata={"generation_job_id": str(job.id), "provider": provider.name},
    )

    result = provider.generate_video(shot_plan)
    duration_seconds = int(result.get("duration_seconds", 0))

    job.status = GenerationJobStatus.SUCCEEDED
    job.result_payload = result | {"model": provider.model}
    reset_review_gate(project, "final_video")
    db.add(
        ProviderCostRecord(
            generation_job_id=job.id,
            provider=provider.name,
            model=provider.model,
            units=duration_seconds,
            unit_name="seconds",
            estimated_cost_usd=provider.cost_per_second_usd * duration_seconds,
        )
    )

    transition_project(
        db,
        project,
        to_status=ProjectStatus.VIDEO_READY,
        trigger="video_generation_succeeded",
        actor=actor,
        metadata={
            "generation_job_id": str(job.id),
            "video_uri": result.get("video_uri"),
        },
    )

    db.commit()
    db.refresh(project)
    return load_project_for_workflow(db, str(project.id))


def select_latest_shot_plan(project: Project) -> ShotPlan:
    if not project.shot_plans:
        raise WorkflowError(f"Project has no shot plan to generate video from: {project.id}")

    return sorted(project.shot_plans, key=lambda shot_plan: shot_plan.created_at)[-1]
