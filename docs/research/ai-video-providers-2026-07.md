# AI Video Generation APIs — Research Report (July 2026)

> **Revised 2026-07-04 (v2).** The v1 recommendation (fal.ai as sole
> aggregator) was rejected in review: a hosted aggregator is a single
> chokepoint — one vendor's outage, rate limits, margin, or deprecation sits
> under every video generation. v2 (below, after the v1 material) recommends
> **direct per-vendor adapters behind ShotStudio's own `VideoProvider`
> interface**, with fal demoted to one optional fallback adapter.

Question: which AI video services have production-ready public APIs suitable for
ShotStudio's short-form vertical (9:16) pipeline, and which service fits which
purpose?

Method: multi-agent deep-research harness (5 search angles → source fetch →
claim extraction → adversarial verification), run 2026-07-03/04. Two runs were
rate-limit interrupted, so verification coverage is partial; load-bearing
prices were re-verified by hand against fal.ai on 2026-07-04. Each claim below
is tagged **[verified]** (adversarially verified 2-1+ or hand-checked against
the primary source) or **[unverified]** (extracted from a source but not
independently confirmed — treat as directional).

## v1 headline (superseded — kept for the record)

**Use fal.ai as the aggregator.** One API key and one queue/webhook integration
fronts Kling, Wan, Veo, Seedance and more — no per-vendor contracts, uniform
async API (submit → status → result), official client libraries, webhook
support. **[verified]** (Kling endpoint, queue mechanics, and pricing page all
confirmed against fal.ai directly.) *Superseded by v2: convenience is real,
but so is the chokepoint.*

## Model comparison (9:16-capable, API-accessible)

| Model | Access | Price | Clip length | 9:16 | Audio | Status |
| --- | --- | --- | --- | --- | --- | --- |
| Wan 2.5 (Alibaba) | fal.ai | $0.05/s [verified] | 5/10s [unverified] | yes [unverified] | no | cheapest listed on fal pricing |
| Kling 2.5 Turbo Pro | fal.ai | $0.07/s [verified] | 5 or 10s [verified] | yes [verified] | no | queue API + webhooks + client lib [verified] |
| Seedance 2.0 (ByteDance) | fal.ai | ~$0.24–0.30/s [unverified] | 4–15s [unverified] | yes (720×1280) [unverified] | **native synced audio + lip-synced dialogue** [unverified] | major 2026 entrant |
| Veo 3 (Google) | fal.ai | $0.40/s [verified] | — | — | — | premium tier on fal |
| Veo 3.1 (Google) | Vertex AI | Lite ~$0.05/s → Standard $0.75/s w/ 4K + audio [unverified] | — | — | native audio [unverified] | tiered direct offering |
| Runway Gen-4.5 | direct API | — | — | portrait 720:1280 [verified] | — | mature multi-model API, T2V + I2V [verified] |
| Sora 2 (OpenAI) | direct API | ~$0.08–0.10/s [unverified] | — | — | Pro has synced audio [unverified] | one source flags "discontinued Sep 2026" — deprecation risk [unverified] |
| Hailuo / MiniMax | fal.ai / direct | ~$0.25/video [unverified] | — | — | — | per-video billing |
| Luma Ray 2 Flash | fal.ai | $0.20/video [unverified] | — | — | — | budget per-clip |
| Pika 2.2 | fal.ai | $0.20 per 5s @720p [unverified] | 5s | — | — | budget per-clip |
| Haiper / Stability / Amazon Nova Reel | — | — | — | — | — | no strong 2026 API signal in results; deprioritized |

Refuted during verification: "Runway tops out at 720p" — its API exposes
models up to 1080p/4K via editing/upscale paths.

## Multi-provider strategy for ShotStudio

| Purpose | Model | Cost per 10s clip | Rationale |
| --- | --- | --- | --- |
| Drafts / iteration | Wan 2.5 | ~$0.50 | cheap enough to reject freely in the review loop |
| Default final | Kling 2.5 Turbo Pro | ~$0.70 | best verified quality-per-dollar |
| Hero clips | Veo 3 (or Veo 3.1 Standard direct) | ~$4.00 | premium quality when it matters |
| Dialogue / audio upgrade | Seedance 2.0 | ~$2.40–3.00 | native lip-synced audio; evolves the captions-only format |
| Talking-head / avatar | (HeyGen/Hedra class — separate category) | — | defer; different API category |

Implemented 2026-07-04 as `apps/api/shotstudio_api/fal_video.py` with
purpose routing (`draft`/`final`/`hero`), `FAL_KEY` auth, and cost-ledger
records. Mock provider remains the default.

## Constraints and open items

