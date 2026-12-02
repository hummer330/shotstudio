import { useCallback, useEffect, useMemo, useState } from "react";
import {
  BadgeCheck,
  CircleDollarSign,
  Clapperboard,
  Database,
  Film,
  FolderOpen,
  Loader2,
  RefreshCcw,
  Rocket,
  ShieldCheck,
  WandSparkles,
} from "lucide-react";
import { createProjectDraft, getHealth, listProjects, type ProjectSummary } from "./api";
import { Pipeline } from "./Pipeline";

const platforms = ["TikTok", "RedNote", "Facebook"];

const SELECTED_PROJECT_KEY = "shotstudio:selectedProjectId";

export function App() {
  const [apiStatus, setApiStatus] = useState<"checking" | "online" | "offline">("checking");
  const [selectedPlatforms, setSelectedPlatforms] = useState<string[]>(["TikTok"]);
  const [projects, setProjects] = useState<ProjectSummary[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<string | null>(() =>
    window.localStorage.getItem(SELECTED_PROJECT_KEY),
  );
  const [projectsLoaded, setProjectsLoaded] = useState(false);
  const [isCreating, setIsCreating] = useState(false);
  const [isLoadingProjects, setIsLoadingProjects] = useState(false);
  const [projectError, setProjectError] = useState<string | null>(null);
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

  const refreshProjects = useCallback(async () => {
    setIsLoadingProjects(true);
    setProjectError(null);
    try {
      const nextProjects = await listProjects();
      setProjects(nextProjects);
      setProjectsLoaded(true);
      setSelectedProjectId((current) => {
        if (current && nextProjects.some((project) => project.id === current)) return current;
        const nextId = nextProjects[0]?.id ?? null;
        if (nextId) {
          window.localStorage.setItem(SELECTED_PROJECT_KEY, nextId);
        } else {
          window.localStorage.removeItem(SELECTED_PROJECT_KEY);
        }
        return nextId;
      });
    } catch (err) {
      setProjectError((err as Error).message);
    } finally {
      setIsLoadingProjects(false);
    }
  }, []);

  useEffect(() => {
    if (apiStatus === "online") {
      refreshProjects();
    }
  }, [apiStatus, refreshProjects]);

  const workflow = useMemo(
    () => [
      { label: "Brief", detail: "Purpose, audience, offer, platform", icon: Clapperboard },
      { label: "Concept", detail: "AI recommends one focused direction", icon: WandSparkles },
      { label: "Script", detail: "Hook, story beats, CTA, captions", icon: Film },
      { label: "Review", detail: "Human approval at every stage gate", icon: ShieldCheck },
      { label: "Export", detail: "Video, captions, hashtags; publishing is planned", icon: Rocket },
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
      selectProject(nextDraft.id);
      await refreshProjects();
    } finally {
      setIsCreating(false);
    }
  }

  function selectProject(projectId: string) {
    window.localStorage.setItem(SELECTED_PROJECT_KEY, projectId);
    setSelectedProjectId(projectId);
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
              <strong>live</strong>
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
              <strong>planned</strong>
            </div>

            <div className="project-list">
              <div className="project-list-header">
                <div>
                  <FolderOpen aria-hidden="true" />
                  <span>Projects</span>
                </div>
                <button
                  aria-label="Refresh projects"
                  disabled={isLoadingProjects}
                  onClick={refreshProjects}
                  type="button"
                >
                  {isLoadingProjects ? <Loader2 className="spin" aria-hidden="true" /> : <RefreshCcw aria-hidden="true" />}
                </button>
              </div>
              {projectError ? <p className="project-error">{projectError}</p> : null}
              {projects.length > 0 ? (
                <ul>
                  {projects.map((project) => (
                    <li key={project.id}>
                      <button
                        className={project.id === selectedProjectId ? "project-item project-item--active" : "project-item"}
                        onClick={() => selectProject(project.id)}
                        type="button"
                      >
                        <span>{project.title}</span>
                        <strong>{project.status.split("_").join(" ")}</strong>
                      </button>
                    </li>
                  ))}
                </ul>
              ) : (
                <p>No saved projects yet.</p>
              )}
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

        {projectsLoaded && selectedProjectId ? (
          <Pipeline
            key={selectedProjectId}
            onChanged={refreshProjects}
            projectId={selectedProjectId}
          />
        ) : null}
      </section>
    </main>
  );
}
