"""Kling (Kuaishou) direct video provider — official kling.ai open platform.

Contract (extracted from kling.ai/document-api, 2026-07-04):
  POST https://api-singapore.klingai.com/text-to-video/{model}
    Authorization: Bearer {api key}
    {"prompt", "aspect_ratio": "9:16", "duration": int, "resolution": "720p",
     "external_task_id": "..."}
  GET  https://api-singapore.klingai.com/tasks?external_task_ids={id}
    -> data[0].status in {"submitted","processing","succeeded","failed"} and a
       material url when succeeded.

Requires KLING_API_KEY. Never the default provider — costs real money.
"""

import time
import uuid
from decimal import Decimal
from typing import Any

import httpx

from shotstudio_api.config import get_settings
from shotstudio_api.models import ShotPlan
from shotstudio_api.video_service import build_clip_prompt, pick_clip_duration
from shotstudio_api.workflow_service import WorkflowError

BASE_URL = "https://api-singapore.klingai.com"
POLL_INTERVAL_SECONDS = 5
POLL_TIMEOUT_SECONDS = 900

# purpose -> (model path segment, estimated USD per output second)
# Prices from official-pricing research (unverified precision; ledger uses
# estimated_cost_usd, actual_cost_usd can be backfilled from account usage).
PURPOSE_MODELS = {
    "draft": ("kling-3.0-turbo", Decimal("0.05")),
    "final": ("kling-3.0", Decimal("0.084")),
    "hero": ("kling-3.0-omni", Decimal("0.168")),
}


class KlingVideoProvider:
    """Text-to-video against the official Kling open platform."""

    name = "kling"
    min_clip_seconds = 3
    max_clip_seconds = 10

    def __init__(self, purpose: str = "final") -> None:
        normalized = purpose.strip().lower()
        if normalized not in PURPOSE_MODELS:
            raise WorkflowError(
                f"Unknown video purpose: {purpose}. Use one of {sorted(PURPOSE_MODELS)}."
            )

        settings = get_settings()
        if not settings.kling_api_key:
            raise WorkflowError("Kling video provider requires KLING_API_KEY (env or .env).")

        self.purpose = normalized
        self.model, self.cost_per_second_usd = PURPOSE_MODELS[normalized]
        self._headers = {"Authorization": f"Bearer {settings.kling_api_key}"}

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
            "kling_external_task_id": clip["kling_external_task_id"],
        }

    def generate_clip(
        self,
        prompt: str,
        duration_seconds: float,
        *,
        negative_prompt: str | None = None,
        reference_image_url: str | None = None,
    ) -> dict[str, Any]:
        # reference_image_url is accepted for protocol parity but ignored:
        # this adapter only wires Kling's text-to-video endpoint, not
        # image-to-video.
        duration = max(
            self.min_clip_seconds, min(self.max_clip_seconds, int(duration_seconds))
        )
        external_task_id = str(uuid.uuid4())

        payload: dict[str, Any] = {
            "prompt": prompt,
            "aspect_ratio": "9:16",
            "resolution": "720p",
            "duration": duration,
            "external_task_id": external_task_id,
        }
        if negative_prompt:
            payload["negative_prompt"] = negative_prompt

        response = httpx.post(
            f"{BASE_URL}/text-to-video/{self.model}",
            headers=self._headers,
            json=payload,
            timeout=30,
        )
        if response.status_code >= 400:
            raise WorkflowError(
                f"Kling submit failed ({response.status_code}): {response.text[:300]}"
            )

        task = self._await_task(external_task_id)
        video_url = find_video_url(task)
        if not video_url:
            raise WorkflowError(f"Kling returned no video url for task {external_task_id}")

        return {
            "clip_uri": video_url,
            "duration_seconds": duration,
            "aspect_ratio": "9:16",
            "kling_external_task_id": external_task_id,
        }

    def _await_task(self, external_task_id: str) -> dict[str, Any]:
        deadline = time.monotonic() + POLL_TIMEOUT_SECONDS

        while time.monotonic() < deadline:
            response = httpx.get(
                f"{BASE_URL}/tasks",
                headers=self._headers,
                params={"external_task_ids": external_task_id},
                timeout=30,
            )
            if response.status_code >= 400:
                raise WorkflowError(
                    f"Kling task query failed ({response.status_code}): {response.text[:300]}"
                )

            task = first_task(response.json())
            status = (task or {}).get("status", "")
            if status == "succeeded":
                return task
            if status in {"failed", "cancelled"}:
                raise WorkflowError(f"Kling generation {status}: {external_task_id}")
            time.sleep(POLL_INTERVAL_SECONDS)

        raise WorkflowError(
            f"Kling generation timed out after {POLL_TIMEOUT_SECONDS}s: {external_task_id}"
        )


def first_task(payload: dict[str, Any]) -> dict[str, Any] | None:
    data = payload.get("data")
    if isinstance(data, list):
        return data[0] if data else None
    if isinstance(data, dict):
        return data
    return None


def find_video_url(node: Any) -> str | None:
    """Depth-first search for an mp4/material url — resilient to schema drift."""
    if isinstance(node, str):
        return node if node.startswith("http") and ".mp4" in node else None
    if isinstance(node, dict):
        for key in ("url", "video_url"):
            found = find_video_url(node.get(key))
            if found:
                return found
        for value in node.values():
            found = find_video_url(value)
            if found:
                return found
    if isinstance(node, list):
        for item in node:
            found = find_video_url(item)
            if found:
                return found
    return None
