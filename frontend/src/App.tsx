import { useEffect, useState } from "react";
import { fetchRun } from "./api";
import { RunView } from "./components/RunView";
import { StandardsModal } from "./components/StandardsModal";
import { StartForm } from "./components/StartForm";

export default function App() {
  const [runId, setRunId] = useState<string | null>(null);
  const [runActiveProject, setRunActiveProject] = useState<string | null>(null);
  const [formProject, setFormProject] = useState<string | null>(null);
  const [standardsOpen, setStandardsOpen] = useState(false);

  useEffect(() => {
    if (!runId) {
      setRunActiveProject(null);
      return;
    }
    fetchRun(runId).then((r) => setRunActiveProject(r.project_name)).catch(console.error);
  }, [runId]);

  // Prefer the running run's project; fall back to whatever is selected
  // in the start form so the Standards modal preselects it before kickoff.
  const activeProject = runActiveProject ?? formProject;

  return (
    <div className="min-h-full bg-gradient-to-br from-slate-50 via-white to-slate-100 text-slate-900">
      <header className="border-b border-slate-200/70 bg-white/60 backdrop-blur">
        <div className="mx-auto flex max-w-5xl items-center justify-between px-6 py-3">
          <div className="flex items-center gap-2">
            <div className="grid h-7 w-7 place-items-center rounded-md bg-slate-900 text-xs font-semibold text-white">
              SD
            </div>
            <span className="text-sm font-semibold tracking-tight">Multi-Agent SDLC</span>
          </div>
          <div className="flex items-center gap-3">
            <button
              onClick={() => setStandardsOpen(true)}
              className="rounded-md px-2.5 py-1 text-xs font-medium text-slate-600 hover:bg-slate-100 hover:text-slate-900"
            >
              Standards
            </button>
            <span className="text-xs text-slate-500">MUNI</span>
          </div>
        </div>
      </header>
      <main className="mx-auto max-w-5xl px-6 py-8">
        {runId ? (
          <RunView runId={runId} onReset={() => setRunId(null)} />
        ) : (
          <StartForm onStarted={setRunId} onProjectChange={setFormProject} />
        )}
      </main>
      {standardsOpen && (
        <StandardsModal
          onClose={() => setStandardsOpen(false)}
          initialProject={activeProject}
        />
      )}
    </div>
  );
}
