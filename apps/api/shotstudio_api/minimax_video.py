"""MiniMax H3 (Hailuo 03) direct video provider — MiniMax open platform.

Contract (platform.minimax.io API reference, video generation V2, verified
2026-08-21 against the official OpenAPI spec at
platform.minimax.io/docs/api-reference/video/generation/api/v2-video-generation.json):
  POST https://api.minimax.io/v2/video_generation
    Authorization: Bearer $MINIMAX_API_KEY
    {"model": "MiniMax-H3",
     "content": [{"type": "text", "text": "..."},
                  {"type": "image_url", "image_url": {"url": ...},
                   "role": "first_frame"}?],
     "resolution": "768P"|"2K", "duration": int 4-15,
     "ratio": "9:16"|"adaptive"|...}
    -> {"task_id": "..."}
  GET  https://api.minimax.io/v2/query/video_generation/{task_id}
    -> {"task": {"status": queued|running|succeeded|failed|cancelled,
                 "content": {"url": ...},
                 "error": {"code", "message"}?}}
  Output URLs are time-limited, so bytes are downloaded immediately and
  persisted under media_dir (durable artifacts).

Notes: MiniMax-H3 is the only model on this endpoint, so every purpose tier
maps to it. Native stereo audio is always on and cannot be disabled — fine,
the stitching path drops audio anyway. The API has no negative-prompt field;
negative_prompt is ignored. Requires MINIMAX_API_KEY. Never the default
provider — costs real money.
"""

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

BASE_URL = "https://api.minimax.io"
POLL_INTERVAL_SECONDS = 5
POLL_TIMEOUT_SECONDS = 900

# Output resolution for generated clips. 2K is also available on the same
# endpoint at higher cost; 768P is plenty for 9:16 short-form drafts.
RESOLUTION = "768P"

# TODO: backfill the official MiniMax-H3 per-second price — the pay-as-you-go
# pricing page (platform.minimax.io/docs/guides/pricing-paygo, checked
# 2026-08-21) lists Hailuo 2.3/02 but not H3 yet. Third-party aggregators
# quote ~$0.27/s for H3 2K; 0.30 is a deliberately conservative placeholder.
# Ledger uses estimated_cost_usd; backfill actual_cost_usd from the MiniMax
# console.
H3_COST_PER_SECOND_USD = Decimal("0.30")

# purpose -> (MiniMax model id, estimated USD per output second)
# Only MiniMax-H3 exists on the V2 endpoint, so all tiers share one model.
PURPOSE_MODELS = {
    "draft": ("MiniMax-H3", H3_COST_PER_SECOND_USD),
    "quality": ("MiniMax-H3", H3_COST_PER_SECOND_USD),
    "final": ("MiniMax-H3", H3_COST_PER_SECOND_USD),
    "hero": ("MiniMax-H3", H3_COST_PER_SECOND_USD),
}


