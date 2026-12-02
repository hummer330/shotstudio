import argparse
import base64
import json
import mimetypes
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[3]
FRAMEWORK_PATH = REPO_ROOT / "packages" / "agent-framework"
if str(FRAMEWORK_PATH) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_PATH))

from agent_framework import EvalCase, FeatureFlagRegistry  # noqa: E402

from shotstudio_api.database import SessionLocal  # noqa: E402
from shotstudio_api.eval_service import (  # noqa: E402
    AGENT_SCRIPT_GENERATION_FEATURE,
    EXPORT_FEATURE,
    GATE_REJECTION_FEATURE,
    PIPELINE_RUN_FEATURE,
    PROJECT_DRAFT_FEATURE,
    REVIEW_GATE_TRANSITIONS_FEATURE,
    SCRIPT_GENERATION_FEATURE,
    SCRIPT_REGENERATION_FEATURE,
    SHOT_PLAN_GENERATION_FEATURE,
    VIDEO_GENERATION_FEATURE,
    VIDEO_SHOT_REGENERATION_FEATURE,
    run_audio_generation_eval,
    run_pipeline_eval,
    run_project_draft_eval,
    run_review_gate_transition_eval,
    run_export_eval,
    run_gate_rejection_eval,
    run_script_generation_eval,
    run_script_regeneration_eval,
    run_shot_plan_eval,
    run_stock_footage_eval,
    run_video_generation_eval,
    run_video_generation_per_shot_eval,
    run_video_shot_regeneration_eval,
)
from shotstudio_api.editing_service import mix_audio_for_project  # noqa: E402
from shotstudio_api.export_service import export_project  # noqa: E402
from shotstudio_api.pipeline_service import run_pipeline  # noqa: E402
from shotstudio_api.voice_service import (  # noqa: E402
    AUDIO_GENERATION_FEATURE,
    AUDIO_MIX_FEATURE,
    generate_voiceover_for_project,
    get_voice_provider,
    select_latest_voiceover,
)
from shotstudio_api.video_service import (  # noqa: E402
    PER_SHOT_VIDEO_GENERATION_FEATURE,
    get_video_provider,
)
from shotstudio_api.generation_service import (  # noqa: E402
    generate_script_for_project,
    generate_shot_plan_for_project,
    get_script_provider,
)
from shotstudio_api.video_service import generate_video_for_project  # noqa: E402
from shotstudio_api.project_service import (  # noqa: E402
    create_project_draft,
    get_project_draft,
    get_project_workflow,
    project_to_workflow_response,
)
from shotstudio_api.schemas import CreateProjectDraftRequest  # noqa: E402
from shotstudio_api.workflow_service import (  # noqa: E402
    WorkflowError,
    approve_review_gate,
    reject_review_gate,
)


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    if args.command == "flags":
        return flags_command()
    if args.command == "create-project-from-fixture":
        return create_project_from_fixture_command(args.fixture)
    if args.command == "inspect-project":
        return inspect_project_command(args.project_id)
    if args.command == "approve-gate":
        return approve_gate_command(args.project_id, args.gate, args.actor)
    if args.command == "reject-gate":
        return reject_gate_command(args.project_id, args.gate, args.actor, args.reason)
    if args.command == "generate-script":
        return generate_script_command(args.project_id, args.actor, args.provider)
    if args.command == "generate-shot-plan":
        return workflow_action_command(generate_shot_plan_for_project, args.project_id, args.actor)
    if args.command == "generate-video":
        image_ref = args.image_url or _image_file_to_data_uri(args.image_file)
        return generate_video_command(
            args.project_id,
            args.actor,
            args.provider,
            args.purpose,
            image_ref,
            args.per_shot,
            args.shots,
        )
    if args.command == "export-project":
        return export_project_command(args.project_id, args.actor)
    if args.command == "generate-audio":
        return generate_audio_command(args.project_id, args.actor, args.provider, args.mix)
    if args.command == "run-pipeline":
        return run_pipeline_command(args)
    if args.command == "eval-pipeline-run":
        return eval_report_command(run_pipeline_eval, args.fixture, args.output_dir)
    if args.command == "eval-audio-generation":
        return eval_report_command(run_audio_generation_eval, args.fixture, args.output_dir)
    if args.command == "eval-project-draft":
        return eval_project_draft_command(args.fixture, args.output_dir)
    if args.command == "eval-review-gates":
        return eval_review_gates_command(args.fixture, args.output_dir)
    if args.command == "eval-script-generation":
        return eval_script_generation_command(args.fixture, args.output_dir)
    if args.command == "eval-shot-plan":
        return eval_report_command(run_shot_plan_eval, args.fixture, args.output_dir)
    if args.command == "eval-video-generation":
        return eval_report_command(run_video_generation_eval, args.fixture, args.output_dir)
    if args.command == "eval-video-generation-per-shot":
        return eval_report_command(run_video_generation_per_shot_eval, args.fixture, args.output_dir)
    if args.command == "eval-video-shot-regeneration":
        return eval_report_command(run_video_shot_regeneration_eval, args.fixture, args.output_dir)
    if args.command == "eval-stock-footage":
        return eval_report_command(run_stock_footage_eval, args.fixture, args.output_dir)
    if args.command == "eval-export":
        return eval_report_command(run_export_eval, args.fixture, args.output_dir)
    if args.command == "eval-gate-rejection":
        return eval_report_command(run_gate_rejection_eval, args.fixture, args.output_dir)
    if args.command == "eval-script-regeneration":
        return eval_report_command(run_script_regeneration_eval, args.fixture, args.output_dir)

    parser.print_help()
    return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="shotstudio",
        description="AI-friendly CLI for running ShotStudio without the UI.",
    )
    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("flags", help="Print feature flag state as JSON.")

    create_parser = subparsers.add_parser(
        "create-project-from-fixture",
        help="Create a persisted project draft from an eval fixture.",
    )
    create_parser.add_argument("fixture")

    inspect_parser = subparsers.add_parser("inspect-project", help="Inspect a project as JSON.")
    inspect_parser.add_argument("project_id")

    approve_parser = subparsers.add_parser(
        "approve-gate",
        help="Approve a review gate and record a project state transition.",
    )
    approve_parser.add_argument("project_id")
    approve_parser.add_argument("gate")
    approve_parser.add_argument("--actor", default="cli")

    reject_parser = subparsers.add_parser(
        "reject-gate",
        help="Reject a review gate and roll the project back for regeneration.",
    )
    reject_parser.add_argument("project_id")
    reject_parser.add_argument("gate")
    reject_parser.add_argument("--actor", default="cli")
    reject_parser.add_argument("--reason", default="")

    generate_script_parser = subparsers.add_parser(
        "generate-script",
        help="Generate a script for a concept-approved project and record the transition.",
    )
    generate_script_parser.add_argument("project_id")
    generate_script_parser.add_argument("--actor", default="cli")
    generate_script_parser.add_argument(
        "--provider",
        default="template",
        choices=["template", "agent"],
        help="template = deterministic; agent = LangGraph writer+critic pipeline (needs ANTHROPIC_API_KEY).",
    )

    shot_plan_parser = subparsers.add_parser(
        "generate-shot-plan",
        help="Generate a shot plan from the approved script.",
    )
    shot_plan_parser.add_argument("project_id")
    shot_plan_parser.add_argument("--actor", default="cli")

    video_parser = subparsers.add_parser(
        "generate-video",
        help="Generate a video from the shot plan and record provider cost.",
    )
    video_parser.add_argument("project_id")
    video_parser.add_argument("--actor", default="cli")
    video_parser.add_argument(
        "--provider",
        default="mock",
        choices=["mock", "kling", "seedance", "fal", "veo", "minimax", "stock"],
        help=(
            "mock = free deterministic; kling = official kling.ai API (KLING_API_KEY); "
            "seedance = BytePlus ModelArk (ARK_API_KEY); fal = fal.ai fallback (FAL_KEY); "
            "veo = Google Veo via Gemini API (GOOGLE_AI_API_KEY); "
            "minimax = MiniMax H3 open platform (MINIMAX_API_KEY); "
            "stock = free stock footage search (PEXELS_API_KEY or PIXABAY_API_KEY). "
            "All generative providers cost real money; stock footage is free."
        ),
    )
    video_parser.add_argument(
        "--purpose",
        default="final",
        choices=["draft", "quality", "final", "hero"],
        help=(
            "Per-provider model tier. kling: turbo/3.0/omni. "
            "seedance: draft=1.0-pro-fast (cheapest) / quality=1.5-pro / "
            "final=2.0 with native audio. fal: Wan/Kling/Veo. "
            "veo: draft/quality=3.1 Fast / final+hero=3.1 (native audio). "
            "minimax: single model (MiniMax-H3) for all tiers, native audio."
        ),
    )
    video_parser.add_argument(
        "--image-url",
        default=None,
        help=(
            "Optional product image URL used as the first frame (Seedance "
            "image-to-video). Renders the real product/logo instead of a "
            "hallucinated one."
        ),
    )
    video_parser.add_argument(
        "--image-file",
        default=None,
        help=(
            "Local product image path; encoded to a base64 data URI and used "
            "as the first frame. Alternative to --image-url."
        ),
    )
    video_parser.add_argument(
        "--per-shot",
        action="store_true",
        help=(
            "Generate one clip per shot (structured per-shot prompts) and "
            "stitch with ffmpeg when possible. Same as setting "
            "FEATURE_PER_SHOT_VIDEO_GENERATION=1. Default: single-clip render."
        ),
    )
    video_parser.add_argument(
        "--shots",
        default=None,
        help=(
            "Comma-separated 0-based shot indices to regenerate, e.g. "
            '"0,4". Requires --per-shot and a prior full per-shot batch: '
            "non-selected shots reuse their existing clips and cost nothing."
        ),
    )

    export_parser = subparsers.add_parser(
        "export-project",
        help="Export platform-ready captions, hashtags, and video metadata.",
    )
    export_parser.add_argument("project_id")
    export_parser.add_argument("--actor", default="cli")

    audio_parser = subparsers.add_parser(
        "generate-audio",
        help="Generate a voiceover (TTS + word timings + SRT) from the approved script.",
    )
    audio_parser.add_argument("project_id")
    audio_parser.add_argument("--actor", default="cli")
    audio_parser.add_argument(
        "--provider",
        default="mock",
        choices=["mock", "edge"],
        help=(
            "mock = free deterministic (default); edge = free neural TTS via "
            "the edge-tts package (needs network). Works regardless of the "
            "FEATURE_AUDIO_GENERATION flag, like --provider kling for video."
        ),
    )
    audio_parser.add_argument(
        "--mix",
        action="store_true",
        help=(
            "After the voiceover, mix it onto the project's video (ffmpeg) "
            "and persist the mp4 WITH audio. Same as setting "
            "FEATURE_AUDIO_MIX=1. Default: voiceover artifact only."
        ),
    )

    pipeline_parser = subparsers.add_parser(
        "run-pipeline",
        help=(
            "Advance a project through the whole pipeline, pausing at each "
            "review gate unless --auto-approve. Re-callable: resumes from the "
            "current status without regenerating finished stages."
        ),
    )
    pipeline_parser.add_argument("project_id")
    pipeline_parser.add_argument("--actor", default="cli")
    pipeline_parser.add_argument(
        "--auto-approve",
        action="store_true",
        help="Approve each review gate as it is reached and run through export.",
    )
    pipeline_parser.add_argument(
        "--script-provider",
        default="template",
        choices=["template", "agent"],
        help="template = deterministic; agent = LangGraph writer+critic pipeline (needs ANTHROPIC_API_KEY).",
    )
    pipeline_parser.add_argument(
        "--video-provider",
        default="mock",
        choices=["mock", "stock", "kling", "seedance", "fal", "veo", "minimax"],
        help=(
            "mock = free deterministic (default); stock = free stock footage "
            "(PEXELS_API_KEY or PIXABAY_API_KEY); kling/seedance/fal/veo/minimax cost "
            "real money per generation."
        ),
    )
    pipeline_parser.add_argument(
        "--per-shot",
        action="store_true",
        help="Generate one clip per shot and stitch with ffmpeg (same as FEATURE_PER_SHOT_VIDEO_GENERATION=1).",
    )
    pipeline_parser.add_argument(
        "--audio",
        action="store_true",
        help="After the final video gate, generate a voiceover (TTS + word timings + SRT).",
    )
    pipeline_parser.add_argument(
        "--audio-provider",
        default="mock",
        choices=["mock", "edge"],
        help="mock = free deterministic (default); edge = free neural TTS via edge-tts (needs network).",
    )
    pipeline_parser.add_argument(
        "--mix",
        action="store_true",
        help="With --audio, mix the voiceover onto the video with ffmpeg (same as FEATURE_AUDIO_MIX=1).",
    )

    pipeline_eval_parser = subparsers.add_parser(
        "eval-pipeline-run",
        help="Run deterministic checks for one-click pipeline runs with review-gate pauses.",
    )
    pipeline_eval_parser.add_argument("fixture")
    pipeline_eval_parser.add_argument("--output-dir", default=None)

    audio_eval_parser = subparsers.add_parser(
        "eval-audio-generation",
        help="Run deterministic checks for voiceover generation, subtitles, and the audio mix.",
    )
    audio_eval_parser.add_argument("fixture")
    audio_eval_parser.add_argument("--output-dir", default=None)

    eval_parser = subparsers.add_parser(
        "eval-project-draft",
        help="Run deterministic checks for the project draft workflow.",
    )
    eval_parser.add_argument("fixture")
    eval_parser.add_argument("--output-dir", default=None)

    transition_eval_parser = subparsers.add_parser(
        "eval-review-gates",
        help="Run deterministic checks for gated workflow transitions.",
    )
    transition_eval_parser.add_argument("fixture")
    transition_eval_parser.add_argument("--output-dir", default=None)

    script_eval_parser = subparsers.add_parser(
        "eval-script-generation",
        help="Run deterministic checks for gated script generation.",
    )
    script_eval_parser.add_argument("fixture")
    script_eval_parser.add_argument("--output-dir", default=None)

    shot_plan_eval_parser = subparsers.add_parser(
        "eval-shot-plan",
        help="Run deterministic checks for gated shot plan generation.",
    )
    shot_plan_eval_parser.add_argument("fixture")
    shot_plan_eval_parser.add_argument("--output-dir", default=None)

    video_eval_parser = subparsers.add_parser(
        "eval-video-generation",
        help="Run deterministic checks for gated video generation and cost records.",
    )
    video_eval_parser.add_argument("fixture")
    video_eval_parser.add_argument("--output-dir", default=None)

    per_shot_video_eval_parser = subparsers.add_parser(
        "eval-video-generation-per-shot",
        help="Run deterministic checks for per-shot video generation (one job and cost record per shot).",
    )
    per_shot_video_eval_parser.add_argument("fixture")
    per_shot_video_eval_parser.add_argument("--output-dir", default=None)

    shot_regen_eval_parser = subparsers.add_parser(
        "eval-video-shot-regeneration",
        help="Run deterministic checks for selective per-shot regeneration (--shots subset re-roll).",
    )
    shot_regen_eval_parser.add_argument("fixture")
    shot_regen_eval_parser.add_argument("--output-dir", default=None)

    export_eval_parser = subparsers.add_parser(
        "eval-export",
        help="Run deterministic checks for the export step.",
    )
    export_eval_parser.add_argument("fixture")
    export_eval_parser.add_argument("--output-dir", default=None)

    stock_eval_parser = subparsers.add_parser(
        "eval-stock-footage",
        help="Run deterministic checks for the stock-footage provider (network-free local source).",
    )
    stock_eval_parser.add_argument("fixture")
    stock_eval_parser.add_argument("--output-dir", default=None)

    rejection_eval_parser = subparsers.add_parser(
        "eval-gate-rejection",
        help="Run deterministic checks for gate rejection and regeneration loops.",
    )
    rejection_eval_parser.add_argument("fixture")
    rejection_eval_parser.add_argument("--output-dir", default=None)

    script_regen_eval_parser = subparsers.add_parser(
        "eval-script-regeneration",
        help="Run deterministic checks for rejecting and regenerating an approved script.",
    )
    script_regen_eval_parser.add_argument("fixture")
    script_regen_eval_parser.add_argument("--output-dir", default=None)

    return parser


