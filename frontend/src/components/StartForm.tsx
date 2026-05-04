import { useState } from "react";
import { startRun, type Mode } from "../api";

type ProjectKind = "new" | "existing";
type Props = { onStarted: (runId: string) => void };

export function StartForm({ onStarted }: Props) {
  const [kind, setKind] = useState<ProjectKind>("new");
  const [mode, setMode] = useState<Mode>("local");
  const [projectName, setProjectName] = useState("");
  const [requirement, setRequirement] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      const runId = await startRun({
        projectName: projectName.trim(),
        requirement: requirement.trim(),
        mode,
      });
      onStarted(runId);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="mx-auto max-w-2xl">
      <h1 className="mb-1 text-2xl font-semibold tracking-tight text-slate-900">
        Start a build
      </h1>
      <p className="mb-6 text-sm text-slate-500">
        A team of agents will turn your requirement into shipped code, pausing for your input at risky steps.
      </p>

      <form
        onSubmit={handleSubmit}
        className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm"
      >
        <Segmented
          options={[
            { value: "new", label: "New project" },
            { value: "existing", label: "Continue existing" },
          ]}
          value={kind}
          onChange={(v) => setKind(v as ProjectKind)}
        />

        <label className="mt-5 flex flex-col gap-1">
          <span className="text-sm font-medium text-slate-700">Project name</span>
          <input
            required
            value={projectName}
            onChange={(e) => setProjectName(e.target.value)}
            placeholder={kind === "new" ? "my-todo-api" : "my-existing-api"}
            className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm shadow-inner outline-none focus:border-slate-900 focus:ring-2 focus:ring-slate-900/10"
          />
          <span className="text-xs text-slate-500">
            {kind === "existing"
              ? "Reuses memory and (in integrated mode) the existing GitHub repo."
              : "A fresh project. Pick something memorable — you can continue it later by reusing the name."}
          </span>
        </label>

        <label className="mt-4 flex flex-col gap-1">
          <span className="text-sm font-medium text-slate-700">
            {kind === "existing" ? "What's next?" : "What do you want to build?"}
          </span>
          <textarea
            required
            value={requirement}
            onChange={(e) => setRequirement(e.target.value)}
            placeholder={
              kind === "existing"
                ? "Add pagination to the /todos endpoint."
                : "A FastAPI service with Todo CRUD…"
            }
            rows={4}
            className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm shadow-inner outline-none focus:border-slate-900 focus:ring-2 focus:ring-slate-900/10"
          />
        </label>

        <fieldset className="mt-5">
          <legend className="mb-2 text-sm font-medium text-slate-700">Mode</legend>
          <div className="grid gap-2 sm:grid-cols-2">
            <ModeCard
              selected={mode === "local"}
              onClick={() => setMode("local")}
              title="Local"
              subtitle="Sandboxed Docker build. No external services."
            />
            <ModeCard
              selected={mode === "integrated"}
              onClick={() => setMode("integrated")}
              title="Integrated"
              subtitle="Real GitHub PRs, CI, and Actions deploy."
            />
          </div>
        </fieldset>

        {error && (
          <div className="mt-4 rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-700">
            {error}
          </div>
        )}

        <button
          type="submit"
          disabled={submitting}
          className="mt-6 w-full rounded-lg bg-slate-900 px-4 py-2.5 text-sm font-medium text-white shadow-sm transition hover:bg-slate-800 disabled:opacity-50"
        >
          {submitting ? "Starting…" : kind === "existing" ? "Continue project" : "Start build"}
        </button>
      </form>
    </div>
  );
}

function Segmented<T extends string>({
  options,
  value,
  onChange,
}: {
  options: { value: T; label: string }[];
  value: T;
  onChange: (v: T) => void;
}) {
  return (
    <div className="inline-flex rounded-lg border border-slate-200 bg-slate-50 p-0.5">
      {options.map((opt) => (
        <button
          key={opt.value}
          type="button"
          onClick={() => onChange(opt.value)}
          className={`rounded-md px-3 py-1.5 text-sm transition ${
            value === opt.value
              ? "bg-white text-slate-900 shadow-sm"
              : "text-slate-500 hover:text-slate-700"
          }`}
        >
          {opt.label}
        </button>
      ))}
    </div>
  );
}

function ModeCard({
  selected,
  onClick,
  title,
  subtitle,
}: {
  selected: boolean;
  onClick: () => void;
  title: string;
  subtitle: string;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={`rounded-lg border p-3 text-left transition ${
        selected
          ? "border-slate-900 bg-slate-900/5 ring-2 ring-slate-900/10"
          : "border-slate-200 bg-white hover:border-slate-300"
      }`}
    >
      <div className="flex items-center justify-between">
        <span className="text-sm font-medium text-slate-900">{title}</span>
        {selected && (
          <span className="grid h-4 w-4 place-items-center rounded-full bg-slate-900 text-[10px] font-bold text-white">
            ✓
          </span>
        )}
      </div>
      <p className="mt-1 text-xs text-slate-500">{subtitle}</p>
    </button>
  );
}
