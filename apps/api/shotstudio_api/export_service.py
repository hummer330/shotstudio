import re
from typing import Any

from sqlalchemy.orm import Session

from shotstudio_api.models import Export, GenerationJobStatus, Project, ProjectStatus
from shotstudio_api.workflow_service import (
    WorkflowError,
    load_project_for_workflow,
    require_status,
    transition_project,
)

MAX_HASHTAGS = 8
HASHTAG_STOPWORDS = {
    "and", "the", "for", "with", "your", "from", "that", "this", "who",
    "want", "wants", "into", "can", "you", "are", "our", "their", "them",
}


def build_hashtags(project: Project) -> list[str]:
    words = re.findall(r"[a-z0-9]+", f"{project.brief.offer} {project.brief.purpose}".lower())
    seen: list[str] = []
    for word in words:
        if len(word) > 3 and word not in HASHTAG_STOPWORDS and word not in seen:
            seen.append(word)
        if len(seen) >= MAX_HASHTAGS:
            break
    return [f"#{word}" for word in seen]


def export_project(db: Session, project_id: str, actor: str = "system") -> Project:
    project = load_project_for_workflow(db, project_id)
    require_status(project, ProjectStatus.APPROVED_FOR_PUBLISH, "export project")

    if project.exports:
        raise WorkflowError(f"Project already has an export: {project.id}")

    script = latest_or_error(project.scripts, "script", project)
    video_job = latest_succeeded_video_job(project)
    hashtags = build_hashtags(project)
    caption_lines = script.content.get("captions", [])
    base_caption = " ".join([script.content.get("hook", ""), script.content.get("cta", "")]).strip()

    content = {
        "version": 1,
        "project_id": str(project.id),
        "title": project.title,
        "video": {
            "uri": video_job.result_payload.get("video_uri"),
            "duration_seconds": video_job.result_payload.get("duration_seconds"),
            "aspect_ratio": video_job.result_payload.get("aspect_ratio"),
            "provider": video_job.provider,
        },
        "captions": caption_lines,
        "platforms": [
            {
                "platform": platform,
                "post_caption": f"{base_caption} {' '.join(hashtags)}".strip(),
                "hashtags": hashtags,
            }
            for platform in project.brief.platforms
        ],
    }

    export = Export(project_id=project.id, content=content)
    db.add(export)
    db.flush()

    transition_project(
        db,
        project,
        to_status=ProjectStatus.APPROVED_FOR_PUBLISH,
        trigger="export_created",
        actor=actor,
        metadata={"export_id": str(export.id)},
    )

    db.commit()
    db.refresh(project)
    return load_project_for_workflow(db, str(project.id))


def latest_or_error(items: list[Any], kind: str, project: Project) -> Any:
    if not items:
        raise WorkflowError(f"Project has no {kind} to export: {project.id}")
    return sorted(items, key=lambda item: item.created_at)[-1]


def latest_succeeded_video_job(project: Project):
    jobs = [
        job
        for job in project.generation_jobs
        if job.status == GenerationJobStatus.SUCCEEDED
        and job.result_payload
        and job.result_payload.get("video_uri")
    ]
    if not jobs:
        raise WorkflowError(f"Project has no completed video to export: {project.id}")
    return sorted(jobs, key=lambda job: job.created_at)[-1]
