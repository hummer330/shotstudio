import { useCallback, useEffect, useState, type ReactElement } from "react";
import {
  BadgeCheck,
  Bot,
  Check,
  CircleDollarSign,
  Clapperboard,
  Copy,
  Download,
  Film,
  ListVideo,
  Loader2,
  Play,
  RefreshCcw,
  ShieldCheck,
  WandSparkles,
  XCircle,
} from "lucide-react";
import {
  API_BASE_URL,
  approveGate,
  exportProject,
  generateScript,
  generateShotPlan,
  generateVideo,
  getProjectDetail,
  regenerateConcept,
  rejectGate,
  runPipeline,
  type ProjectDetail,
} from "./api";

const STATUS_STEPS = [
  { key: "concept_ready", label: "Concept" },
  { key: "concept_approved", label: "Concept approved" },
  { key: "script_ready", label: "Script" },
  { key: "script_approved", label: "Script approved" },
  { key: "video_ready", label: "Video" },
  { key: "approved_for_publish", label: "Publish approved" },
] as const;

const STATUS_ORDER = [
  "draft",
  "concept_ready",
  "concept_approved",
  "script_ready",
  "script_approved",
  "video_generating",
  "video_ready",
  "approved_for_publish",
];

const GATE_LABELS: Record<string, string> = {
  concept: "concept approval",
  script: "script approval",
  final_video: "final video approval",
};

