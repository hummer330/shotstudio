# Agent Notes

ShotStudio is a browser-based AI video production studio.

Use this architecture unless the product direction changes:

- Frontend: Vite + React in `apps/web`
- Backend: FastAPI in `apps/api`
- Database: Postgres through Docker Compose for local development
- All-in-one deployment: `docker compose up --build` runs Postgres + api +
  web (nginx serving the built SPA on :3000, proxying `/api` and `/media` to
  the api on :8000; the web app calls the API through the same-origin
  relative base `/api` — `apps/web/src/api.ts` — which the Vite dev server
  proxies too, so no host is baked into the bundle). Migrations run on api
  container start. Mock providers are the default, so a keyless first run
  works; provider keys reach the api container via the root `.env`.
- Future worker: `apps/worker`

Keep provider integrations behind interfaces. Do not couple workflows directly to a single video model or publishing platform.

## Quality Rules

Build new agentic features behind feature flags. Each feature should include:

- machine-readable intermediate state
- deterministic assertions for hard workflow guarantees
- eval fixtures that can run without the UI
- JSON reports that another AI can read
- a future LLM judge rubric for fuzzy quality checks

Prefer CLI-driven workflows for agent automation:

```bash
cd apps/api
source .venv/bin/activate
python -m shotstudio_api.cli eval-project-draft ../../evals/cases/product_launch.json
```

Review-gate transition guarantees are checked with:

```bash
cd apps/api
source .venv/bin/activate
python -m shotstudio_api.cli eval-review-gates ../../evals/cases/review_gate_transition.json
```

Gate rejection rolls a project back for regeneration. The script gate can be
rejected from BOTH `script_ready` and `script_approved` (rolling back to
`concept_approved`) so an approved script can be regenerated, e.g. to pick up
writer-prompt improvements. This is checked with:

```bash
cd apps/api
source .venv/bin/activate
python -m shotstudio_api.cli eval-gate-rejection ../../evals/cases/gate_rejection.json
python -m shotstudio_api.cli eval-script-regeneration ../../evals/cases/script_regeneration.json
```

Script generation guarantees are checked with:

```bash
cd apps/api
source .venv/bin/activate
python -m shotstudio_api.cli eval-script-generation ../../evals/cases/script_generation.json
```

Shot plan and video generation guarantees are checked with:

```bash
cd apps/api
source .venv/bin/activate
python -m shotstudio_api.cli eval-shot-plan ../../evals/cases/shot_plan_generation.json
python -m shotstudio_api.cli eval-video-generation ../../evals/cases/video_generation.json
```

Per-shot video generation (one clip per shot, stitched with ffmpeg) is behind
the `per_shot_video_generation` feature flag (default off). Its guarantees are
checked with:

```bash
cd apps/api
source .venv/bin/activate
python -m shotstudio_api.cli eval-video-generation-per-shot ../../evals/cases/video_generation_per_shot.json
```

A subset of shots can be re-rolled without paying for the rest:
`--shots "0,4"` regenerates only those 0-based shot indices (implies
`--per-shot`); every other shot reuses its latest succeeded clip — no new job
rows, no provider cost. Requires a prior full per-shot batch on the same shot
plan. Checked with:

```bash
cd apps/api
source .venv/bin/activate
python -m shotstudio_api.cli eval-video-shot-regeneration ../../evals/cases/video_shot_regeneration.json
```

Export guarantees are checked with:

```bash
cd apps/api
source .venv/bin/activate
python -m shotstudio_api.cli eval-export ../../evals/cases/project_export.json
```

Voiceover generation (`voice_service.py`) synthesizes one TTS track per scene
of the approved script — one `GenerationJob` + `ProviderCostRecord` per scene,
audio persisted under `media_dir/audio` — and stores a machine-readable
voiceover artifact (per-scene audio_uri, duration, word timings) plus an SRT
subtitle document (`subtitle_service.py`) as a `Voiceover` row. Scripts carry
an optional per-scene `voiceover` line (spoken narration, distinct from the
on-screen caption); the writer prompt in `agents/script_agents.py` requires
it. Voiceover adds no workflow statuses and is re-runnable (new artifact
version per run). The deterministic `MockVoiceProvider` (stdlib sine-tone
WAV) is the default; `EdgeTtsVoiceProvider` (free TTS via the edge-tts
package, real WordBoundary timings, needs network) is never the default and
fails loudly when the package or network is unavailable. Flags:
`audio_generation` and `audio_mix` (`FEATURE_AUDIO_GENERATION` /
`FEATURE_AUDIO_MIX`, both default off) gate UI/default behavior only — the
CLI `--provider edge` works regardless, like `--provider kling` for video.
The audio mix pass (`editing_service.mix_audio_for_project`, behind
`audio_mix` / `--mix`) lays the voiceover over the stitched video with
ffmpeg, with an optional user-supplied BGM file ducked via amix; no music is
bundled. Run it with:

