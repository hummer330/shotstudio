from pathlib import Path
import json
import shutil
import subprocess
import sys
import tempfile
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
from shotstudio_api.config import get_settings
from shotstudio_api.editing_service import mix_audio_for_project, stitch_clips
from shotstudio_api.subtitle_service import MAX_CUE_LINE_LENGTH, parse_srt
from shotstudio_api.voice_service import (
    AUDIO_GENERATION_FEATURE,
    MockVoiceProvider,
    generate_voiceover_for_project,
)
from shotstudio_api.generation_service import (
    generate_script_for_project,
    generate_shot_plan_for_project,
)
from shotstudio_api.models import Export, GenerationJob, GenerationJobStatus, Project, ProviderCostRecord
from shotstudio_api.pipeline_service import run_pipeline
from shotstudio_api.project_service import (
    create_project_draft,
    get_project_draft,
    regenerate_concept,
)
from shotstudio_api.schemas import CreateProjectDraftRequest
from shotstudio_api.stock_video import (
    LocalStockSource,
    PexelsStockSource,
    StockFootageProvider,
    extract_search_keywords,
)
from shotstudio_api.video_service import (
    PER_SHOT_VIDEO_GENERATION_FEATURE,
    MockVideoProvider,
    generate_video_for_project,
    is_product_beat,
)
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
SCRIPT_REGENERATION_FEATURE = "script_regeneration"
VIDEO_SHOT_REGENERATION_FEATURE = "video_shot_regeneration"
STOCK_FOOTAGE_FEATURE = "stock_footage"
PIPELINE_RUN_FEATURE = "pipeline_run"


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


def run_video_generation_per_shot_eval(db: Session, case: EvalCase):
    runner = EvalRunner(
        feature=PER_SHOT_VIDEO_GENERATION_FEATURE,
        evaluator=lambda eval_case: evaluate_video_generation_per_shot(db, eval_case),
    )
    return runner.run(case)


def evaluate_video_generation_per_shot(
    db: Session,
    case: EvalCase,
) -> tuple[list[AssertionResult], dict[str, Any]]:
    payload = CreateProjectDraftRequest(**case.input)
    created = create_project_draft(db, payload)

    approve_review_gate(db, created.id, "concept", actor="eval")
    generate_script_for_project(db, created.id, actor="eval")
    approve_review_gate(db, created.id, "script", actor="eval")
    generate_shot_plan_for_project(db, created.id, actor="eval")

    # A fake reference image exercises the per-beat routing: product beats
    # must carry it, hook/problem beats must not.
    reference_image_url = case.expectations.get("reference_image_url")
    provider = MockVideoProvider()
    provider.reference_image_url = reference_image_url
    project = generate_video_for_project(
        db, created.id, actor="eval", provider=provider, per_shot=True
    )
    status_after_generation = project.status.value

    shot_plans = sorted(project.shot_plans, key=lambda plan: plan.created_at)
    shots = shot_plans[-1].content.get("shots", []) if shot_plans else []
    jobs = sorted(project.generation_jobs, key=lambda job: job.created_at)
    video_jobs = [job for job in jobs if job.request_payload.get("shot_plan_id")]
    # Video jobs are committed in one transaction and can share a created_at;
    # shot_index is the deterministic tiebreaker.
    video_jobs.sort(key=lambda job: (job.created_at, job.request_payload.get("shot_index", 0)))
    prompts = [job.request_payload.get("prompt") or "" for job in video_jobs]
    clip_uris = [
        job.result_payload.get("clip_uri")
        for job in video_jobs
        if job.result_payload and job.result_payload.get("clip_uri")
    ]
    cost_records = [record for job in video_jobs for record in job.cost_records]

    def job_shot(job) -> dict:
        return shots[job.request_payload.get("shot_index", 0)]

    product_jobs = [job for job in video_jobs if is_product_beat(job_shot(job))]
    story_jobs = [job for job in video_jobs if not is_product_beat(job_shot(job))]
    product_prompts = [job.request_payload.get("prompt") or "" for job in product_jobs]
    story_prompts = [job.request_payload.get("prompt") or "" for job in story_jobs]
    batch = (video_jobs[-1].result_payload or {}).get("batch") if video_jobs else None

    approved = approve_review_gate(db, created.id, "final_video", actor="eval")

    assertions = [
        assert_equal("status_after_generation", status_after_generation, "video_ready"),
        assert_equal("one_job_per_shot", len(video_jobs), len(shots)),
        assert_truthy(
            "every_clip_job_succeeded",
            video_jobs
            and all(job.status == GenerationJobStatus.SUCCEEDED for job in video_jobs),
        ),
        assert_truthy(
            "every_prompt_has_camera_direction",
            prompts and all("Camera:" in prompt for prompt in prompts),
        ),
        assert_truthy(
            "every_prompt_has_lighting_direction",
            prompts and all("Lighting:" in prompt for prompt in prompts),
        ),
        assert_truthy(
            "prompts_have_no_caption_boilerplate",
            prompts and all("On-screen caption" not in prompt for prompt in prompts),
        ),
        assert_equal("cost_record_per_clip", len(cost_records), len(shots)),
        assert_truthy(
            "every_cost_positive_in_seconds",
            cost_records
            and all(
                record.unit_name == "seconds" and record.estimated_cost_usd > 0
                for record in cost_records
            ),
        ),
        assert_equal("clip_uris_match_shot_count", len(clip_uris), len(shots)),
        assert_equal(
            "final_gate_approves_to_publish",
            approved.status.value,
            "approved_for_publish",
        ),
        assert_truthy(
            "reference_image_key_recorded_on_every_job",
            video_jobs
            and all("reference_image_url" in job.request_payload for job in video_jobs),
        ),
        assert_truthy(
            "product_beats_carry_reference_image",
            product_jobs
            and all(
                job.request_payload.get("reference_image_url") == reference_image_url
                and (job.result_payload or {}).get("reference_image_url")
                == reference_image_url
                for job in product_jobs
            ),
        ),
        assert_truthy(
            "story_beats_have_no_reference_image",
            story_jobs
            and all(
                job.request_payload.get("reference_image_url") is None
                for job in story_jobs
            ),
        ),
        assert_truthy(
            "product_beat_prompts_name_product",
            product_prompts
            and all("Product:" in prompt for prompt in product_prompts),
        ),
        assert_truthy(
            "story_beat_prompts_have_no_product_line",
            story_prompts
            and all("Product:" not in prompt for prompt in story_prompts),
        ),
        assert_truthy(
            "batch_payload_recorded_unstitched_for_mock",
            batch
            and batch.get("shot_count") == len(shots)
            and batch.get("stitched") is False,
        ),
    ]

    return assertions, {
        "project_id": str(project.id),
        "status_after_final_gate": approved.status.value,
        "shot_count": len(shots),
        "clip_uris": clip_uris,
        "per_shot_prompts": prompts,
        "reference_image_url": reference_image_url,
        "batch": batch,
        "cost_records": [
            {
                "provider": record.provider,
                "model": record.model,
                "units": record.units,
                "unit_name": record.unit_name,
                "estimated_cost_usd": str(record.estimated_cost_usd),
            }
            for record in cost_records
        ],
    }


