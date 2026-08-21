// Default is a same-origin relative base: the Vite dev server (and nginx in
// the Docker image) proxy /api to the API service, so no host is baked in.
// Set VITE_API_BASE_URL to an absolute URL only for cross-origin setups.
export const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? "/api";

export type HealthResponse = {
  status: string;
  service: string;
};

export type CreateProjectRequest = {
  purpose: string;
  audience: string;
  offer: string;
  platforms: string[];
  tone: string;
};

export type ProjectDraft = {
  id: string;
  title: string;
  status: string;
  concept: string;
  review_gates: string[];
};

export type ProjectSummary = {
  id: string;
  title: string;
  status: string;
  created_at: string;
};

export async function getHealth(): Promise<HealthResponse> {
  const response = await fetch(`${API_BASE_URL}/health`);

  if (!response.ok) {
    throw new Error("API health check failed");
  }

  return response.json();
}

export type ReviewGateState = {
  name: string;
  status: "pending" | "approved" | "rejected";
  sequence: number;
};

export type TransitionState = {
  from_status: string;
  to_status: string;
  trigger: string;
  actor: string;
};

export type Scene = {
  sequence: number;
  beat: string;
  caption: string;
  visual_direction: string;
  duration_seconds: number;
};

export type ScriptContent = {
  hook: string;
  cta: string;
  scenes: Scene[];
  captions: string[];
  agent_trace?: { revisions: number; unresolved_issues: string[] };
};

export type ShotPlanContent = {
  total_duration_seconds: number;
  aspect_ratio: string;
  shots: { sequence: number; beat: string; prompt: string; duration_seconds: number }[];
};

export type VideoInfo = {
  video_uri: string;
  duration_seconds: number;
  aspect_ratio: string;
  provider: string;
};

export type ExportContent = {
  video: { uri: string; duration_seconds: number; aspect_ratio: string; provider: string };
  captions: string[];
  platforms: { platform: string; post_caption: string; hashtags: string[] }[];
};

export type CostRecord = {
  provider: string;
  model: string;
  units: number;
  unit_name: string;
  estimated_cost_usd: number;
  actual_cost_usd: number | null;
};

export type ProjectCosts = {
  total_estimated_usd: number;
  records: CostRecord[];
};

export type ProjectDetail = {
  id: string;
  title: string;
  status: string;
  concept: string;
  review_gates: ReviewGateState[];
  transitions: TransitionState[];
  script: ScriptContent | null;
  shot_plan: ShotPlanContent | null;
  video: VideoInfo | null;
  export: ExportContent | null;
  costs: ProjectCosts;
};

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}`, init);

  if (!response.ok) {
    let detail = `Request failed (${response.status})`;
    try {
      const body = await response.json();
      if (body.detail) detail = body.detail;
    } catch {
      // keep default detail
    }
    throw new Error(detail);
  }

  return response.json();
}

function postJson<T>(path: string, payload: unknown): Promise<T> {
  return requestJson<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function createProjectDraft(payload: CreateProjectRequest): Promise<ProjectDraft> {
  return postJson("/projects/drafts", payload);
}

export function listProjects(): Promise<ProjectSummary[]> {
  return requestJson("/projects");
}

export function getProjectDetail(projectId: string): Promise<ProjectDetail> {
  return requestJson(`/projects/${projectId}/detail`);
}

export function approveGate(projectId: string, gate: string): Promise<unknown> {
  return postJson(`/projects/${projectId}/review-gates/approve`, { gate, actor: "web" });
}

export function rejectGate(projectId: string, gate: string, reason: string): Promise<unknown> {
  return postJson(`/projects/${projectId}/review-gates/reject`, { gate, actor: "web", reason });
}

export function regenerateConcept(projectId: string): Promise<unknown> {
  return postJson(`/projects/${projectId}/concept/regenerate`, { actor: "web" });
}

export function generateScript(projectId: string, provider: "template" | "agent"): Promise<unknown> {
  return postJson(`/projects/${projectId}/script/generate`, { actor: "web", provider });
}

export function generateShotPlan(projectId: string): Promise<unknown> {
  return postJson(`/projects/${projectId}/shot-plan/generate`, { actor: "web" });
}

export function generateVideo(
  projectId: string,
  provider: "mock" | "kling" | "seedance" | "fal" = "mock",
  purpose: "draft" | "quality" | "final" | "hero" = "final",
  referenceImageUrl?: string,
): Promise<unknown> {
  return postJson(`/projects/${projectId}/video/generate`, {
    actor: "web",
    provider,
    purpose,
    reference_image_url: referenceImageUrl ?? null,
  });
}

export function exportProject(projectId: string): Promise<unknown> {
  return postJson(`/projects/${projectId}/export`, { actor: "web" });
}

export type PipelineStep = {
  stage: string;
  action: string;
  result: string;
};

export type PipelineRunReport = {
  project_id: string;
  final_status: string;
  steps: PipelineStep[];
  stopped_at_gate: string | null;
};

export function runPipeline(projectId: string, autoApprove = false): Promise<PipelineRunReport> {
  return postJson(`/projects/${projectId}/run-pipeline`, {
    actor: "web",
    auto_approve: autoApprove,
  });
}
