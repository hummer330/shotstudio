"""fal.ai video provider — one integration, many models.

fal fronts Kling, Wan, Veo, Seedance and more behind a single queue API, so
ShotStudio routes by *purpose* (draft / final / hero) to a model id instead of
integrating each vendor. Costs are estimated per second and recorded in the
cost ledger like every other provider.

Requires FAL_KEY. Never selected by default — the mock provider stays the
default so nothing spends money unless explicitly requested.
"""

import time
from decimal import Decimal
from typing import Any

import httpx

from shotstudio_api.config import get_settings
from shotstudio_api.models import ShotPlan
from shotstudio_api.video_service import build_clip_prompt
from shotstudio_api.workflow_service import WorkflowError

QUEUE_BASE = "https://queue.fal.run"
POLL_INTERVAL_SECONDS = 5
POLL_TIMEOUT_SECONDS = 600

# purpose -> (fal model id, estimated USD per output second)
PURPOSE_MODELS = {
    "draft": ("fal-ai/wan/v2.5/text-to-video", Decimal("0.05")),
    "final": ("fal-ai/kling-video/v2.5-turbo/pro/text-to-video", Decimal("0.07")),
    "hero": ("fal-ai/veo3", Decimal("0.40")),
}


class FalVideoProvider:
    """Text-to-video through fal.ai's queue API, routed by purpose."""

    name = "fal"
    min_clip_seconds = 5
    max_clip_seconds = 10

    def __init__(self, purpose: str = "final") -> None:
        normalized = purpose.strip().lower()
        if normalized not in PURPOSE_MODELS:
            raise WorkflowError(
                f"Unknown video purpose: {purpose}. Use one of {sorted(PURPOSE_MODELS)}."
            )

        settings = get_settings()
        if not settings.fal_api_key:
            raise WorkflowError("fal video provider requires FAL_KEY (env or .env).")

        self.purpose = normalized
        self.model, self.cost_per_second_usd = PURPOSE_MODELS[normalized]
        self._headers = {"Authorization": f"Key {settings.fal_api_key}"}

    def generate_video(self, shot_plan: ShotPlan) -> dict[str, Any]:
        duration = pick_clip_duration(shot_plan)
        clip = self.generate_clip(build_clip_prompt(shot_plan), duration)

        return {
            "video_uri": clip["clip_uri"],
            "duration_seconds": clip["duration_seconds"],
            "aspect_ratio": "9:16",
            "shot_count": len(shot_plan.content.get("shots", [])),
            "purpose": self.purpose,
            "fal_request_id": clip["fal_request_id"],
        }

    def generate_clip(
        self,
        prompt: str,
        duration_seconds: float,
        *,
        negative_prompt: str | None = None,
        reference_image_url: str | None = None,
    ) -> dict[str, Any]:
        # fal's queue API has no negative-prompt field and this adapter wires
        # text-to-video models only; both extras are ignored.
        duration = snap_clip_duration(duration_seconds)

        request_id = self._submit(prompt, duration)
        result = self._await_result(request_id)

        video_url = (result.get("video") or {}).get("url")
        if not video_url:
            raise WorkflowError(f"fal returned no video url for request {request_id}")

        return {
            "clip_uri": video_url,
            "duration_seconds": duration,
            "aspect_ratio": "9:16",
            "fal_request_id": request_id,
        }

    def _submit(self, prompt: str, duration: int) -> str:
        response = httpx.post(
            f"{QUEUE_BASE}/{self.model}",
            headers=self._headers,
            json={
                "prompt": prompt,
                "duration": str(duration),
                "aspect_ratio": "9:16",
            },
            timeout=30,
        )
        if response.status_code >= 400:
            raise WorkflowError(f"fal submit failed ({response.status_code}): {response.text[:300]}")
        request_id = response.json().get("request_id")
        if not request_id:
            raise WorkflowError(f"fal submit returned no request_id: {response.text[:300]}")
        return request_id

    def _await_result(self, request_id: str) -> dict[str, Any]:
        deadline = time.monotonic() + POLL_TIMEOUT_SECONDS
        status_url = f"{QUEUE_BASE}/{self.model}/requests/{request_id}/status"
        result_url = f"{QUEUE_BASE}/{self.model}/requests/{request_id}"

        while time.monotonic() < deadline:
            status_response = httpx.get(status_url, headers=self._headers, timeout=30)
            if status_response.status_code >= 400:
                raise WorkflowError(
                    f"fal status failed ({status_response.status_code}): "
                    f"{status_response.text[:300]}"
                )
            status = status_response.json().get("status")
            if status == "COMPLETED":
                result_response = httpx.get(result_url, headers=self._headers, timeout=60)
                if result_response.status_code >= 400:
                    raise WorkflowError(
                        f"fal result failed ({result_response.status_code}): "
                        f"{result_response.text[:300]}"
                    )
                return result_response.json()
            if status in {"FAILED", "CANCELLED"}:
                raise WorkflowError(f"fal generation {status.lower()}: {request_id}")
            time.sleep(POLL_INTERVAL_SECONDS)

        raise WorkflowError(f"fal generation timed out after {POLL_TIMEOUT_SECONDS}s: {request_id}")


def pick_clip_duration(shot_plan: ShotPlan) -> int:
    """fal models accept exactly 5s or 10s clips; snap to the closest fit."""
    total = shot_plan.content.get("total_duration_seconds", 10)
    return snap_clip_duration(total)


def snap_clip_duration(duration_seconds: float) -> int:
    """Snap a requested clip length to fal's 5s/10s grid."""
    return 5 if duration_seconds <= 7 else 10
