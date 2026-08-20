from typing import Any, Protocol

from sqlalchemy.orm import Session

from shotstudio_api.models import (
    Brief,
    Concept,
    GenerationJob,
    GenerationJobStatus,
    Project,
    ProjectStatus,
    ReviewGateStatus,
    Script,
    ShotPlan,
)
from shotstudio_api.workflow_service import (
    WorkflowError,
    find_gate,
    load_project_for_workflow,
    require_status,
    reset_review_gate,
    transition_project,
)


class ScriptProvider(Protocol):
    name: str
    model: str

    def generate_script(self, brief: Brief, concept: Concept) -> dict[str, Any]: ...


class TemplateScriptProvider:
    """Deterministic script provider used for local development and evals.

    Real LLM providers must implement the same interface and return the same
    machine-readable script structure.
    """

    name = "template"
    model = "template-script-v1"

    def generate_script(self, brief: Brief, concept: Concept) -> dict[str, Any]:
        purpose = brief.purpose.strip().rstrip(".!?")
        audience = brief.audience.strip().rstrip(".!?")
        offer = brief.offer.strip().rstrip(".!?")

        hook = f"Stop scrolling: {offer} is here."
        cta = f"Try {offer} today."
        scenes = [
            {
                "sequence": 1,
                "beat": "hook",
                "caption": hook,
                # Spoken narration for the voiceover pass — distinct from the
                # short on-screen caption.
                "voiceover": f"Stop scrolling. {offer} changes everything.",
                "visual_direction": f"Fast cut opener for {audience}, bold on-screen text.",
                "duration_seconds": 3,
            },
            {
                "sequence": 2,
                "beat": "problem",
                "caption": f"Made for {audience}.",
                "voiceover": f"For {audience}, the old way wastes time and money.",
                "visual_direction": "Relatable problem moment, handheld feel.",
                "duration_seconds": 6,
            },
            {
                "sequence": 3,
                "beat": "payoff",
                "caption": f"{purpose}.",
                "voiceover": f"With {offer}, you get exactly this: {purpose}.",
                "visual_direction": f"Show the offer in action. Keep the tone {brief.tone}.",
                "duration_seconds": 8,
            },
            {
                "sequence": 4,
                "beat": "cta",
                "caption": cta,
                "voiceover": f"Try {offer} today and see the difference yourself.",
                "visual_direction": "End card with CTA text and logo.",
                "duration_seconds": 3,
            },
        ]

        return {
            "version": 1,
            "concept_title": concept.title,
            "hook": hook,
            "cta": cta,
            "tone": brief.tone,
            "platform_targets": list(brief.platforms),
            "scenes": scenes,
            "captions": [scene["caption"] for scene in scenes],
        }


def get_default_script_provider() -> ScriptProvider:
    return TemplateScriptProvider()


def get_script_provider(name: str) -> ScriptProvider:
    normalized = name.strip().lower()
    if normalized == "template":
        return TemplateScriptProvider()
    if normalized in {"agent", "langgraph"}:
        import os

        from shotstudio_api.config import get_settings

        if not (get_settings().anthropic_api_key or os.getenv("ANTHROPIC_API_KEY")):
            raise WorkflowError(
                "Agent script provider requires ANTHROPIC_API_KEY (env or .env)."
            )
        from shotstudio_api.agents import LangGraphScriptProvider

        return LangGraphScriptProvider()
    raise WorkflowError(f"Unknown script provider: {name}")


def generate_script_for_project(
    db: Session,
    project_id: str,
    actor: str = "system",
    provider: ScriptProvider | None = None,
) -> Project:
    provider = provider or get_default_script_provider()
    project = load_project_for_workflow(db, project_id)
    require_status(project, ProjectStatus.CONCEPT_APPROVED, "generate script")

    concept = select_concept(project)
    request_payload = {
        "purpose": project.brief.purpose,
        "audience": project.brief.audience,
        "offer": project.brief.offer,
        "tone": project.brief.tone,
        "platforms": list(project.brief.platforms),
        "concept_id": str(concept.id),
        "concept_body": concept.body,
    }

    job = GenerationJob(
        project_id=project.id,
        provider=provider.name,
        status=GenerationJobStatus.RUNNING,
        request_payload=request_payload,
    )
    db.add(job)
    db.flush()

    script_content = provider.generate_script(project.brief, concept)
    script = Script(project_id=project.id, content=script_content)
    db.add(script)
    db.flush()
    reset_review_gate(project, "script")

    job.status = GenerationJobStatus.SUCCEEDED
    job.result_payload = {"script_id": str(script.id), "model": provider.model}

    transition_project(
        db,
        project,
        to_status=ProjectStatus.SCRIPT_READY,
        trigger="generate_script",
        actor=actor,
        metadata={
            "script_id": str(script.id),
            "generation_job_id": str(job.id),
            "provider": provider.name,
        },
    )

    db.commit()
    db.refresh(project)
    return load_project_for_workflow(db, str(project.id))


class ShotPlanProvider(Protocol):
    name: str
    model: str

    def generate_shot_plan(self, brief: Brief, script: Script) -> dict[str, Any]: ...


# Deterministic per-beat cinematography defaults for structured shot prompts.
# Keyed by script beat; unknown beats fall back to the "default" entry.
SHOT_CAMERA_MOVES = {
    "hook": "fast push-in",
    "problem": "handheld tracking shot",
    "payoff": "slow orbit",
    "cta": "locked-off hero shot",
    "default": "steady medium shot",
}

