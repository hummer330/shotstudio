"""Stock-footage video provider — zero-cost real-footage tier.

Sits between the mock provider and the paid generative providers
(Kling/Seedance/Veo): instead of rendering a clip, it searches a stock
footage API (Pexels or Pixabay) for keywords derived from the shot's visual,
downloads the best match, and conforms it with ffmpeg (trim/loop to the
requested duration, scale+pad to the target aspect, fixed fps) so the clip
drops straight into the existing per-shot stitching path.

Design notes (ref: docs/research/moneyprinterturbo-evaluation-2026-08.md):
- Search results are cached for 24h and downloads are deduped by URL hash
  under media_dir/stock_cache, so re-runs cost no network and no disk.
- Footage is free: cost_per_second_usd is 0, but GenerationJob +
  ProviderCostRecord rows are still recorded per clip so the ledger stays
  complete (zero-cost rows are correct rows).
- HTTP lives behind the StockSource protocol so evals inject LocalStockSource
  (fixture mp4 files, no network). The default HTTP source requires
  PEXELS_API_KEY or PIXABAY_API_KEY and fails loudly when neither is set —
  it never silently falls back to mock or empty results.
- Never the default provider; opt in with `--provider stock`.
"""

import hashlib
import json
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol

from shotstudio_api.config import get_settings
from shotstudio_api.models import ShotPlan
from shotstudio_api.video_service import build_clip_prompt, pick_clip_duration
from shotstudio_api.workflow_service import WorkflowError

SEARCH_CACHE_TTL_SECONDS = 24 * 60 * 60
DOWNLOAD_TIMEOUT_SECONDS = 120
SEARCH_TIMEOUT_SECONDS = 30
FFMPEG_TIMEOUT_SECONDS = 300
# Conformed clips must probe within this of the requested duration.
DURATION_TOLERANCE_SECONDS = 0.5
# Fixed output rate/geometry so every stock clip stitches cleanly (xfade
# hard-fails on mismatched inputs) at the shot plan's default 9:16 aspect.
OUTPUT_FPS = 30

PEXELS_SEARCH_URL = "https://api.pexels.com/videos/search"
PIXABAY_SEARCH_URL = "https://pixabay.com/api/videos/"

# aspect ratio -> (width, height) for the conformed output.
ASPECT_DIMENSIONS = {
    "9:16": (720, 1280),
    "16:9": (1280, 720),
    "1:1": (960, 960),
}
DEFAULT_ASPECT_RATIO = "9:16"

MIN_KEYWORDS = 2
MAX_KEYWORDS = 4

# Generic English stopwords plus the boilerplate vocabulary of
# build_shot_prompt (cinematography directions, "Vertical 9:16 ..." framing)
# so search keywords come from the shot's actual subject matter.
KEYWORD_STOPWORDS = {
    "a", "an", "and", "the", "of", "to", "in", "on", "for", "with", "your",
    "from", "that", "this", "it", "its", "is", "are", "as", "at", "by", "or",
    "into", "over", "under", "while", "then", "than", "so", "no", "not",
    "up", "out", "off", "per", "you", "our", "their", "them", "can", "who",
    "vertical", "commercial", "product", "video", "camera", "lens",
    "lighting", "motion", "shot", "high", "production", "value", "clean",
    "composition", "advertising", "grade", "text", "watermark", "steady",
    "medium", "wide", "angle", "slow", "fast", "moderate", "soft", "softbox",
    "tone", "caption", "screen", "paced", "feel", "keep", "show",
}

# Padded in when a visual yields fewer than MIN_KEYWORDS usable tokens.
FALLBACK_KEYWORDS = ["product", "lifestyle"]


def extract_search_keywords(visual: str) -> list[str]:
    """Derive 2-4 deterministic search keywords from a shot's visual text.

    Same input always yields the same keywords (order-preserving dedupe, no
    randomness), so cached searches and downloads stay stable across re-runs.
    """
    words = re.findall(r"[a-z0-9]+", (visual or "").lower())
    keywords: list[str] = []
    for word in words:
        if len(word) > 2 and word not in KEYWORD_STOPWORDS and word not in keywords:
            keywords.append(word)
        if len(keywords) >= MAX_KEYWORDS:
            break
    for fallback in FALLBACK_KEYWORDS:
        if len(keywords) >= MIN_KEYWORDS:
            break
        if fallback not in keywords:
            keywords.append(fallback)
    return keywords


class StockSource(Protocol):
    """Testability seam: where stock clips come from.

    search() returns clip metadata dicts
    {id, url, duration_seconds, width, height, source}; download() writes the
    clip's bytes to the given destination path.
    """

    name: str

    def search(self, keywords: list[str]) -> list[dict[str, Any]]: ...

    def download(self, clip: dict[str, Any], destination: Path) -> None: ...


