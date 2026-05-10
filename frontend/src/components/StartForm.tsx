import { useEffect, useState } from "react";
import { checkProject, fetchProjects, startRun, type Mode, type ProjectCheck } from "../api";

type ProjectKind = "new" | "existing";
type Props = {
  onStarted: (runId: string) => void;
  onProjectChange?: (name: string | null) => void;
};

export function StartForm({ onStarted, onProjectChange }: Props) {
  const [kind, setKind] = useState<ProjectKind>("new");
  const [mode, setMode] = useState<Mode>("local");
  const [projectName, setProjectName] = useState("");
  const [requirement, setRequirement] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [knownProjects, setKnownProjects] = useState<string[] | null>(null);
  const [check, setCheck] = useState<ProjectCheck | null>(null);

  useEffect(() => {
    if (kind !== "existing") return;
    fetchProjects()
      .then(setKnownProjects)
      .catch((e) => console.error("fetchProjects:", e));
  }, [kind]);

  useEffect(() => {
    const name = projectName.trim();
    onProjectChange?.(name || null);
    if (!name) {
      setCheck(null);
      return;
    }
    let cancelled = false;
    const t = setTimeout(() => {
      checkProject(name, mode)
        .then((r) => {
          if (!cancelled) setCheck(r);
        })
        .catch(() => {
          if (!cancelled) setCheck(null);
        });
    }, 250);
    return () => {
      cancelled = true;
      clearTimeout(t);
    };
  }, [projectName, mode, onProjectChange]);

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

  const hint = renderHint(kind, mode, check);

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
          onChange={(v) => {
            setKind(v as ProjectKind);
            setProjectName("");
            setCheck(null);
          }}
        />

        <label className="mt-5 flex flex-col gap-1">
          <span className="text-sm font-medium text-slate-700">Project name</span>
          {kind === "existing" ? (
            knownProjects === null ? (
              <input
                disabled
                value="Loading…"
                className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-400"
              />
            ) : knownProjects.length === 0 ? (
              <div className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm text-amber-800">
                No previous projects found. Start a new one instead.
              </div>
            ) : (
              <select
                required
                value={projectName}
                onChange={(e) => setProjectName(e.target.value)}
                className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm shadow-inner outline-none focus:border-slate-900 focus:ring-2 focus:ring-slate-900/10"
              >
                <option value="" disabled>
                  Select a project…
                </option>
                {knownProjects.map((p) => (
                  <option key={p} value={p}>
                    {p}
                  </option>
                ))}
              </select>
            )
          ) : (
            <input
              required
              value={projectName}
              onChange={(e) => setProjectName(e.target.value)}
              placeholder="my-todo-api"
              className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm shadow-inner outline-none focus:border-slate-900 focus:ring-2 focus:ring-slate-900/10"
            />
          )}
          {hint && <span className={`text-xs ${hint.tone}`}>{hint.text}</span>}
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
          disabled={submitting || (kind === "existing" && !projectName)}
          className="mt-6 w-full rounded-lg bg-slate-900 px-4 py-2.5 text-sm font-medium text-white shadow-sm transition hover:bg-slate-800 disabled:opacity-50"
        >
          {submitting ? "Starting…" : kind === "existing" ? "Continue project" : "Start build"}
        </button>
      </form>
    </div>
  );
}

function renderHint(
  kind: ProjectKind,
  mode: Mode,
  check: ProjectCheck | null,
): { text: string; tone: string } | null {
  if (!check) {
    return kind === "new"
      ? { text: "Pick a memorable name — you can continue this project later.", tone: "text-slate-500" }
      : null;
  }

  if (mode === "integrated") {
    if (check.github_exists === true) {
      return { text: "✓ GitHub repo found — agents will reuse it.", tone: "text-emerald-700" };
    }
    if (check.github_exists === false) {
      return { text: "+ GitHub repo will be created on first push.", tone: "text-slate-500" };
    }
    return { text: "GitHub status unknown (no token, network error, or owner not set).", tone: "text-slate-500" };
  }

  if (check.has_local) {
    return { text: "✓ Prior local artifacts found — agents will inherit memory and standards.", tone: "text-emerald-700" };
  }
  return { text: "No prior local artifacts — first run for this name.", tone: "text-slate-500" };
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
