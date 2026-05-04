import { useEffect, useRef, useState } from "react";
import { submitHitl, subscribeRun, type RunEvent } from "../api";
import { EventRow } from "./EventRow";
import { HitlPrompt } from "./HitlPrompt";

type Props = { runId: string; onReset: () => void };

type HitlEvent = Extract<RunEvent, { type: "hitl_request" }>;

export function RunView({ runId, onReset }: Props) {
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [pendingHitl, setPendingHitl] = useState<HitlEvent | null>(null);
  const [done, setDone] = useState(false);
  const feedRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const close = subscribeRun(runId, (event) => {
      setEvents((prev) => [...prev, event]);
      if (event.type === "hitl_request") setPendingHitl(event);
      if (event.type === "done") setDone(true);
    });
    return close;
  }, [runId]);

  useEffect(() => {
    feedRef.current?.scrollTo({ top: feedRef.current.scrollHeight });
  }, [events.length]);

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
      : { dot: "bg-blue-500 animate-pulse", label: "Running" };

  return (
    <div className="flex flex-col gap-5">
      <div className="flex items-center justify-between rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <span className={`h-2 w-2 rounded-full ${status.dot}`} />
            <span className="text-sm font-medium text-slate-700">{status.label}</span>
          </div>
          <h1 className="mt-1 truncate font-mono text-sm text-slate-500">run · {runId}</h1>
        </div>
        <button
          onClick={onReset}
          className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 shadow-sm hover:bg-slate-50"
        >
          New run
        </button>
      </div>

      {pendingHitl && <HitlPrompt event={pendingHitl} onSubmit={handleHitl} />}

      <div
        ref={feedRef}
        className="h-[60vh] overflow-y-auto rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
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
    </div>
  );
}
