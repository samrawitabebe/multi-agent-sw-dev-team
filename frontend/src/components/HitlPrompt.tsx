import { useState } from "react";
import type { RunEvent } from "../api";

type HitlEvent = Extract<RunEvent, { type: "hitl_request" }>;

type Props = {
  event: HitlEvent;
  onSubmit: (payload: { request_id: string; label: string; choice: number; guidance?: string }) => Promise<void>;
};

export function HitlPrompt({ event, onSubmit }: Props) {
  const [guidance, setGuidance] = useState("");
  const [busy, setBusy] = useState(false);

  async function pick(label: string, choice: number) {
    setBusy(true);
    try {
      await onSubmit({
        request_id: event.request_id,
        label,
        choice,
        guidance: guidance.trim() || undefined,
      });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="rounded-xl border border-amber-300/70 bg-gradient-to-br from-amber-50 to-amber-50/50 p-5 shadow-sm">
      <div className="mb-3 flex items-center gap-2">
        <span className="rounded-md bg-amber-200/70 px-2 py-0.5 text-xs font-semibold uppercase tracking-wide text-amber-900">
          {event.agent}
        </span>
        <span className="text-sm text-amber-900/70">needs a decision</span>
      </div>
      <p className="mb-4 text-[15px] text-slate-800">{event.reason}</p>

      {Object.keys(event.context).length > 0 && (
        <dl className="mb-4 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 rounded-lg border border-amber-200/60 bg-white/60 p-3 text-sm">
          {Object.entries(event.context).map(([k, v]) => (
            <div key={k} className="contents">
              <dt className="font-medium text-slate-600">{k}</dt>
              <dd className="break-words whitespace-pre-wrap text-slate-800">{v}</dd>
            </div>
          ))}
        </dl>
      )}

      {event.guidance_prompt && (
        <label className="mb-4 flex flex-col gap-1">
          <span className="text-sm font-medium text-slate-700">{event.guidance_prompt}</span>
          <textarea
            value={guidance}
            onChange={(e) => setGuidance(e.target.value)}
            rows={2}
            className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm shadow-inner outline-none focus:border-slate-900 focus:ring-2 focus:ring-slate-900/10"
          />
        </label>
      )}

      <div className="flex flex-wrap gap-2">
        {event.options.map((opt, i) => (
          <button
            key={opt.label}
            onClick={() => pick(opt.label, i + 1)}
            disabled={busy}
            className="group rounded-lg border border-slate-300 bg-white px-3 py-2 text-left text-sm shadow-sm transition hover:border-slate-900 hover:bg-slate-900 hover:text-white disabled:opacity-50"
          >
            <span className="font-medium">{opt.label}</span>
            <span className="ml-2 text-slate-500 group-hover:text-slate-300">{opt.description}</span>
          </button>
        ))}
      </div>
    </div>
  );
}
