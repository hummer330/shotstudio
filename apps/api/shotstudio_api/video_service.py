import re
import tempfile
import uuid
from decimal import Decimal
from pathlib import Path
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

PER_SHOT_VIDEO_GENERATION_FEATURE = "per_shot_video_generation"

# Artifacts the video models keep producing on commercial product shots;
# passed to providers that support negative prompts (Kling).
NEGATIVE_PROMPT = (
    "warped hands, distorted face, text artifacts, watermark, morphing logo, "
    "low quality, blurry"
)

MAX_SHOTS_PER_BATCH = 8

# Hook/problem beats sell the story, not the product — they never get the
# reference image or the "Product:" prompt line. Everything else
# (solution/payoff/cta/end_card, or a missing beat) is a product beat.
NON_PRODUCT_BEATS = {"hook", "problem"}


def is_product_beat(shot: dict) -> bool:
    """True when the shot should show/name the actual product."""
    return shot.get("beat") not in NON_PRODUCT_BEATS


class VideoProvider(Protocol):
    name: str
    model: str
    cost_per_second_usd: Decimal
    min_clip_seconds: int
    max_clip_seconds: int

    def generate_video(self, shot_plan: ShotPlan) -> dict[str, Any]: ...

    def generate_clip(
        self,
        prompt: str,
        duration_seconds: float,
        *,
        negative_prompt: str | None = None,
        reference_image_url: str | None = None,
    ) -> dict[str, Any]:
        """Render one clip; returns at least {clip_uri, duration_seconds}.

        reference_image_url grounds the product's appearance (image-to-video
        first frame) where the provider supports it; an empty string means
        "explicitly no reference image" and must override instance defaults.
        """
        ...


