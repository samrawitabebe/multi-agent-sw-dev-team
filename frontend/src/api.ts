export type HitlOption = { label: string; description: string };

export type HitlStory = {
  title: string;
  description: string;
  acceptance_criteria: string[];
  issue_number: number | null;
};

export type HitlKvBlock = {
  kind: "kv";
  title: string | null;
  items: { key: string; value: string }[];
};

export type HitlTextBlock = {
  kind: "text";
  title: string | null;
  body: string;
};

export type HitlBulletsBlock = {
  kind: "bullets";
  title: string | null;
  items: string[];
};

export type HitlStoriesBlock = {
  kind: "stories";
  title: string | null;
  stories: HitlStory[];
};

export type HitlBlock = HitlKvBlock | HitlTextBlock | HitlBulletsBlock | HitlStoriesBlock;

export type RunEvent = (
  | { type: "executor_invoked"; executor_id: string }
  | { type: "executor_completed"; executor_id: string; data: string }
  | { type: "executor_failed"; executor_id: string; error: string }
  | { type: "error"; executor_id: string | null; error: string }
  | { type: "warning"; executor_id: string | null; message: string }
  | { type: "log"; module: string; level: string; message: string }
  | { type: "trace_ready"; trace_url: string }
  | {
      type: "hitl_request";
      request_id: string;
      agent: string;
      return_to: string;
      reason: string;
      blocks: HitlBlock[];
      options: HitlOption[];
      guidance_prompt: string | null;
    }
  | { type: "done" }
) & { ts?: number };

export type RunInfo = {
  run_id: string;
  project_name: string;
  requirement: string;
  mode: Mode;
  session_id: string;
  trace_url: string | null;
  github_url: string | null;
  finished: boolean;
};

// Other event types from the framework (started, status, superstep_*, ...) are
// tolerated at runtime but ignored by the UI.

export type Mode = "local" | "integrated";

export async function startRun(args: {
  projectName: string;
  requirement: string;
  mode: Mode;
}): Promise<string> {
  const res = await fetch("/api/runs", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      project_name: args.projectName,
      requirement: args.requirement,
      mode: args.mode,
    }),
  });
  if (!res.ok) throw new Error(`startRun failed: ${res.status}`);
  const data = (await res.json()) as { run_id: string };
  return data.run_id;
}

export function subscribeRun(runId: string, onEvent: (e: RunEvent) => void): () => void {
  const es = new EventSource(`/api/runs/${runId}/events`);
  es.onmessage = (msg) => {
    try {
      onEvent(JSON.parse(msg.data));
    } catch (e) {
      console.error("Failed to parse SSE event", e, msg.data);
    }
  };
  es.onerror = () => {
    es.close();
  };
  return () => es.close();
}

export async function submitHitl(
  runId: string,
  payload: { request_id: string; label: string; choice: number; guidance?: string },
): Promise<void> {
  const res = await fetch(`/api/runs/${runId}/hitl`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error(`submitHitl failed: ${res.status}`);
}

export async function fetchRun(runId: string): Promise<RunInfo> {
  const res = await fetch(`/api/runs/${runId}`);
  if (!res.ok) throw new Error(`fetchRun failed: ${res.status}`);
  return (await res.json()) as RunInfo;
}

export type StandardsResponse = {
  content: string;
  scope: "project" | "default" | "empty";
  project: string | null;
  locked: boolean;
};

export async function fetchStandards(project?: string): Promise<StandardsResponse> {
  const url = project ? `/api/standards?project=${encodeURIComponent(project)}` : "/api/standards";
  const res = await fetch(url);
  if (!res.ok) throw new Error(`fetchStandards failed: ${res.status}`);
  return (await res.json()) as StandardsResponse;
}

export type Artifacts = {
  project: string;
  report: string | null;
  tar: { available: boolean; size: number; url: string | null };
};

export type ProjectCheck = {
  project: string;
  has_local: boolean;
  github_exists: boolean | null;
};

export async function fetchProjects(): Promise<string[]> {
  const res = await fetch("/api/projects");
  if (!res.ok) throw new Error(`fetchProjects failed: ${res.status}`);
  const data = (await res.json()) as { projects: string[] };
  return data.projects;
}

export async function checkProject(project: string, mode: Mode): Promise<ProjectCheck> {
  const res = await fetch(
    `/api/projects/${encodeURIComponent(project)}/check?mode=${mode}`,
  );
  if (!res.ok) throw new Error(`checkProject failed: ${res.status}`);
  return (await res.json()) as ProjectCheck;
}

export async function fetchArtifacts(project: string): Promise<Artifacts> {
  const res = await fetch(`/api/projects/${encodeURIComponent(project)}/artifacts`);
  if (!res.ok) throw new Error(`fetchArtifacts failed: ${res.status}`);
  return (await res.json()) as Artifacts;
}

export async function saveStandards(content: string, project?: string): Promise<StandardsResponse> {
  const url = project ? `/api/standards?project=${encodeURIComponent(project)}` : "/api/standards";
  const res = await fetch(url, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ content }),
  });
  if (!res.ok) throw new Error(`saveStandards failed: ${res.status}`);
  return (await res.json()) as StandardsResponse;
}
