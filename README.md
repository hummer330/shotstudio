# ShotStudio

ShotStudio is a browser-based, local-first AI video production studio. Give
it a brief — purpose, audience, offer, platform, tone — and it walks a
project through concept, script, shot plan, per-shot generated video,
voiceover and subtitles, and export. Human review gates sit between stages,
every provider call lands in a cost ledger, and a deterministic eval harness
lets agents drive and verify the whole pipeline from the CLI.

```txt
brief -> concept -> script -> shot plan -> per-shot video -> voiceover -> export
```

The initial stack is:

- `apps/web`: Vite + React frontend
- `apps/api`: FastAPI backend
- `Postgres`: local database through Docker Compose

## Run with Docker

The whole stack — Postgres, API, and web UI — runs with one command, no
local Python/Node tooling required:

```bash
docker compose up --build
```

Then open http://localhost:3000. The API is on http://localhost:8000
(health: http://localhost:8000/health, docs: http://localhost:8000/docs).

No API keys are needed: all providers default to deterministic mocks. To use
real (paid) providers, `cp .env.example .env`, fill in the keys you want, and
restart — compose passes `.env` to the api container.

Data persists in named volumes (`postgres_data`, `media_data`); generated
media is served through the web UI at `/media`. To run only Postgres for
local development, use `docker compose up -d postgres` as before.

## Features

- Brief-to-export workflow with human review gates between stages; gate
  rejection rolls a project back for regeneration.
- Structured shot plans (visual, camera move, lens, lighting, motion) and
  per-shot video generation stitched with ffmpeg.
- Voiceover (TTS) and SRT subtitles per scene, plus an ffmpeg audio mix pass.
- Stock footage tier (Pexels/Pixabay) as a zero-cost real-footage option.
- Provider cost ledger: every generation records an estimated cost.
- One-click pipeline runs that advance a project through every stage.
- Agent-first CLI: every workflow step is scriptable, and 13 deterministic
  evals verify workflow guarantees without the UI.

## Providers

All providers default to deterministic mocks, so a keyless first run works.
Free tiers are opt-in: edge-tts for voiceover and Pexels/Pixabay for stock
footage. Paid video providers (Kling, Seedance, Veo, fal.ai) are opt-in via
API keys and never the default. See `AGENTS.md` for the provider interfaces.

## Getting Started (local development)

Copy the environment files:

```bash
cp .env.example .env
cp apps/web/.env.example apps/web/.env
cp apps/api/.env.example apps/api/.env
```

Start Postgres:

```bash
docker compose up -d postgres
```

Install frontend dependencies:

```bash
npm install
```

Install backend dependencies:

```bash
cd apps/api
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Apply database migrations:

```bash
cd apps/api
source .venv/bin/activate
alembic upgrade head
```

Run the API:

```bash
cd apps/api
source .venv/bin/activate
uvicorn shotstudio_api.main:app --reload --port 8000
```

Run the web app:

```bash
npm run dev:web
```

Open:

- Web: http://localhost:5173
- API health: http://localhost:8000/health
- API docs: http://localhost:8000/docs

## MVP Scope

The original MVP framing (historical — the current feature set, see Features
above, has moved well past captions-only):

1. Capture purpose, audience, offer, platform, and tone.
2. Generate one concept, story, script, and shot plan.
3. Generate or prepare one video through a provider abstraction.
4. Review before export or publishing.
5. Export platform-ready video metadata, captions, and hashtags.

Automated publishing should come after the review flow and cost ledger are stable.

## Agent-Friendly Development

ShotStudio keeps the backend runnable without the UI. Other agents should use the CLI and JSON fixtures to create, inspect, and evaluate workflow state.

Run a deterministic eval:

```bash
cd apps/api
source .venv/bin/activate
python -m shotstudio_api.cli eval-project-draft ../../evals/cases/product_launch.json
```

Create a project from a fixture:

```bash
cd apps/api
source .venv/bin/activate
python -m shotstudio_api.cli create-project-from-fixture ../../evals/cases/product_launch.json
```

Inspect a project:

```bash
cd apps/api
source .venv/bin/activate
python -m shotstudio_api.cli inspect-project <project-id>
```

Approve a review gate:

```bash
cd apps/api
source .venv/bin/activate
python -m shotstudio_api.cli approve-gate <project-id> concept --actor codex
```

Run the review-gate transition eval:

```bash
cd apps/api
source .venv/bin/activate
python -m shotstudio_api.cli eval-review-gates ../../evals/cases/review_gate_transition.json
```

Generate a script for a concept-approved project:

```bash
cd apps/api
source .venv/bin/activate
python -m shotstudio_api.cli generate-script <project-id> --actor codex
```

Generate a script with the multi-agent LangGraph pipeline (writer + critic,
requires `ANTHROPIC_API_KEY`):

```bash
cd apps/api
source .venv/bin/activate
python -m shotstudio_api.cli generate-script <project-id> --provider agent
```

Run the script generation eval:

```bash
cd apps/api
source .venv/bin/activate
python -m shotstudio_api.cli eval-script-generation ../../evals/cases/script_generation.json
```

Generate a shot plan, then a video, for a script-approved project:

```bash
cd apps/api
source .venv/bin/activate
python -m shotstudio_api.cli generate-shot-plan <project-id> --actor codex
python -m shotstudio_api.cli generate-video <project-id> --actor codex
```

Run the shot plan and video generation evals:

```bash
cd apps/api
source .venv/bin/activate
python -m shotstudio_api.cli eval-shot-plan ../../evals/cases/shot_plan_generation.json
python -m shotstudio_api.cli eval-video-generation ../../evals/cases/video_generation.json
```

Export a publish-approved project and run the export eval:

```bash
cd apps/api
source .venv/bin/activate
python -m shotstudio_api.cli export-project <project-id> --actor codex
python -m shotstudio_api.cli eval-export ../../evals/cases/project_export.json
```

Feature flags are exposed through:

```bash
cd apps/api
source .venv/bin/activate
python -m shotstudio_api.cli flags
```

Reusable framework primitives live in `packages/agent-framework`. ShotStudio-specific workflow logic lives in `apps/api/shotstudio_api`.

## License

MIT — see [LICENSE](LICENSE).
