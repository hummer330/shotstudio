# AI Video Generation APIs — Research Report (July 2026)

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

## Headline decision

**Use fal.ai as the aggregator.** One API key and one queue/webhook integration
fronts Kling, Wan, Veo, Seedance and more — no per-vendor contracts, uniform
async API (submit → status → result), official client libraries, webhook
support. **[verified]** (Kling endpoint, queue mechanics, and pricing page all
confirmed against fal.ai directly.)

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

## Primary sources

- https://fal.ai/pricing (hand-verified 2026-07-04)
- https://fal.ai/models/fal-ai/kling-video/v2.5-turbo/pro/text-to-video/api (hand-verified 2026-07-04)
- https://docs.dev.runwayml.com/assets/inputs/
- https://fal.ai/docs/model-api-reference/video-generation-api/bytedance-seedance-2.0-text-to-video
- https://evolink.ai/blog/best-ai-video-generation-models-2026-pricing-guide
- https://www.buildmvpfast.com/api-costs/ai-video
