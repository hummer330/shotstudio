# ShotStudio

ShotStudio is a local-first AI video production studio that runs in your
browser. You describe what you want to promote (purpose, audience, offer,
tone, platform), and ShotStudio walks the project through concept, script,
shot plan, video, optional voiceover and subtitles, and an export package.
You approve or reject each stage before the next one starts, and every
provider call is recorded in a cost ledger.

```txt
brief -> concept -> script -> shot plan -> video -> voiceover (optional) -> export
```

![The ShotStudio brief form](docs/images/brief.png)

**Status:** early and under active development. ShotStudio runs on your own
machine and has no user accounts or authentication (see
[Security](#security-local-use-only)). Publishing to TikTok, RedNote or
Facebook is planned but not built yet; today the last step is an export
package with captions, hashtags and video metadata.

Everything works without API keys. By default every stage uses a free,
deterministic mock provider, so you can try the whole flow before paying for
any AI service.

## Quick start (Docker)

You need [Docker](https://docs.docker.com/get-docker/) with Docker Compose.

```bash
git clone https://github.com/hummer330/shotstudio.git
cd shotstudio
docker compose up --build
```

When the logs settle, open http://localhost:3000. The first build takes a few
minutes.

- Web UI: http://localhost:3000
- API: http://localhost:8000 (health check at `/health`, interactive docs at
  `/docs`)

Projects are stored in Postgres and generated media in the `media_data`
volume, so they survive restarts. Stop the stack with `Ctrl+C` or
`docker compose down`. Add `-v` to `docker compose down` only if you want to
delete all projects and media.

## Your first video

1. **Fill in the brief.** On the home page, describe the purpose, the
   audience, and the product or offer you're promoting, pick a tone and one
   or more platforms, then click **Generate draft**. The project appears
   under **Projects** and its pipeline opens below the form.
2. **Review the concept.** ShotStudio proposes one creative direction. Click
   **Approve concept**, or **Reject concept** to send it back for a new one.
3. **Generate and review the script.** Click
   **Generate script (free template)**. The script is split into story beats
   (hook, problem, payoff, call to action) with on-screen captions. Approve
   it or reject it to regenerate.
4. **Generate the shot plan.** Click **Generate shot plan**. Each shot gets
   a visual description, camera move, lens, lighting and motion speed.
5. **Generate the video.** Click **Generate video (mock, free)** for a free
   test run, or one of the paid provider buttons (see
   [Using real AI providers](#using-real-ai-providers)). You can attach a
   product image first; some providers use it as the first frame of product
   shots.
6. **Approve the final video and export.** Click **Approve final video**,
   then **Export platform package**. The export panel shows the caption and
   hashtags for each platform you selected.

![A project pipeline with concept, script, shot plan and video](docs/images/pipeline.png)

![The cost ledger and export panel](docs/images/export.png)

**Run pipeline** does all of this in one click with free providers. It stops
at each review gate so you can approve, unless you tick **Auto-approve review
gates**. Clicking it again resumes from where the project is.

**What the mock provider gives you.** The mock video provider doesn't render
real footage: the video panel shows a placeholder clip ID such as
`mock://clips/....mp4`. The cost ledger still records a simulated cost
($0.05 per second) so you can see how costs are tracked, but nothing is
billed. For real, watchable footage at no cost, use the stock footage
provider (free Pexels or Pixabay key, see below).

## Using real AI providers

To enable a provider, copy the example environment file, fill in the key, and
restart the stack:

```bash
cp .env.example .env
# edit .env and uncomment the keys you have
docker compose up -d
```

Docker Compose passes `.env` to the API container. Keys stay on the server
and are never sent to the browser.

| Provider | What it does | Key in `.env` | Approx. price* | Where to use it |
| --- | --- | --- | --- | --- |
| Mock / template | Free placeholder script, video and voice | none | free | Web UI and CLI (default) |
| [Pexels](https://www.pexels.com/api/) / [Pixabay](https://pixabay.com/api/docs/) | Real stock footage matched to each shot | `PEXELS_API_KEY` or `PIXABAY_API_KEY` | free | CLI |
| [edge-tts](https://github.com/rany2/edge-tts) | Voiceover and subtitles | none (needs internet) | free | CLI |
| [Anthropic Claude](https://console.anthropic.com/) | Writer + critic AI agents for scripts | `ANTHROPIC_API_KEY` | per token | Web UI and CLI |
| [BytePlus Seedance](https://www.byteplus.com/en/product/modelark) | Video, image-to-video, native audio (2.0) | `ARK_API_KEY` | $0.01–$0.25 / s | Web UI and CLI |
| [Kling](https://klingai.com/) | Video | `KLING_API_KEY` | $0.05–$0.17 / s | Web UI and CLI |
| [Google Veo](https://ai.google.dev/) | Video with native audio | `GOOGLE_AI_API_KEY` | $0.10–$0.40 / s | CLI |
| [MiniMax](https://www.minimax.io/) | Video with native audio | `MINIMAX_API_KEY` | placeholder | CLI |
| [fal.ai](https://fal.ai/) | Fallback video aggregator | `FAL_KEY` | $0.05–$0.40 / s | CLI |

\* These are the per-second estimates ShotStudio writes to its cost ledger,
taken from public price pages at the time of writing. Check each provider's
current pricing and your own dashboard for actual charges.

Providers marked "CLI" aren't in the web UI yet; run them with the
[command line](docs/cli.md). For example, to render real stock footage for
every shot:

```bash
docker compose exec api python -m shotstudio_api.cli generate-video <project-id> --provider stock --per-shot
```

Run video commands on a project whose script is approved and whose shot plan
exists (step 4 above). `<project-id>` is shown under the project title in the
pipeline (click the copy icon). Every CLI command, including the evals, works this way through
`docker compose exec api`.

**Costs.** Every paid provider bills your own account per generated clip.
ShotStudio never makes a paid provider the default: you always pick it
explicitly. The MiniMax price is a placeholder until MiniMax publishes H3
pricing.

**Third-party terms.** edge-tts talks to Microsoft Edge's online read-aloud
service, which has no official public API; it may break or be restricted at
any time. Pexels and Pixabay footage is free to use in your videos, but their
licenses forbid redistributing the raw clips on their own. You are
responsible for complying with each provider's terms.

## Feature flags

Two flags change the CLI's defaults. Both are off by default; set them to `1`
in `.env` (Docker) or `apps/api/.env` (local development).

| Variable | Effect when set to `1` |
| --- | --- |
| `FEATURE_PER_SHOT_VIDEO_GENERATION` | `generate-video` and `run-pipeline` render one clip per shot and stitch them with ffmpeg, as if you passed `--per-shot`. |
| `FEATURE_AUDIO_MIX` | `generate-audio` and `run-pipeline --audio` mix the voiceover onto the video, as if you passed `--mix`. |

`python -m shotstudio_api.cli flags` lists these and other flags that track
which workflow features exist; only the two above currently change behavior.

## Security: local use only

ShotStudio has **no authentication**. Anyone who can reach the API can
create projects, read them, and trigger generations with whatever provider
keys you configured, which spends your money. For that reason
`docker compose` publishes every port (web, API, Postgres) on `127.0.0.1`
only, and Postgres uses a default password (`shotstudio`).

Do not expose the stack to a network as is. If you need remote access, put
it behind your own authenticating reverse proxy, change `POSTGRES_PASSWORD`,
and only then set `BIND_ADDRESS` in `.env`. To report a vulnerability, open a
private security advisory on GitHub rather than a public issue.

## Local development

Use this setup to change the code, run the CLI, or run the evals.

**Prerequisites:** Python 3.10+ (CI uses 3.12), Node.js 22+, Docker (for
Postgres), and [ffmpeg](https://ffmpeg.org/download.html) with `ffprobe` on
your `PATH` (`brew install ffmpeg` on macOS, `sudo apt install ffmpeg` on
Debian/Ubuntu).

```bash
# 1. Environment files
cp .env.example .env
cp apps/api/.env.example apps/api/.env
cp apps/web/.env.example apps/web/.env

# 2. Postgres only (published on 127.0.0.1:55432)
docker compose up -d postgres

# 3. Backend
cd apps/api
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
alembic upgrade head
uvicorn shotstudio_api.main:app --reload --port 8000

# 4. Frontend (in a second terminal, from the repo root)
npm install
npm run dev:web
```

Open http://localhost:5173. The Vite dev server forwards `/api` and `/media`
to the API on port 8000. Provider keys for local development go in
`apps/api/.env`.

## Command line and evals

Every step in the UI is also a CLI command that prints JSON, so scripts and
AI agents can drive ShotStudio without the browser:

```bash
cd apps/api
source .venv/bin/activate
python -m shotstudio_api.cli create-project-from-fixture ../../evals/cases/product_launch.json
python -m shotstudio_api.cli run-pipeline <project-id> --auto-approve
python -m shotstudio_api.cli inspect-project <project-id>
```

The project's tests are 13 deterministic evals that check workflow
guarantees (gates, cost records, per-shot generation, audio, export) without
the UI or any paid API. CI runs them on every push and pull request. There is
no separate unit-test suite yet.

See [docs/cli.md](docs/cli.md) for every command and how to run the evals.
[AGENTS.md](AGENTS.md) describes the architecture and provider interfaces in
more depth.

## Troubleshooting

- **The UI says "API offline".** Check that all three containers are
  running and healthy with `docker compose ps`, and look at
  `docker compose logs api`. The web UI waits for the API to pass its health
  check, which includes running database migrations.
- **A port is already in use.** Set `WEB_PORT`, `API_PORT` or `POSTGRES_PORT`
  in `.env`, then run `docker compose up -d` again.
- **Postgres keeps restarting with `bogus data in lock file "postmaster.pid"`.**
  This happens after an unclean shutdown. Remove the stale lock file from the
  data volume, then start again:

  ```bash
  docker compose run --rm --entrypoint sh postgres -c 'rm -f /var/lib/postgresql/data/postmaster.pid'
  docker compose up -d
  ```
- **`ffmpeg` or `ffprobe` not found** (local development only). Install
  ffmpeg and make sure both commands are on your `PATH`. The Docker image
  already includes them.
- **A provider fails with a missing-key error.** The key isn't set where the
  API reads it: `.env` for Docker (restart with `docker compose up -d`), or
  `apps/api/.env` for local development (restart uvicorn).
- **The video panel shows `mock://clips/...`.** That's expected with the
  free mock provider; see [Your first video](#your-first-video).

## Project layout

```txt
apps/web                  Vite + React web UI
apps/api                  FastAPI backend, CLI, providers, migrations
packages/agent-framework  Reusable eval, assertion and feature-flag helpers
evals/cases               JSON fixtures for the deterministic evals
docs                      Product plan, provider research, CLI reference
```

## Contributing

Contributions are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) for setup,
the eval workflow and the pull request checklist.

## License

MIT, see [LICENSE](LICENSE).