def run_video_shot_regeneration_eval(db: Session, case: EvalCase):
    runner = EvalRunner(
        feature=VIDEO_SHOT_REGENERATION_FEATURE,
        evaluator=lambda eval_case: evaluate_video_shot_regeneration(db, eval_case),
    )
    return runner.run(case)


def evaluate_video_shot_regeneration(
    db: Session,
    case: EvalCase,
) -> tuple[list[AssertionResult], dict[str, Any]]:
    payload = CreateProjectDraftRequest(**case.input)
    created = create_project_draft(db, payload)
    subset = case.expectations.get("regenerated_shots", [1, 2])

    approve_review_gate(db, created.id, "concept", actor="eval")
    generate_script_for_project(db, created.id, actor="eval")
    approve_review_gate(db, created.id, "script", actor="eval")
    generate_shot_plan_for_project(db, created.id, actor="eval")

    # A subset run before any full batch must be blocked with a clear error.
    blocked_subset_first = capture_workflow_error(
        lambda: generate_video_for_project(
            db, created.id, actor="eval", per_shot=True, shot_indices=subset
        )
    )

    # Full per-shot batch.
    project = generate_video_for_project(db, created.id, actor="eval", per_shot=True)

    def video_jobs_of(current: Project):
        jobs = [
            job
            for job in current.generation_jobs
            if job.request_payload.get("shot_plan_id")
            and job.request_payload.get("shot_index") is not None
        ]
        return sorted(
            jobs, key=lambda job: (job.created_at, job.request_payload["shot_index"])
        )

    run1_jobs = video_jobs_of(project)
    run1_clips = {
        job.request_payload["shot_index"]: job.result_payload["clip_uri"]
        for job in run1_jobs
    }
    run1_job_ids = {job.id for job in run1_jobs}
    shot_count = len(run1_jobs)

    # Roll back to script_approved and change the subset shots' prompt text.
    reject_review_gate(db, created.id, "final_video", actor="eval", reason="Re-roll two shots")
    plan = sorted(project.shot_plans, key=lambda plan: plan.created_at)[-1]
    modified_shots = [dict(shot) for shot in plan.content["shots"]]
    for index in subset:
        modified_shots[index]["visual"] = modified_shots[index]["visual"] + " Alternate take."
    plan.content = plan.content | {"shots": modified_shots}
    db.commit()

    project = generate_video_for_project(
        db, created.id, actor="eval", per_shot=True, shot_indices=subset
    )

    all_jobs = video_jobs_of(project)
    run2_jobs = [job for job in all_jobs if job.id not in run1_job_ids]
    run2_indices = sorted(job.request_payload["shot_index"] for job in run2_jobs)
    run2_clips = {
        job.request_payload["shot_index"]: job.result_payload["clip_uri"]
        for job in run2_jobs
    }
    cost_records = [record for job in all_jobs for record in job.cost_records]
    # The batch lands on the last newly generated job (highest subset index).
    batch_job = next(
        job for job in run2_jobs if job.request_payload["shot_index"] == run2_indices[-1]
    )
    batch = (batch_job.result_payload or {}).get("batch") or {}
    final_clips = batch.get("clip_uris", [])

    assertions = [
        assert_truthy("subset_without_full_batch_blocked", blocked_subset_first),
        assert_equal("new_jobs_only_for_selected_shots", run2_indices, subset),
        assert_equal("final_clip_count_matches_shots", len(final_clips), shot_count),
        assert_truthy(
            "reused_clips_identical",
            all(
                final_clips[index] == run1_clips[index]
                for index in range(shot_count)
                if index not in subset
            ),
        ),
        assert_truthy(
            "regenerated_clips_differ",
            all(final_clips[index] != run1_clips[index] for index in subset),
        ),
        assert_truthy(
            "clip_order_preserved",
            final_clips
            == [
                run2_clips.get(index) or run1_clips.get(index)
                for index in range(shot_count)
            ],
        ),
        assert_equal(
            "cost_records_only_for_new_jobs",
            len(cost_records),
            shot_count + len(subset),
        ),
        assert_truthy(
            "regenerated_prompts_changed",
            all("Alternate take." in job.request_payload["prompt"] for job in run2_jobs),
        ),
        assert_equal("status_after_subset_run", project.status.value, "video_ready"),
        assert_equal("batch_lists_regenerated_shots", batch.get("regenerated_shots"), subset),
    ]

    return assertions, {
        "project_id": str(project.id),
        "blocked_subset_first": blocked_subset_first,
        "run2_shot_indices": run2_indices,
        "batch": batch,
        "run1_clips": {str(index): uri for index, uri in run1_clips.items()},
        "run2_clips": {str(index): uri for index, uri in run2_clips.items()},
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


def run_script_regeneration_eval(db: Session, case: EvalCase):
    runner = EvalRunner(
        feature=SCRIPT_REGENERATION_FEATURE,
        evaluator=lambda eval_case: evaluate_script_regeneration(db, eval_case),
    )
    return runner.run(case)


def evaluate_script_regeneration(
    db: Session,
    case: EvalCase,
) -> tuple[list[AssertionResult], dict[str, Any]]:
    payload = CreateProjectDraftRequest(**case.input)
    created = create_project_draft(db, payload)

    approve_review_gate(db, created.id, "concept", actor="eval")
    generate_script_for_project(db, created.id, actor="eval")
    approve_review_gate(db, created.id, "script", actor="eval")

    # An approved script can be rejected to regenerate it (e.g. to pick up
    # writer-prompt improvements); rollback mirrors the script_ready path.
    rejected = reject_review_gate(
        db, created.id, "script", actor="eval", reason="Pick up new writer prompt"
    )
    status_after_reject = rejected.status.value
    gate_states_after_reject = {
        gate.sequence: gate.status.value for gate in rejected.review_gates
    }

    regenerated = generate_script_for_project(db, created.id, actor="eval")
    status_after_regen = regenerated.status.value
    gate_states_after_regen = {
        gate.sequence: gate.status.value for gate in regenerated.review_gates
    }

    reapproved = approve_review_gate(db, created.id, "script", actor="eval")
    status_after_reapproval = reapproved.status.value

    generate_shot_plan_for_project(db, created.id, actor="eval")
    project = generate_video_for_project(db, created.id, actor="eval")

    transitions = sorted(project.transitions, key=lambda transition: transition.created_at)
    triggers = [transition.trigger for transition in transitions]

    assertions = [
        assert_equal(
            "approved_script_rejection_rolls_back",
            status_after_reject,
            "concept_approved",
        ),
        assert_equal(
            "script_gate_marked_rejected",
            gate_states_after_reject.get(2),
            "rejected",
        ),
        assert_equal(
            "script_regenerates_to_ready", status_after_regen, "script_ready"
        ),
        assert_equal(
            "script_gate_reset_to_pending",
            gate_states_after_regen.get(2),
            "pending",
        ),
        assert_equal(
            "reapproval_reaches_script_approved",
            status_after_reapproval,
            "script_approved",
        ),
        assert_min_count("two_scripts_after_regen", len(project.scripts), 2),
        assert_min_count("shot_plan_after_regen", len(project.shot_plans), 1),
        assert_equal(
            "video_ready_after_full_loop", project.status.value, "video_ready"
        ),
        assert_equal(
            "reject_transition_count",
            triggers.count("reject_gate:script"),
            1,
        ),
    ]

    return assertions, {
        "project_id": str(project.id),
        "triggers": triggers,
        "status_after_reject": status_after_reject,
        "status_after_regen": status_after_regen,
        "gate_states_after_reject": gate_states_after_reject,
        "gate_states_after_regen": gate_states_after_regen,
    }


def run_audio_generation_eval(db: Session, case: EvalCase):
    runner = EvalRunner(
        feature=AUDIO_GENERATION_FEATURE,
        evaluator=lambda eval_case: evaluate_audio_generation(db, eval_case),
    )
    return runner.run(case)


def evaluate_audio_generation(
    db: Session,
    case: EvalCase,
) -> tuple[list[AssertionResult], dict[str, Any]]:
    payload = CreateProjectDraftRequest(**case.input)
    created = create_project_draft(db, payload)

    approve_review_gate(db, created.id, "concept", actor="eval")
    generate_script_for_project(db, created.id, actor="eval")
    blocked_before_script_approval = capture_workflow_error(
        lambda: generate_voiceover_for_project(db, created.id, actor="eval")
    )
    approve_review_gate(db, created.id, "script", actor="eval")

    project = generate_voiceover_for_project(
        db, created.id, actor="eval", provider=MockVoiceProvider()
    )
    status_after_generation = project.status.value

    scripts = sorted(project.scripts, key=lambda script: script.created_at)
    scenes = scripts[-1].content.get("scenes", []) if scripts else []
    voiceovers = sorted(project.voiceovers, key=lambda voiceover: voiceover.created_at)
    run1 = voiceovers[-1].content if voiceovers else {}
    run1_scenes = run1.get("scenes", [])
    run1_srt = run1.get("subtitles_srt", "")

    try:
        cues = parse_srt(run1_srt)
        srt_error = None
    except ValueError as error:
        cues = []
        srt_error = str(error)

    voice_jobs = [
        job
        for job in project.generation_jobs
        if job.request_payload.get("scene_index") is not None
    ]
    cost_records = [record for job in voice_jobs for record in job.cost_records]
    transitions = sorted(project.transitions, key=lambda transition: transition.created_at)
    triggers = [transition.trigger for transition in transitions]

    # Re-run with the mock provider: a new artifact version with identical
    # content (URIs/job ids excluded) and identical audio bytes.
    project = generate_voiceover_for_project(
        db, created.id, actor="eval", provider=MockVoiceProvider()
    )
    voiceovers_after_rerun = sorted(
        project.voiceovers, key=lambda voiceover: voiceover.created_at
    )
    run2 = voiceovers_after_rerun[-1].content if voiceovers_after_rerun else {}
    run2_scenes = run2.get("scenes", [])

    def portable(scene_list: list[dict]) -> list[dict]:
        return [
            {key: value for key, value in scene.items() if key not in {"audio_uri", "generation_job_id"}}
            for scene in scene_list
        ]

    media_dir = Path(get_settings().media_dir)
    audio_bytes_identical = bool(run1_scenes) and len(run1_scenes) == len(run2_scenes) and all(
        _media_bytes(scene1.get("audio_uri"), media_dir)
        == _media_bytes(scene2.get("audio_uri"), media_dir)
        for scene1, scene2 in zip(run1_scenes, run2_scenes)
    )

    timings_monotonic = all(
        all(
            timing["end_seconds"] >= timing["start_seconds"]
            and (index == 0 or timing["start_seconds"] >= timings[index - 1]["start_seconds"])
            for index, timing in enumerate(timings)
        )
        for timings in (scene.get("word_timings", []) for scene in run1_scenes)
    )

    assertions = [
        assert_truthy("voiceover_blocked_before_script_approval", blocked_before_script_approval),
        assert_truthy(
            "script_scenes_have_voiceover",
            scenes and all(scene.get("voiceover") for scene in scenes),
        ),
        assert_equal(
            "status_unchanged_by_voiceover",
            status_after_generation,
            case.expectations.get("status", "script_approved"),
        ),
        assert_truthy("voiceover_artifact_exists", run1),
        assert_equal("one_artifact_entry_per_scene", len(run1_scenes), len(scenes)),
        assert_truthy(
            "every_scene_has_audio_and_duration",
            run1_scenes
            and all(
                (scene.get("audio_uri") or "").startswith("/media/audio/")
                and scene.get("duration_seconds", 0) > 0
                for scene in run1_scenes
            ),
        ),
        assert_truthy("word_timings_monotonic_within_scenes", timings_monotonic),
        assert_truthy(
            "word_timings_cover_scene_text",
            run1_scenes
            and all(
                " ".join(timing["word"] for timing in scene.get("word_timings", []))
                == scene.get("text")
                for scene in run1_scenes
            ),
        ),
        assert_truthy("srt_parses", cues and srt_error is None),
        assert_equal(
            "srt_indices_sequential",
            [cue["index"] for cue in cues],
            list(range(1, len(cues) + 1)),
        ),
        assert_truthy(
            "srt_timestamps_ordered",
            cues
            and all(
                cue["end_seconds"] >= cue["start_seconds"]
                and (index == 0 or cue["start_seconds"] >= cues[index - 1]["start_seconds"])
                for index, cue in enumerate(cues)
            ),
        ),
        assert_truthy(
            "srt_cues_within_line_length",
            cues and all(len(cue["text"]) <= MAX_CUE_LINE_LENGTH for cue in cues),
        ),
        assert_equal("one_generation_job_per_scene", len(voice_jobs), len(scenes)),
        assert_truthy(
            "every_voice_job_succeeded",
            voice_jobs
            and all(job.status == GenerationJobStatus.SUCCEEDED for job in voice_jobs),
        ),
        assert_truthy(
            "cost_record_per_scene",
            len(cost_records) == len(scenes)
            and all(
                record.unit_name == "milliseconds" and record.estimated_cost_usd > 0
                for record in cost_records
            ),
        ),
        assert_equal("rerun_creates_new_artifact_version", len(voiceovers_after_rerun), 2),
        assert_equal(
            "rerun_artifact_content_deterministic",
            (portable(run1_scenes), run1_srt),
            (portable(run2_scenes), run2.get("subtitles_srt", "")),
        ),
        assert_truthy("rerun_audio_bytes_identical", audio_bytes_identical),
        assert_truthy("voiceover_transition_recorded", "generate_voiceover" in triggers),
    ]

    context: dict[str, Any] = {
        "project_id": str(project.id),
        "blocked_before_script_approval": blocked_before_script_approval,
        "srt_error": srt_error,
        "voiceover": run1,
        "voice_job_count": len(voice_jobs),
        "transition_triggers": triggers,
    }

    if case.expectations.get("audio_mix"):
        assertions.extend(_evaluate_audio_mix(db, created.id, project, media_dir, context))

    return assertions, context


def _evaluate_audio_mix(
    db: Session,
    project_id: str,
    project: Project,
    media_dir: Path,
    context: dict[str, Any],
) -> list[AssertionResult]:
    """Mix the voiceover onto a real stitched video and check durations.

    The mock video provider returns mock:// URIs (no real files), so the eval
    builds real silent clips with ffmpeg from the shot plan's durations and
    stitches them via the production stitch_clips path before mixing.
    """
    generate_shot_plan_for_project(db, project_id, actor="eval")
    shot_plans = sorted(project.shot_plans, key=lambda plan: plan.created_at)
    shots = shot_plans[-1].content.get("shots", []) if shot_plans else []

    work_dir = Path(tempfile.mkdtemp(prefix="shotstudio-audio-eval-"))
    clip_uris = []
    for index, shot in enumerate(shots):
        clip_path = work_dir / f"clip_{index:02d}.mp4"
        if _build_silent_clip(clip_path, float(shot.get("duration_seconds", 3))):
            clip_uris.append(clip_path.as_uri())
    stitched_uri = stitch_clips(clip_uris, work_dir) if len(clip_uris) == len(shots) else None

    mixed_video_uri = None
    mix_error = None
    stitched_duration = None
    mixed_duration = None
    mixed_has_audio = False
    if stitched_uri is not None:
        stitched_path = Path(stitched_uri.removeprefix("file://"))
        try:
            mixed_project = mix_audio_for_project(
                db, project_id, actor="eval", video_path=stitched_path
            )
            mix_transitions = sorted(
                mixed_project.transitions, key=lambda transition: transition.created_at
            )
            mix_transition = next(
                (
                    transition
                    for transition in reversed(mix_transitions)
                    if transition.trigger == "audio_mix_created"
                ),
                None,
            )
            mixed_video_uri = (
                mix_transition.metadata_.get("mixed_video_uri") if mix_transition else None
            )
            mixed_path = _resolve_media_uri(mixed_video_uri, media_dir)
            stitched_duration = _probe_duration_seconds(stitched_path)
            mixed_duration = (
                _probe_duration_seconds(mixed_path) if mixed_path else None
            )
            mixed_has_audio = bool(mixed_path) and _has_audio_stream(mixed_path)
        except WorkflowError as error:
            mix_error = str(error)

    context["audio_mix"] = {
        "stitched_uri": stitched_uri,
        "mixed_video_uri": mixed_video_uri,
        "mix_error": mix_error,
        "stitched_duration_seconds": stitched_duration,
        "mixed_duration_seconds": mixed_duration,
        "mixed_has_audio_stream": mixed_has_audio,
    }

    return [
        assert_truthy("stitched_video_built", stitched_uri),
        assert_truthy("audio_mix_succeeded", mix_error is None and mixed_video_uri),
        assert_truthy(
            "mixed_duration_matches_stitched",
            stitched_duration is not None
            and mixed_duration is not None
            and abs(mixed_duration - stitched_duration) <= 0.5,
        ),
        assert_truthy("mixed_video_has_audio_stream", mixed_has_audio),
    ]


def _media_bytes(uri: str | None, media_dir: Path) -> bytes | None:
    path = _resolve_media_uri(uri, media_dir)
    return path.read_bytes() if path else None


def _resolve_media_uri(uri: str | None, media_dir: Path) -> Path | None:
    if not uri:
        return None
    path = (
        Path(uri.removeprefix("file://"))
        if uri.startswith("file://")
        else media_dir / uri.removeprefix("/media/")
        if uri.startswith("/media/")
        else None
    )
    return path if path and path.is_file() else None


def _build_silent_clip(path: Path, duration_seconds: float) -> bool:
    if shutil.which("ffmpeg") is None:
        return False
    completed = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c=navy:s=720x1280:r=30:d={duration_seconds}",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        capture_output=True,
        timeout=120,
    )
    return completed.returncode == 0 and path.exists()


