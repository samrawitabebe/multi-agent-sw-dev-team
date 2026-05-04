export type HitlOption = { label: string; description: string };

export type RunEvent =
  | { type: "executor_invoked"; executor_id: string }
  | { type: "executor_completed"; executor_id: string; data: string }
  | { type: "executor_failed"; executor_id: string; error: string }
  | { type: "error"; executor_id: string | null; error: string }
  | { type: "warning"; executor_id: string | null; message: string }
  | {
      type: "hitl_request";
      request_id: string;
      agent: string;
      return_to: string;
      reason: string;
      context: Record<string, string>;
      options: HitlOption[];
      guidance_prompt: string | null;
    }
  | { type: "done" };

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
