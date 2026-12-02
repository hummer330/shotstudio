# ShotStudio command line

Every step of the web UI is also a CLI command. Commands print JSON, so
scripts and AI agents can create, inspect and advance projects without the
browser. Projects created from the CLI show up in the web UI and the other
way round, because both use the same Postgres database.

## Running the CLI

With the Docker stack running (`docker compose up`):

```bash
docker compose exec api python -m shotstudio_api.cli <command> [options]
```

From a local development checkout (see the README's "Local development"):

```bash
cd apps/api
source .venv/bin/activate
python -m shotstudio_api.cli <command> [options]
```

The examples below use the short form `shotstudio` for
`python -m shotstudio_api.cli`. Run any command with `--help` for its full
options.

Most commands accept `--actor <name>`, which records who made the change in
the project's transition history (for example `--actor alice` or
`--actor my-agent`).

## Project workflow

A project moves through these statuses. Each review gate is a human (or
agent) decision:

```txt
draft -> concept_ready -[concept gate]-> concept_approved
      -> script_ready -[script gate]-> script_approved
      -> video_ready -[final_video gate]-> approved_for_publish -> export
```

Exporting doesn't change the status, and each project can be exported once;
a second `export-project` call fails with "Project already has an export".

### Create and inspect

```bash
# Create a project from a JSON brief (the eval fixtures are good examples)
shotstudio create-project-from-fixture ../../evals/cases/product_launch.json

# Show the full project: brief, concept, script, shot plan, video, costs
shotstudio inspect-project <project-id>

# Show which feature flags are on
shotstudio flags
```

### Review gates

Gate names are `concept`, `script` and `final_video`.

```bash
shotstudio approve-gate <project-id> concept
shotstudio reject-gate <project-id> script --reason "Hook is too slow"
```

Rejecting a gate rolls the project back so that stage can be regenerated.
The script gate can be rejected even after it was approved.

### Generate each stage

```bash
# Script: free template (default) or Claude writer + critic agents
shotstudio generate-script <project-id>
shotstudio generate-script <project-id> --provider agent    # needs ANTHROPIC_API_KEY

# Shot plan from the approved script
shotstudio generate-shot-plan <project-id>

# Video (mock is the free default)
shotstudio generate-video <project-id>
shotstudio generate-video <project-id> --provider stock --per-shot
shotstudio generate-video <project-id> --provider seedance --purpose final
```

`generate-video` options:

| Option | Meaning |
| --- | --- |
| `--provider` | `mock` (default), `stock`, `kling`, `seedance`, `veo`, `minimax`, `fal` |
| `--purpose` | Quality tier: `draft`, `quality`, `final` (default) or `hero`. Each provider maps tiers to its own models. |
| `--per-shot` | Render one clip per shot and stitch them with ffmpeg crossfades. |
| `--shots "0,4"` | Re-render only these 0-based shots and reuse the rest (implies `--per-shot`; needs an earlier per-shot run). |
| `--image-url` / `--image-file` | Product image used as the first frame of product shots (Seedance, Veo, MiniMax). |

Every provider except `mock` and `stock` costs money per generated clip.
See the README's provider table for keys and prices.

### Voiceover and audio mix

```bash
# One TTS track per scene, with word timings and an SRT subtitle file
shotstudio generate-audio <project-id>                    # free mock tone
shotstudio generate-audio <project-id> --provider edge    # free edge-tts voice, needs internet
shotstudio generate-audio <project-id> --provider edge --mix   # also mix it onto the video
```

### Export

```bash
shotstudio export-project <project-id>
```

The export contains per-platform captions, hashtags and video metadata. The
project must have passed the `final_video` gate.

### One-command pipeline

`run-pipeline` advances a project from its current status through every
remaining stage. It stops at each review gate unless you pass
`--auto-approve`, and it's safe to run again: it resumes where the project
is and never regenerates finished stages.

```bash
shotstudio run-pipeline <project-id>
shotstudio run-pipeline <project-id> --auto-approve
shotstudio run-pipeline <project-id> --auto-approve --video-provider stock --per-shot --audio --audio-provider edge --mix
```

It prints a report like
`{"project_id": ..., "final_status": ..., "steps": [...], "stopped_at_gate": ...}`.

## Evals

The evals are the project's tests. Each one loads a JSON fixture from
`evals/cases/`, runs a workflow against the database with free providers,
checks hard guarantees (for example "every clip has a cost record" or "a
rejected gate rolls back to the right status") and prints a JSON report. A
failing check makes the command exit with a non-zero status.

| Command | Fixture | Checks |
| --- | --- | --- |
| `eval-project-draft` | `product_launch.json` | Project draft and concept |
| `eval-review-gates` | `review_gate_transition.json` | Gate approvals and transition history |
| `eval-gate-rejection` | `gate_rejection.json` | Rejection and rollback |
| `eval-script-regeneration` | `script_regeneration.json` | Rejecting an approved script |
| `eval-script-generation` | `script_generation.json` | Script structure |
| `eval-shot-plan` | `shot_plan_generation.json` | Structured shot plans |
| `eval-video-generation` | `video_generation.json` | Video job and cost record |
| `eval-video-generation-per-shot` | `video_generation_per_shot.json` | One job and cost record per shot, ffmpeg stitch |
| `eval-video-shot-regeneration` | `video_shot_regeneration.json` | Re-rendering a subset of shots |
| `eval-audio-generation` | `audio_generation.json` | Voiceover, subtitles and audio mix |
| `eval-stock-footage` | `stock_footage.json` | Stock footage search and conform, no network |
| `eval-pipeline-run` | `pipeline_run.json` | One-command pipeline and gate pauses |
| `eval-export` | `project_export.json` | Export package |

Run one:

```bash
shotstudio eval-export ../../evals/cases/project_export.json
```

Run all of them the way CI does (from `apps/api` in a local checkout, or
inside the container with `docker compose exec api sh`):

```bash
for pair in \
  "eval-project-draft product_launch" \
  "eval-review-gates review_gate_transition" \
  "eval-gate-rejection gate_rejection" \
  "eval-script-regeneration script_regeneration" \
  "eval-script-generation script_generation" \
  "eval-shot-plan shot_plan_generation" \
  "eval-video-generation video_generation" \
  "eval-video-generation-per-shot video_generation_per_shot" \
  "eval-video-shot-regeneration video_shot_regeneration" \
  "eval-audio-generation audio_generation" \
  "eval-stock-footage stock_footage" \
  "eval-pipeline-run pipeline_run" \
  "eval-export project_export"; do
  set -- $pair
  python -m shotstudio_api.cli "$1" "../../evals/cases/$2.json" > /dev/null && echo "pass $1" || echo "FAIL $1"
done
```

The evals need Postgres and ffmpeg, but no API keys or network access. They
create their own projects, so run them against a development database rather
than one with projects you care about.
