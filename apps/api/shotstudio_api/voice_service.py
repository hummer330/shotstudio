"""Voiceover (TTS) generation for approved scripts.

Voiceover is an artifact generated from the approved script — it adds no
workflow statuses or gates. Providers mirror the VideoProvider pattern: the
deterministic MockVoiceProvider is the default for local development and
evals; real providers (EdgeTtsVoiceProvider) implement the same interface,
return the same result structure, and are recorded through GenerationJob +
ProviderCostRecord rows (one pair per scene, mirroring per-shot video
generation). Audio bytes are persisted under media_dir and referenced as
/media/audio/<file> URIs; the machine-readable voiceover artifact (per-scene
audio_uri, duration, word timings, plus the SRT subtitle document) is stored
as a Voiceover row, so every run creates a new artifact version.

Feature flags (env, mirroring FeatureFlagRegistry): FEATURE_AUDIO_GENERATION
and FEATURE_AUDIO_MIX gate UI/default behavior only; an explicit CLI
--provider / --mix works regardless, like --provider kling for video.
"""

import asyncio
import math
import shutil
import struct
import tempfile
import uuid
import wave
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol

from sqlalchemy.orm import Session

from shotstudio_api.config import get_settings
from shotstudio_api.generation_service import select_latest_script
from shotstudio_api.models import (
    GenerationJob,
    GenerationJobStatus,
    Project,
    ProjectStatus,
    ProviderCostRecord,
    Voiceover,
)
from shotstudio_api.subtitle_service import build_srt
from shotstudio_api.workflow_service import (
    WorkflowError,
    load_project_for_workflow,
    transition_project,
)

AUDIO_GENERATION_FEATURE = "audio_generation"
AUDIO_MIX_FEATURE = "audio_mix"

# Voiceover needs an approved script but is orthogonal to video generation,
# so any status at or past script_approved is allowed; the status machine
# itself is left untouched.
VOICEOVER_STATUSES = {
    ProjectStatus.SCRIPT_APPROVED,
    ProjectStatus.VIDEO_READY,
    ProjectStatus.APPROVED_FOR_PUBLISH,
}

# Mock voice: fixed per-word duration, so durations and word timings derive
# deterministically from the input text.
MOCK_WORD_DURATION_SECONDS = 0.35
MOCK_SAMPLE_RATE = 16000
MOCK_TONE_HERTZ = 440.0
MOCK_TONE_AMPLITUDE = 0.1


class VoiceProvider(Protocol):
    name: str
    model: str
    cost_per_second_usd: Decimal

    def synthesize(
        self, text: str, output_path: Path, *, voice: str | None = None
    ) -> dict[str, Any]:
        """Synthesize text into output_path; returns at least {audio_uri,
        duration_seconds, word_timings} where word_timings is a scene-local
        list of {word, start_seconds, end_seconds}."""
        ...


class MockVoiceProvider:
    """Deterministic voice provider used for local development and evals.

    Synthesizes a quiet sine-tone WAV with the Python stdlib only; word
    timings are the text split on whitespace at a fixed per-word duration.
    Same input text produces identical bytes and timings.
    """

    name = "mock"
    model = "mock-voice-v1"
    cost_per_second_usd = Decimal("0.0001")
    audio_suffix = ".wav"

    def synthesize(
        self, text: str, output_path: Path, *, voice: str | None = None
    ) -> dict[str, Any]:
        word_timings = []
        cursor = 0.0
        for word in text.split():
            word_timings.append(
                {
                    "word": word,
                    "start_seconds": round(cursor, 3),
                    "end_seconds": round(cursor + MOCK_WORD_DURATION_SECONDS, 3),
                }
            )
            cursor += MOCK_WORD_DURATION_SECONDS
        duration_seconds = round(cursor, 3)

        _write_tone_wav(output_path, duration_seconds)
        return {
            "audio_uri": output_path.as_uri(),
            "duration_seconds": duration_seconds,
            "word_timings": word_timings,
        }