export function Pipeline({
  projectId,
  onChanged,
}: {
  projectId: string;
  onChanged?: () => void;
}) {
  const [detail, setDetail] = useState<ProjectDetail | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refImage, setRefImage] = useState<{ name: string; dataUri: string } | null>(null);
  const [copied, setCopied] = useState(false);
  const [autoApprove, setAutoApprove] = useState(false);
  const [pipelineNote, setPipelineNote] = useState<string | null>(null);

  const onPickImage = useCallback((file: File | null) => {
    if (!file) {
      setRefImage(null);
      return;
    }
    const reader = new FileReader();
    reader.onload = () => setRefImage({ name: file.name, dataUri: String(reader.result) });
    reader.readAsDataURL(file);
  }, []);

  const refresh = useCallback(async () => {
    setDetail(await getProjectDetail(projectId));
    setError(null);
  }, [projectId]);

  useEffect(() => {
    refresh().catch((err: Error) => setError(err.message));
  }, [refresh]);

  async function run(label: string, action: () => Promise<unknown>) {
    setBusy(label);
    setError(null);
    try {
      const performed = await action();
      if (performed !== SKIPPED) {
        await refresh();
        onChanged?.();
      }
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(null);
    }
  }

  async function runPipelineAction() {
    setBusy("Run pipeline");
    setError(null);
    setPipelineNote(null);
    try {
      const report = await runPipeline(projectId, autoApprove);
      if (report.stopped_at_gate) {
        const gate = GATE_LABELS[report.stopped_at_gate] ?? report.stopped_at_gate;
        setPipelineNote(`Paused at ${gate} — review and approve below, then run again to continue.`);
      } else if (report.steps.length > 0) {
        setPipelineNote(`Pipeline finished — status: ${report.final_status.split("_").join(" ")}.`);
      } else {
        setPipelineNote(`Nothing to do — status: ${report.final_status.split("_").join(" ")}.`);
      }
      await refresh();
      onChanged?.();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(null);
    }
  }

  if (!detail) {
    return (
      <section className="pipeline-panel">
        {error ? <p className="pipeline-error">{error}</p> : <Loader2 className="spin" aria-hidden="true" />}
      </section>
    );
  }

  const statusIndex = STATUS_ORDER.indexOf(detail.status);
  const actions = buildActions(detail, refImage?.dataUri ?? null);

  async function copyProjectId() {
    if (!detail) return;
    await navigator.clipboard.writeText(detail.id);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  }

  return (
    <section className="pipeline-panel">
      <header className="pipeline-header">
        <div>
          <p className="eyebrow">Pipeline</p>
          <h2>{detail.title}</h2>
          <button
            className="project-id"
            type="button"
            onClick={copyProjectId}
            title="Copy project ID"
          >
            <code>{detail.id}</code>
            {copied ? <Check aria-hidden="true" /> : <Copy aria-hidden="true" />}
          </button>
        </div>
        <span className="status-chip">{detail.status.split("_").join(" ")}</span>
      </header>

      <ol className="pipeline-steps">
        {STATUS_STEPS.map((step) => {
          const reached = statusIndex >= STATUS_ORDER.indexOf(step.key);
          return (
            <li className={reached ? "step step--done" : "step"} key={step.key}>
              <BadgeCheck aria-hidden="true" />
              {step.label}
            </li>
          );
        })}
      </ol>

      <div className="pipeline-run">
        <button
          className="action-button"
          disabled={busy !== null}
          onClick={runPipelineAction}
          type="button"
        >
          {busy === "Run pipeline" ? <Loader2 className="spin" aria-hidden="true" /> : <Play aria-hidden="true" />}
          Run pipeline
        </button>
        <label className="pipeline-run__auto">
          <input
            type="checkbox"
            checked={autoApprove}
            onChange={(event) => setAutoApprove(event.target.checked)}
          />
          Auto-approve review gates
        </label>
      </div>
      {pipelineNote ? <p className="pipeline-note">{pipelineNote}</p> : null}

      {error ? <p className="pipeline-error">{error}</p> : null}

      {detail.status === "script_approved" ? (
        <div className="reference-image">
          <label className="reference-image__label">
            Product image (optional) — used as the first frame so the real
            product & logo render. Best with Seedance 1.5 Pro.
            <input
              type="file"
              accept="image/*"
              onChange={(event) => onPickImage(event.target.files?.[0] ?? null)}
            />
          </label>
          {refImage ? (
            <span className="reference-image__chip">
              <img src={refImage.dataUri} alt="product reference" />
              {refImage.name}
              <button type="button" onClick={() => onPickImage(null)}>
                <XCircle aria-hidden="true" />
              </button>
            </span>
          ) : null}
        </div>
      ) : null}

      <div className="pipeline-actions">
        {actions.map((action) => (
          <button
            className={`action-button${action.kind ? ` action-button--${action.kind}` : ""}`}
            disabled={busy !== null}
            key={action.label}
            onClick={() => run(action.label, action.perform)}
            type="button"
          >
            {busy === action.label ? <Loader2 className="spin" aria-hidden="true" /> : action.icon}
            {action.label}
          </button>
        ))}
        {actions.length === 0 ? <p className="pipeline-done">All steps complete. Export is ready below.</p> : null}
      </div>

      <div className="artifact-grid">
        <article className="artifact-card">
          <h3>
            <WandSparkles aria-hidden="true" /> Concept
          </h3>
          <p>{detail.concept}</p>
        </article>

        {detail.script ? (
          <article className="artifact-card">
            <h3>
              <Film aria-hidden="true" /> Script
            </h3>
            <p className="artifact-strong">{detail.script.hook}</p>
            <ul className="scene-list">
              {detail.script.scenes.map((scene) => (
                <li key={scene.sequence}>
                  <span className="scene-beat">{scene.beat}</span>
                  <span>{scene.caption}</span>
                  <span className="scene-duration">{scene.duration_seconds}s</span>
                </li>
              ))}
            </ul>
            <p className="artifact-strong">{detail.script.cta}</p>
            {detail.script.agent_trace ? (
              <p className="agent-note">
                <Bot aria-hidden="true" /> Multi-agent draft — {detail.script.agent_trace.revisions} pass(es)
              </p>
            ) : null}
          </article>
        ) : null}

        {detail.shot_plan ? (
          <article className="artifact-card">
            <h3>
              <ListVideo aria-hidden="true" /> Shot plan
            </h3>
            <p>
              {detail.shot_plan.shots.length} shots · {detail.shot_plan.total_duration_seconds}s ·{" "}
              {detail.shot_plan.aspect_ratio}
            </p>
            <ul className="scene-list">
              {detail.shot_plan.shots.map((shot) => (
                <li key={shot.sequence}>
                  <span className="scene-beat">{shot.beat}</span>
                  <span>{shot.prompt}</span>
                  <span className="scene-duration">{shot.duration_seconds}s</span>
                </li>
              ))}
            </ul>
          </article>
        ) : null}

        {detail.video ? (
          <article className="artifact-card">
            <h3>
              <Clapperboard aria-hidden="true" /> Video
            </h3>
            <p>
              {detail.video.provider} · {detail.video.duration_seconds}s · {detail.video.aspect_ratio}
            </p>
            {playableVideoSrc(detail.video.video_uri) ? (
              <video
                className="artifact-video"
                controls
                preload="metadata"
                src={playableVideoSrc(detail.video.video_uri) ?? undefined}
              />
            ) : (
              <code className="artifact-code">{detail.video.video_uri}</code>
            )}
          </article>
        ) : null}

        <article className="artifact-card">
          <h3>
            <CircleDollarSign aria-hidden="true" /> Cost ledger
          </h3>
          <p className="artifact-strong">{formatUsd(detail.costs.total_estimated_usd)} estimated</p>
          {detail.costs.records.length > 0 ? (
            <ul className="cost-list">
              {detail.costs.records.map((record, index) => (
                <li key={`${record.provider}-${record.model}-${index}`}>
                  <span>
                    {record.provider} / {record.model}
                  </span>
                  <span>
                    {record.units} {record.unit_name}
                  </span>
                  <strong>{formatUsd(record.actual_cost_usd ?? record.estimated_cost_usd)}</strong>
                </li>
              ))}
            </ul>
          ) : (
            <p>No provider spend recorded yet.</p>
          )}
        </article>

        {detail.export ? (
          <article className="artifact-card artifact-card--wide">
            <h3>
              <Download aria-hidden="true" /> Export
            </h3>
            {detail.export.platforms.map((entry) => (
              <div className="export-platform" key={entry.platform}>
                <strong>{entry.platform}</strong>
                <p>{entry.post_caption}</p>
              </div>
            ))}
          </article>
        ) : null}
      </div>
    </section>
  );
}

