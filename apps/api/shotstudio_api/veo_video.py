"""Veo (Google) direct video provider — Gemini API predictLongRunning.

Contract (Gemini API docs for Veo 3.1, verified 2026-08-08):
  POST https://generativelanguage.googleapis.com/v1beta/models/{model}:predictLongRunning
    x-goog-api-key: $GOOGLE_AI_API_KEY
    {"instances": [{"prompt": ..., "image": {"bytesBase64Encoded", "mimeType"}?}],
     "parameters": {"aspectRatio": "9:16", "durationSeconds": 4|6|8,
                    "resolution": "720p", "negativePrompt": ...?}}
  GET  /v1beta/{operation_name}  until done:true
    -> response.generateVideoResponse.generatedSamples[0].video.uri
  The download URI requires the x-goog-api-key header and expires, so bytes
  are fetched immediately and persisted under media_dir (durable artifacts).

Notes: media inputs must use bytesBase64Encoded (inlineData/fileUri are
rejected); durationSeconds must be a number; image-to-video requires
personGeneration="allow_adult". Requires GOOGLE_AI_API_KEY. Never the
default provider — costs real money.
"""

import base64
import time
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx

from shotstudio_api.config import get_settings
from shotstudio_api.models import ShotPlan
from shotstudio_api.video_service import build_clip_prompt, pick_clip_duration
from shotstudio_api.workflow_service import WorkflowError

BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
POLL_INTERVAL_SECONDS = 10
POLL_TIMEOUT_SECONDS = 900

# Veo only generates 4s, 6s, or 8s clips (durationSeconds, a number).
CLIP_DURATIONS = (4, 6, 8)

# purpose -> (Gemini API model id, estimated USD per output second)
# Prices from the official Google Cloud generative-AI pricing page
# (cloud.google.com/vertex-ai/generative-ai/pricing, checked 2026-08-08):
# Veo 3.1 Fast 720p video+audio $0.10/s; Veo 3.1 720p video+audio $0.40/s.
# Ledger uses estimated_cost_usd; backfill actual_cost_usd from AI Studio usage.
PURPOSE_MODELS = {
    "draft": ("veo-3.1-fast-generate-preview", Decimal("0.10")),
    "quality": ("veo-3.1-fast-generate-preview", Decimal("0.10")),
    "final": ("veo-3.1-generate-preview", Decimal("0.40")),
    "hero": ("veo-3.1-generate-preview", Decimal("0.40")),
}


