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

Content generation providers implement the interfaces in
`apps/api/shotstudio_api/generation_service.py`. The deterministic
`TemplateScriptProvider` is the default for local development and evals; real
LLM providers must return the same machine-readable script structure and be
recorded through `GenerationJob` rows.

Video providers implement the `VideoProvider` interface in
`apps/api/shotstudio_api/video_service.py`. The deterministic
`MockVideoProvider` is the default; every video generation must record a
`GenerationJob` and a `ProviderCostRecord` with estimated cost so the cost
ledger stays accurate when real providers (Runway first) are added.

Do not hide important state in the frontend. Persist artifacts and workflow state in Postgres so other agents can inspect and continue work.

Reusable agent-development primitives belong in `packages/agent-framework`. ShotStudio-specific adapters belong in `apps/api/shotstudio_api`.
