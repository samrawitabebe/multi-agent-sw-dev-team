import { useState } from "react";
import type {
  HitlBlock,
  HitlBulletsBlock,
  HitlKvBlock,
  HitlStoriesBlock,
  HitlStory,
  HitlTextBlock,
  RunEvent,
} from "../api";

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

  const blocks = event.blocks ?? [];

  return (
    <div className="rounded-xl border border-amber-300/70 bg-gradient-to-br from-amber-50 to-amber-50/50 p-5 shadow-sm">
      <div className="mb-3 flex items-center gap-2">
        <span className="rounded-md bg-amber-200/70 px-2 py-0.5 text-xs font-semibold uppercase tracking-wide text-amber-900">
          {event.agent}
        </span>
        <span className="text-sm text-amber-900/70">needs a decision</span>
      </div>
      <p className="mb-4 text-[15px] text-slate-800">{event.reason}</p>

      {blocks.length > 0 && (
        <div className="mb-4 max-h-[55vh] space-y-3 overflow-y-auto rounded-lg border border-amber-200/60 bg-white/60 p-3">
          {blocks.map((block, i) => (
            <Block key={i} block={block} />
          ))}
        </div>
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

function Block({ block }: { block: HitlBlock }) {
  switch (block.kind) {
    case "kv":
      return <KvBlockView block={block} />;
    case "text":
      return <TextBlockView block={block} />;
    case "bullets":
      return <BulletsBlockView block={block} />;
    case "stories":
      return <StoriesBlockView block={block} />;
  }
}

function BlockTitle({ title }: { title: string | null }) {
  if (!title) return null;
  return (
    <div className="mb-1.5 text-[11px] font-medium uppercase tracking-wide text-slate-500">{title}</div>
  );
}

function KvBlockView({ block }: { block: HitlKvBlock }) {
  return (
    <div>
      <BlockTitle title={block.title} />
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-sm">
        {block.items.map((it, i) => (
          <div key={i} className="contents">
            <dt className="font-medium text-slate-600">{it.key}</dt>
            <dd className="break-words whitespace-pre-wrap text-slate-800">{it.value}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

function TextBlockView({ block }: { block: HitlTextBlock }) {
  return (
    <div>
      <BlockTitle title={block.title} />
      <p className="whitespace-pre-wrap break-words text-sm leading-relaxed text-slate-800">{block.body}</p>
    </div>
  );
}

function BulletsBlockView({ block }: { block: HitlBulletsBlock }) {
  return (
    <div>
      <BlockTitle title={block.title} />
      <ul className="space-y-1 text-sm text-slate-800">
        {block.items.map((it, i) => (
          <li key={i} className="flex gap-2">
            <span className="mt-1 h-1.5 w-1.5 flex-shrink-0 rounded-full bg-slate-400" />
            <span className="whitespace-pre-wrap break-words">{it}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function StoriesBlockView({ block }: { block: HitlStoriesBlock }) {
  return (
    <div>
      <BlockTitle title={block.title ?? `${block.stories.length} ${block.stories.length === 1 ? "story" : "stories"}`} />
      <ul className="space-y-2">
        {block.stories.map((s, i) => (
          <StoryCard key={i} story={s} index={i + 1} />
        ))}
      </ul>
    </div>
  );
}

function StoryCard({ story, index }: { story: HitlStory; index: number }) {
  const issue = story.issue_number ?? index;
  return (
    <li className="rounded-lg border border-slate-200 bg-white p-3 shadow-sm">
      <div className="flex items-baseline gap-2">
        <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[11px] font-medium text-slate-600">
          #{issue}
        </span>
        <h4 className="text-sm font-semibold text-slate-900">{story.title}</h4>
      </div>
      {story.description && (
        <p className="mt-1.5 text-sm leading-relaxed text-slate-700">{story.description}</p>
      )}
      {story.acceptance_criteria.length > 0 && (
        <div className="mt-2">
          <div className="text-[11px] font-medium uppercase tracking-wide text-slate-500">Acceptance criteria</div>
          <ul className="mt-1 space-y-1 text-sm text-slate-700">
            {story.acceptance_criteria.map((c, j) => (
              <li key={j} className="flex gap-2">
                <span className="mt-1 h-1.5 w-1.5 flex-shrink-0 rounded-full bg-slate-400" />
                <span>{c}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </li>
  );
}
