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
    PROJECT_DRAFT_FEATURE,
    REVIEW_GATE_TRANSITIONS_FEATURE,
    SCRIPT_GENERATION_FEATURE,
    SHOT_PLAN_GENERATION_FEATURE,
    VIDEO_GENERATION_FEATURE,
    run_project_draft_eval,
    run_review_gate_transition_eval,
    run_export_eval,
    run_gate_rejection_eval,
    run_script_generation_eval,
    run_shot_plan_eval,
    run_video_generation_eval,
)
from shotstudio_api.export_service import export_project  # noqa: E402
from shotstudio_api.video_service import get_video_provider  # noqa: E402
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
            args.project_id, args.actor, args.provider, args.purpose, image_ref
        )
    if args.command == "export-project":
        return export_project_command(args.project_id, args.actor)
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
    if args.command == "eval-export":
        return eval_report_command(run_export_eval, args.fixture, args.output_dir)
    if args.command == "eval-gate-rejection":
        return eval_report_command(run_gate_rejection_eval, args.fixture, args.output_dir)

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
        choices=["mock", "kling", "seedance", "fal"],
        help=(
            "mock = free deterministic; kling = official kling.ai API (KLING_API_KEY); "
            "seedance = BytePlus ModelArk (ARK_API_KEY); fal = fal.ai fallback (FAL_KEY). "
            "All non-mock providers cost real money."
        ),
    )
    video_parser.add_argument(
        "--purpose",
        default="final",
        choices=["draft", "quality", "final", "hero"],
        help=(
            "Per-provider model tier. kling: turbo/3.0/omni. "
            "seedance: draft=1.0-pro-fast (cheapest) / quality=1.5-pro / "
            "final=2.0 with native audio. fal: Wan/Kling/Veo."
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

    export_parser = subparsers.add_parser(
        "export-project",
        help="Export platform-ready captions, hashtags, and video metadata.",
    )
    export_parser.add_argument("project_id")
    export_parser.add_argument("--actor", default="cli")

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

    export_eval_parser = subparsers.add_parser(
        "eval-export",
        help="Run deterministic checks for the export step.",
    )
    export_eval_parser.add_argument("fixture")
    export_eval_parser.add_argument("--output-dir", default=None)

    rejection_eval_parser = subparsers.add_parser(
        "eval-gate-rejection",
        help="Run deterministic checks for gate rejection and regeneration loops.",
    )
    rejection_eval_parser.add_argument("fixture")
    rejection_eval_parser.add_argument("--output-dir", default=None)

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
            EXPORT_FEATURE: True,
            GATE_REJECTION_FEATURE: True,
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
                EXPORT_FEATURE: registry.describe(
                    EXPORT_FEATURE,
                    "Export platform-ready captions, hashtags, and video metadata.",
                ).__dict__,
                GATE_REJECTION_FEATURE: registry.describe(
                    GATE_REJECTION_FEATURE,
                    "Reject review gates and roll projects back for regeneration.",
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
) -> int:
    with SessionLocal() as db:
        try:
            provider = get_video_provider(
                provider_name, purpose=purpose, reference_image_url=image_url
            )
            project = generate_video_for_project(db, project_id, actor=actor, provider=provider)
        except WorkflowError as error:
            print(json.dumps({"error": str(error), "project_id": project_id}, indent=2))
            return 1

        print(project_to_workflow_response(project).model_dump_json(indent=2))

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
