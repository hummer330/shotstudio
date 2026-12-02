# Contributing to ShotStudio

Thanks for your interest in improving ShotStudio. Bug reports, docs fixes,
new providers and workflow features are all welcome.

## Before you start

- For anything larger than a small fix, open an issue first to discuss the
  approach.
- Report security problems privately through a GitHub security advisory, not
  a public issue (see "Security" in the README).

## Development setup

Follow "Local development" in the [README](README.md): Python 3.10+,
Node.js 22+, Docker for Postgres, and ffmpeg. The [CLI reference](docs/cli.md)
covers every command. [AGENTS.md](AGENTS.md) describes the architecture,
provider interfaces and design decisions in detail; read it before changing
the workflow or adding a provider.

## Checks to run

CI runs these on every pull request, so run them locally first.

Backend: all 13 evals (the loop is in [docs/cli.md](docs/cli.md#evals)).
They need Postgres and ffmpeg but no API keys.

Frontend:

```bash
npm run lint:web
npm run build:web
```

## Project rules

- **Free by default.** The mock and template providers stay the default
  everywhere. A provider that costs money must never become the default and
  must only run when the user picks it explicitly.
- **Record every generation.** Each provider call writes a `GenerationJob`
  and a `ProviderCostRecord` with an estimated cost, even when the cost is
  zero, so the cost ledger stays complete.
- **Keep providers behind interfaces.** Script, video and voice providers
  implement the protocols in `generation_service.py`, `video_service.py` and
  `voice_service.py`. Don't couple workflows to one vendor.
- **Put new features behind a feature flag**, default off, and give them:
  persisted, machine-readable state; deterministic assertions; an eval
  fixture in `evals/cases/` that runs without the UI or network; and a JSON
  report. Add the new eval to `.github/workflows/ci.yml`.
- **Keep state in Postgres**, not only in the frontend, so the CLI and other
  agents can inspect and continue a project.
- **Never commit secrets.** Keys go in `.env` files, which are git-ignored.
  Add any new setting to the matching `.env.example` with an empty value.
- **Network calls with user-supplied URLs** must reject private and internal
  addresses (see `_check_public_url` in `veo_video.py`).

## Adding a video provider

1. Add `apps/api/shotstudio_api/<name>_video.py` implementing the
   `VideoProvider` interface in `video_service.py`, with a per-second cost
   estimate and its source and date in a comment.
2. Register it in `get_video_provider` and in the CLI `--provider` choices.
3. Read its key from `config.py` and add the key to both `.env.example`
   files.
4. Download generated media into `media_dir` straight away; vendor URLs
   usually expire.
5. Document it in the README provider table and in `AGENTS.md`.

## Pull requests

- Keep each PR focused on one change, and describe what it does and how you
  tested it.
- Make sure the evals, lint and build pass.
- Update the README, `docs/cli.md` or `AGENTS.md` when behavior or commands
  change.

By contributing, you agree that your contributions are licensed under the
[MIT License](LICENSE).
