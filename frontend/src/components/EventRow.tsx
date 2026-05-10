import { useState } from "react";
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

const SUMMARY_LIMIT = 140;

export function EventRow({ event }: { event: RunEvent }) {
  const [expanded, setExpanded] = useState(false);

  if (event.type === "hitl_request") return null;

  if (event.type === "log") {
    const color = LOG_LEVEL_COLOR[event.level] ?? "text-slate-700";
    const tag = (event.module || "").replace(/\.py$/, "");
    return (
      <Row
        color={color}
        leading="·"
        leadingClass="text-slate-400"
        ts={event.ts}
        tag={tag}
        body={event.message}
        expanded={expanded}
        onToggle={setExpanded}
      />
    );
  }

  const meta = VISIBLE[event.type];
  if (!meta) return null;

  let body = "";
  if (event.type === "executor_invoked") body = event.executor_id;
  else if (event.type === "executor_completed") body = `${event.executor_id} ✓ ${event.data ?? ""}`.trim();
  else if (event.type === "executor_failed") body = `${event.executor_id}: ${event.error}`;
  else if (event.type === "error") body = `${event.executor_id ?? ""}: ${event.error}`;
  else if (event.type === "warning") body = (event as { message: string }).message;
  else if (event.type === "done") body = "workflow complete";

  return (
    <Row
      color={meta.color}
      leading={meta.icon}
      ts={event.ts}
      body={body}
      expanded={expanded}
      onToggle={setExpanded}
    />
  );
}

function Row({
  color,
  leading,
  leadingClass,
  ts,
  tag,
  body,
  expanded,
  onToggle,
}: {
  color: string;
  leading: string;
  leadingClass?: string;
  ts: number | undefined;
  tag?: string;
  body: string;
  expanded: boolean;
  onToggle: (v: boolean) => void;
}) {
  const truncated = body.length > SUMMARY_LIMIT;
  const display = expanded || !truncated ? body : body.slice(0, SUMMARY_LIMIT) + "…";

  return (
    <div className={`group flex gap-3 font-mono text-[13px] leading-5 ${color}`}>
      <span aria-hidden className={`w-4 shrink-0 ${leadingClass ?? ""}`}>
        {leading}
      </span>
      {ts !== undefined && (
        <span className="shrink-0 text-slate-400">{formatTime(ts)}</span>
      )}
      {tag && (
        <span className="shrink-0 rounded bg-slate-100 px-1.5 text-[11px] text-slate-600">
          {tag}
        </span>
      )}
      <span className="min-w-0 flex-1 break-words whitespace-pre-wrap">
        {display}
        {truncated && (
          <button
            type="button"
            onClick={() => onToggle(!expanded)}
            className="ml-2 text-[11px] font-medium text-slate-500 underline decoration-dotted hover:text-slate-900"
          >
            {expanded ? "show less" : "show more"}
          </button>
        )}
      </span>
    </div>
  );
}

function formatTime(ts: number): string {
  const d = new Date(ts * 1000);
  return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
}
