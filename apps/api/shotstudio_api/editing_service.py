"""Clip stitching for per-shot video generation.

Concatenates per-shot clips into one video with ffmpeg, using 0.5s crossfade
dissolves (xfade) at clip boundaries so angle/subject changes read as
transitions instead of hard cuts. If the xfade pass cannot run (ffprobe
missing, unreadable clip metadata, clips shorter than the fade, xfade filter
failure) it falls back to the plain concat demuxer (hard cuts) — stitching
degrades, it never fails. Returns None whenever stitching is not possible at
all (mock clips, ffmpeg missing, unknown URI scheme, download/ffmpeg failure)
so the caller can fall back to the first clip.
`persist_stitched_video` copies a stitched file out of the temp work dir into
the durable media directory (served at /media) before the OS purges it.

`mix_audio` is the unified audio pass deferred by stitch_clips: it lays the
per-scene voiceover tracks (concatenated, timed sequentially) over the
stitched silent video, optionally mixed with a user-supplied BGM file ducked
to BGM_VOLUME via amix, and returns an mp4 WITH audio. Callers gate it behind
the audio_mix feature flag; stitch_clips itself is unchanged and keeps
dropping audio. `mix_audio_for_project` wires the pass to the database:
latest voiceover artifact + latest generated video -> mixed mp4 persisted in
media_dir.
"""

import json
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

import httpx
from sqlalchemy.orm import Session

from shotstudio_api.config import get_settings
from shotstudio_api.models import GenerationJobStatus, Project
from shotstudio_api.voice_service import select_latest_voiceover
from shotstudio_api.workflow_service import (
    WorkflowError,
    load_project_for_workflow,
    transition_project,
)

DOWNLOAD_TIMEOUT_SECONDS = 120
FFMPEG_TIMEOUT_SECONDS = 300

# Dissolve length at each clip boundary. Total output duration is
# sum(clip durations) - (n-1) * XFADE_DURATION_SECONDS.
XFADE_DURATION_SECONDS = 0.5


def stitch_clips(clip_uris: list[str], work_dir: Path) -> str | None:
    """Concatenate clips into one H.264 mp4; returns a file:// uri or None."""
    if len(clip_uris) <= 1:
        return None
    if any(uri.startswith("mock://") for uri in clip_uris):
        return None
    if shutil.which("ffmpeg") is None:
        return None

    work_dir.mkdir(parents=True, exist_ok=True)
    local_paths: list[Path] = []
    for index, uri in enumerate(clip_uris):
        if uri.startswith("file://"):
            local_paths.append(Path(uri.removeprefix("file://")))
        elif uri.startswith("http://") or uri.startswith("https://"):
            destination = work_dir / f"clip_{index:02d}.mp4"
            try:
                _download(uri, destination)
            except Exception:
                return None
            local_paths.append(destination)
        else:
            return None

    output = work_dir / "stitched.mp4"
    if _stitch_with_crossfades(local_paths, output):
        return output.as_uri()
    return _stitch_with_concat(local_paths, work_dir, output)


def _stitch_with_crossfades(local_paths: list[Path], output: Path) -> bool:
    """xfade-dissolve all clips into output; False means "fall back to concat"."""
    if shutil.which("ffprobe") is None:
        return False

    probes = [_probe_clip(path) for path in local_paths]
    if any(probe is None for probe in probes):
        return False
    # xfade needs every clip longer than the fade and a positive first offset.
    durations = [probe["duration"] for probe in probes]
    if any(duration <= XFADE_DURATION_SECONDS for duration in durations):
        return False

    # Normalize every input to the first clip's geometry/rate — clips in a
    # batch come from one provider so this is usually a no-op, but xfade
    # hard-fails on any mismatch.
    width, height, frame_rate = probes[0]["width"], probes[0]["height"], probes[0]["fps"]
    filters = []
    for index in range(len(local_paths)):
        filters.append(
            f"[{index}:v]scale={width}:{height},fps={frame_rate},"
            f"format=yuv420p,setsar=1[v{index}]"
        )

    # Offset of the k-th transition = duration of the accumulated output so
    # far minus the fade (each xfade overlaps the two inputs by the fade).
    previous = "v0"
    accumulated = durations[0]
    for index in range(1, len(local_paths)):
        offset = accumulated - XFADE_DURATION_SECONDS
        label = f"x{index}"
        filters.append(
            f"[{previous}][v{index}]xfade=transition=fade:"
            f"duration={XFADE_DURATION_SECONDS}:offset={offset:.3f}[{label}]"
        )
        previous = label
        accumulated = offset + durations[index]

    command = ["ffmpeg", "-y"]
    for path in local_paths:
        command += ["-i", str(path)]
    # Audio decision: drop audio (-an). Kling/fal/mock clips have no audio, and
    # Seedance/Veo generate an independent audio bed per clip — crossfading
    # those beds would smear dialogue/SFX across boundaries, and muxing a
    # silent track per silent clip is not worth the complexity at Tier 1.
    # The unified audio pass (voiceover + BGM) is mix_audio below, gated by
    # the audio_mix feature flag.
    command += [
        "-filter_complex",
        ";".join(filters),
        "-map",
        f"[{previous}]",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-an",
        str(output),
    ]
    return _run_ffmpeg(command, output)


