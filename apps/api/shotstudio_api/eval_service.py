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

from shotstudio_api.export_service import export_project
from shotstudio_api.generation_service import (
    generate_script_for_project,
    generate_shot_plan_for_project,
)
from shotstudio_api.models import GenerationJobStatus, Project
from shotstudio_api.project_service import (
    create_project_draft,
    get_project_draft,
    regenerate_concept,
)
from shotstudio_api.schemas import CreateProjectDraftRequest
from shotstudio_api.video_service import generate_video_for_project
from shotstudio_api.workflow_service import (
    WorkflowError,
    approve_review_gate,
    reject_review_gate,
)


PROJECT_DRAFT_FEATURE = "project_draft_persistence"
REVIEW_GATE_TRANSITIONS_FEATURE = "review_gate_transitions"
SCRIPT_GENERATION_FEATURE = "script_generation"
SHOT_PLAN_GENERATION_FEATURE = "shot_plan_generation"
VIDEO_GENERATION_FEATURE = "video_generation"
AGENT_SCRIPT_GENERATION_FEATURE = "agent_script_generation"
EXPORT_FEATURE = "project_export"
GATE_REJECTION_FEATURE = "gate_rejection"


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


def run_shot_plan_eval(db: Session, case: EvalCase):
    runner = EvalRunner(
        feature=SHOT_PLAN_GENERATION_FEATURE,
        evaluator=lambda eval_case: evaluate_shot_plan_generation(db, eval_case),
    )
    return runner.run(case)


def evaluate_shot_plan_generation(
    db: Session,
    case: EvalCase,
) -> tuple[list[AssertionResult], dict[str, Any]]:
    payload = CreateProjectDraftRequest(**case.input)
    created = create_project_draft(db, payload)

    approve_review_gate(db, created.id, "concept", actor="eval")
    generate_script_for_project(db, created.id, actor="eval")
    blocked_before_script_approval = capture_workflow_error(
        lambda: generate_shot_plan_for_project(db, created.id, actor="eval")
    )
    approve_review_gate(db, created.id, "script", actor="eval")
    project = generate_shot_plan_for_project(db, created.id, actor="eval")
    blocked_duplicate_plan = capture_workflow_error(
        lambda: generate_shot_plan_for_project(db, created.id, actor="eval")
    )

    shot_plans = sorted(project.shot_plans, key=lambda plan: plan.created_at)
    plan_content = shot_plans[-1].content if shot_plans else {}
    shots = plan_content.get("shots", [])
    scripts = sorted(project.scripts, key=lambda script: script.created_at)
    scene_count = len(scripts[-1].content.get("scenes", [])) if scripts else 0
    transitions = sorted(project.transitions, key=lambda transition: transition.created_at)

    assertions = [
        assert_truthy("plan_blocked_before_script_approval", blocked_before_script_approval),
        assert_equal("status_unchanged_by_shot_plan", project.status.value, "script_approved"),
        assert_min_count("shot_plan_count", len(shot_plans), 1),
        assert_equal("shots_match_script_scenes", len(shots), scene_count),
        assert_truthy(
            "every_shot_has_prompt_and_duration",
            all(shot.get("prompt") and shot.get("duration_seconds") for shot in shots),
        ),
        assert_equal(
            "total_duration_matches_shots",
            plan_content.get("total_duration_seconds"),
            sum(shot.get("duration_seconds", 0) for shot in shots),
        ),
        assert_equal(
            "latest_transition_trigger",
            transitions[-1].trigger if transitions else None,
            "generate_shot_plan",
        ),
        assert_truthy("duplicate_shot_plan_blocked", blocked_duplicate_plan),
    ]

    return assertions, {
        "project_id": str(project.id),
        "status": project.status.value,
        "blocked_before_script_approval": blocked_before_script_approval,
        "blocked_duplicate_plan": blocked_duplicate_plan,
        "shot_plan": plan_content,
    }


def run_video_generation_eval(db: Session, case: EvalCase):
    runner = EvalRunner(
        feature=VIDEO_GENERATION_FEATURE,
        evaluator=lambda eval_case: evaluate_video_generation(db, eval_case),
    )
    return runner.run(case)


