# MoneyPrinterTurbo Evaluation & Open-Source Strategy (August 2026)

Question: can [harry0703/MoneyPrinterTurbo](https://github.com/harry0703/MoneyPrinterTurbo)
(~111k stars, MIT) be used in ShotStudio, and what does its success imply for
open-sourcing ShotStudio itself?

Method: direct read of the repo via GitHub API (tree + key source files on
`main`, 2026-08-20), cross-checked against a capability inventory of this repo.
No code was executed.

## What MoneyPrinterTurbo is

A mature **linear batch renderer**, not a video generation model:

```
topic/keyword → LLM script (single-shot) → 5–8 stock-footage keywords
→ Pexels/Pixabay/Coverr download → edge-tts voiceover
→ subtitles from TTS word boundaries → MoviePy/ffmpeg assembly + BGM → mp4
→ optional cross-post (TikTok/IG/YouTube via upload-post.com)
```

Key implementation facts (file paths are upstream repo paths):

- Pipeline orchestrator `app/services/task.py` (~54 KB), sequential with
  `stop_at` checkpoints (`script|terms|audio|subtitle|materials|video`).
- Script: single-shot LLM call, hardcoded system prompt, no critic loop
  (`app/services/llm.py`). ~20 LLM providers via a registry, all normalized
  to plain text; errors propagate as `"Error: "` sentinel strings.
- Footage: `app/services/material.py` — Pexels/Pixabay/Coverr APIs with key
  rotation, 24 h search cache, md5-named download dedup, MoviePy validation.
  Alternatives: local uploads (Ken Burns for images) or paid AI generation
  (LoomLoom).
- TTS: `app/services/voice.py` (~85 KB) — edge-tts default (free, no key,
  word-boundary events drive subtitle timing), Azure, ElevenLabs, Gemini TTS,
  MiniMax T2A, SiliconFlow, self-hosted Chatterbox, plus silent mode.
- Subtitles: `app/services/subtitle.py` — SRT from TTS word boundaries, or
  opt-in faster-whisper (large-v3, word timestamps) with Levenshtein
  script-text correction. Engines without real timestamps get
  character-proportional fake timing (drift expected).
- Composition: `app/services/video.py` (~57 KB) — MoviePy per-clip cuts and
  transitions, ffmpeg concat demuxer for joining, TextClip subtitle overlay,
  voice+BGM mix, libx264 with hardware-encoder fallback chains.
- State/deploy: no database — in-memory dict or Redis (`ast.literal_eval`
  deserialization), artifacts on local filesystem. FastAPI + Streamlit WebUI
  (8 languages), Dockerfile + all-in-one compose, real CI (ruff, pytest on
  3.11/3.13, Windows smoke job).

## Architectural verdict

MoneyPrinterTurbo is hardened but monolithic: four giant modules
(`voice.py` 85 KB, `video.py` 57 KB, `task.py` 54 KB, `webui/Main.py` 67 KB),
provider dispatch by string-prefix `if/elif` chains, in-process thread pools,
no durable workflow state, **no review gates, no per-shot structure, no cost
ledger**. Its GitHub issues are dominated by output-quality complaints — the
ceiling of "generate-and-hope".

ShotStudio is already ahead on every structural axis: gate state machine with
rollback (`workflow_service.py`), per-shot generation and selective re-roll,
`GenerationJob` + `ProviderCostRecord` cost ledger, LangGraph writer+critic,
Postgres-persisted state, headless eval harness. **Do not import or vendor
MoneyPrinterTurbo code.** It is MIT, but nothing in it is worth coupling to;
their bundled fonts/BGM also have murky redistribution terms — copy ideas,
not assets.

## What to borrow (mapped to ShotStudio gaps)

ShotStudio inventory (2026-08-20): **no audio at all** (no TTS, voiceover,
BGM, or SRT/VTT — `editing_service.py` drops audio with `-an` and defers a
unified audio pass as "Tier-2"), **no stock-footage source**, no one-click
flow (every stage is a separate button in `Pipeline.tsx`), no publishing
beyond the export metadata package, and Postgres-only docker-compose.

| # | Borrow | ShotStudio gap it closes | Shape in this repo |
| --- | --- | --- | --- |
| 1 | **Audio stack**: edge-tts (free, keyless) voiceover, word-boundary → SRT subtitles, opt-in faster-whisper alignment, BGM mix with volume/fade | Silent output; per-shot stitch discards provider-native audio | New `VoiceProvider` + `SubtitleProvider` interfaces behind feature flag, mirroring `VideoProvider`; unified audio pass in `editing_service.py` |
| 2 | **Stock footage** as a visual source (Pexels/Pixabay/Coverr search + cache + download, ref: their `material.py`) | No zero-cost real-footage tier between mock and paid Kling/Seedance/Veo | `StockFootageProvider` implementing `VideoProvider`; enables keyless draft mode and cheaper evals |
| 3 | **One-click run with checkpoints** (their `stop_at` pattern) | No "generate everything" flow; gates are manual buttons | Thin orchestrator over `workflow_service.py` that runs stages and pauses at each review gate; CLI first, then a UI button |
| 4 | **Cross-post publishing** (their `upload_post.py`: TikTok/IG/YouTube) | `export_service.py` stops at a metadata package | `PublishProvider` interface; upload-post.com or per-platform adapters, behind a flag |
| 5 | **Distribution mechanics**: all-in-one Dockerfile/compose, i18n, WebUI simplicity | Postgres-only compose; venv/npm dev setup; English-only | Deployment work, not architecture |

## Open-source strategy

MoneyPrinterTurbo's 111k stars prove the demand and the distribution formula:
**keyless first run** (edge-tts + Pexels + default LLM), one command to a
finished video, docker one-liner, demo GIF. Its quality ceiling is
ShotStudio's opening — position as the controllable alternative:

> The open-source AI video studio with review gates and a cost ledger.
> MoneyPrinterTurbo is one-click disposable content; ShotStudio is one-click
> controllable production — per-shot generation, selective re-roll, rollback,
> persisted state, eval fixtures.

### Pre-launch milestones (priority order)

1. **Audio pass** — TTS + subtitles + BGM behind provider interfaces,
   edge-tts as the free default. Without audio the output is DOA for the
   short-form audience. Spec: see milestone section below.
2. **Zero-key path** — `StockFootageProvider` + mock everything else, so
   `git clone` → finished video in ~5 minutes with no API keys. This is the
   star-driving feature.
3. **One-click run with gate pauses** — CLI subcommand first, then UI.
4. **All-in-one docker-compose** (api + web + postgres; worker when it lands).
5. **Housekeeping** — commit the dirty tree, add the 3 newest evals
   (`script_regeneration`, `video_generation_per_shot`,
   `video_shot_regeneration`) to CI, choose a license (MIT for adoption,
   AGPL for SaaS protection), README with demo GIF.

### Milestone 1 spec sketch: audio pass

- `voice_service.py`: `VoiceProvider` protocol (`name`, `cost_per_second_usd`,
  `synthesize(text) -> audio bytes + word timings`). Providers:
  `edge_tts_voice.py` (default, free), `mock_voice.py` (deterministic, for
  evals). Paid voices (ElevenLabs/Azure) later, each recording
  `GenerationJob` + `ProviderCostRecord` like video providers.
- `subtitle_service.py`: word timings → SRT/VTT artifact persisted in
  Postgres; whisper alignment deferred (edge-tts timings are real).
- `music_service.py`: BGM selection (user-supplied or bundled CC0 tracks —
  do **not** copy MPT's mp3s), volume/ducking mix.
- `editing_service.py`: replace `-an` with a unified audio mix pass
  (voiceover + BGM, per-shot provider audio where present) behind the
  `audio_mix` feature flag, keeping the silent path as default until evals
  pass.
- Evals: `evals/cases/audio_generation.json` — deterministic assertions on
  SRT timing monotonicity, audio duration ≈ video duration, cost-record
  presence; run without UI like the rest of the harness.
- Script impact: current scripts are deliberately "caption-led with no
  voiceover" (`agents/script_agents.py`). Voiceover script lines become a
  new per-scene field; captions stay. Writer prompt update is part of the
  milestone, gated by `eval-script-generation`.

## Related

- `docs/research/ai-video-providers-2026-07.md` — video provider strategy
  (direct vendor adapters; the `StockFootageProvider` and audio providers
  follow the same interface-first rule).
- MiniMax H3 (Hailuo 03), released 2026-07-31 with open weights, is a
  candidate future `VideoProvider` adapter (4–15 s clips, 2K, always-on
  native audio, `MiniMax-H3` on the official platform API). Note: always-on
  audio interacts with milestone 1's mix pass; weights license excludes
  EU/UK/KR/US — hosted API only.