class EdgeTtsVoiceProvider:
    """Free neural TTS via the edge-tts package (Microsoft Edge read-aloud).

    Word timings come from edge-tts WordBoundary events (offsets are 100-ns
    ticks). Requires the edge-tts package and network access; it is never the
    default provider and never falls back to the mock — any failure raises a
    clear WorkflowError.
    """

    name = "edge"
    cost_per_second_usd = Decimal("0")
    audio_suffix = ".mp3"
    default_voice = "en-US-ChristopherNeural"

    def __init__(self, voice: str | None = None) -> None:
        self.voice = voice or self.default_voice
        self.model = self.voice

    def synthesize(
        self, text: str, output_path: Path, *, voice: str | None = None
    ) -> dict[str, Any]:
        try:
            import edge_tts
        except ImportError:
            raise WorkflowError(
                "Edge TTS provider requires the edge-tts package; "
                "install apps/api/requirements.txt (pip install edge-tts)."
            ) from None

        async def stream() -> tuple[bytes, list[dict]]:
            communicate = edge_tts.Communicate(
                text, voice or self.voice, boundary="WordBoundary"
            )
            audio = bytearray()
            timings: list[dict] = []
            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    audio.extend(chunk["data"])
                elif chunk["type"] == "WordBoundary":
                    start = chunk["offset"] / 10_000_000
                    timings.append(
                        {
                            "word": chunk["text"],
                            "start_seconds": round(start, 3),
                            "end_seconds": round(start + chunk["duration"] / 10_000_000, 3),
                        }
                    )
            return bytes(audio), timings

        try:
            audio_bytes, word_timings = asyncio.run(stream())
        except WorkflowError:
            raise
        except Exception as error:
            raise WorkflowError(
                f"Edge TTS synthesis failed ({type(error).__name__}); "
                "check network access to the Edge read-aloud service."
            ) from error
        if not audio_bytes:
            raise WorkflowError("Edge TTS returned no audio for the scene text.")

        output_path.write_bytes(audio_bytes)
        duration_seconds = word_timings[-1]["end_seconds"] if word_timings else 0.0
        return {
            "audio_uri": output_path.as_uri(),
            "duration_seconds": duration_seconds,
            "word_timings": word_timings,
        }


def get_voice_provider(name: str) -> VoiceProvider:
    normalized = name.strip().lower()
    if normalized in {"mock", "template"}:
        return MockVoiceProvider()
    if normalized == "edge":
        return EdgeTtsVoiceProvider()
    raise WorkflowError(f"Unknown voice provider: {name}")


def get_default_voice_provider() -> VoiceProvider:
    return MockVoiceProvider()