def _probe_duration_seconds(path: Path) -> float | None:
    if shutil.which("ffprobe") is None:
        return None
    completed = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        timeout=30,
    )
    if completed.returncode != 0:
        return None
    try:
        return float(json.loads(completed.stdout)["format"]["duration"])
    except (ValueError, KeyError):
        return None


def _has_audio_stream(path: Path) -> bool:
    if shutil.which("ffprobe") is None:
        return False
    completed = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        timeout=30,
    )
    if completed.returncode != 0:
        return False
    try:
        streams = json.loads(completed.stdout).get("streams", [])
    except ValueError:
        return False
    return any(stream.get("codec_type") == "audio" for stream in streams)


def run_stock_footage_eval(db: Session, case: EvalCase):
    runner = EvalRunner(
        feature=STOCK_FOOTAGE_FEATURE,
        evaluator=lambda eval_case: evaluate_stock_footage(db, eval_case),
    )
    return runner.run(case)


def evaluate_stock_footage(
    db: Session,
    case: EvalCase,
) -> tuple[list[AssertionResult], dict[str, Any]]:
    """Stock-footage provider checks — network-free via LocalStockSource.

    Builds fixture mp4s with ffmpeg (varied durations/geometries to exercise
    the trim/loop/scale/pad conform paths), runs a per-shot batch with the
    stock provider against a fresh temp cache dir, then rejects the final
    gate and re-runs to prove the cache serves the second run without new
    downloads (cache file count stable, clip URIs identical).
    """
    payload = CreateProjectDraftRequest(**case.input)
    created = create_project_draft(db, payload)

    approve_review_gate(db, created.id, "concept", actor="eval")
    generate_script_for_project(db, created.id, actor="eval")
    approve_review_gate(db, created.id, "script", actor="eval")
    generate_shot_plan_for_project(db, created.id, actor="eval")

    # Fixture clips: one longer than any shot (trim), one shorter (loop),
    # one square and one landscape (scale+pad to 9:16).
    work_dir = Path(tempfile.mkdtemp(prefix="shotstudio-stock-eval-"))
    fixture_dir = work_dir / "fixtures"
    fixture_dir.mkdir(parents=True, exist_ok=True)
    fixture_specs = [
        ("fixture_long.mp4", 10.0, "1280x720", "crimson"),
        ("fixture_short.mp4", 2.0, "720x1280", "navy"),
        ("fixture_square.mp4", 5.0, "640x640", "darkgreen"),
    ]
    fixtures_built = all(
        _build_fixture_clip(fixture_dir / name, duration, size, color)
        for name, duration, size, color in fixture_specs
    )

    cache_dir = work_dir / "stock_cache"
    provider = StockFootageProvider(
        source=LocalStockSource(fixture_dir), cache_dir=cache_dir
    )
    project = generate_video_for_project(
        db, created.id, actor="eval", provider=provider, per_shot=True
    )
    status_after_generation = project.status.value

    shot_plans = sorted(project.shot_plans, key=lambda plan: plan.created_at)
    shots = shot_plans[-1].content.get("shots", []) if shot_plans else []
    expected_durations = [
        max(
            provider.min_clip_seconds,
            min(provider.max_clip_seconds, int(shot.get("duration_seconds", 0))),
        )
        for shot in shots
    ]

    def video_jobs_of(current: Project) -> list:
        jobs = [
            job
            for job in current.generation_jobs
            if job.request_payload.get("shot_plan_id")
            and job.request_payload.get("shot_index") is not None
        ]
        return sorted(
            jobs, key=lambda job: (job.created_at, job.request_payload["shot_index"])
        )

    run1_jobs = video_jobs_of(project)
    run1_job_ids = {job.id for job in run1_jobs}
    clip_uris = [
        (job.result_payload or {}).get("clip_uri") for job in run1_jobs
    ]
    clip_paths = [
        Path(uri.removeprefix("file://")) if uri and uri.startswith("file://") else None
        for uri in clip_uris
    ]
    clip_probes = [
        _probe_video_geometry(path) if path else None for path in clip_paths
    ]
    cost_records = [record for job in run1_jobs for record in job.cost_records]
    batch = (run1_jobs[-1].result_payload or {}).get("batch") if run1_jobs else None

    media_dir = Path(get_settings().media_dir)
    stitched_path = (
        _resolve_media_uri(batch.get("video_uri"), media_dir) if batch else None
    )

    prompts = [job.request_payload.get("prompt") or "" for job in run1_jobs]
    keyword_sets = [extract_search_keywords(prompt) for prompt in prompts]
    keywords_deterministic = all(
        keywords == extract_search_keywords(prompt)
        for keywords, prompt in zip(keyword_sets, prompts)
    )

    cache_file_count = _count_files(cache_dir)

    # Re-run after a final-video rejection: same keywords hit the search
    # cache, same downloads hit the clip/conform caches — zero new files.
    reject_review_gate(
        db, created.id, "final_video", actor="eval", reason="Re-run for cache check"
    )
    project = generate_video_for_project(
        db, created.id, actor="eval", provider=provider, per_shot=True
    )
    run2_jobs = [job for job in video_jobs_of(project) if job.id not in run1_job_ids]
    run2_clip_uris = [(job.result_payload or {}).get("clip_uri") for job in run2_jobs]
    cache_file_count_after_rerun = _count_files(cache_dir)

    # The production HTTP source must fail loudly without an API key.
    missing_key_error = capture_workflow_error(lambda: PexelsStockSource(api_key=""))

    expected_dimensions = case.expectations.get("dimensions", [720, 1280])

    assertions = [
        assert_truthy("fixture_clips_built", fixtures_built),
        assert_equal("status_after_generation", status_after_generation, "video_ready"),
        assert_equal("one_job_per_shot", len(run1_jobs), len(shots)),
        assert_truthy(
            "every_clip_job_succeeded",
            run1_jobs
            and all(job.status == GenerationJobStatus.SUCCEEDED for job in run1_jobs),
        ),
        assert_equal("cost_record_per_clip", len(cost_records), len(shots)),
        assert_truthy(
            "every_cost_record_zero_cost_seconds",
            cost_records
            and all(
                record.provider == "stock"
                and record.unit_name == "seconds"
                and record.estimated_cost_usd == 0
                for record in cost_records
            ),
        ),
        assert_truthy(
            "every_clip_exists_and_probes",
            clip_probes and all(probe is not None for probe in clip_probes),
        ),
        assert_truthy(
            "clip_durations_match_shots",
            clip_probes
            and all(
                probe is not None
                and abs(probe[2] - expected) <= 0.5
                for probe, expected in zip(clip_probes, expected_durations)
            ),
        ),
        assert_truthy(
            "clip_geometry_matches_aspect",
            clip_probes
            and all(
                probe is not None
                and (probe[0], probe[1]) == tuple(expected_dimensions)
                for probe in clip_probes
            ),
        ),
        assert_truthy(
            "stitched_output_persisted",
            batch and batch.get("stitched") is True and stitched_path is not None,
        ),
        assert_truthy("keyword_extraction_deterministic", keywords_deterministic),
        assert_truthy(
            "keyword_count_in_range",
            keyword_sets and all(2 <= len(kw) <= 4 for kw in keyword_sets),
        ),
        assert_equal(
            "rerun_adds_no_cache_files",
            cache_file_count_after_rerun,
            cache_file_count,
        ),
        assert_equal("rerun_clip_uris_identical", run2_clip_uris, clip_uris),
        assert_truthy("missing_api_key_fails_loudly", missing_key_error),
    ]

    return assertions, {
        "project_id": str(project.id),
        "shot_count": len(shots),
        "clip_uris": clip_uris,
        "expected_durations": expected_durations,
        "clip_probes": clip_probes,
        "keyword_sets": keyword_sets,
        "cache_file_count": cache_file_count,
        "cache_file_count_after_rerun": cache_file_count_after_rerun,
        "batch": batch,
        "missing_key_error": missing_key_error,
    }


