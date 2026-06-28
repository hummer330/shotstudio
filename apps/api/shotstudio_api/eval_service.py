from pathlib import Path
import sys
from typing import Any

from sqlalchemy.orm import Session

REPO_ROOT = Path(__file__).resolve().parents[3]
FRAMEWORK_PATH = REPO_ROOT / "packages" / "agent-framework"
if str(FRAMEWORK_PATH) not in sys.path:
    sys.path.insert(0, str(FRAMEWORK_PATH))

from agent_framework import EvalCase, EvalRunner  # noqa: E402
from agent_framework.assertions import (  # noqa: E402
    AssertionResult,
    assert_equal,
    assert_min_count,
    assert_truthy,
)

from shotstudio_api.models import Project
from shotstudio_api.project_service import create_project_draft, get_project_draft
from shotstudio_api.schemas import CreateProjectDraftRequest


PROJECT_DRAFT_FEATURE = "project_draft_persistence"


def run_project_draft_eval(db: Session, case: EvalCase):
    runner = EvalRunner(
        feature=PROJECT_DRAFT_FEATURE,
        evaluator=lambda eval_case: evaluate_project_draft(db, eval_case),
    )
    return runner.run(case)


def evaluate_project_draft(
    db: Session,
    case: EvalCase,
) -> tuple[list[AssertionResult], dict[str, Any]]:
    payload = CreateProjectDraftRequest(**case.input)
    created = create_project_draft(db, payload)
    fetched = get_project_draft(db, created.id)
    project = db.get(Project, created.id)

    assertions = [
        assert_truthy("project_id_created", created.id),
        assert_truthy("project_can_be_fetched", fetched),
        assert_equal("project_status", created.status, case.expectations.get("status")),
        assert_min_count(
            "review_gate_count",
            len(created.review_gates),
            case.expectations.get("minimum_review_gates", 1),
        ),
        assert_truthy("concept_is_persisted", created.concept),
        assert_equal("concept_has_clean_punctuation", ".." in created.concept, False),
        assert_equal(
            "fetched_project_matches_created",
            fetched.id if fetched else None,
            created.id,
        ),
        assert_truthy("brief_is_persisted", bool(project and project.brief)),
    ]

    expected_platforms = case.expectations.get("platforms")
    if expected_platforms:
        actual_platforms = project.brief.platforms if project and project.brief else []
        assertions.append(assert_equal("brief_platforms", actual_platforms, expected_platforms))

    return assertions, {
        "project_id": created.id,
        "project": created.model_dump(),
        "case_input": case.input,
    }