def flags_command() -> int:
    registry = FeatureFlagRegistry(
        defaults={
            PROJECT_DRAFT_FEATURE: True,
            REVIEW_GATE_TRANSITIONS_FEATURE: True,
            SCRIPT_GENERATION_FEATURE: True,
            SHOT_PLAN_GENERATION_FEATURE: True,
            VIDEO_GENERATION_FEATURE: True,
            AGENT_SCRIPT_GENERATION_FEATURE: False,
            PER_SHOT_VIDEO_GENERATION_FEATURE: False,
            EXPORT_FEATURE: True,
            GATE_REJECTION_FEATURE: True,
            SCRIPT_REGENERATION_FEATURE: True,
            VIDEO_SHOT_REGENERATION_FEATURE: True,
            AUDIO_GENERATION_FEATURE: False,
            AUDIO_MIX_FEATURE: False,
            PIPELINE_RUN_FEATURE: True,
        }
    )
    print(
        json.dumps(
            {
                PROJECT_DRAFT_FEATURE: registry.describe(
                    PROJECT_DRAFT_FEATURE,
                    "Persist project drafts with brief, concept, and review gates.",
                ).__dict__,
                REVIEW_GATE_TRANSITIONS_FEATURE: registry.describe(
                    REVIEW_GATE_TRANSITIONS_FEATURE,
                    "Enforce review gates and persist project transition history.",
                ).__dict__,
                SCRIPT_GENERATION_FEATURE: registry.describe(
                    SCRIPT_GENERATION_FEATURE,
                    "Generate machine-readable scripts behind the concept review gate.",
                ).__dict__,
                SHOT_PLAN_GENERATION_FEATURE: registry.describe(
                    SHOT_PLAN_GENERATION_FEATURE,
                    "Generate shot plans from approved scripts behind the script review gate.",
                ).__dict__,
                VIDEO_GENERATION_FEATURE: registry.describe(
                    VIDEO_GENERATION_FEATURE,
                    "Generate videos from shot plans and record provider cost.",
                ).__dict__,
                AGENT_SCRIPT_GENERATION_FEATURE: registry.describe(
                    AGENT_SCRIPT_GENERATION_FEATURE,
                    "Multi-agent LangGraph writer+critic script generation via Claude.",
                ).__dict__,
                PER_SHOT_VIDEO_GENERATION_FEATURE: registry.describe(
                    PER_SHOT_VIDEO_GENERATION_FEATURE,
                    "Generate one clip per shot with structured prompts and stitch with ffmpeg.",
                ).__dict__,
                EXPORT_FEATURE: registry.describe(
                    EXPORT_FEATURE,
                    "Export platform-ready captions, hashtags, and video metadata.",
                ).__dict__,
                GATE_REJECTION_FEATURE: registry.describe(
                    GATE_REJECTION_FEATURE,
                    "Reject review gates and roll projects back for regeneration.",
                ).__dict__,
                SCRIPT_REGENERATION_FEATURE: registry.describe(
                    SCRIPT_REGENERATION_FEATURE,
                    "Reject an approved script to regenerate it with a fresh writer pass.",
                ).__dict__,
                VIDEO_SHOT_REGENERATION_FEATURE: registry.describe(
                    VIDEO_SHOT_REGENERATION_FEATURE,
                    "Regenerate a subset of per-shot clips while reusing the rest.",
                ).__dict__,
                AUDIO_GENERATION_FEATURE: registry.describe(
                    AUDIO_GENERATION_FEATURE,
                    "Generate a TTS voiceover (one job per scene) with word timings and SRT subtitles.",
                ).__dict__,
                AUDIO_MIX_FEATURE: registry.describe(
                    AUDIO_MIX_FEATURE,
                    "Mix the voiceover (plus optional user BGM) onto the video with ffmpeg.",
                ).__dict__,
                PIPELINE_RUN_FEATURE: registry.describe(
                    PIPELINE_RUN_FEATURE,
                    "One-click pipeline run that pauses at review gates unless auto-approve is on.",
                ).__dict__,
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def create_project_from_fixture_command(fixture: str) -> int:
    case = EvalCase.from_file(fixture)

    with SessionLocal() as db:
        payload = CreateProjectDraftRequest(**case.input)
        project = create_project_draft(db, payload)
        print(project.model_dump_json(indent=2))

    return 0


def inspect_project_command(project_id: str) -> int:
    with SessionLocal() as db:
        project = get_project_workflow(db, project_id)

    if project is None:
        print(json.dumps({"error": "Project not found", "project_id": project_id}, indent=2))
        return 1

    print(project.model_dump_json(indent=2))
    return 0


def approve_gate_command(project_id: str, gate: str, actor: str) -> int:
    with SessionLocal() as db:
        try:
            project = approve_review_gate(db, project_id, gate, actor=actor)
        except WorkflowError as error:
            print(json.dumps({"error": str(error), "project_id": project_id, "gate": gate}, indent=2))
            return 1

        print(project_to_workflow_response(project).model_dump_json(indent=2))

    return 0


def reject_gate_command(project_id: str, gate: str, actor: str, reason: str) -> int:
    with SessionLocal() as db:
        try:
            project = reject_review_gate(db, project_id, gate, actor=actor, reason=reason)
        except WorkflowError as error:
            print(json.dumps({"error": str(error), "project_id": project_id, "gate": gate}, indent=2))
            return 1

        print(project_to_workflow_response(project).model_dump_json(indent=2))

    return 0


def generate_script_command(project_id: str, actor: str, provider_name: str = "template") -> int:
    with SessionLocal() as db:
        try:
            provider = get_script_provider(provider_name)
            project = generate_script_for_project(db, project_id, actor=actor, provider=provider)
        except WorkflowError as error:
            print(json.dumps({"error": str(error), "project_id": project_id}, indent=2))
            return 1

        print(project_to_workflow_response(project).model_dump_json(indent=2))

    return 0


def workflow_action_command(action, project_id: str, actor: str) -> int:
    with SessionLocal() as db:
        try:
            project = action(db, project_id, actor=actor)
        except WorkflowError as error:
            print(json.dumps({"error": str(error), "project_id": project_id}, indent=2))
            return 1

        print(project_to_workflow_response(project).model_dump_json(indent=2))

    return 0


def _image_file_to_data_uri(path: str | None) -> str | None:
    if not path:
        return None
    file_path = Path(path).expanduser()
    if not file_path.is_file():
        raise WorkflowError(f"Image file not found: {file_path}")
    mime = mimetypes.guess_type(str(file_path))[0] or "image/jpeg"
    encoded = base64.b64encode(file_path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def generate_video_command(
    project_id: str,
    actor: str,
    provider_name: str,
    purpose: str,
    image_url: str | None = None,
    per_shot: bool = False,
    shots: str | None = None,
) -> int:
    registry = FeatureFlagRegistry(defaults={PER_SHOT_VIDEO_GENERATION_FEATURE: False})
    per_shot = per_shot or registry.is_enabled(PER_SHOT_VIDEO_GENERATION_FEATURE)

    try:
        shot_indices = _parse_shot_indices(shots)
    except WorkflowError as error:
        print(json.dumps({"error": str(error), "project_id": project_id}, indent=2))
        return 1
    if shot_indices is not None:
        # A shot subset only makes sense on the per-shot path.
        per_shot = True

    with SessionLocal() as db:
        try:
            provider = get_video_provider(
                provider_name, purpose=purpose, reference_image_url=image_url
            )
            project = generate_video_for_project(
                db,
                project_id,
                actor=actor,
                provider=provider,
                per_shot=per_shot,
                shot_indices=shot_indices,
            )
        except WorkflowError as error:
            print(json.dumps({"error": str(error), "project_id": project_id}, indent=2))
            return 1

        print(project_to_workflow_response(project).model_dump_json(indent=2))

    return 0


def _parse_shot_indices(raw: str | None) -> list[int] | None:
    if raw is None:
        return None
    try:
        indices = [int(part.strip()) for part in raw.split(",") if part.strip()]
    except ValueError:
        raise WorkflowError(f'Invalid --shots value: {raw!r} (expected e.g. "0,4").') from None
    if not indices:
        raise WorkflowError('Empty --shots value; pass indices like "0,4" or omit the flag.')
    return indices


def generate_audio_command(project_id: str, actor: str, provider_name: str, mix: bool) -> int:
    registry = FeatureFlagRegistry(defaults={AUDIO_MIX_FEATURE: False})
    mix = mix or registry.is_enabled(AUDIO_MIX_FEATURE)

    with SessionLocal() as db:
        try:
            provider = get_voice_provider(provider_name)
            project = generate_voiceover_for_project(
                db, project_id, actor=actor, provider=provider
            )
            mixed_video_uri = None
            if mix:
                project = mix_audio_for_project(db, project_id, actor=actor)
                transitions = sorted(project.transitions, key=lambda t: t.created_at)
                mixed_video_uri = transitions[-1].metadata_.get("mixed_video_uri")
        except WorkflowError as error:
            print(json.dumps({"error": str(error), "project_id": project_id}, indent=2))
            return 1

        voiceover = select_latest_voiceover(project)
        output = voiceover.content | {"mixed_video_uri": mixed_video_uri}
        print(json.dumps(output, indent=2))

    return 0


def export_project_command(project_id: str, actor: str) -> int:
    with SessionLocal() as db:
        try:
            project = export_project(db, project_id, actor=actor)
        except WorkflowError as error:
            print(json.dumps({"error": str(error), "project_id": project_id}, indent=2))
            return 1

        latest_export = sorted(project.exports, key=lambda export: export.created_at)[-1]
        print(json.dumps(latest_export.content, indent=2))

    return 0


def run_pipeline_command(args) -> int:
    # Explicit CLI options work regardless of env flags, like generate-video
    # --per-shot and generate-audio --mix.
    registry = FeatureFlagRegistry(
        defaults={
            PER_SHOT_VIDEO_GENERATION_FEATURE: False,
            AUDIO_MIX_FEATURE: False,
        }
    )
    per_shot = args.per_shot or registry.is_enabled(PER_SHOT_VIDEO_GENERATION_FEATURE)
    mix = args.mix or registry.is_enabled(AUDIO_MIX_FEATURE)

    with SessionLocal() as db:
        try:
            report = run_pipeline(
                db,
                args.project_id,
                auto_approve=args.auto_approve,
                script_provider=get_script_provider(args.script_provider),
                video_provider=get_video_provider(args.video_provider),
                per_shot=per_shot,
                audio=args.audio,
                audio_provider=get_voice_provider(args.audio_provider),
                mix=mix,
                actor=args.actor,
            )
        except WorkflowError as error:
            print(json.dumps({"error": str(error), "project_id": args.project_id}, indent=2))
            return 1

        print(json.dumps(report, indent=2))

    return 0


def eval_report_command(runner, fixture: str, output_dir: str | None) -> int:
    case = EvalCase.from_file(fixture)

    with SessionLocal() as db:
        report = runner(db, case)

    if output_dir:
        report_path = report.write(output_dir)
        output = report.to_dict() | {"report_path": str(report_path)}
        print(json.dumps(output, indent=2, sort_keys=True))
    else:
        print(report.to_json())

    return 0 if report.summary.passed else 1


def eval_project_draft_command(fixture: str, output_dir: str | None) -> int:
    case = EvalCase.from_file(fixture)

    with SessionLocal() as db:
        report = run_project_draft_eval(db, case)

    if output_dir:
        report_path = report.write(output_dir)
        output = report.to_dict() | {"report_path": str(report_path)}
        print(json.dumps(output, indent=2, sort_keys=True))
    else:
        print(report.to_json())

    return 0 if report.summary.passed else 1


def eval_review_gates_command(fixture: str, output_dir: str | None) -> int:
    case = EvalCase.from_file(fixture)

    with SessionLocal() as db:
        report = run_review_gate_transition_eval(db, case)

    if output_dir:
        report_path = report.write(output_dir)
        output = report.to_dict() | {"report_path": str(report_path)}
        print(json.dumps(output, indent=2, sort_keys=True))
    else:
        print(report.to_json())

    return 0 if report.summary.passed else 1


def eval_script_generation_command(fixture: str, output_dir: str | None) -> int:
    case = EvalCase.from_file(fixture)

    with SessionLocal() as db:
        report = run_script_generation_eval(db, case)

    if output_dir:
        report_path = report.write(output_dir)
        output = report.to_dict() | {"report_path": str(report_path)}
        print(json.dumps(output, indent=2, sort_keys=True))
    else:
        print(report.to_json())

    return 0 if report.summary.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