def generate_voiceover_for_project(
    db: Session,
    project_id: str,
    actor: str = "system",
    provider: VoiceProvider | None = None,
) -> Project:
    """Synthesize one voiceover track per script scene and store the artifact.

    Re-runnable: every run records fresh per-scene GenerationJob +
    ProviderCostRecord rows and a new Voiceover artifact version; the latest
    row (by created_at) is the current one.
    """
    provider = provider or get_default_voice_provider()
    project = load_project_for_workflow(db, project_id)
    if project.status not in VOICEOVER_STATUSES:
        allowed = " or ".join(sorted(status.value for status in VOICEOVER_STATUSES))
        raise WorkflowError(
            f"Cannot generate voiceover while project is {project.status.value}; "
            f"expected {allowed}."
        )

    script = select_latest_script(project)
    scenes = script.content.get("scenes", [])
    if not scenes:
        raise WorkflowError(f"Script has no scenes to voice: {script.id}")

    settings = get_settings()
    media_dir = Path(settings.media_dir)
    work_dir = Path(tempfile.mkdtemp(prefix="shotstudio-voice-"))
    suffix = getattr(provider, "audio_suffix", ".wav")

    jobs: list[GenerationJob] = []
    artifact_scenes: list[dict] = []
    for index, scene in enumerate(scenes):
        text = (scene.get("voiceover") or scene.get("caption") or "").strip()
        job = GenerationJob(
            project_id=project.id,
            provider=provider.name,
            status=GenerationJobStatus.RUNNING,
            request_payload={
                "script_id": str(script.id),
                "scene_index": index,
                "scene_sequence": scene.get("sequence"),
                "text": text,
            },
        )
        db.add(job)
        db.flush()

        try:
            result = provider.synthesize(text, work_dir / f"scene_{index:02d}{suffix}")
        except Exception:
            job.status = GenerationJobStatus.FAILED
            db.commit()
            raise

        audio_uri = persist_voiceover_audio(
            result["audio_uri"], media_dir, str(project.id), scene.get("sequence")
        )
        if audio_uri is None:
            # Persist rule says artifacts must survive; keep the temp file URI
            # only when the provider returned bytes we cannot copy (never for
            # file:// results, which both built-in providers produce).
            audio_uri = result["audio_uri"]
        duration_seconds = float(result.get("duration_seconds", 0))

        job.status = GenerationJobStatus.SUCCEEDED
        job.result_payload = {
            "scene_index": index,
            "audio_uri": audio_uri,
            "duration_seconds": duration_seconds,
            "model": provider.model,
        }
        units = max(1, round(duration_seconds * 1000))
        db.add(
            ProviderCostRecord(
                generation_job_id=job.id,
                provider=provider.name,
                model=provider.model,
                units=units,
                unit_name="milliseconds",
                estimated_cost_usd=provider.cost_per_second_usd * units / 1000,
            )
        )
        jobs.append(job)
        artifact_scenes.append(
            {
                "sequence": scene.get("sequence"),
                "beat": scene.get("beat"),
                "text": text,
                "audio_uri": audio_uri,
                "duration_seconds": duration_seconds,
                "word_timings": result.get("word_timings", []),
                "generation_job_id": str(job.id),
            }
        )

    content = {
        "version": 1,
        "script_id": str(script.id),
        "provider": provider.name,
        "model": provider.model,
        "scenes": artifact_scenes,
        "subtitles_srt": build_srt(artifact_scenes),
        "total_duration_seconds": round(
            sum(scene["duration_seconds"] for scene in artifact_scenes), 3
        ),
    }
    voiceover = Voiceover(project_id=project.id, content=content)
    db.add(voiceover)
    db.flush()

    transition_project(
        db,
        project,
        to_status=project.status,
        trigger="generate_voiceover",
        actor=actor,
        metadata={
            "voiceover_id": str(voiceover.id),
            "generation_job_id": str(jobs[-1].id),
            "provider": provider.name,
            "scene_count": len(artifact_scenes),
        },
    )

    db.commit()
    db.refresh(project)
    return load_project_for_workflow(db, str(project.id))


def select_latest_voiceover(project: Project) -> Voiceover:
    if not project.voiceovers:
        raise WorkflowError(f"Project has no voiceover artifact: {project.id}")

    return sorted(project.voiceovers, key=lambda voiceover: voiceover.created_at)[-1]


def persist_voiceover_audio(
    audio_uri: str, media_dir: Path, project_id: str, scene_sequence: Any
) -> str | None:
    """Copy a synthesized file:// audio clip into media_dir/audio durably.

    Returns the /media URL path for the copy, or None when the source is not
    a readable local file.
    """
    if not audio_uri.startswith("file://"):
        return None
    source = Path(audio_uri.removeprefix("file://"))
    if not source.is_file():
        return None

    audio_dir = media_dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{project_id}-scene{scene_sequence}-{uuid.uuid4().hex[:8]}{source.suffix}"
    shutil.copy2(source, audio_dir / filename)
    return f"/media/audio/{filename}"


def _write_tone_wav(output_path: Path, duration_seconds: float) -> None:
    """Write a deterministic quiet sine-tone WAV (16-bit mono PCM)."""
    frame_count = int(duration_seconds * MOCK_SAMPLE_RATE)
    frames = bytearray()
    for index in range(frame_count):
        sample = MOCK_TONE_AMPLITUDE * math.sin(
            2 * math.pi * MOCK_TONE_HERTZ * index / MOCK_SAMPLE_RATE
        )
        frames += struct.pack("<h", round(sample * 32767))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(output_path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(MOCK_SAMPLE_RATE)
        wav.writeframes(bytes(frames))