class PexelsStockSource:
    """Pexels video API (https://www.pexels.com/api/). Stdlib urllib only."""

    name = "pexels"

    def __init__(self, api_key: str | None = None) -> None:
        key = api_key if api_key is not None else (get_settings().pexels_api_key or "")
        if not key.strip():
            raise WorkflowError(
                "Pexels stock source requires PEXELS_API_KEY (env or .env)."
            )
        self._api_key = key.strip()

    def search(self, keywords: list[str]) -> list[dict[str, Any]]:
        query = urllib.parse.urlencode(
            {"query": " ".join(keywords), "per_page": 15, "orientation": "portrait"}
        )
        request = urllib.request.Request(
            f"{PEXELS_SEARCH_URL}?{query}",
            headers={"Authorization": self._api_key},
        )
        payload = _get_json(request, "Pexels")
        clips = []
        for video in payload.get("videos", []):
            file = _pick_pexels_file(video.get("video_files", []))
            if not file or not file.get("link"):
                continue
            clips.append(
                {
                    "id": str(video.get("id")),
                    "url": file["link"],
                    "duration_seconds": float(video.get("duration") or 0),
                    "width": int(file.get("width") or 0),
                    "height": int(file.get("height") or 0),
                    "source": self.name,
                }
            )
        return clips

    def download(self, clip: dict[str, Any], destination: Path) -> None:
        _download_url(clip["url"], destination, "Pexels")


class PixabayStockSource:
    """Pixabay video API (https://pixabay.com/api/docs/). Stdlib urllib only."""

    name = "pixabay"

    def __init__(self, api_key: str | None = None) -> None:
        key = api_key if api_key is not None else (get_settings().pixabay_api_key or "")
        if not key.strip():
            raise WorkflowError(
                "Pixabay stock source requires PIXABAY_API_KEY (env or .env)."
            )
        self._api_key = key.strip()

    def search(self, keywords: list[str]) -> list[dict[str, Any]]:
        query = urllib.parse.urlencode(
            {"key": self._api_key, "q": " ".join(keywords), "per_page": 15}
        )
        request = urllib.request.Request(f"{PIXABAY_SEARCH_URL}?{query}")
        payload = _get_json(request, "Pixabay")
        clips = []
        for hit in payload.get("hits", []):
            file = _pick_pixabay_file(hit.get("videos", {}))
            if not file or not file.get("url"):
                continue
            clips.append(
                {
                    "id": str(hit.get("id")),
                    "url": file["url"],
                    "duration_seconds": float(hit.get("duration") or 0),
                    "width": int(file.get("width") or 0),
                    "height": int(file.get("height") or 0),
                    "source": self.name,
                }
            )
        return clips

    def download(self, clip: dict[str, Any], destination: Path) -> None:
        _download_url(clip["url"], destination, "Pixabay")


class LocalStockSource:
    """Offline source over a fixture directory of mp4 files — used by evals.

    Deterministic: the keyword hash picks the starting fixture, so the same
    keywords always return the same clips in the same order. `url` is a
    file:// URI, so download dedup keys on the fixture path.
    """

    name = "local"

    def __init__(self, fixture_dir: str | Path) -> None:
        self.fixture_dir = Path(fixture_dir)
        self._files = sorted(self.fixture_dir.glob("*.mp4"))
        if not self._files:
            raise WorkflowError(
                f"Local stock source found no .mp4 fixtures in: {self.fixture_dir}"
            )

    def search(self, keywords: list[str]) -> list[dict[str, Any]]:
        digest = int(
            hashlib.md5(" ".join(keywords).encode("utf-8")).hexdigest(), 16
        )
        start = digest % len(self._files)
        ordered = self._files[start:] + self._files[:start]
        return [
            {
                "id": path.stem,
                "url": path.as_uri(),
                "duration_seconds": 0,
                "width": 0,
                "height": 0,
                "source": self.name,
            }
            for path in ordered
        ]

    def download(self, clip: dict[str, Any], destination: Path) -> None:
        source = Path(urllib.parse.unquote(urllib.parse.urlparse(clip["url"]).path))
        if not source.is_file():
            raise WorkflowError(f"Local stock fixture missing: {source}")
        shutil.copy2(source, destination)


def default_stock_source() -> StockSource:
    """Production source: Pexels preferred, Pixabay as alternate. Loud failure."""
    settings = get_settings()
    if settings.pexels_api_key:
        return PexelsStockSource()
    if settings.pixabay_api_key:
        return PixabayStockSource()
    raise WorkflowError(
        "Stock footage provider requires PEXELS_API_KEY or PIXABAY_API_KEY "
        "(env or .env). Without a key there is no stock source — nothing was "
        "generated."
    )


