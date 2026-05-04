import { useEffect, useRef, useState } from "react";
import { fetchRun, submitHitl, subscribeRun, type RunEvent, type RunInfo } from "../api";
import { ArtifactsPanel } from "./ArtifactsPanel";
import { EventRow } from "./EventRow";
import { HitlPrompt } from "./HitlPrompt";

type Props = { runId: string; onReset: () => void };

type HitlEvent = Extract<RunEvent, { type: "hitl_request" }>;

export function RunView({ runId, onReset }: Props) {
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [pendingHitl, setPendingHitl] = useState<HitlEvent | null>(null);
  const [done, setDone] = useState(false);
  const [info, setInfo] = useState<RunInfo | null>(null);
  const [now, setNow] = useState(Date.now());
  const feedRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    fetchRun(runId).then(setInfo).catch(console.error);
    const close = subscribeRun(runId, (event) => {
      setEvents((prev) => [...prev, event]);
      if (event.type === "hitl_request") setPendingHitl(event);
      if (event.type === "done") setDone(true);
      if (event.type === "trace_ready") {
        setInfo((prev) => (prev ? { ...prev, trace_url: event.trace_url } : prev));
      }
    });
    return close;
  }, [runId]);

  useEffect(() => {
    feedRef.current?.scrollTo({ top: feedRef.current.scrollHeight });
  }, [events.length]);

  useEffect(() => {
    if (done) return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [done]);

  const lastEvent = events[events.length - 1];
  const lastTs = lastEvent?.ts ? lastEvent.ts * 1000 : null;
  const sinceLast = lastTs ? Math.max(0, Math.floor((now - lastTs) / 1000)) : 0;
  const lastExecutor = [...events]
    .reverse()
    .find((e) => e.type === "executor_invoked" || e.type === "executor_completed");
  const currentAgent =
    lastExecutor && lastExecutor.type === "executor_invoked"
      ? lastExecutor.executor_id
      : null;

  async function handleHitl(payload: {
    request_id: string;
    label: string;
    choice: number;
    guidance?: string;
  }) {
    await submitHitl(runId, payload);
    setPendingHitl(null);
  }

  const status = done
    ? { dot: "bg-emerald-500", label: "Complete" }
    : pendingHitl
      ? { dot: "bg-amber-500", label: "Awaiting your decision" }
      : currentAgent
        ? { dot: "bg-blue-500 animate-pulse", label: `Running · ${currentAgent}` }
        : { dot: "bg-blue-500 animate-pulse", label: "Running" };

  return (
    <div className="flex flex-col gap-5">
      <div className="flex items-center justify-between rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <span className={`h-2 w-2 rounded-full ${status.dot}`} />
            <span className="text-sm font-medium text-slate-700">{status.label}</span>
            {!done && lastTs && (
              <span className="text-xs text-slate-400">
                · last event {formatAgo(sinceLast)}
              </span>
            )}
          </div>
          <h1 className="mt-1 truncate font-mono text-sm text-slate-500">run · {runId}</h1>
        </div>
        <div className="flex items-center gap-2">
          {info?.github_url && (
            <a
              href={info.github_url}
              target="_blank"
              rel="noreferrer"
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 shadow-sm hover:bg-slate-50"
            >
              Repo ↗
            </a>
          )}
          {info?.trace_url && (
            <a
              href={info.trace_url}
              target="_blank"
              rel="noreferrer"
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 shadow-sm hover:bg-slate-50"
            >
              View in Langfuse ↗
            </a>
          )}
          <button
            onClick={onReset}
            className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 shadow-sm hover:bg-slate-50"
          >
            New run
          </button>
        </div>
      </div>

      {pendingHitl && <HitlPrompt event={pendingHitl} onSubmit={handleHitl} />}

      <div
        ref={feedRef}
        className="h-[55vh] overflow-y-auto rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
      >
        <div className="flex flex-col gap-1.5">
          {events.length === 0 && (
            <div className="text-sm text-slate-400">Waiting for first event…</div>
          )}
          {events.map((e, i) => (
            <EventRow key={i} event={e} />
          ))}
        </div>
      </div>

      {done && info && <ArtifactsPanel project={info.project_name} githubUrl={info.github_url} />}
    </div>
  );
}

function formatAgo(s: number): string {
  if (s < 1) return "just now";
  if (s < 60) return `${s}s ago`;
  const m = Math.floor(s / 60);
  const r = s % 60;
  return r ? `${m}m ${r}s ago` : `${m}m ago`;
}
