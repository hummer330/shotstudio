# ShotStudio Product Plan

## Product Direction

ShotStudio is for creators, marketers, founders, agencies, and anyone who wants to create short-form videos or promote something.

It should accept either:

- a rough shot idea, or
- a purpose such as sell, explain, announce, educate, entertain, or grow audience.

The system then orchestrates the video from creative brief to reviewed export and, later, publishing.

## First Workflow

```txt
brief -> concept -> story -> script -> shot plan -> video generation -> captions -> review -> export
```

Publishing is intentionally gated behind review.

## V1 Constraints

- Browser-based app.
- Local-first development.
- SaaS-ready backend.
- Postgres locally through Docker.
- One generated video first.
- Captions only for v1, no voiceover.
- Platform targets: TikTok, RedNote, Facebook first.
- Billing should eventually cover AI video API cost.

## Architecture

```txt
apps/web       Vite + React frontend
apps/api       FastAPI backend
apps/worker    future background worker
packages/*     future shared contracts or generated clients
postgres       Docker Compose locally, managed Postgres later
```

## Recommended Provider Path

Decision (2026-07-04 v2, see `docs/research/ai-video-providers-2026-07.md`):
**no hosted aggregator as the sole path** — an aggregator is a single
chokepoint (outage, margin, rate limits, deprecation) under every generation.
ShotStudio's own `VideoProvider` interface is the router; integrate vendors
directly:

| Priority | Adapter | Purpose |
| --- | --- | --- |
| 1 | Veo 3.1 via Vertex AI (Lite/Fast/Quality tiers, native 9:16 + audio) | draft / mid / hero |
| 2 | Kling 3.0 via kling.ai official dev API | final default, second independent vendor |
| 3 | fal.ai adapter (already built) | fallback only |
| 4 | self-hosted LTX-Video / Wan worker (~10x cheaper drafts) | when volume justifies GPU ops |

OpenMontage (AGPLv3) was evaluated: not embedded (license + agent-first shape),
but its direct-adapter list, scored provider selection, and stitching design
inform this plan. Known limits: models generate 5–15s clips, so multi-shot
plans need per-shot generation plus stitching (follow-up). Publishing order
is unchanged:

1. TikTok Content Posting API after review/export is stable.
2. Facebook/Instagram publishing after Meta permissions and app review are clear.
3. RedNote manual export first unless official posting access is available.

## Required Review Gates

- Concept review.
- Script review.
- Shot plan review.
- Generated video review.
- Publish review.

## Cost Controls

ShotStudio should include a cost ledger before public SaaS launch:

- provider request records
- estimated provider cost
- actual provider cost when available
- user credit balance
- failed generation states
- retry/regeneration tracking
- admin markup configuration

## Agent Framework Decision

Content generation agents use **LangGraph** (chosen 2026-07-03 over Claude
Agent SDK, Strands, CrewAI, and PydanticAI). Rationale: the production
pipeline is a known workflow with human review gates, which maps directly to
a state graph; LangGraph supports Postgres checkpointing (matching the
"persist state in Postgres" rule) and any model provider (matching the
provider-abstraction rule). The first agentic stage is script generation:
a writer agent drafted by Claude, reviewed by a critic agent, with up to two
revision loops. The Claude Agent SDK remains a candidate for a future
open-ended research/producer agent.

## Agentic Development Framework

ShotStudio uses an internal reusable framework for agent-friendly development loops:

```txt
feature flag -> eval fixture -> implementation -> deterministic assertions -> report -> improvement
```

The generic framework should stay domain-free and live in `packages/agent-framework`.

ShotStudio supplies domain adapters:

- project draft evals
- video workflow evals
- provider cost evals
- publishing safety evals

The first implemented eval is `project_draft_persistence`, which verifies that the backend can create and read a project draft without the UI.

The second implemented eval is `review_gate_transitions`, which verifies that workflow transitions are blocked until the right gate is approved and that transition history is persisted for other agents.

The third implemented eval is `script_generation`, which verifies that script generation is blocked until the concept gate is approved, produces a machine-readable script (scenes, captions, hook, CTA, platform targets), and records a `GenerationJob` for the future cost ledger.

The fourth implemented eval is `shot_plan_generation`, which verifies that shot plans are blocked until the script gate is approved, derive one shot per script scene with prompts and durations, and record an audit transition.

The fifth implemented eval is `video_generation`, which verifies that video generation requires a shot plan, records a `GenerationJob` and a `ProviderCostRecord` with estimated cost, transitions through `video_generating` to `video_ready`, and that the final gate then approves the project for publish. This completes the mock end-to-end pipeline from brief to publish approval.

The sixth implemented eval is `project_export`, which verifies that export is blocked until publish approval, bundles video metadata, script captions, and per-platform post captions with deterministic hashtags, and blocks duplicate exports. This completes the MVP loop from brief to platform-ready export.