def run_pipeline_eval(db: Session, case: EvalCase):
    runner = EvalRunner(
        feature=PIPELINE_RUN_FEATURE,
        evaluator=lambda eval_case: evaluate_pipeline_run(db, eval_case),
    )
    return runner.run(case)


def evaluate_pipeline_run(
    db: Session,
    case: EvalCase,
) -> tuple[list[AssertionResult], dict[str, Any]]:
    payload = CreateProjectDraftRequest(**case.input)

    def job_rows(project_id: str) -> list[GenerationJob]:
        return (
            db.query(GenerationJob)
            .filter(GenerationJob.project_id == project_id)
            .order_by(GenerationJob.created_at)
            .all()
        )

    def export_count(project_id: str) -> int:
        return db.query(Export).filter(Export.project_id == project_id).count()

    def cost_record_count(project_id: str) -> int:
        return (
            db.query(ProviderCostRecord)
            .join(GenerationJob, ProviderCostRecord.generation_job_id == GenerationJob.id)
            .filter(GenerationJob.project_id == project_id)
            .count()
        )

    # (a) A fresh project (concept already drafted) stops at the first gate.
    created = create_project_draft(db, payload)
    default_report = run_pipeline(db, created.id, actor="eval")

    # (b) After a human approves the concept gate, re-calling resumes and
    # stops at the script gate.
    approve_review_gate(db, created.id, "concept", actor="eval")
    resume_report = run_pipeline(db, created.id, actor="eval")
    resume_jobs = job_rows(created.id)

    # (c)/(d) A fresh project with auto_approve runs to approved_for_publish
    # and export in one call, with exactly the mock-provider job trail.
    auto_created = create_project_draft(db, payload)
    auto_report = run_pipeline(db, auto_created.id, auto_approve=True, actor="eval")
    auto_jobs = job_rows(auto_created.id)
    auto_exports = export_count(auto_created.id)
    auto_cost_records = cost_record_count(auto_created.id)

    # (e) Re-running after completion is a no-op.
    noop_report = run_pipeline(db, auto_created.id, auto_approve=True, actor="eval")
    jobs_after_noop = job_rows(auto_created.id)
    exports_after_noop = export_count(auto_created.id)

    report_keys = sorted(default_report.keys())
    expected_stage_sequence = [
        "concept_gate",
        "script",
        "script_gate",
        "shot_plan",
        "video",
        "final_video_gate",
        "export",
    ]

    assertions = [
        # (f) Machine-readable report shape.
        assert_equal(
            "report_keys",
            report_keys,
            ["final_status", "project_id", "steps", "stopped_at_gate"],
        ),
        assert_truthy(
            "report_steps_shape",
            all(
                sorted(step.keys()) == ["action", "result", "stage"]
                for step in auto_report["steps"]
            ),
        ),
        # (a)
        assert_equal(
            "default_run_stops_at_first_gate",
            default_report["stopped_at_gate"],
            case.expectations.get("first_stop_gate", "concept"),
        ),
        assert_equal(
            "default_run_final_status",
            default_report["final_status"],
            case.expectations.get("first_stop_status", "concept_ready"),
        ),
        assert_equal("default_run_generates_nothing", default_report["steps"], []),
        # (b)
        assert_equal(
            "resume_stops_at_script_gate",
            resume_report["stopped_at_gate"],
            case.expectations.get("second_stop_gate", "script"),
        ),
        assert_equal("resume_final_status", resume_report["final_status"], "script_ready"),
        assert_equal(
            "resume_steps",
            [step["stage"] for step in resume_report["steps"]],
            ["script"],
        ),
        assert_equal("resume_script_job_recorded", len(resume_jobs), 1),
        # (c)
        assert_equal(
            "auto_run_final_status",
            auto_report["final_status"],
            case.expectations.get("final_status", "approved_for_publish"),
        ),
        assert_equal("auto_run_no_gate_stop", auto_report["stopped_at_gate"], None),
        assert_equal(
            "auto_run_stage_sequence",
            [step["stage"] for step in auto_report["steps"]],
            expected_stage_sequence,
        ),
        assert_equal("auto_run_export_created", auto_exports, 1),
        # (d)
        assert_equal(
            "auto_run_job_count",
            len(auto_jobs),
            case.expectations.get("job_count", 3),
        ),
        assert_equal(
            "auto_run_job_providers",
            sorted({job.provider for job in auto_jobs}),
            ["mock", "template"],
        ),
        assert_truthy(
            "auto_run_jobs_succeeded",
            auto_jobs
            and all(job.status == GenerationJobStatus.SUCCEEDED for job in auto_jobs),
        ),
        assert_equal("auto_run_cost_records", auto_cost_records, 1),
        # (e)
        assert_equal("rerun_after_completion_is_noop", noop_report["steps"], []),
        assert_equal("rerun_status_unchanged", noop_report["final_status"], "approved_for_publish"),
        assert_equal("rerun_no_new_jobs", len(jobs_after_noop), len(auto_jobs)),
        assert_equal("rerun_no_new_exports", exports_after_noop, 1),
    ]

    return assertions, {
        "default_report": default_report,
        "resume_report": resume_report,
        "auto_report": auto_report,
        "noop_report": noop_report,
        "auto_job_providers": sorted({job.provider for job in auto_jobs}),
    }


def _build_fixture_clip(path: Path, duration_seconds: float, size: str, color: str) -> bool:
    if shutil.which("ffmpeg") is None:
        return False
    completed = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c={color}:s={size}:r=30:d={duration_seconds}",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        capture_output=True,
        timeout=120,
    )
    return completed.returncode == 0 and path.exists()


def _probe_video_geometry(path: Path) -> tuple[int, int, float] | None:
    """(width, height, duration_seconds) for one clip, or None when unreadable."""
    if shutil.which("ffprobe") is None:
        return None
    completed = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height:format=duration",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        timeout=30,
    )
    if completed.returncode != 0:
        return None
    try:
        payload = json.loads(completed.stdout)
        stream = (payload.get("streams") or [{}])[0]
        return (
            int(stream["width"]),
            int(stream["height"]),
            float(payload["format"]["duration"]),
        )
    except (ValueError, KeyError, IndexError):
        return None


def _count_files(directory: Path) -> int:
    if not directory.is_dir():
        return 0
    return sum(1 for path in directory.rglob("*") if path.is_file())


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