def evaluate_video_generation(
    db: Session,
    case: EvalCase,
) -> tuple[list[AssertionResult], dict[str, Any]]:
    payload = CreateProjectDraftRequest(**case.input)
    created = create_project_draft(db, payload)

    approve_review_gate(db, created.id, "concept", actor="eval")
    generate_script_for_project(db, created.id, actor="eval")
    approve_review_gate(db, created.id, "script", actor="eval")
    blocked_without_shot_plan = capture_workflow_error(
        lambda: generate_video_for_project(db, created.id, actor="eval")
    )
    generate_shot_plan_for_project(db, created.id, actor="eval")
    project = generate_video_for_project(db, created.id, actor="eval")
    status_after_generation = project.status.value

    jobs = sorted(project.generation_jobs, key=lambda job: job.created_at)
    video_job = jobs[-1] if jobs else None
    cost_records = video_job.cost_records if video_job else []
    cost_record = cost_records[0] if cost_records else None
    transitions = sorted(project.transitions, key=lambda transition: transition.created_at)
    transition_triggers = [transition.trigger for transition in transitions]

    approved = approve_review_gate(db, created.id, "final_video", actor="eval")

    assertions = [
        assert_truthy("video_blocked_without_shot_plan", blocked_without_shot_plan),
        assert_equal("status_after_generation", status_after_generation, "video_ready"),
        assert_truthy(
            "video_uri_recorded",
            video_job.result_payload.get("video_uri") if video_job else None,
        ),
        assert_equal(
            "video_job_succeeded",
            video_job.status if video_job else None,
            GenerationJobStatus.SUCCEEDED,
        ),
        assert_truthy("cost_record_written", cost_record),
        assert_truthy(
            "estimated_cost_positive",
            cost_record and cost_record.estimated_cost_usd > 0,
        ),
        assert_equal(
            "cost_units_are_seconds",
            cost_record.unit_name if cost_record else None,
            "seconds",
        ),
        assert_truthy(
            "generating_transition_recorded",
            "start_video_generation" in transition_triggers,
        ),
        assert_truthy(
            "ready_transition_recorded",
            "video_generation_succeeded" in transition_triggers,
        ),
        assert_equal(
            "final_gate_approves_to_publish",
            approved.status.value,
            "approved_for_publish",
        ),
    ]

    return assertions, {
        "project_id": str(project.id),
        "status_after_final_gate": approved.status.value,
        "blocked_without_shot_plan": blocked_without_shot_plan,
        "video_result": video_job.result_payload if video_job else None,
        "cost_record": {
            "provider": cost_record.provider if cost_record else None,
            "model": cost_record.model if cost_record else None,
            "units": cost_record.units if cost_record else None,
            "unit_name": cost_record.unit_name if cost_record else None,
            "estimated_cost_usd": str(cost_record.estimated_cost_usd) if cost_record else None,
        },
        "transition_triggers": transition_triggers,
    }


def run_export_eval(db: Session, case: EvalCase):
    runner = EvalRunner(
        feature=EXPORT_FEATURE,
        evaluator=lambda eval_case: evaluate_export(db, eval_case),
    )
    return runner.run(case)


def evaluate_export(
    db: Session,
    case: EvalCase,
) -> tuple[list[AssertionResult], dict[str, Any]]:
    payload = CreateProjectDraftRequest(**case.input)
    created = create_project_draft(db, payload)

    blocked_before_publish_approval = capture_workflow_error(
        lambda: export_project(db, created.id, actor="eval")
    )
    approve_review_gate(db, created.id, "concept", actor="eval")
    generate_script_for_project(db, created.id, actor="eval")
    approve_review_gate(db, created.id, "script", actor="eval")
    generate_shot_plan_for_project(db, created.id, actor="eval")
    generate_video_for_project(db, created.id, actor="eval")
    approve_review_gate(db, created.id, "final_video", actor="eval")

    project = export_project(db, created.id, actor="eval")
    blocked_duplicate_export = capture_workflow_error(
        lambda: export_project(db, created.id, actor="eval")
    )

    exports = sorted(project.exports, key=lambda export: export.created_at)
    content = exports[-1].content if exports else {}
    platforms = content.get("platforms", [])
    scripts = sorted(project.scripts, key=lambda script: script.created_at)
    script_captions = scripts[-1].content.get("captions", []) if scripts else []
    transitions = sorted(project.transitions, key=lambda transition: transition.created_at)

    assertions = [
        assert_truthy("export_blocked_before_publish_approval", blocked_before_publish_approval),
        assert_min_count("export_count", len(exports), 1),
        assert_truthy("video_uri_present", content.get("video", {}).get("uri")),
        assert_equal("captions_match_script", content.get("captions"), script_captions),
        assert_equal(
            "platform_entries_match_brief",
            [entry.get("platform") for entry in platforms],
            case.input.get("platforms"),
        ),
        assert_truthy(
            "every_platform_has_caption_and_hashtags",
            platforms
            and all(entry.get("post_caption") and entry.get("hashtags") for entry in platforms),
        ),
        assert_equal(
            "latest_transition_trigger",
            transitions[-1].trigger if transitions else None,
            "export_created",
        ),
        assert_truthy("duplicate_export_blocked", blocked_duplicate_export),
    ]

    return assertions, {
        "project_id": str(project.id),
        "blocked_before_publish_approval": blocked_before_publish_approval,
        "blocked_duplicate_export": blocked_duplicate_export,
        "export": content,
    }


def run_gate_rejection_eval(db: Session, case: EvalCase):
    runner = EvalRunner(
        feature=GATE_REJECTION_FEATURE,
        evaluator=lambda eval_case: evaluate_gate_rejection(db, eval_case),
    )
    return runner.run(case)


