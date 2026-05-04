import { useEffect, useState } from "react";
import { fetchArtifacts, type Artifacts } from "../api";

type Props = { project: string; githubUrl?: string | null };

export function ArtifactsPanel({ project, githubUrl }: Props) {
  const [data, setData] = useState<Artifacts | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetchArtifacts(project)
      .then(setData)
      .catch((e) => setError(e instanceof Error ? e.message : String(e)));
  }, [project]);

  if (error) {
    return (
      <div className="rounded-xl border border-slate-200 bg-white p-4 text-sm text-red-600 shadow-sm">
        Could not load artifacts: {error}
      </div>
    );
  }
  if (!data) {
    return (
      <div className="rounded-xl border border-slate-200 bg-white p-4 text-sm text-slate-500 shadow-sm">
        Loading artifacts…
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-3 rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-base font-semibold text-slate-900">Final delivery</h2>
        <div className="flex flex-wrap items-center gap-2">
          {githubUrl && (
            <a
              href={githubUrl}
              target="_blank"
              rel="noreferrer"
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 shadow-sm hover:bg-slate-50"
            >
              Open GitHub repo ↗
            </a>
          )}
          {data.tar.available && data.tar.url && (
            <a
              href={data.tar.url}
              className="rounded-lg bg-slate-900 px-3 py-1.5 text-sm font-medium text-white shadow-sm hover:bg-slate-800"
            >
              Download image ({formatSize(data.tar.size)})
            </a>
          )}
        </div>
      </div>
      {data.report ? (
        <pre className="max-h-[40vh] overflow-y-auto whitespace-pre-wrap rounded-lg border border-slate-200 bg-slate-50 p-3 font-mono text-[13px] text-slate-800">
          {data.report}
        </pre>
      ) : (
        <p className="text-sm text-slate-500">
          No deployment report yet. {data.tar.available
            ? "Tar is built but the report is missing — odd."
            : "The run probably ended before DevOps deployed."}
        </p>
      )}
    </div>
  );
}

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}
