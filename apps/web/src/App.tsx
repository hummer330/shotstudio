import { useEffect, useMemo, useState } from "react";
import {
  BadgeCheck,
  CircleDollarSign,
  Clapperboard,
  Database,
  Film,
  Loader2,
  Rocket,
  ShieldCheck,
  WandSparkles,
} from "lucide-react";
import { createProjectDraft, getHealth, type ProjectDraft } from "./api";

const platforms = ["TikTok", "RedNote", "Facebook"];

export function App() {
  const [apiStatus, setApiStatus] = useState<"checking" | "online" | "offline">("checking");
  const [selectedPlatforms, setSelectedPlatforms] = useState<string[]>(["TikTok"]);
  const [draft, setDraft] = useState<ProjectDraft | null>(null);
  const [isCreating, setIsCreating] = useState(false);
  const [form, setForm] = useState({
    purpose: "Promote a new product with a short, caption-led video.",
    audience: "Busy social media viewers who decide in the first 3 seconds.",
    offer: "A useful product or service that needs a clear hook and CTA.",
    tone: "clear, energetic, trustworthy",
  });

  useEffect(() => {
    getHealth()
      .then(() => setApiStatus("online"))
      .catch(() => setApiStatus("offline"));
  }, []);

  const workflow = useMemo(
    () => [
      { label: "Brief", detail: "Purpose, audience, offer, platform", icon: Clapperboard },
      { label: "Concept", detail: "AI recommends one focused direction", icon: WandSparkles },
      { label: "Script", detail: "Hook, story beats, CTA, captions", icon: Film },
      { label: "Review", detail: "Human approval before export or publish", icon: ShieldCheck },
      { label: "Publish", detail: "TikTok, RedNote, Facebook first", icon: Rocket },
    ],
    [],
  );

  function togglePlatform(platform: string) {
    setSelectedPlatforms((current) =>
      current.includes(platform)
        ? current.filter((item) => item !== platform)
        : [...current, platform],
    );
  }

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setIsCreating(true);

    try {
      const nextDraft = await createProjectDraft({
        ...form,
        platforms: selectedPlatforms,
      });
      setDraft(nextDraft);
    } finally {
      setIsCreating(false);
    }
  }

  return (
    <main className="app-shell">
      <section className="workbench">
        <header className="topbar">
          <div>
            <p className="eyebrow">ShotStudio</p>
            <h1>AI shot production from brief to reviewed export.</h1>
          </div>
          <div className={`status-pill status-pill--${apiStatus}`}>
            <span />
            API {apiStatus}
          </div>
        </header>

        <div className="workspace-grid">
          <form className="brief-panel" onSubmit={handleSubmit}>
            <div className="panel-heading">
              <Clapperboard aria-hidden="true" />
              <div>
                <h2>Create first video</h2>
                <p>Start with a purpose. ShotStudio turns it into a caption-led short video plan.</p>
              </div>
            </div>

            <label>
              Purpose
              <textarea
                value={form.purpose}
                onChange={(event) => setForm({ ...form, purpose: event.target.value })}
                rows={3}
              />
            </label>

            <label>
              Audience
              <textarea
                value={form.audience}
                onChange={(event) => setForm({ ...form, audience: event.target.value })}
                rows={2}
              />
            </label>

            <label>
              Offer or thing being promoted
              <textarea
                value={form.offer}
                onChange={(event) => setForm({ ...form, offer: event.target.value })}
                rows={2}
              />
            </label>

            <label>
              Tone
              <input
                value={form.tone}
                onChange={(event) => setForm({ ...form, tone: event.target.value })}
              />
            </label>

            <fieldset>
              <legend>Platforms</legend>
              <div className="platform-row">
                {platforms.map((platform) => (
                  <button
                    className={selectedPlatforms.includes(platform) ? "chip chip--selected" : "chip"}
                    key={platform}
                    onClick={() => togglePlatform(platform)}
                    type="button"
                  >
                    {platform}
                  </button>
                ))}
              </div>
            </fieldset>

            <button className="primary-action" disabled={isCreating || apiStatus !== "online"} type="submit">
              {isCreating ? <Loader2 className="spin" aria-hidden="true" /> : <WandSparkles aria-hidden="true" />}
              Generate draft
            </button>
          </form>

          <aside className="ops-panel">
            <div className="metric-row">
              <div>
                <CircleDollarSign aria-hidden="true" />
                <span>Cost ledger</span>
              </div>
              <strong>planned</strong>
            </div>
            <div className="metric-row">
              <div>
                <Database aria-hidden="true" />
                <span>Postgres</span>
              </div>
              <strong>Docker</strong>
            </div>
            <div className="metric-row">
              <div>
                <BadgeCheck aria-hidden="true" />
                <span>Publishing</span>
              </div>
              <strong>review gated</strong>
            </div>

            <div className="timeline">
              {workflow.map((step, index) => {
                const Icon = step.icon;
                return (
                  <div className="timeline-item" key={step.label}>
                    <div className="timeline-marker">
                      <Icon aria-hidden="true" />
                    </div>
                    <div>
                      <span>0{index + 1}</span>
                      <h3>{step.label}</h3>
                      <p>{step.detail}</p>
                    </div>
                  </div>
                );
              })}
            </div>
          </aside>
        </div>

        {draft ? (
          <section className="draft-output">
            <div>
              <p className="eyebrow">Draft ready</p>
              <h2>{draft.title}</h2>
              <p>{draft.concept}</p>
            </div>
            <ul>
              {draft.review_gates.map((gate) => (
                <li key={gate}>
                  <ShieldCheck aria-hidden="true" />
                  {gate}
                </li>
              ))}
            </ul>
          </section>
        ) : null}
      </section>
    </main>
  );
}