```bash
cd apps/api
source .venv/bin/activate
python -m shotstudio_api.cli generate-audio <project-id> --provider mock
python -m shotstudio_api.cli generate-audio <project-id> --provider edge --mix
```

Audio generation and mix guarantees are checked with:

```bash
cd apps/api
source .venv/bin/activate
python -m shotstudio_api.cli eval-audio-generation ../../evals/cases/audio_generation.json
```

One-click pipeline runs (`pipeline_service.run_pipeline`, also
`POST /projects/{id}/run-pipeline` and the "Run pipeline" button +
auto-approve checkbox in `apps/web/src/Pipeline.tsx`) advance a project from
its current status through every remaining stage — concept, script, shot
plan, video, optional voiceover/mix, export — pausing at each human review
gate unless `--auto-approve` is on. Gate transitions go through
`workflow_service.approve_review_gate`; statuses are never mutated directly
and rejection/rollback stays a human action. Each call returns a
machine-readable report `{project_id, final_status, steps: [{stage, action,
result}], stopped_at_gate}` and is safely re-callable: it resumes from the
current status, reuses an existing current shot plan, and a finished project
(export exists) is a no-op. Run it with:

```bash
cd apps/api
source .venv/bin/activate
python -m shotstudio_api.cli run-pipeline <project-id>
python -m shotstudio_api.cli run-pipeline <project-id> --auto-approve --audio --mix
```

Pipeline run guarantees are checked with:

```bash
cd apps/api
source .venv/bin/activate
python -m shotstudio_api.cli eval-pipeline-run ../../evals/cases/pipeline_run.json
```

Content generation providers implement the interfaces in
`apps/api/shotstudio_api/generation_service.py`. The deterministic
`TemplateScriptProvider` is the default for local development and evals; real
LLM providers must return the same machine-readable script structure and be
recorded through `GenerationJob` rows.

Agentic generation uses **LangGraph** (decided 2026-07-03). The
writer + critic script pipeline lives in
`apps/api/shotstudio_api/agents/script_agents.py` (Claude via
langchain-anthropic, max 2 critic revision loops, `agent_script_generation`
flag, default off). Run it with:

```bash
cd apps/api
source .venv/bin/activate
ANTHROPIC_API_KEY=... python -m shotstudio_api.cli generate-script <project-id> --provider agent
```

New agentic stages must be LangGraph graphs implementing the existing
provider protocols — never one-shot LLM calls, and never a hard dependency
that breaks the deterministic template/eval path.

Video providers implement the `VideoProvider` interface in
`apps/api/shotstudio_api/video_service.py`. The deterministic
`MockVideoProvider` is the default; every video generation must record a
`GenerationJob` and a `ProviderCostRecord` with estimated cost so the cost
ledger stays accurate.

Real video generation uses **direct vendor adapters** (decision 2026-07-04:
no hosted-aggregator dependency — see
`docs/research/ai-video-providers-2026-07.md`):

- `kling_video.py` — official kling.ai open platform (`KLING_API_KEY`);
  purpose tiers: draft = Kling 3.0 Turbo, final = Kling 3.0, hero = 3.0 Omni.
- `seedance_video.py` — BytePlus ModelArk (`ARK_API_KEY`); draft =
  Seedance 1.5 Pro, final/hero = Seedance 2.0 (native synced audio).
- `fal_video.py` — fal.ai aggregator, kept as fallback only (`FAL_KEY`).
- `veo_video.py` — Google Veo via the Gemini API predictLongRunning endpoint
  (`GOOGLE_AI_API_KEY`); draft/quality = Veo 3.1 Fast, final/hero = Veo 3.1
  (both native audio, 4/6/8s clips, 9:16, negative prompts, image-to-video
  first frame). Generated bytes are downloaded with the API key and persisted
  under `media_dir` immediately — Veo download URIs expire.
