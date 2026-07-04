# Agent Notes

ShotStudio is a browser-based AI video production studio.

Use this architecture unless the product direction changes:

- Frontend: Vite + React in `apps/web`
- Backend: FastAPI in `apps/api`
- Database: Postgres through Docker Compose for local development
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

Export guarantees are checked with:

```bash
cd apps/api
source .venv/bin/activate
python -m shotstudio_api.cli eval-export ../../evals/cases/project_export.json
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

Real video generation goes through **fal.ai**
(`apps/api/shotstudio_api/fal_video.py`), routed by purpose: draft = Wan 2.5,
final = Kling 2.5 Turbo Pro, hero = Veo 3. It requires `FAL_KEY`, costs real
money per generation, and must never become the default provider:

```bash
cd apps/api
source .venv/bin/activate
FAL_KEY=... python -m shotstudio_api.cli generate-video <project-id> --provider fal --purpose draft
```

Do not hide important state in the frontend. Persist artifacts and workflow state in Postgres so other agents can inspect and continue work.

Reusable agent-development primitives belong in `packages/agent-framework`. ShotStudio-specific adapters belong in `apps/api/shotstudio_api`.
