import type { RunEvent } from "../api";

const VISIBLE: Record<string, { icon: string; color: string }> = {
  executor_invoked:   { icon: "▶", color: "text-blue-600" },
  executor_completed: { icon: "✓", color: "text-emerald-600" },
  executor_failed:    { icon: "✗", color: "text-red-600" },
  error:              { icon: "✗", color: "text-red-600" },
  warning:            { icon: "⚠", color: "text-amber-600" },
  done:               { icon: "🏁", color: "text-emerald-700 font-semibold" },
};

const LOG_LEVEL_COLOR: Record<string, string> = {
  info:    "text-slate-700",
  warning: "text-amber-600",
  error:   "text-red-600",
};

export function EventRow({ event }: { event: RunEvent }) {
  if (event.type === "hitl_request") return null;

  if (event.type === "log") {
    const color = LOG_LEVEL_COLOR[event.level] ?? "text-slate-700";
    const tag = (event.module || "").replace(/\.py$/, "");
    return (
      <div className={`flex gap-3 font-mono text-[13px] leading-5 ${color}`}>
        <span aria-hidden className="w-4 shrink-0 text-slate-400">·</span>
        {event.ts && <span className="shrink-0 text-slate-400">{formatTime(event.ts)}</span>}
        <span className="shrink-0 rounded bg-slate-100 px-1.5 text-[11px] text-slate-600">{tag}</span>
        <span className="break-words whitespace-pre-wrap">{event.message}</span>
      </div>
    );
  }

  const meta = VISIBLE[event.type];
  if (!meta) return null;

  let body = "";
  if (event.type === "executor_invoked") body = event.executor_id;
  else if (event.type === "executor_completed") body = `${event.executor_id} ✓`;
  else if (event.type === "executor_failed") body = `${event.executor_id}: ${event.error}`;
  else if (event.type === "error") body = `${event.executor_id ?? ""}: ${event.error}`;
  else if (event.type === "warning") body = (event as { message: string }).message;
  else if (event.type === "done") body = "workflow complete";

  return (
    <div className={`flex gap-3 font-mono text-[13px] leading-5 ${meta.color}`}>
      <span aria-hidden className="w-4 shrink-0">{meta.icon}</span>
      {event.ts && <span className="shrink-0 text-slate-400">{formatTime(event.ts)}</span>}
      <span className="break-words whitespace-pre-wrap">{body}</span>
    </div>
  );
}

function formatTime(ts: number): string {
  const d = new Date(ts * 1000);
  return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
}