- `minimax_video.py` — MiniMax H3 (Hailuo 03) via the official MiniMax open
  platform video generation V2 API (`MINIMAX_API_KEY`); single model
  `MiniMax-H3` for all purpose tiers (4-15s clips, 768P, 9:16, native audio
  always on, image-to-video first frame). Submit → poll → download; output
  URLs are time-limited, so bytes are persisted under `media_dir`
  immediately. `cost_per_second_usd` is a placeholder — the official
  pay-as-you-go page did not list H3 yet (checked 2026-08-21).

All cost real money per generation and must never become the default
provider; the mock provider stays the default:

```bash
cd apps/api
source .venv/bin/activate
python -m shotstudio_api.cli generate-video <project-id> --provider kling --purpose draft
python -m shotstudio_api.cli generate-video <project-id> --provider seedance --purpose final
python -m shotstudio_api.cli generate-video <project-id> --provider minimax --purpose draft
```

`stock_video.py` — `StockFootageProvider`, a zero-cost real-footage tier
between mock and the paid generative providers (see
`docs/research/moneyprinterturbo-evaluation-2026-08.md`, "Stock footage as a
visual source"). Per shot it derives 2–4 deterministic search keywords from
the shot's `visual` (stdlib stopword filtering), searches **Pexels**
(`PEXELS_API_KEY`) or **Pixabay** (`PIXABAY_API_KEY`) with stdlib `urllib`
only, downloads the best match, and conforms it with ffmpeg (trim, or
`-stream_loop` when too short; scale/pad to the plan aspect, default 9:16
720x1280; 30 fps; `-an`), validated with ffprobe. Search results are cached
24h and downloads/conforms deduped by URL hash under
`media_dir/stock_cache/`, so re-runs cost no network. Footage is free
(`cost_per_second_usd = 0`) but every clip still records a `GenerationJob` +
zero-cost `ProviderCostRecord` — the ledger stays complete. HTTP lives
behind the `StockSource` protocol so evals inject `LocalStockSource`
(fixture mp4s, no network); the default HTTP source fails loudly when
neither API key is set — never a silent fallback. Opt-in only, never the
default:

```bash
cd apps/api
source .venv/bin/activate
python -m shotstudio_api.cli generate-video <project-id> --provider stock --per-shot
```

Stock footage guarantees are checked with:

```bash
cd apps/api
source .venv/bin/activate
python -m shotstudio_api.cli eval-stock-footage ../../evals/cases/stock_footage.json
```

Shot prompts are structured: each shot in a shot plan carries `visual`,
`camera_move`, `lens`, `lighting` (derived from the brief tone),
`motion_speed`, and `product` (the brief's offer, stamped on every shot)
alongside the legacy `prompt`. Providers render clips from
`build_shot_prompt(shot)` in `video_service.py`; Kling also receives the
shared `NEGATIVE_PROMPT` constant. Beats are split by
`is_product_beat(shot)`: hook/problem beats never name the product, all
other beats (solution/payoff/cta/end_card, or a missing beat) get a
`Product: {offer}.` line in the prompt and the provider's reference image
as the first frame (per-beat reference routing; Seedance supports it,
Kling/fal ignore it for now). Script writers (see
`agents/script_agents.py`) must name the actual product and make
solution/payoff/cta scenes visually demonstrate how it works.

Per-shot generation renders one clip per shot (one `GenerationJob` +
`ProviderCostRecord` per clip) and stitches clips with ffmpeg via
`editing_service.stitch_clips`: 0.5s `xfade` crossfade dissolves at clip
boundaries (falling back to the hard-cut concat demuxer when xfade can't
run), audio dropped (clips are silent or have incompatible per-shot audio
beds). Stitched videos are copied out of the
temp work dir into the durable `media_dir` setting (`apps/api/media` by
default, `MEDIA_DIR` env-overridable, gitignored) and referenced as
`/media/videos/<file>` URL paths; the API serves that directory at
`/media` and the web client plays those URIs in a `<video>` element.
Enable it per run with `--per-shot` or with
`FEATURE_PER_SHOT_VIDEO_GENERATION=1`:

```bash
cd apps/api
source .venv/bin/activate
python -m shotstudio_api.cli generate-video <project-id> --provider mock --per-shot
```

Do not hide important state in the frontend. Persist artifacts and workflow state in Postgres so other agents can inspect and continue work.

Reusable agent-development primitives belong in `packages/agent-framework`. ShotStudio-specific adapters belong in `apps/api/shotstudio_api`.