class StockFootageProvider:
    """VideoProvider backed by stock footage search + ffmpeg conformance."""

    name = "stock"
    cost_per_second_usd = Decimal("0")
    min_clip_seconds = 1
    max_clip_seconds = 30

    def __init__(
        self,
        source: StockSource | None = None,
        cache_dir: str | Path | None = None,
        aspect_ratio: str = DEFAULT_ASPECT_RATIO,
    ) -> None:
        self.source = source if source is not None else default_stock_source()
        self.model = f"stock-{self.source.name}"
        self.aspect_ratio = aspect_ratio
        self.cache_dir = (
            Path(cache_dir)
            if cache_dir is not None
            else Path(get_settings().media_dir) / "stock_cache"
        )

    def generate_video(self, shot_plan: ShotPlan) -> dict[str, Any]:
        shots = shot_plan.content.get("shots", [])
        duration = pick_clip_duration(
            shot_plan, minimum=self.min_clip_seconds, maximum=self.max_clip_seconds
        )
        visuals = " ".join(
            (shot.get("visual") or shot.get("prompt") or "") for shot in shots
        ).strip()
        clip = self._render_clip(
            extract_search_keywords(visuals or build_clip_prompt(shot_plan)),
            duration,
            shot_plan.content.get("aspect_ratio", self.aspect_ratio),
        )
        return {
            "video_uri": clip["clip_uri"],
            "duration_seconds": clip["duration_seconds"],
            "aspect_ratio": clip["aspect_ratio"],
            "shot_count": len(shots),
            "keywords": clip["keywords"],
            "stock_clip_id": clip["stock_clip_id"],
        }

    def generate_clip(
        self,
        prompt: str,
        duration_seconds: float,
        *,
        negative_prompt: str | None = None,
        reference_image_url: str | None = None,
    ) -> dict[str, Any]:
        # negative_prompt / reference_image_url are accepted for protocol
        # parity and ignored: stock footage is searched, not rendered.
        duration = max(
            self.min_clip_seconds, min(self.max_clip_seconds, int(duration_seconds))
        )
        return self._render_clip(
            extract_search_keywords(prompt), duration, self.aspect_ratio
        )

    def _render_clip(
        self, keywords: list[str], duration: int, aspect_ratio: str
    ) -> dict[str, Any]:
        clip = self._select_clip(keywords, duration)
        raw_path = self._download_cached(clip)
        conformed_path = conform_clip_cached(
            self.cache_dir,
            clip,
            raw_path,
            duration,
            aspect_ratio=aspect_ratio,
        )
        probe = probe_clip(conformed_path)
        if probe is None:
            raise WorkflowError(f"Stock clip is unreadable after conform: {conformed_path}")
        if abs(probe["duration"] - duration) > DURATION_TOLERANCE_SECONDS:
            raise WorkflowError(
                f"Stock clip duration {probe['duration']:.2f}s does not match "
                f"requested {duration}s: {conformed_path}"
            )
        width, height = ASPECT_DIMENSIONS.get(
            aspect_ratio, ASPECT_DIMENSIONS[DEFAULT_ASPECT_RATIO]
        )
        if (probe["width"], probe["height"]) != (width, height):
            raise WorkflowError(
                f"Stock clip geometry {probe['width']}x{probe['height']} does not "
                f"match target {width}x{height}: {conformed_path}"
            )
        return {
            "clip_uri": conformed_path.as_uri(),
            "duration_seconds": duration,
            "aspect_ratio": aspect_ratio,
            "keywords": keywords,
            "stock_clip_id": clip.get("id"),
            "stock_source": self.source.name,
        }

    def _select_clip(self, keywords: list[str], duration: int) -> dict[str, Any]:
        results = self._search_cached(keywords)
        if not results:
            raise WorkflowError(
                f"Stock source '{self.source.name}' returned no clips for "
                f"keywords: {keywords}"
            )
        # Prefer a clip long enough to avoid looping; otherwise take the
        # first hit and let the conform pass loop it.
        for clip in results:
            if not clip.get("duration_seconds") or clip["duration_seconds"] >= duration:
                return clip
        return results[0]

    def _search_cached(self, keywords: list[str]) -> list[dict[str, Any]]:
        cache_key = hashlib.md5(
            f"{self.source.name}|{' '.join(keywords)}".encode("utf-8")
        ).hexdigest()
        cache_path = self.cache_dir / "search" / f"{cache_key}.json"
        if cache_path.is_file() and (
            time.time() - cache_path.stat().st_mtime < SEARCH_CACHE_TTL_SECONDS
        ):
            return json.loads(cache_path.read_text(encoding="utf-8"))
        results = self.source.search(keywords)
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(results), encoding="utf-8")
        return results

    def _download_cached(self, clip: dict[str, Any]) -> Path:
        digest = hashlib.md5(clip["url"].encode("utf-8")).hexdigest()
        cache_path = self.cache_dir / "clips" / f"{digest}.mp4"
        if cache_path.is_file():
            return cache_path
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        partial = cache_path.with_suffix(".part")
        self.source.download(clip, partial)
        partial.replace(cache_path)
        return cache_path