type PipelineAction = {
  label: string;
  icon: ReactElement;
  kind?: "agent" | "danger" | "secondary";
  perform: () => Promise<unknown>;
};

function buildActions(detail: ProjectDetail, refImageDataUri: string | null): PipelineAction[] {
  const id = detail.id;

  switch (detail.status) {
    case "draft":
      return [
        {
          label: "Regenerate concept",
          icon: <RefreshCcw aria-hidden="true" />,
          kind: "secondary",
          perform: () => regenerateConcept(id),
        },
      ];
    case "concept_ready":
      return [
        {
          label: "Approve concept",
          icon: <ShieldCheck aria-hidden="true" />,
          perform: () => approveGate(id, "concept"),
        },
        rejectAction(id, "concept", "Reject concept"),
      ];
    case "concept_approved":
      return [
        {
          label: "Generate script (free template)",
          icon: <Film aria-hidden="true" />,
          perform: () => generateScript(id, "template"),
        },
        {
          label: "Generate script (AI agents — uses Claude API, costs money)",
          icon: <Bot aria-hidden="true" />,
          kind: "agent",
          perform: () => generateScript(id, "agent"),
        },
      ];
    case "script_ready":
      return [
        {
          label: "Approve script",
          icon: <ShieldCheck aria-hidden="true" />,
          perform: () => approveGate(id, "script"),
        },
        rejectAction(id, "script", "Reject script"),
      ];
    case "script_approved":
      return detail.shot_plan
        ? [
            {
              label: "Generate video (mock, free)",
              icon: <Clapperboard aria-hidden="true" />,
              perform: () => generateVideo(id, "mock"),
            },
            {
              label: "Draft video (Seedance 1.0 Fast, cheapest — free credits)",
              icon: <Clapperboard aria-hidden="true" />,
              kind: "agent",
              perform: () =>
                generateVideo(id, "seedance", "draft", refImageDataUri ?? undefined),
            },
            {
              label: refImageDataUri
                ? "Quality video (Seedance 1.5 Pro + your product image)"
                : "Quality video (Seedance 1.5 Pro — add a product image above)",
              icon: <WandSparkles aria-hidden="true" />,
              kind: "agent",
              perform: () =>
                generateVideo(id, "seedance", "quality", refImageDataUri ?? undefined),
            },
            {
              label: "Draft video (Kling Turbo, ~$0.50 — costs money)",
              icon: <Clapperboard aria-hidden="true" />,
              kind: "agent",
              perform: () => generateVideo(id, "kling", "draft"),
            },
            {
              label: "Final video (Kling 3.0, ~$0.85 — costs money)",
              icon: <Clapperboard aria-hidden="true" />,
              kind: "agent",
              perform: () => generateVideo(id, "kling", "final"),
            },
            {
              label: "Final video with audio (Seedance 2.0, ~$2.50 — costs money)",
              icon: <Clapperboard aria-hidden="true" />,
              kind: "agent",
              perform: () => generateVideo(id, "seedance", "final"),
            },
            {
              label: "Regenerate shot plan",
              icon: <ListVideo aria-hidden="true" />,
              perform: () => generateShotPlan(id),
            },
            rejectAction(id, "script", "Regenerate script"),
          ]
        : [
            {
              label: "Generate shot plan",
              icon: <ListVideo aria-hidden="true" />,
              perform: () => generateShotPlan(id),
            },
            rejectAction(id, "script", "Regenerate script"),
          ];
    case "video_ready":
      return [
        {
          label: "Approve final video",
          icon: <ShieldCheck aria-hidden="true" />,
          perform: () => approveGate(id, "final_video"),
        },
        rejectAction(id, "final_video", "Reject final video"),
      ];
    case "approved_for_publish":
      return detail.export
        ? []
        : [
            {
              label: "Export platform package",
              icon: <Download aria-hidden="true" />,
              perform: () => exportProject(id),
            },
          ];
    default:
      return [];
  }
}

export const SKIPPED = Symbol("action-skipped");

function playableVideoSrc(uri: string): string | null {
  if (uri.startsWith("/media")) {
    // /media is proxied same-origin alongside /api; only prefix when the API
    // base is an absolute cross-origin URL.
    return API_BASE_URL.startsWith("http") ? `${API_BASE_URL}${uri}` : uri;
  }
  if (uri.startsWith("http://") || uri.startsWith("https://")) return uri;
  return null;
}

function rejectAction(projectId: string, gate: string, label: string): PipelineAction {
  return {
    label,
    icon: <XCircle aria-hidden="true" />,
    kind: "danger",
    perform: () => {
      const reason = window.prompt("Reason for rejection?", "");
      if (reason === null) return Promise.resolve(SKIPPED);
      return rejectGate(projectId, gate, reason);
    },
  };
}

const usdFormatter = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  minimumFractionDigits: 2,
  maximumFractionDigits: 4,
});

function formatUsd(value: number): string {
  return usdFormatter.format(value);
}
