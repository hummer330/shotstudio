const API_BASE_URL = import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000";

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
  status: "draft" | "concept_ready";
  concept: string;
  review_gates: string[];
};

export async function getHealth(): Promise<HealthResponse> {
  const response = await fetch(`${API_BASE_URL}/health`);

  if (!response.ok) {
    throw new Error("API health check failed");
  }

  return response.json();
}

export async function createProjectDraft(payload: CreateProjectRequest): Promise<ProjectDraft> {
  const response = await fetch(`${API_BASE_URL}/projects/drafts`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
  });

  if (!response.ok) {
    throw new Error("Could not create project draft");
  }

  return response.json();
}

