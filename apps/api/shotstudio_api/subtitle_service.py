"""SRT subtitles built from voiceover word timings.

`build_srt` turns the per-scene word timings of a voiceover artifact into a
single SRT document on the video's global timeline: scenes play back-to-back,
so each scene's scene-local timings are offset by the cumulative duration of
the scenes before it. Words are packed greedily into cues of at most
MAX_CUE_LINE_LENGTH characters; cue indices are sequential and timestamps
monotonically non-decreasing. `parse_srt` is the matching reader used by the
eval harness to assert those invariants. Both are deterministic.
"""

import re

# Maximum characters on a single subtitle cue line (standard broadcast cue
# length; keeps cues readable on vertical video).
MAX_CUE_LINE_LENGTH = 42

_TIMESTAMP_PATTERN = re.compile(
    r"(\d{2}):(\d{2}):(\d{2}),(\d{3})\s*-->\s*(\d{2}):(\d{2}):(\d{2}),(\d{3})"
)


def build_srt(scenes: list[dict]) -> str:
    """Render voiceover scenes as SRT; scenes carry duration_seconds and
    scene-local word_timings [{word, start_seconds, end_seconds}]."""
    cues: list[tuple[float, float, str]] = []
    offset = 0.0
    for scene in scenes:
        words: list[str] = []
        cue_start = 0.0
        cue_end = 0.0
        for timing in scene.get("word_timings") or []:
            candidate = " ".join([*words, timing["word"]])
            if words and len(candidate) > MAX_CUE_LINE_LENGTH:
                cues.append((cue_start, cue_end, " ".join(words)))
                words = []
            if not words:
                cue_start = offset + float(timing["start_seconds"])
            cue_end = offset + float(timing["end_seconds"])
            words.append(timing["word"])
        if words:
            cues.append((cue_start, cue_end, " ".join(words)))
        offset += float(scene.get("duration_seconds") or 0)

    blocks = [
        f"{index}\n{_format_timestamp(start)} --> {_format_timestamp(end)}\n{text}"
        for index, (start, end, text) in enumerate(cues, start=1)
    ]
    return "\n\n".join(blocks) + "\n" if blocks else ""


def parse_srt(text: str) -> list[dict]:
    """Parse SRT into [{index, start_seconds, end_seconds, text}]; raises
    ValueError on malformed cues so evals fail loudly on bad output."""
    cues = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = [line for line in block.strip().splitlines() if line.strip()]
        if len(lines) < 3:
            raise ValueError(f"Malformed SRT cue: {block!r}")
        match = _TIMESTAMP_PATTERN.fullmatch(lines[1].strip())
        if match is None:
            raise ValueError(f"Malformed SRT timestamp line: {lines[1]!r}")
        cues.append(
            {
                "index": int(lines[0]),
                "start_seconds": _timestamp_seconds(*match.group(1, 2, 3, 4)),
                "end_seconds": _timestamp_seconds(*match.group(5, 6, 7, 8)),
                "text": "\n".join(lines[2:]),
            }
        )
    return cues


def _format_timestamp(seconds: float) -> str:
    millis = round(seconds * 1000)
    hours, millis = divmod(millis, 3_600_000)
    minutes, millis = divmod(millis, 60_000)
    secs, millis = divmod(millis, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def _timestamp_seconds(hours: str, minutes: str, seconds: str, millis: str) -> float:
    return (
        int(hours) * 3600 + int(minutes) * 60 + int(seconds) + int(millis) / 1000
    )