class VeoVideoProvider:
    """Text/image-to-video against the Gemini API (Veo family)."""

    name = "veo"
    min_clip_seconds = min(CLIP_DURATIONS)
    max_clip_seconds = max(CLIP_DURATIONS)

    def __init__(
        self, purpose: str = "final", reference_image_url: str | None = None
    ) -> None:
        normalized = purpose.strip().lower()
        if normalized not in PURPOSE_MODELS:
            raise WorkflowError(
                f"Unknown video purpose: {purpose}. Use one of {sorted(PURPOSE_MODELS)}."
            )

        settings = get_settings()
        if not settings.google_ai_api_key:
            raise WorkflowError("Veo video provider requires GOOGLE_AI_API_KEY (env or .env).")

        self.purpose = normalized
        self.model, self.cost_per_second_usd = PURPOSE_MODELS[normalized]
        self.reference_image_url = (reference_image_url or "").strip() or None
        self._headers = {"x-goog-api-key": settings.google_ai_api_key}

    def generate_video(self, shot_plan: ShotPlan) -> dict[str, Any]:
        duration = pick_clip_duration(
            shot_plan, minimum=self.min_clip_seconds, maximum=self.max_clip_seconds
        )
        clip = self.generate_clip(build_clip_prompt(shot_plan), duration)

        return {
            "video_uri": clip["clip_uri"],
            "duration_seconds": clip["duration_seconds"],
            "aspect_ratio": "9:16",
            "shot_count": len(shot_plan.content.get("shots", [])),
            "purpose": self.purpose,
            "veo_operation": clip["veo_operation"],
        }

    def generate_clip(
        self,
        prompt: str,
        duration_seconds: float,
        *,
        negative_prompt: str | None = None,
        reference_image_url: str | None = None,
    ) -> dict[str, Any]:
        # reference_image_url overrides the instance-level default per call;
        # an empty string explicitly disables it (per-shot hook/problem beats).
        duration = snap_clip_duration(duration_seconds)
        if reference_image_url is None:
            reference = self.reference_image_url
        else:
            reference = reference_image_url.strip() or None

        instance: dict[str, Any] = {"prompt": prompt}
        if reference:
            # Product photo as the first frame, so the model animates the real
            # product instead of hallucinating one. bytesBase64Encoded only —
            # inlineData/fileUri are rejected by this endpoint.
            instance["image"] = _load_image(reference, self._headers)

        parameters: dict[str, Any] = {
            "aspectRatio": "9:16",
            "resolution": "720p",
            "durationSeconds": duration,
        }
        if negative_prompt:
            parameters["negativePrompt"] = negative_prompt
        if reference:
            # Required by the API for image-to-video.
            parameters["personGeneration"] = "allow_adult"

        response = httpx.post(
            f"{BASE_URL}/models/{self.model}:predictLongRunning",
            headers=self._headers,
            json={"instances": [instance], "parameters": parameters},
            timeout=60,
        )
        if response.status_code >= 400:
            raise WorkflowError(
                f"Veo submit failed ({response.status_code}): {response.text[:300]}"
            )
        operation_name = response.json().get("name")
        if not operation_name:
            raise WorkflowError(f"Veo submit returned no operation name: {response.text[:300]}")

        operation = self._await_operation(operation_name)
        video_url = extract_video_uri(operation)
        if not video_url:
            raise WorkflowError(f"Veo returned no video uri for operation {operation_name}")

        # The download URI needs the API key and expires — persist the bytes
        # into the durable media dir and reference the local file.
        clip_path = self._download_clip(video_url)

        return {
            "clip_uri": clip_path.as_uri(),
            "duration_seconds": duration,
            "aspect_ratio": "9:16",
            "veo_operation": operation_name,
            "has_audio": True,
        }

    def _await_operation(self, operation_name: str) -> dict[str, Any]:
        deadline = time.monotonic() + POLL_TIMEOUT_SECONDS

        while time.monotonic() < deadline:
            response = httpx.get(
                f"{BASE_URL}/{operation_name}", headers=self._headers, timeout=30
            )
            if response.status_code >= 400:
                raise WorkflowError(
                    f"Veo operation query failed ({response.status_code}): "
                    f"{response.text[:300]}"
                )

            operation = response.json()
            if operation.get("done") is True:
                error = operation.get("error")
                if error:
                    raise WorkflowError(
                        f"Veo generation failed: {error.get('message', error)}"
                    )
                return operation
            time.sleep(POLL_INTERVAL_SECONDS)

        raise WorkflowError(
            f"Veo generation timed out after {POLL_TIMEOUT_SECONDS}s: {operation_name}"
        )

    def _download_clip(self, video_url: str) -> Path:
        videos_dir = Path(get_settings().media_dir) / "videos"
        videos_dir.mkdir(parents=True, exist_ok=True)
        destination = videos_dir / f"veo-clip-{uuid.uuid4().hex[:8]}.mp4"

        with httpx.stream(
            "GET", video_url, headers=self._headers, timeout=120, follow_redirects=True
        ) as response:
            if response.status_code >= 400:
                raise WorkflowError(
                    f"Veo clip download failed ({response.status_code}): {video_url[:120]}"
                )
            with open(destination, "wb") as file:
                for chunk in response.iter_bytes():
                    file.write(chunk)
        return destination


def snap_clip_duration(duration_seconds: float) -> int:
    """Snap a requested clip length to Veo's 4s/6s/8s grid."""
    return min(CLIP_DURATIONS, key=lambda option: abs(option - duration_seconds))


def extract_video_uri(operation: dict[str, Any]) -> str | None:
    samples = (
        (operation.get("response") or {})
        .get("generateVideoResponse", {})
        .get("generatedSamples")
        or []
    )
    for sample in samples:
        uri = (sample.get("video") or {}).get("uri")
        if isinstance(uri, str) and uri.startswith("http"):
            return uri
    return None


def _load_image(reference: str, headers: dict[str, str]) -> dict[str, str]:
    """Resolve a data URI or http(s) URL into Veo's bytesBase64Encoded shape."""
    if reference.startswith("data:"):
        header, _, encoded = reference.partition(",")
        mime = header.removeprefix("data:").removesuffix(";base64") or "image/jpeg"
        if not encoded:
            raise WorkflowError("Reference image data URI is empty.")
        return {"bytesBase64Encoded": encoded, "mimeType": mime}

    if reference.startswith("http://") or reference.startswith("https://"):
        response = httpx.get(reference, timeout=60, follow_redirects=True)
        if response.status_code >= 400:
            raise WorkflowError(
                f"Reference image download failed ({response.status_code}): {reference[:120]}"
            )
        mime = response.headers.get("content-type", "image/jpeg").split(";")[0]
        return {
            "bytesBase64Encoded": base64.b64encode(response.content).decode("ascii"),
            "mimeType": mime,
        }

    raise WorkflowError(f"Unsupported reference image (need data URI or http(s)): {reference[:80]}")