def evaluate_gate_rejection(
    db: Session,
    case: EvalCase,
) -> tuple[list[AssertionResult], dict[str, Any]]:
    payload = CreateProjectDraftRequest(**case.input)
    created = create_project_draft(db, payload)

    # Concept rejection rolls back to draft, then regeneration produces a new take.
    rejected_concept = reject_review_gate(
        db, created.id, "concept", actor="eval", reason="Hook is weak"
    )
    status_after_concept_reject = rejected_concept.status.value
    regenerated = regenerate_concept(db, created.id, actor="eval")
    status_after_regenerate = regenerated.status.value
    selected_concepts = [concept for concept in regenerated.concepts if concept.is_selected]

    # Script rejection rolls back to concept_approved for a regenerate loop.
    approve_review_gate(db, created.id, "concept", actor="eval")
    generate_script_for_project(db, created.id, actor="eval")
    blocked_wrong_state_reject = capture_workflow_error(
        lambda: reject_review_gate(db, created.id, "final_video", actor="eval")
    )
    rejected_script = reject_review_gate(
        db, created.id, "script", actor="eval", reason="CTA missing"
    )
    status_after_script_reject = rejected_script.status.value
    gate_states_after_script_reject = {
        gate.sequence: gate.status.value for gate in rejected_script.review_gates
    }
    generate_script_for_project(db, created.id, actor="eval")
    project = approve_review_gate(db, created.id, "script", actor="eval")

    # Final-video rejection must allow regenerating the shot plan (and thus a
    # different video), not just re-rendering the same plan.
    generate_shot_plan_for_project(db, created.id, actor="eval")
    project = generate_video_for_project(db, created.id, actor="eval")
    first_video_uri = latest_video_uri(project)
    reject_review_gate(db, created.id, "final_video", actor="eval", reason="Pacing wrong")
    blocked_plan_regen = capture_workflow_error(
        lambda: generate_shot_plan_for_project(db, created.id, actor="eval")
    )
    generate_video_for_project(db, created.id, actor="eval")
    project = approve_review_gate(db, created.id, "final_video", actor="eval")
    second_video_uri = latest_video_uri(project)

    transitions = sorted(project.transitions, key=lambda transition: transition.created_at)
    triggers = [transition.trigger for transition in transitions]
    reject_metadata = next(
        (
            transition.metadata_
            for transition in transitions
            if transition.trigger == "reject_gate:script"
        ),
        {},
    )

    assertions = [
        assert_equal("concept_reject_rolls_back_to_draft", status_after_concept_reject, "draft"),
        assert_min_count("regenerated_concept_count", len(regenerated.concepts), 2),
        assert_equal("one_concept_selected_after_regen", len(selected_concepts), 1),
        assert_equal(
            "regen_returns_to_concept_ready", status_after_regenerate, "concept_ready"
        ),
        assert_truthy("wrong_state_rejection_blocked", blocked_wrong_state_reject),
        assert_equal(
            "script_reject_rolls_back", status_after_script_reject, "concept_approved"
        ),
        assert_equal(
            "script_reject_marks_script_gate_only",
            (
                gate_states_after_script_reject.get(1),
                gate_states_after_script_reject.get(2),
            ),
            ("approved", "rejected"),
        ),
        assert_equal("rejection_reason_recorded", reject_metadata.get("reason"), "CTA missing"),
        assert_truthy(
            "reject_transitions_recorded",
            "reject_gate:concept" in triggers
            and "reject_gate:script" in triggers
            and "reject_gate:final_video" in triggers,
        ),
        assert_min_count("two_scripts_after_regen_loop", len(project.scripts), 2),
        assert_equal("shot_plan_regen_allowed_after_video_reject", blocked_plan_regen, None),
        assert_min_count("two_shot_plans_after_video_reject", len(project.shot_plans), 2),
        assert_equal(
            "regenerated_video_differs",
            bool(second_video_uri) and first_video_uri != second_video_uri,
            True,
        ),
        assert_equal(
            "final_status_after_full_loop", project.status.value, "approved_for_publish"
        ),
    ]

    return assertions, {
        "project_id": str(project.id),
        "triggers": triggers,
        "status_after_concept_reject": status_after_concept_reject,
        "status_after_regenerate": status_after_regenerate,
        "status_after_script_reject": status_after_script_reject,
        "gate_states_after_script_reject": gate_states_after_script_reject,
        "first_video_uri": first_video_uri,
        "second_video_uri": second_video_uri,
    }


def latest_video_uri(project: Project) -> str | None:
    jobs = [
        job
        for job in sorted(project.generation_jobs, key=lambda job: job.created_at)
        if job.status == GenerationJobStatus.SUCCEEDED
        and job.result_payload
        and job.result_payload.get("video_uri")
    ]
    return jobs[-1].result_payload["video_uri"] if jobs else None


def capture_workflow_error(action) -> str | None:
    try:
        action()
    except WorkflowError as error:
        return str(error)
    return None
