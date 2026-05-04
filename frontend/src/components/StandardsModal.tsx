import { useEffect, useState } from "react";
import { fetchStandards, saveStandards, type StandardsResponse } from "../api";

type Props = {
  onClose: () => void;
  initialProject?: string | null;
};

export function StandardsModal({ onClose, initialProject }: Props) {
  const [scope, setScope] = useState<"default" | "project">(
    initialProject ? "project" : "default"
  );
  const [project, setProject] = useState<string>(initialProject ?? "");
  const [data, setData] = useState<StandardsResponse | null>(null);
  const [content, setContent] = useState<string>("");
  const [original, setOriginal] = useState<string>("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setError(null);
    setData(null);
    const ask = scope === "project" ? project.trim() : undefined;
    if (scope === "project" && !ask) {
      setContent("");
      setOriginal("");
      return;
    }
    fetchStandards(ask)
      .then((r) => {
        setData(r);
        setContent(r.content);
        setOriginal(r.content);
      })
      .catch((e) => setError(e instanceof Error ? e.message : String(e)));
  }, [scope, project]);

  const dirty = content !== original;
  const canEdit = scope === "default" || project.trim().length > 0;

  async function handleSave() {
    setSaving(true);
    setError(null);
    try {
      const r = await saveStandards(content, scope === "project" ? project.trim() : undefined);
      setData(r);
      setOriginal(r.content);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="fixed inset-0 z-10 grid place-items-center bg-slate-900/40 p-4 backdrop-blur-sm">
      <div className="flex h-[80vh] w-full max-w-3xl flex-col rounded-xl border border-slate-200 bg-white shadow-xl">
        <header className="flex items-start justify-between border-b border-slate-200 px-5 py-3">
          <div>
            <h2 className="text-base font-semibold text-slate-900">Project standards</h2>
            <p className="text-xs text-slate-500">
              Constitution agents read at startup. Per-project files override the default.
            </p>
          </div>
          <button
            onClick={onClose}
            className="rounded-md p-1 text-slate-500 hover:bg-slate-100 hover:text-slate-900"
            aria-label="Close"
          >
            ✕
          </button>
        </header>

        <div className="flex flex-wrap items-center gap-2 border-b border-slate-200 bg-slate-50/50 px-5 py-3">
          <Segment
            options={[
              { value: "default", label: "Default template" },
              { value: "project", label: "Specific project" },
            ]}
            value={scope}
            onChange={(v) => setScope(v as "default" | "project")}
          />
          {scope === "project" && (
            <input
              value={project}
              onChange={(e) => setProject(e.target.value)}
              placeholder="project name"
              className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-sm shadow-inner outline-none focus:border-slate-900 focus:ring-2 focus:ring-slate-900/10"
            />
          )}
          {data && (
            <span className="ml-auto rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-medium uppercase tracking-wide text-slate-600">
              {data.scope === "project"
                ? `editing project · ${data.project}`
                : data.scope === "default"
                  ? "showing default"
                  : "empty"}
              {scope === "project" && data.scope === "default" && " (no override yet)"}
            </span>
          )}
        </div>

        <div className="flex-1 overflow-hidden p-5">
          {!canEdit ? (
            <div className="text-sm text-slate-500">Enter a project name to load its standards.</div>
          ) : data === null && !error ? (
            <div className="text-sm text-slate-500">Loading…</div>
          ) : (
            <textarea
              value={content}
              onChange={(e) => setContent(e.target.value)}
              spellCheck={false}
              className="h-full w-full resize-none rounded-lg border border-slate-300 bg-slate-50 p-3 font-mono text-sm shadow-inner outline-none focus:border-slate-900 focus:ring-2 focus:ring-slate-900/10"
            />
          )}
        </div>

        <footer className="flex items-center justify-between border-t border-slate-200 px-5 py-3">
          <span className="text-xs text-slate-500">
            {error ? (
              <span className="text-red-600">{error}</span>
            ) : !canEdit ? (
              "Pick a project to start"
            ) : dirty ? (
              "Unsaved changes"
            ) : (
              "Saved"
            )}
          </span>
          <div className="flex gap-2">
            <button
              onClick={onClose}
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
            >
              Close
            </button>
            <button
              onClick={handleSave}
              disabled={!canEdit || !dirty || saving}
              className="rounded-lg bg-slate-900 px-3 py-1.5 text-sm font-medium text-white shadow-sm hover:bg-slate-800 disabled:opacity-50"
            >
              {saving ? "Saving…" : scope === "project" ? "Save for project" : "Save default"}
            </button>
          </div>
        </footer>
      </div>
    </div>
  );
}

function Segment<T extends string>({
  options,
  value,
  onChange,
}: {
  options: { value: T; label: string }[];
  value: T;
  onChange: (v: T) => void;
}) {
  return (
    <div className="inline-flex rounded-lg border border-slate-200 bg-white p-0.5">
      {options.map((opt) => (
        <button
          key={opt.value}
          type="button"
          onClick={() => onChange(opt.value)}
          className={`rounded-md px-2.5 py-1 text-xs font-medium transition ${
            value === opt.value
              ? "bg-slate-900 text-white"
              : "text-slate-600 hover:text-slate-900"
          }`}
        >
          {opt.label}
        </button>
      ))}
    </div>
  );
}
