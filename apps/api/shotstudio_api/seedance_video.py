"""Seedance (ByteDance) direct video provider — BytePlus ModelArk.

Contract (extracted from docs.byteplus.com ModelArk API reference, 2026-07-04):
  POST https://ark.ap-southeast.bytepluses.com/api/v3/contents/generations/tasks
    Authorization: Bearer $ARK_API_KEY
    {"model": "...", "content": [{"type": "text", "text": "..."}],
     "ratio": "9:16", "resolution": "720p", "duration": int}
  GET  .../contents/generations/tasks/{id}
    -> status in {"queued","running","succeeded","failed"};
       content.video_url on success.

Seedance 2.0 generates synchronized native audio. Requires ARK_API_KEY.
Never the default provider — costs real money.
"""

import time
from decimal import Decimal
from typing import Any

import httpx

from shotstudio_api.config import get_settings
from shotstudio_api.models import ShotPlan
from shotstudio_api.video_service import build_clip_prompt, pick_clip_duration
from shotstudio_api.workflow_service import WorkflowError

BASE_URL = "https://ark.ap-southeast.bytepluses.com/api/v3"
POLL_INTERVAL_SECONDS = 5
POLL_TIMEOUT_SECONDS = 900

# purpose -> (Ark model id, estimated USD per output second)
# Model ids from the ModelArk API reference; prices from research (unverified
# precision — backfill actual_cost_usd from the Ark console).
PURPOSE_MODELS = {
    # Cheapest tier: 1.0-pro-fast — 3x faster, ~72% cheaper, tuned for prompt
    # adherence (t2v). Best default for draft demos on free credits.
    "draft": ("seedance-1-0-pro-fast-251015", Decimal("0.010")),
    "quality": ("seedance-1-5-pro-251215", Decimal("0.025")),
    "final": ("dreamina-seedance-2-0-260128", Decimal("0.25")),
    "hero": ("dreamina-seedance-2-0-260128", Decimal("0.25")),
}


class SeedanceVideoProvider:
    """Text-to-video against BytePlus ModelArk (Seedance family)."""

    name = "seedance"
    min_clip_seconds = 4
    max_clip_seconds = 10

    def __init__(
        self, purpose: str = "final", reference_image_url: str | None = None
    ) -> None:
        normalized = purpose.strip().lower()
        if normalized not in PURPOSE_MODELS:
            raise WorkflowError(
                f"Unknown video purpose: {purpose}. Use one of {sorted(PURPOSE_MODELS)}."
            )

        settings = get_settings()
        if not settings.ark_api_key:
            raise WorkflowError("Seedance video provider requires ARK_API_KEY (env or .env).")

        self.purpose = normalized
        self.model, self.cost_per_second_usd = PURPOSE_MODELS[normalized]
        self.reference_image_url = (reference_image_url or "").strip() or None
        self._headers = {"Authorization": f"Bearer {settings.ark_api_key}"}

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
            "ark_task_id": clip["ark_task_id"],
            "has_audio": self.model.startswith("dreamina-seedance-2"),
            "resolution": "1080p",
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
        # ModelArk has no negative-prompt field; negative_prompt is ignored.
        # reference_image_url overrides the instance-level default per call;
        # an empty string explicitly disables it (per-shot hook/problem beats).
        duration = max(
            self.min_clip_seconds, min(self.max_clip_seconds, int(duration_seconds))
        )
        if reference_image_url is None:
            reference = self.reference_image_url
        else:
            reference = reference_image_url.strip() or None

        content: list[dict[str, Any]] = [
            {"type": "text", "text": prompt}
        ]
        if reference:
            # Product photo as the opening frame — model animates the real
            # product (correct shape/logo) instead of hallucinating one.
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": reference},
                    "role": "first_frame",
                }
            )

        response = httpx.post(
            f"{BASE_URL}/contents/generations/tasks",
            headers=self._headers,
            json={
                "model": self.model,
                "content": content,
                "ratio": "9:16",
                "resolution": "1080p",
                "duration": duration,
            },
            timeout=30,
        )
        if response.status_code >= 400:
            raise WorkflowError(
                f"Seedance submit failed ({response.status_code}): {response.text[:300]}"
            )
        task_id = response.json().get("id")
        if not task_id:
            raise WorkflowError(f"Seedance submit returned no task id: {response.text[:300]}")

        result = self._await_task(task_id)
        video_url = extract_video_url(result)
        if not video_url:
            raise WorkflowError(f"Seedance returned no video url for task {task_id}")

        return {
            "clip_uri": video_url,
            "duration_seconds": duration,
            "aspect_ratio": "9:16",
            "ark_task_id": task_id,
        }

    def _await_task(self, task_id: str) -> dict[str, Any]:
        deadline = time.monotonic() + POLL_TIMEOUT_SECONDS
        task_url = f"{BASE_URL}/contents/generations/tasks/{task_id}"

        while time.monotonic() < deadline:
            response = httpx.get(task_url, headers=self._headers, timeout=30)
            if response.status_code >= 400:
                raise WorkflowError(
                    f"Seedance task query failed ({response.status_code}): "
                    f"{response.text[:300]}"
                )

            payload = response.json()
            status = payload.get("status", "")
            if status == "succeeded":
                return payload
            if status in {"failed", "cancelled"}:
                reason = (payload.get("error") or {}).get("message", "")
                raise WorkflowError(f"Seedance generation {status}: {task_id} {reason}".strip())
            time.sleep(POLL_INTERVAL_SECONDS)

        raise WorkflowError(f"Seedance generation timed out after {POLL_TIMEOUT_SECONDS}s: {task_id}")


def extract_video_url(payload: dict[str, Any]) -> str | None:
    content = payload.get("content")
    if isinstance(content, dict):
        url = content.get("video_url")
        if isinstance(url, str) and url.startswith("http"):
            return url
        if isinstance(url, dict):
            inner = url.get("url")
            if isinstance(inner, str) and inner.startswith("http"):
                return inner
    return None