class MockVideoProvider:
    """Deterministic video provider used for local development and evals.

    Real providers (Runway first) must implement the same interface, return the
    same result structure, and report cost through ProviderCostRecord rows.
    """

    name = "mock"
    model = "mock-video-v1"
    cost_per_second_usd = Decimal("0.05")
    min_clip_seconds = 1
    max_clip_seconds = 30

    def generate_video(self, shot_plan: ShotPlan) -> dict[str, Any]:
        duration = pick_clip_duration(
            shot_plan, minimum=self.min_clip_seconds, maximum=self.max_clip_seconds
        )
        clip = self.generate_clip(build_clip_prompt(shot_plan), duration)

        return {
            "video_uri": clip["clip_uri"],
            "duration_seconds": clip["duration_seconds"],
            "aspect_ratio": shot_plan.content.get("aspect_ratio", "9:16"),
            "shot_count": len(shot_plan.content.get("shots", [])),
        }

    def generate_clip(
        self,
        prompt: str,
        duration_seconds: float,
        *,
        negative_prompt: str | None = None,
        reference_image_url: str | None = None,
    ) -> dict[str, Any]:
        return {
            "clip_uri": f"mock://clips/{uuid.uuid4()}.mp4",
            "duration_seconds": int(duration_seconds),
            "aspect_ratio": "9:16",
            "prompt": prompt,
            # Echoed (not used) so per-shot evals can assert routing.
            "reference_image_url": reference_image_url or None,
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
    if normalized == "veo":
        from shotstudio_api.veo_video import VeoVideoProvider

        return VeoVideoProvider(purpose=purpose, reference_image_url=reference_image_url)
    if normalized == "minimax":
        from shotstudio_api.minimax_video import MiniMaxVideoProvider

        return MiniMaxVideoProvider(
            purpose=purpose, reference_image_url=reference_image_url
        )
    if normalized == "stock":
        from shotstudio_api.stock_video import StockFootageProvider

        return StockFootageProvider()
    raise WorkflowError(f"Unknown video provider: {name}")


def pick_clip_duration(shot_plan: ShotPlan, minimum: int, maximum: int) -> int:
    """Clamp the plan's total duration into a provider's clip-length range.

    Providers generate one 3-15s clip per call; on the default single-clip path
    multi-shot plans longer than the maximum get compressed into one clip. The
    per-shot path (per_shot_video_generation flag) renders each shot separately.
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


def build_shot_prompt(shot: dict) -> str:
    """Compose a commercial-grade prompt for a single shot.

    Structured shots (visual/camera_move/lens/lighting/motion_speed) get full
    cinematography direction; older shot dicts that only carry `prompt` fall
    back to the stripped visual description with generic defaults.
    """
    visual = shot.get("visual") or _shot_visual(shot)
    if not visual:
        visual = "A clean, product-focused shot"
    camera_move = shot.get("camera_move") or "steady medium shot"
    lens = shot.get("lens") or "35mm"
    lighting = shot.get("lighting") or "clean softbox lighting"
    motion_speed = shot.get("motion_speed") or "moderate"
    # Name the actual product on product beats so the model renders the right
    # object instead of hallucinating one — never on hook/problem beats.
    product = shot.get("product")
    product_line = f"Product: {product}. " if product and is_product_beat(shot) else ""
    return (
        f"Vertical 9:16 commercial product video. {product_line}{visual}. "
        f"Camera: {camera_move}, {lens} lens. "
        f"Lighting: {lighting}. "
        f"Motion: {motion_speed}. "
        "High production value, clean composition, advertising-grade color grade, "
        "no text, no watermark."
    )


def clamp_shot_duration(provider: VideoProvider, duration_seconds: float) -> int:
    """Clamp a per-shot duration into the provider's per-clip range."""
    minimum = getattr(provider, "min_clip_seconds", 3)
    maximum = getattr(provider, "max_clip_seconds", 10)
    return max(minimum, min(maximum, int(duration_seconds)))


def get_default_video_provider() -> VideoProvider:
    return MockVideoProvider()


def generate_video_for_project(
    db: Session,
    project_id: str,
    actor: str = "system",
    provider: VideoProvider | None = None,
    per_shot: bool = False,
    shot_indices: list[int] | None = None,
) -> Project:
    provider = provider or get_default_video_provider()
    project = load_project_for_workflow(db, project_id)
    require_status(project, ProjectStatus.SCRIPT_APPROVED, "generate video")

    shot_plan = select_latest_shot_plan(project)

    if per_shot:
        return _generate_video_per_shot(
            db, project, shot_plan, provider, actor, shot_indices=shot_indices
        )
    if shot_indices is not None:
        raise WorkflowError("Shot subset regeneration requires the per-shot path (--per-shot).")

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

    try:
        result = provider.generate_video(shot_plan)
    except Exception:
        _fail_video_generation(db, project, job, actor)
        raise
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


def _generate_video_per_shot(
    db: Session,
    project: Project,
    shot_plan: ShotPlan,
    provider: VideoProvider,
    actor: str,
    shot_indices: list[int] | None = None,
) -> Project:
    """Generate one clip per shot, record a GenerationJob per clip, then stitch.

    Enabled via the per_shot_video_generation feature flag / --per-shot CLI
    flag; the single-clip path above stays the default.

    shot_indices (0-based) selects a subset to regenerate: those shots get new
    GenerationJobs and provider calls, while every other shot reuses the
    clip_uri from its latest SUCCEEDED job for this shot plan — no new job
    rows, no provider cost for reused shots. All clips (reused + new) are
    stitched in shot order; the batch payload lands on the last NEW job
    (the subset is processed in ascending shot order, so that is the
    highest-index regenerated shot).
    """
    from shotstudio_api.config import get_settings
    from shotstudio_api.editing_service import persist_stitched_video, stitch_clips

    shots = shot_plan.content.get("shots", [])[:MAX_SHOTS_PER_BATCH]
    if not shots:
        raise WorkflowError(f"Shot plan has no shots to generate video from: {shot_plan.id}")

    regenerate: list[int] | None = None
    reused_uris: dict[int, str] = {}
    if shot_indices is not None:
        regenerate = sorted(set(shot_indices))
        invalid = [index for index in regenerate if index < 0 or index >= len(shots)]
        if invalid:
            raise WorkflowError(
                f"Shot indices out of range for plan with {len(shots)} shots: {invalid}"
            )
        missing = []
        for index in range(len(shots)):
            if index in regenerate:
                continue
            clip_uri = _latest_succeeded_clip_uri(db, project, shot_plan, index)
            if clip_uri is None:
                missing.append(index)
            else:
                reused_uris[index] = clip_uri
        if missing:
            raise WorkflowError(
                f"Shots {missing} have no prior succeeded clip for shot plan "
                f"{shot_plan.id}; run a full per-shot batch first (without --shots)."
            )

    # Ground product shots with the provider's reference image; hook/problem
    # beats get "" which explicitly disables any instance-level default.
    provider_reference = getattr(provider, "reference_image_url", None)

    jobs: list[GenerationJob] = []
    for index, shot in enumerate(shots):
        if regenerate is not None and index not in regenerate:
            continue
        shot_reference = provider_reference if is_product_beat(shot) else None
        job = GenerationJob(
            project_id=project.id,
            provider=provider.name,
            status=GenerationJobStatus.QUEUED,
            request_payload={
                "shot_plan_id": str(shot_plan.id),
                "shot_index": index,
                "shot_sequence": shot.get("sequence"),
                "prompt": build_shot_prompt(shot),
                "negative_prompt": NEGATIVE_PROMPT,
                "reference_image_url": shot_reference,
            },
        )
        db.add(job)
        jobs.append(job)
    db.flush()

    transition_project(
        db,
        project,
        to_status=ProjectStatus.VIDEO_GENERATING,
        trigger="start_video_generation",
        actor=actor,
        metadata={
            "generation_job_id": str(jobs[0].id),
            "provider": provider.name,
            "per_shot": True,
            "shot_count": len(shots),
            "regenerated_shots": regenerate,
        },
    )

    clip_uris: list[str] = []
    for index, shot in enumerate(shots):
        if regenerate is not None and index not in regenerate:
            clip_uris.append(reused_uris[index])
            continue
        job = next(job for job in jobs if job.request_payload["shot_index"] == index)
        prompt = job.request_payload["prompt"]
        duration = clamp_shot_duration(provider, shot.get("duration_seconds", 0))
        job.status = GenerationJobStatus.RUNNING
        try:
            clip = provider.generate_clip(
                prompt,
                duration,
                negative_prompt=NEGATIVE_PROMPT,
                reference_image_url=job.request_payload["reference_image_url"] or "",
            )
        except Exception:
            _fail_video_generation(
                db,
                project,
                job,
                actor,
                pending_jobs=[
                    pending
                    for pending in jobs
                    if pending.status == GenerationJobStatus.QUEUED
                ],
            )
            raise

        clip_duration = int(clip.get("duration_seconds", duration))
        clip_uris.append(clip["clip_uri"])
        job.status = GenerationJobStatus.SUCCEEDED
        job.result_payload = {
            "shot_index": index,
            "clip_uri": clip["clip_uri"],
            "duration_seconds": clip_duration,
            "model": provider.model,
            "reference_image_url": clip.get("reference_image_url"),
        }
        db.add(
            ProviderCostRecord(
                generation_job_id=job.id,
                provider=provider.name,
                model=provider.model,
                units=clip_duration,
                unit_name="seconds",
                estimated_cost_usd=provider.cost_per_second_usd * clip_duration,
            )
        )

    work_dir = Path(tempfile.mkdtemp(prefix="shotstudio-stitch-"))
    stitched_uri = stitch_clips(clip_uris, work_dir)
    video_uri = stitched_uri or clip_uris[0]
    if stitched_uri is not None:
        # Persist to media_dir — tempdirs get purged by the OS, breaking the
        # persist-artifacts rule — and reference it by its /media URL path.
        persisted_uri = persist_stitched_video(
            stitched_uri, Path(get_settings().media_dir), str(project.id)
        )
        if persisted_uri:
            video_uri = persisted_uri
    batch = {
        "video_uri": video_uri,
        "clip_uris": clip_uris,
        "shot_count": len(shots),
        "purpose": getattr(provider, "purpose", None),
        "stitched": stitched_uri is not None,
        "regenerated_shots": regenerate,
    }
    # Top-level video_uri keeps the last job compatible with project detail
    # and export, which look up the final artifact by that key. For subset
    # runs the batch lands on the last newly generated job (see docstring).
    jobs[-1].result_payload = jobs[-1].result_payload | {
        "video_uri": video_uri,
        "batch": batch,
    }

    reset_review_gate(project, "final_video")
    transition_project(
        db,
        project,
        to_status=ProjectStatus.VIDEO_READY,
        trigger="video_generation_succeeded",
        actor=actor,
        metadata={
            "generation_job_id": str(jobs[-1].id),
            "video_uri": video_uri,
            "per_shot": True,
            "stitched": stitched_uri is not None,
            "regenerated_shots": regenerate,
        },
    )

    db.commit()
    db.refresh(project)
    return load_project_for_workflow(db, str(project.id))


def _latest_succeeded_clip_uri(
    db: Session, project: Project, shot_plan: ShotPlan, shot_index: int
) -> str | None:
    """Latest succeeded per-shot clip for a plan + shot index, or None."""
    candidates = (
        db.query(GenerationJob)
        .filter(
            GenerationJob.project_id == project.id,
            GenerationJob.status == GenerationJobStatus.SUCCEEDED,
        )
        .order_by(GenerationJob.created_at.desc())
        .all()
    )
    for job in candidates:
        payload = job.request_payload or {}
        result = job.result_payload or {}
        if (
            payload.get("shot_plan_id") == str(shot_plan.id)
            and payload.get("shot_index") == shot_index
            and result.get("clip_uri")
        ):
            return result["clip_uri"]
    return None


def _fail_video_generation(
    db: Session,
    project: Project,
    job: GenerationJob,
    actor: str,
    pending_jobs: list[GenerationJob] | None = None,
) -> None:
    """Mark the running job failed and roll the project back for a retry.

    Per-shot batches pre-create one job per shot; jobs that were never
    attempted are canceled so no row is left stuck in a queued/running state.
    """
    job.status = GenerationJobStatus.FAILED
    for pending in pending_jobs or []:
        pending.status = GenerationJobStatus.CANCELED
    transition_project(
        db,
        project,
        to_status=ProjectStatus.SCRIPT_APPROVED,
        trigger="video_generation_failed",
        actor=actor,
        metadata={"generation_job_id": str(job.id), "provider": job.provider},
    )
    db.commit()


def select_latest_shot_plan(project: Project) -> ShotPlan:
    if not project.shot_plans:
        raise WorkflowError(f"Project has no shot plan to generate video from: {project.id}")

    return sorted(project.shot_plans, key=lambda shot_plan: shot_plan.created_at)[-1]
