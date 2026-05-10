import { useEffect, useState } from "react";
import { fetchStandards, saveStandards, type StandardsResponse } from "../api";

type Props = {
  onClose: () => void;
  initialProject?: string | null;
};

export function StandardsModal({ onClose, initialProject }: Props) {
  const project = initialProject ?? null;
  const [data, setData] = useState<StandardsResponse | null>(null);
  const [content, setContent] = useState<string>("");
  const [original, setOriginal] = useState<string>("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setError(null);
    setData(null);
    fetchStandards(project ?? undefined)
      .then((r) => {
        setData(r);
        setContent(r.content);
        setOriginal(r.content);
      })
      .catch((e) => setError(e instanceof Error ? e.message : String(e)));
  }, [project]);

  const dirty = content !== original;
  const locked = !!data?.locked;

  async function handleSave() {
    setSaving(true);
    setError(null);
    try {
      const r = await saveStandards(content, project ?? undefined);
      setData(r);
      setOriginal(r.content);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  }

  const headline = project
    ? `Project constitution · ${project}`
    : "Default constitution template";
  const subhead = project
    ? "The standards the agents read for this project."
    : "Edits to the default apply to every new project that does not have its own constitution.";

  return (
    <div className="fixed inset-0 z-10 grid place-items-center bg-slate-900/40 p-4 backdrop-blur-sm">
      <div className="flex h-[80vh] w-full max-w-3xl flex-col rounded-xl border border-slate-200 bg-white shadow-xl">
        <header className="flex items-start justify-between border-b border-slate-200 px-5 py-3">
          <div>
            <h2 className="text-base font-semibold text-slate-900">{headline}</h2>
            <p className="text-xs text-slate-500">{subhead}</p>
          </div>
          <div className="flex items-center gap-2">
            {locked && (
              <span className="rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-medium uppercase tracking-wide text-amber-800">
                Locked
              </span>
            )}
            <button
              onClick={onClose}
              className="rounded-md p-1 text-slate-500 hover:bg-slate-100 hover:text-slate-900"
              aria-label="Close"
            >
              ✕
            </button>
          </div>
        </header>

        <div className="flex flex-1 flex-col gap-2 overflow-hidden p-5">
          {locked && (
            <div className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
              This project's constitution is locked. The standards were stored at first
              save and the agents read them from then on; editing after the fact would
              risk contradicting the repository state already produced. To use different
              standards, start a new project.
            </div>
          )}
          {data === null && !error ? (
            <div className="text-sm text-slate-500">Loading…</div>
          ) : error ? (
            <div className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">
              {error}
            </div>
          ) : (
            <textarea
              value={content}
              onChange={(e) => setContent(e.target.value)}
              spellCheck={false}
              readOnly={locked}
              className={`h-full w-full resize-none rounded-lg border p-3 font-mono text-sm shadow-inner outline-none ${
                locked
                  ? "border-slate-200 bg-slate-100 text-slate-700"
                  : "border-slate-300 bg-slate-50 focus:border-slate-900 focus:ring-2 focus:ring-slate-900/10"
              }`}
            />
          )}
        </div>

        <footer className="flex items-center justify-between border-t border-slate-200 px-5 py-3">
          <span className="text-xs text-slate-500">
            {error ? (
              <span className="text-red-600">{error}</span>
            ) : locked ? (
              "Read-only"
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
              disabled={!dirty || saving || locked}
              className="rounded-lg bg-slate-900 px-3 py-1.5 text-sm font-medium text-white shadow-sm hover:bg-slate-800 disabled:opacity-50"
            >
              {saving ? "Saving…" : project ? "Save for project" : "Save default"}
            </button>
          </div>
        </footer>
      </div>
    </div>
  );
}