SHOT_LENSES = {
    "hook": "35mm",
    "problem": "35mm",
    "payoff": "macro",
    "cta": "50mm",
    "default": "35mm",
}

SHOT_MOTION_SPEEDS = {
    "hook": "fast",
    "problem": "moderate",
    "payoff": "slow, deliberate",
    "cta": "static",
    "default": "moderate",
}


def lighting_for_tone(tone: str) -> str:
    """Map the brief's tone to a deterministic lighting direction."""
    normalized = tone.lower()
    if any(word in normalized for word in ("energetic", "bold", "fast", "playful")):
        return "bright high-key studio lighting"
    if any(word in normalized for word in ("calm", "premium", "luxury", "elegant", "warm")):
        return "soft golden-hour lighting"
    return "clean softbox lighting"


class TemplateShotPlanProvider:
    """Deterministic shot plan provider derived from the approved script."""

    name = "template"
    model = "template-shot-plan-v1"

    def generate_shot_plan(self, brief: Brief, script: Script) -> dict[str, Any]:
        scenes = script.content.get("scenes", [])
        lighting = lighting_for_tone(brief.tone)
        shots = []
        for scene in scenes:
            beat = scene["beat"]
            camera_move = SHOT_CAMERA_MOVES.get(beat, SHOT_CAMERA_MOVES["default"])
            lens = SHOT_LENSES.get(beat, SHOT_LENSES["default"])
            motion_speed = SHOT_MOTION_SPEEDS.get(beat, SHOT_MOTION_SPEEDS["default"])
            visual = scene["visual_direction"]
            shots.append(
                {
                    "sequence": scene["sequence"],
                    "beat": beat,
                    # Kept for backward compatibility; recomposed from the
                    # structured fields below plus the caption/tone boilerplate.
                    "prompt": (
                        f"{visual} Camera: {camera_move}, {lens} lens. "
                        f"Lighting: {lighting}. Motion: {motion_speed}. "
                        f"On-screen caption: \"{scene['caption']}\". "
                        f"Vertical 9:16, tone: {brief.tone}."
                    ),
                    "caption": scene["caption"],
                    "visual": visual,
                    "camera_move": camera_move,
                    "lens": lens,
                    "lighting": lighting,
                    "motion_speed": motion_speed,
                    # The advertised product, stamped on every shot so prompt
                    # builders can name it on product beats.
                    "product": brief.offer,
                    "duration_seconds": scene["duration_seconds"],
                    "aspect_ratio": "9:16",
                }
            )

        return {
            "version": 1,
            "script_version": script.content.get("version"),
            "aspect_ratio": "9:16",
            "total_duration_seconds": sum(shot["duration_seconds"] for shot in shots),
            "platform_targets": list(brief.platforms),
            "shots": shots,
        }


def get_default_shot_plan_provider() -> ShotPlanProvider:
    return TemplateShotPlanProvider()


def generate_shot_plan_for_project(
    db: Session,
    project_id: str,
    actor: str = "system",
    provider: ShotPlanProvider | None = None,
) -> Project:
    provider = provider or get_default_shot_plan_provider()
    project = load_project_for_workflow(db, project_id)
    require_status(project, ProjectStatus.SCRIPT_APPROVED, "generate shot plan")

    script = select_latest_script(project)
    latest_plan = (
        sorted(project.shot_plans, key=lambda plan: plan.created_at)[-1]
        if project.shot_plans
        else None
    )
    if latest_plan is not None:
        # A plan can be redone after the final video was rejected, or when a
        # newer script superseded it; otherwise block accidental duplicates.
        final_gate = find_gate(project, "final_video")
        video_was_rejected = (
            final_gate is not None and final_gate.status == ReviewGateStatus.REJECTED
        )
        plan_is_current = latest_plan.created_at >= script.created_at
        if plan_is_current and not video_was_rejected:
            raise WorkflowError(f"Project already has a shot plan: {project.id}")
    job = GenerationJob(
        project_id=project.id,
        provider=provider.name,
        status=GenerationJobStatus.RUNNING,
        request_payload={"script_id": str(script.id)},
    )
    db.add(job)
    db.flush()

    shot_plan_content = provider.generate_shot_plan(project.brief, script)
    shot_plan = ShotPlan(project_id=project.id, content=shot_plan_content)
    db.add(shot_plan)
    db.flush()

    job.status = GenerationJobStatus.SUCCEEDED
    job.result_payload = {"shot_plan_id": str(shot_plan.id), "model": provider.model}

    transition_project(
        db,
        project,
        to_status=ProjectStatus.SCRIPT_APPROVED,
        trigger="generate_shot_plan",
        actor=actor,
        metadata={
            "shot_plan_id": str(shot_plan.id),
            "generation_job_id": str(job.id),
            "provider": provider.name,
        },
    )

    db.commit()
    db.refresh(project)
    return load_project_for_workflow(db, str(project.id))


def select_latest_script(project: Project) -> Script:
    if not project.scripts:
        raise WorkflowError(f"Project has no script to plan shots from: {project.id}")

    return sorted(project.scripts, key=lambda script: script.created_at)[-1]


def select_concept(project: Project) -> Concept:
    concept = next(
        (concept for concept in project.concepts if concept.is_selected),
        project.concepts[0] if project.concepts else None,
    )

    if concept is None:
        raise WorkflowError(f"Project has no concept to script: {project.id}")

    return concept