def conform_clip_cached(
    cache_dir: Path,
    clip: dict[str, Any],
    raw_path: Path,
    duration_seconds: int,
    *,
    aspect_ratio: str = DEFAULT_ASPECT_RATIO,
) -> Path:
    """Conform a raw download to duration/aspect/fps, cached by input hash."""
    width, height = ASPECT_DIMENSIONS.get(
        aspect_ratio, ASPECT_DIMENSIONS[DEFAULT_ASPECT_RATIO]
    )
    cache_key = hashlib.md5(
        f"{clip['url']}|{duration_seconds}|{width}x{height}|{OUTPUT_FPS}".encode("utf-8")
    ).hexdigest()
    cache_path = cache_dir / "conformed" / f"{cache_key}.mp4"
    if cache_path.is_file():
        return cache_path
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    conform_clip(raw_path, cache_path, duration_seconds, width=width, height=height)
    return cache_path


def conform_clip(
    source: Path,
    destination: Path,
    duration_seconds: int,
    *,
    width: int,
    height: int,
) -> None:
    """Trim (or loop, when shorter) a clip to duration and scale/pad to WxH.

    Raises WorkflowError on any failure — a non-conforming clip must never
    reach the stitch pass.
    """
    if shutil.which("ffmpeg") is None:
        raise WorkflowError("Stock footage conformance requires ffmpeg on PATH.")
    probe = probe_clip(source)
    if probe is None:
        raise WorkflowError(f"Stock clip is unreadable by ffprobe: {source}")

    command = ["ffmpeg", "-y"]
    if probe["duration"] < duration_seconds:
        # Loop short clips to reach the requested duration.
        command += ["-stream_loop", "-1"]
    command += [
        "-i",
        str(source),
        "-t",
        str(duration_seconds),
        "-vf",
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,"
        f"fps={OUTPUT_FPS},format=yuv420p",
        "-c:v",
        "libx264",
        "-an",
        str(destination),
    ]
    try:
        completed = subprocess.run(
            command, capture_output=True, timeout=FFMPEG_TIMEOUT_SECONDS
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise WorkflowError(
            f"ffmpeg conform failed to run ({type(error).__name__}): {source}"
        ) from error
    if completed.returncode != 0 or not destination.exists():
        raise WorkflowError(f"ffmpeg conform failed for stock clip: {source}")


def probe_clip(path: Path) -> dict[str, Any] | None:
    """width/height/duration for one clip via ffprobe, or None when unreadable."""
    if shutil.which("ffprobe") is None:
        return None
    try:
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
        payload = json.loads(completed.stdout)
        stream = (payload.get("streams") or [{}])[0]
        return {
            "width": int(stream["width"]),
            "height": int(stream["height"]),
            "duration": float(payload["format"]["duration"]),
        }
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, IndexError):
        return None


def _get_json(request: urllib.request.Request, source_name: str) -> dict[str, Any]:
    try:
        with urllib.request.urlopen(request, timeout=SEARCH_TIMEOUT_SECONDS) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as error:
        raise WorkflowError(
            f"{source_name} stock search failed with HTTP {error.code}."
        ) from error
    except (urllib.error.URLError, OSError, ValueError) as error:
        raise WorkflowError(
            f"{source_name} stock search failed ({type(error).__name__})."
        ) from error


def _download_url(url: str, destination: Path, source_name: str) -> None:
    request = urllib.request.Request(url)
    try:
        with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response:
            with open(destination, "wb") as file:
                shutil.copyfileobj(response, file)
    except urllib.error.HTTPError as error:
        raise WorkflowError(
            f"{source_name} clip download failed with HTTP {error.code}."
        ) from error
    except (urllib.error.URLError, OSError) as error:
        raise WorkflowError(
            f"{source_name} clip download failed ({type(error).__name__})."
        ) from error


def _pick_pexels_file(video_files: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Pick the video file closest to the 720x1280 output height."""
    candidates = [file for file in video_files if file.get("link")]
    if not candidates:
        return None
    return min(candidates, key=lambda file: abs((file.get("height") or 0) - 1280))


def _pick_pixabay_file(videos: dict[str, Any]) -> dict[str, Any] | None:
    """Prefer the medium rendition (enough for 720x1280), then large/small."""
    for size in ("medium", "large", "small", "tiny"):
        file = videos.get(size)
        if file and file.get("url"):
            return file
    return None
