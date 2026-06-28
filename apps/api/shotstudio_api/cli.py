import argparse
import json
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[3]
FRAMEWORK_PATH = REPO_ROOT / "packages" / "agent-framework"
if str(FRAMEWORK_PATH) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_PATH))

from agent_framework import EvalCase, FeatureFlagRegistry  # noqa: E402

from shotstudio_api.database import SessionLocal  # noqa: E402
from shotstudio_api.eval_service import PROJECT_DRAFT_FEATURE, run_project_draft_eval  # noqa: E402
from shotstudio_api.project_service import create_project_draft, get_project_draft  # noqa: E402
from shotstudio_api.schemas import CreateProjectDraftRequest  # noqa: E402


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    if args.command == "flags":
        return flags_command()
    if args.command == "create-project-from-fixture":
        return create_project_from_fixture_command(args.fixture)
    if args.command == "inspect-project":
        return inspect_project_command(args.project_id)
    if args.command == "eval-project-draft":
        return eval_project_draft_command(args.fixture, args.output_dir)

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

    eval_parser = subparsers.add_parser(
        "eval-project-draft",
        help="Run deterministic checks for the project draft workflow.",
    )
    eval_parser.add_argument("fixture")
    eval_parser.add_argument("--output-dir", default=None)

    return parser


def flags_command() -> int:
    registry = FeatureFlagRegistry(defaults={PROJECT_DRAFT_FEATURE: True})
    print(
        json.dumps(
            {
                PROJECT_DRAFT_FEATURE: registry.describe(
                    PROJECT_DRAFT_FEATURE,
                    "Persist project drafts with brief, concept, and review gates.",
                ).__dict__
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
        project = get_project_draft(db, project_id)

    if project is None:
        print(json.dumps({"error": "Project not found", "project_id": project_id}, indent=2))
        return 1

    print(project.model_dump_json(indent=2))
    return 0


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


if __name__ == "__main__":
    raise SystemExit(main())