def _stitch_with_concat(local_paths: list[Path], work_dir: Path, output: Path) -> str | None:
    """Original hard-cut concat demuxer path — fallback when xfade can't run."""
    list_file = work_dir / "concat.txt"
    list_file.write_text(
        "".join(f"file '{path}'\n" for path in local_paths), encoding="utf-8"
    )
    command = [
        "ffmpeg",
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(list_file),
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-an",
        str(output),
    ]
    if _run_ffmpeg(command, output):
        return output.as_uri()
    return None


def _probe_clip(path: Path) -> dict | None:
    """width/height/fps/duration for one clip, or None when unreadable."""
    try:
        completed = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height,r_frame_rate:format=duration",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            timeout=30,
        )
        if completed.returncode != 0:
            return None
        payload = json.loads(completed.stdout)
        stream = (payload.get("streams") or [{}])[0]
        return {
            "width": int(stream["width"]),
            "height": int(stream["height"]),
            "fps": stream.get("r_frame_rate") or "30",
            "duration": float(payload["format"]["duration"]),
        }
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, IndexError):
        return None


def _run_ffmpeg(command: list[str], output: Path) -> bool:
    try:
        completed = subprocess.run(
            command, capture_output=True, timeout=FFMPEG_TIMEOUT_SECONDS
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return completed.returncode == 0 and output.exists()


def persist_stitched_video(
    stitched_uri: str, media_dir: Path, project_id: str
) -> str | None:
    """Copy a stitched file:// video into media_dir/videos durably.

    Returns the /media URL path for the copy, or None when the source is not
    a readable local file.
    """
    if not stitched_uri.startswith("file://"):
        return None
    source = Path(stitched_uri.removeprefix("file://"))
    if not source.is_file():
        return None

    videos_dir = media_dir / "videos"
    videos_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{project_id}-{uuid.uuid4().hex[:8]}.mp4"
    shutil.copy2(source, videos_dir / filename)
    return f"/media/videos/{filename}"


def _download(uri: str, destination: Path) -> None:
    with httpx.stream(
        "GET", uri, timeout=DOWNLOAD_TIMEOUT_SECONDS, follow_redirects=True
    ) as response:
        response.raise_for_status()
        with open(destination, "wb") as file:
            for chunk in response.iter_bytes():
                file.write(chunk)


# BGM sits under the voiceover at this gain (user-supplied file only — no
# bundled music in this milestone).
BGM_VOLUME = 0.15


def mix_audio(
    video_path: Path,
    voiceover_tracks: list[Path],
    work_dir: Path,
    bgm_path: Path | None = None,
) -> str | None:
    """Lay voiceover (+ optional BGM) over a silent video; file:// uri or None.

    Voiceover tracks play sequentially in scene order starting at 0; the
    voiceover bed is padded/trimmed to the video duration so the mixed output
    matches the stitched video's duration. With bgm_path the music is ducked
    to BGM_VOLUME and mixed under the voiceover via amix. Returns None (never
    raises) when ffmpeg/ffprobe is missing or any input is unreadable, so the
    caller can surface a clear error.
    """
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        return None
    video_path = Path(video_path)
    tracks = [Path(track) for track in voiceover_tracks]
    inputs = tracks + ([Path(bgm_path)] if bgm_path else [])
    if not video_path.is_file() or not tracks or any(not path.is_file() for path in inputs):
        return None

    probe = _probe_clip(video_path)
    if probe is None:
        return None
    duration = probe["duration"]

    work_dir.mkdir(parents=True, exist_ok=True)
    output = work_dir / "mixed.mp4"

    # Normalize every audio input before concat/amix — tracks may come from
    # different providers with different rates/layouts.
    filters = [
        f"[{index + 1}:a]aresample=44100,aformat=channel_layouts=stereo[a{index}]"
        for index in range(len(tracks))
    ]
    joined = "".join(f"[a{index}]" for index in range(len(tracks)))
    filters.append(f"{joined}concat=n={len(tracks)}:v=0:a=1,apad,atrim=0:{duration:.3f}[vo]")
    if bgm_path:
        filters.append(
            f"[{len(tracks) + 1}:a]aresample=44100,aformat=channel_layouts=stereo,"
            f"volume={BGM_VOLUME},apad,atrim=0:{duration:.3f}[bg]"
        )
        filters.append("[vo][bg]amix=inputs=2:duration=first[aout]")
    else:
        filters.append("[vo]acopy[aout]")

    command = ["ffmpeg", "-y", "-i", str(video_path)]
    for path in inputs:
        command += ["-i", str(path)]
    command += [
        "-filter_complex",
        ";".join(filters),
        "-map",
        "0:v",
        "-map",
        "[aout]",
        "-c:v",
        "copy",
        "-c:a",
        "aac",
        str(output),
    ]
    if _run_ffmpeg(command, output):
        return output.as_uri()
    return None


def mix_audio_for_project(
    db: Session,
    project_id: str,
    actor: str = "system",
    video_path: Path | None = None,
    bgm_path: Path | None = None,
) -> Project:
    """Mix the latest voiceover artifact onto the project's video; returns Project.

    Voiceover tracks resolve from the artifact's /media/audio URIs. The video
    defaults to the latest succeeded video job's video_uri (/media or file://
    only — mock:// and remote URIs cannot be mixed); video_path overrides it
    (used by the audio eval, which stitches eval-built clips). Records a
    status-preserving audio_mix_created transition with the mixed URI.
    """
    project = load_project_for_workflow(db, project_id)
    voiceover = select_latest_voiceover(project)
    scenes = voiceover.content.get("scenes", [])
    if not scenes:
        raise WorkflowError(f"Voiceover artifact has no scenes to mix: {voiceover.id}")

    media_dir = Path(get_settings().media_dir)
    tracks = []
    for scene in scenes:
        track = _resolve_media_path(scene.get("audio_uri"), media_dir)
        if track is None:
            raise WorkflowError(
                f"Voiceover audio for scene {scene.get('sequence')} is not a "
                f"readable local file: {scene.get('audio_uri')}"
            )
        tracks.append(track)

    if video_path is None:
        video_jobs = [
            job
            for job in project.generation_jobs
            if job.status == GenerationJobStatus.SUCCEEDED
            and job.result_payload
            and job.result_payload.get("video_uri")
        ]
        if not video_jobs:
            raise WorkflowError(f"Project has no completed video to mix: {project.id}")
        latest_job = sorted(video_jobs, key=lambda job: job.created_at)[-1]
        video_uri = latest_job.result_payload["video_uri"]
        video_path = _resolve_media_path(video_uri, media_dir)
        if video_path is None:
            raise WorkflowError(
                f"Video is not a readable local file and cannot be mixed: {video_uri}"
            )

    if bgm_path is not None and not Path(bgm_path).is_file():
        raise WorkflowError(f"BGM file not found: {bgm_path}")

    work_dir = Path(tempfile.mkdtemp(prefix="shotstudio-mix-"))
    mixed_uri = mix_audio(video_path, tracks, work_dir, bgm_path=bgm_path)
    if mixed_uri is None:
        raise WorkflowError(
            "Audio mix failed (ffmpeg/ffprobe missing or unreadable inputs)."
        )
    mixed_video_uri = persist_stitched_video(mixed_uri, media_dir, str(project.id))
    if mixed_video_uri is None:
        raise WorkflowError(f"Could not persist mixed video: {mixed_uri}")

    transition_project(
        db,
        project,
        to_status=project.status,
        trigger="audio_mix_created",
        actor=actor,
        metadata={
            "voiceover_id": str(voiceover.id),
            "mixed_video_uri": mixed_video_uri,
            "bgm": bgm_path is not None,
        },
    )

    db.commit()
    db.refresh(project)
    return load_project_for_workflow(db, str(project.id))


def _resolve_media_path(uri: str | None, media_dir: Path) -> Path | None:
    """Resolve a file:// or /media/... URI to a readable local path, or None."""
    if not uri:
        return None
    if uri.startswith("file://"):
        path = Path(uri.removeprefix("file://"))
    elif uri.startswith("/media/"):
        path = media_dir / uri.removeprefix("/media/")
    else:
        return None
    return path if path.is_file() else None
