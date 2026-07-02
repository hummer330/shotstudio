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

from shotstudio_api.generation_service import generate_script_for_project
from shotstudio_api.models import GenerationJobStatus, Project
from shotstudio_api.project_service import create_project_draft, get_project_draft
from shotstudio_api.schemas import CreateProjectDraftRequest
from shotstudio_api.workflow_service import WorkflowError, approve_review_gate


PROJECT_DRAFT_FEATURE = "project_draft_persistence"
REVIEW_GATE_TRANSITIONS_FEATURE = "review_gate_transitions"
SCRIPT_GENERATION_FEATURE = "script_generation"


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


def run_review_gate_transition_eval(db: Session, case: EvalCase):
    runner = EvalRunner(
        feature=REVIEW_GATE_TRANSITIONS_FEATURE,
        evaluator=lambda eval_case: evaluate_review_gate_transitions(db, eval_case),
    )
    return runner.run(case)


def evaluate_review_gate_transitions(
    db: Session,
    case: EvalCase,
) -> tuple[list[AssertionResult], dict[str, Any]]:
    payload = CreateProjectDraftRequest(**case.input)
    created = create_project_draft(db, payload)

    blocked_script_before_concept = capture_workflow_error(
        lambda: approve_review_gate(db, created.id, "script", actor="eval")
    )
    approved = approve_review_gate(db, created.id, "concept", actor="eval")
    blocked_duplicate_concept = capture_workflow_error(
        lambda: approve_review_gate(db, created.id, "concept", actor="eval")
    )

    transitions = sorted(approved.transitions, key=lambda transition: transition.created_at)
    review_gate_states = {gate.name: gate.status.value for gate in approved.review_gates}

    assertions = [
        assert_truthy("script_gate_blocked_before_concept_approval", blocked_script_before_concept),
        assert_equal("status_after_concept_approval", approved.status.value, "concept_approved"),
        assert_min_count("transition_history_count", len(transitions), 1),
        assert_equal(
            "latest_transition_trigger",
            transitions[-1].trigger if transitions else None,
            "approve_gate:concept",
        ),
        assert_equal(
            "concept_gate_marked_approved",
            review_gate_states.get("Approve concept before script generation"),
            "approved",
        ),
        assert_truthy("duplicate_concept_approval_blocked", blocked_duplicate_concept),
    ]

    return assertions, {
        "project_id": str(approved.id),
        "status": approved.status.value,
        "blocked_script_before_concept": blocked_script_before_concept,
        "blocked_duplicate_concept": blocked_duplicate_concept,
        "transitions": [
            {
                "from_status": transition.from_status.value,
                "to_status": transition.to_status.value,
                "trigger": transition.trigger,
                "actor": transition.actor,
            }
            for transition in transitions
        ],
        "review_gates": review_gate_states,
    }


def run_script_generation_eval(db: Session, case: EvalCase):
    runner = EvalRunner(
        feature=SCRIPT_GENERATION_FEATURE,
        evaluator=lambda eval_case: evaluate_script_generation(db, eval_case),
    )
    return runner.run(case)


def evaluate_script_generation(
    db: Session,
    case: EvalCase,
) -> tuple[list[AssertionResult], dict[str, Any]]:
    payload = CreateProjectDraftRequest(**case.input)
    created = create_project_draft(db, payload)

    blocked_before_concept_approval = capture_workflow_error(
        lambda: generate_script_for_project(db, created.id, actor="eval")
    )
    approve_review_gate(db, created.id, "concept", actor="eval")
    project = generate_script_for_project(db, created.id, actor="eval")
    blocked_duplicate_generation = capture_workflow_error(
        lambda: generate_script_for_project(db, created.id, actor="eval")
    )

    scripts = sorted(project.scripts, key=lambda script: script.created_at)
    script_content = scripts[-1].content if scripts else {}
    jobs = sorted(project.generation_jobs, key=lambda job: job.created_at)
    latest_job = jobs[-1] if jobs else None
    transitions = sorted(project.transitions, key=lambda transition: transition.created_at)

    minimum_scenes = case.expectations.get("minimum_scenes", 3)
    scenes = script_content.get("scenes", [])

    assertions = [
        assert_truthy("generation_blocked_before_concept_approval", blocked_before_concept_approval),
        assert_equal("status_after_generation", project.status.value, "script_ready"),
        assert_min_count("script_count", len(scripts), 1),
        assert_min_count("scene_count", len(scenes), minimum_scenes),
        assert_truthy("script_has_hook", script_content.get("hook")),
        assert_truthy("script_has_cta", script_content.get("cta")),
        assert_equal(
            "captions_match_scenes",
            script_content.get("captions"),
            [scene.get("caption") for scene in scenes],
        ),
        assert_equal(
            "script_targets_brief_platforms",
            script_content.get("platform_targets"),
            case.input.get("platforms"),
        ),
        assert_truthy("generation_job_recorded", latest_job),
        assert_equal(
            "generation_job_succeeded",
            latest_job.status if latest_job else None,
            GenerationJobStatus.SUCCEEDED,
        ),
        assert_equal(
            "latest_transition_trigger",
            transitions[-1].trigger if transitions else None,
            "generate_script",
        ),
        assert_truthy("duplicate_generation_blocked", blocked_duplicate_generation),
    ]

    return assertions, {
        "project_id": str(project.id),
        "status": project.status.value,
        "blocked_before_concept_approval": blocked_before_concept_approval,
        "blocked_duplicate_generation": blocked_duplicate_generation,
        "script": script_content,
        "generation_job": {
            "provider": latest_job.provider if latest_job else None,
            "status": latest_job.status.value if latest_job else None,
            "result_payload": latest_job.result_payload if latest_job else None,
        },
    }


def capture_workflow_error(action) -> str | None:
    try:
        action()
    except WorkflowError as error:
        return str(error)
    return None
