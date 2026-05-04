import { useState } from "react";
import { RunView } from "./components/RunView";
import { StartForm } from "./components/StartForm";

export default function App() {
  const [runId, setRunId] = useState<string | null>(null);

  return (
    <div className="min-h-full bg-gradient-to-br from-slate-50 via-white to-slate-100 text-slate-900">
      <header className="border-b border-slate-200/70 bg-white/60 backdrop-blur">
        <div className="mx-auto flex max-w-5xl items-center justify-between px-6 py-3">
          <div className="flex items-center gap-2">
            <div className="grid h-7 w-7 place-items-center rounded-md bg-slate-900 text-xs font-semibold text-white">
              SD
            </div>
            <span className="text-sm font-semibold tracking-tight">
              Multi-Agent SDLC
            </span>
          </div>
          <span className="text-xs text-slate-500">Thesis demo</span>
        </div>
      </header>
      <main className="mx-auto max-w-5xl px-6 py-8">
        {runId ? (
          <RunView runId={runId} onReset={() => setRunId(null)} />
        ) : (
          <StartForm onStarted={setRunId} />
        )}
      </main>
    </div>
  );
}