class MiniMaxVideoProvider:
    """Text/image-to-video against the MiniMax open platform (MiniMax-H3)."""

    name = "minimax"
    min_clip_seconds = 4
    max_clip_seconds = 15

    def __init__(
        self, purpose: str = "final", reference_image_url: str | None = None
    ) -> None:
        normalized = purpose.strip().lower()
        if normalized not in PURPOSE_MODELS:
            raise WorkflowError(
                f"Unknown video purpose: {purpose}. Use one of {sorted(PURPOSE_MODELS)}."
            )

        settings = get_settings()
        if not settings.minimax_api_key:
            raise WorkflowError(
                "MiniMax video provider requires MINIMAX_API_KEY (env or .env)."
            )

        self.purpose = normalized
        self.model, self.cost_per_second_usd = PURPOSE_MODELS[normalized]
        self.reference_image_url = (reference_image_url or "").strip() or None
        self._headers = {"Authorization": f"Bearer {settings.minimax_api_key}"}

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
            "minimax_task_id": clip["minimax_task_id"],
            "has_audio": True,
            "resolution": RESOLUTION,
            "reference_image_url": self.reference_image_url,
        }

    def generate_clip(
        self,
        prompt: str,
        duration_seconds: float,
        *,
        negative_prompt: str | None = None,
        reference_image_url: str | None = None,
    ) -> dict[str, Any]:
        # The V2 endpoint has no negative-prompt field; negative_prompt is
        # ignored. reference_image_url overrides the instance-level default
        # per call; an empty string explicitly disables it (per-shot
        # hook/problem beats).
        duration = max(
            self.min_clip_seconds, min(self.max_clip_seconds, int(duration_seconds))
        )
        if reference_image_url is None:
            reference = self.reference_image_url
        else:
            reference = reference_image_url.strip() or None

        response = httpx.post(
            f"{BASE_URL}/v2/video_generation",
            headers=self._headers,
            json=build_task_request(self.model, prompt, duration, reference),
            timeout=30,
        )
        if response.status_code >= 400:
            raise WorkflowError(
                f"MiniMax submit failed ({response.status_code}): {response.text[:300]}"
            )
        task_id = response.json().get("task_id")
        if not task_id:
            raise WorkflowError(f"MiniMax submit returned no task id: {response.text[:300]}")

        task = self._await_task(task_id)
        video_url = extract_video_url(task)
        if not video_url:
            raise WorkflowError(f"MiniMax returned no video url for task {task_id}")

        # Output URLs are time-limited — persist the bytes into the durable
        # media dir and reference the local file (same pattern as Veo).
        clip_path = self._download_clip(video_url)

        return {
            "clip_uri": clip_path.as_uri(),
            "duration_seconds": duration,
            "aspect_ratio": "9:16",
            "minimax_task_id": task_id,
            "has_audio": True,
        }

    def _await_task(self, task_id: str) -> dict[str, Any]:
        deadline = time.monotonic() + POLL_TIMEOUT_SECONDS
        task_url = f"{BASE_URL}/v2/query/video_generation/{task_id}"

        while time.monotonic() < deadline:
            response = httpx.get(task_url, headers=self._headers, timeout=30)
            if response.status_code >= 400:
                raise WorkflowError(
                    f"MiniMax task query failed ({response.status_code}): "
                    f"{response.text[:300]}"
                )

            task = (response.json() or {}).get("task") or {}
            status = task.get("status", "")
            if status == "succeeded":
                return task
            if status in {"failed", "cancelled"}:
                reason = (task.get("error") or {}).get("message", "")
                raise WorkflowError(f"MiniMax generation {status}: {task_id} {reason}".strip())
            time.sleep(POLL_INTERVAL_SECONDS)

        raise WorkflowError(
            f"MiniMax generation timed out after {POLL_TIMEOUT_SECONDS}s: {task_id}"
        )

    def _download_clip(self, video_url: str) -> Path:
        videos_dir = Path(get_settings().media_dir) / "videos"
        videos_dir.mkdir(parents=True, exist_ok=True)
        destination = videos_dir / f"minimax-clip-{uuid.uuid4().hex[:8]}.mp4"

        with httpx.stream(
            "GET", video_url, timeout=120, follow_redirects=True
        ) as response:
            if response.status_code >= 400:
                raise WorkflowError(
                    f"MiniMax clip download failed ({response.status_code}): {video_url[:120]}"
                )
            with open(destination, "wb") as file:
                for chunk in response.iter_bytes():
                    file.write(chunk)
        return destination


def build_task_request(
    model: str, prompt: str, duration: int, reference: str | None
) -> dict[str, Any]:
    """Pure request-body construction, kept separate for inspectability.

    Text-to-video requires a concrete ratio; image-to-video (first frame)
    derives the aspect ratio from the image and the API treats any ratio as
    adaptive, so we say so explicitly.
    """
    content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
    if reference:
        # Product photo as the first frame — the model animates the real
        # product (correct shape/logo) instead of hallucinating one. The API
        # accepts public URLs and data:image/<fmt>;base64 URIs as-is.
        content.append(
            {
                "type": "image_url",
                "image_url": {"url": reference},
                "role": "first_frame",
            }
        )
    return {
        "model": model,
        "content": content,
        "resolution": RESOLUTION,
        "duration": duration,
        "ratio": "adaptive" if reference else "9:16",
    }


def extract_video_url(task: dict[str, Any]) -> str | None:
    url = (task.get("content") or {}).get("url")
    if isinstance(url, str) and url.startswith("http"):
        return url
    return None