- **Clip length:** fal models cap at ~10–15s per generation. Multi-shot plans
  (ShotStudio's default is ~20s across 4 shots) need per-shot generation plus
  stitching — the main follow-up build.
- **Licensing/commercial rights:** not verified per model; check each model's
  terms on fal.ai before commercial launch.
- **Rate limits:** not verified; fal queue absorbs bursts but per-account
  limits unknown.
- **Prices move fast:** three distinct price snapshots for the same vendors
  appeared across 2025–2026 sources; re-verify before any pricing page ships.

## v2: direct-integration research (2026-07-04)

### Direct vendor APIs — all viable, no aggregator required

| Vendor | Direct access | Price (direct) | Notes |
| --- | --- | --- | --- |
| **Kling 3.0** (Kuaishou) | kling.ai dev platform, prepaid packages | $0.084/s standard → $0.168/s Pro [unverified] | Official API distinct from consumer plans; **failed tasks don't consume credits**; onboarding reportedly tedious for overseas devs. Kling 3.0 Turbo + Omni shipped Jun 2026. |
| **Veo 3.1** (Google) | Vertex AI, standard GCP auth | Lite $0.03–0.05/s, Fast $0.10–0.15/s, Quality $0.20–0.40/s [unverified] | **Native 9:16 MP4 with synchronized audio in the same call**; 4K at premium. Direct is cheaper than fal's Veo 3 ($0.40/s) with more tiers. |
| **Runway Gen-4.5** | dev API | credit-based | Portrait 720:1280 verified in v1. |
| **Sora 2** (OpenAI) | direct API | ~$0.08–0.10/s [unverified] | Deprecation flag (Sep 2026) — avoid as a foundation. |

### Self-hosted open models — the real cost floor

| Model | Hardware | Cost per finished second | Notes |
| --- | --- | --- | --- |
| **LTX-Video** (Lightricks) | 8GB VRAM+; H100 spot best value | **~$0.002–0.007/s** [unverified] | order of magnitude cheaper than any API; draft-tier quality |
| **Wan 2.2** (open weights) | 24GB+ (I2V needs H100-class) | ~$0.03–0.036/s [unverified] | best open-model photorealism, esp. humans |
| **HunyuanVideo 1.5** (Tencent) | mid-range GPU | — | third major open option |

Self-hosting adds GPU infra + ops burden; economical once draft volume is
steady, not before.

### OpenMontage evaluation (github.com/calesthio/OpenMontage)

Agent-first open-source video production orchestrator; ~32.5k stars, active.
Relevant capabilities: **direct adapters** for Kling, Runway Gen-4, Veo 3,
MiniMax, HeyGen, Grok, Higgsfield; **self-hosted model support** (Wan 2.1,
Hunyuan, CogVideo, LTX-Video); free stock sources; 7-dimension scored provider
selection with audit trail; **clip stitching** (crossfades, trims) via
Remotion/ffmpeg tooling; JSON checkpointing.

Verdict: **don't embed, learn from it.** Two blockers:

1. **AGPLv3** — embedding it in the ShotStudio backend would put the SaaS
   under AGPL's network copyleft. Isolating it as an unmodified sidecar
   service is legally arguable but a real compliance risk for a commercial
   product. Get legal advice before any runtime dependency.
2. **Shape mismatch** — it is agent-first (designed to be driven by a coding
   assistant reading skill files), not a library with a stable embedding API.
   ShotStudio already owns the equivalent seam: the `VideoProvider` protocol.

What to borrow: per-vendor adapter list (proves direct APIs are practical),
scored provider selection (maps onto purpose routing), stitching pipeline
design (ffmpeg/Remotion) for the multi-shot follow-up.

### v2 recommendation — own the router, integrate vendors directly

ShotStudio's `VideoProvider` interface **is** the router; no external
aggregator or framework needed. Adapter plan:

| Priority | Adapter | Purpose | Cost per 10s clip |
| --- | --- | --- | --- |
| 1 | **VertexVeoProvider** (Veo 3.1 Lite/Fast/Quality) | draft ($0.30–0.50) / mid ($1.00–1.50) / hero ($2.00–4.00, native audio) | one integration, three tiers, standard GCP auth |
| 2 | **KlingDirectProvider** (kling.ai dev API) | final default (~$0.84–1.68) | second independent vendor = real redundancy |
| 3 | existing **FalVideoProvider** | fallback only | already built; keep, demote |
| 4 | **Self-hosted LTX/Wan worker** | drafts at ~$0.02–0.07/clip | when volume justifies GPU ops |

Resilience property: any single vendor outage reroutes to another adapter;
no shared chokepoint. Cost ledger already records per-provider spend, so
routing decisions can eventually be data-driven (OpenMontage-style scoring).

### v2 sources

- <https://github.com/calesthio/OpenMontage>
- <https://kling.ai/dev/pricing> (official Kling API)
- [Atlas Cloud Kling 3.0 guide](https://www.atlascloud.ai/blog/guides/kling-3.0-review-features-pricing-ai-alternatives)
- [Kling API pricing guides](https://crazyrouter.com/en/blog/kling-ai-pricing-complete-guide-2026)
- [Veo 3.1 Lite on Vertex AI (Google Cloud blog)](https://cloud.google.com/blog/products/ai-machine-learning/veo-3-1-lite-and-a-new-veo-upscaling-capability-on-vertex-ai)
- [Veo pricing calculator](https://costgoat.com/pricing/google-veo)
- [Veo 3.1 API guide](https://unifically.com/blogs/veo-3.1)
- [Spheron: LTX/Wan/Hunyuan GPU deployment](https://www.spheron.network/blog/image-to-video-gpu-cloud-ltx-wan-hunyuan/)
- [Open-model comparison 2026](https://www.aimagicx.com/blog/open-source-ai-video-models-comparison-2026)

## Primary sources

- <https://fal.ai/pricing> (hand-verified 2026-07-04)
- <https://fal.ai/models/fal-ai/kling-video/v2.5-turbo/pro/text-to-video/api> (hand-verified 2026-07-04)
- <https://docs.dev.runwayml.com/assets/inputs/>
- <https://fal.ai/docs/model-api-reference/video-generation-api/bytedance-seedance-2.0-text-to-video>
- <https://evolink.ai/blog/best-ai-video-generation-models-2026-pricing-guide>
- <https://www.buildmvpfast.com/api-costs/ai-video>
