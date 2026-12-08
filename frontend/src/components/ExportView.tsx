import { useEffect, useState } from "react";
import {
  CheckCircle2,
  ExternalLink,
  FilePlus2,
  Package,
  RefreshCw,
  XCircle,
} from "lucide-react";
import { api } from "../api";
import type { BundleStatusResponse, OverviewResponse } from "../types";

interface ExportViewProps {
  overview: OverviewResponse;
  onExport: () => Promise<void>;
  onRebuild: () => Promise<void>;
  onInitAgents: () => Promise<boolean>;
  busyAction: string | null;
}

export function ExportView({
  overview,
  onExport,
  onRebuild,
  onInitAgents,
  busyAction,
}: ExportViewProps) {
  const [status, setStatus] = useState<BundleStatusResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = () => {
    api
      .exportStatus()
      .then(setStatus)
      .catch((err: Error) => setError(err.message));
  };

  useEffect(() => {
    load();
  }, []);

  const hasGraphAndCodemap = overview.built && overview.codemap.exists;
  const hasAgents = overview.agents.exists;
  const readyToExport = hasGraphAndCodemap && hasAgents;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-5">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-[8px] border border-[var(--border)] bg-[var(--bg-muted)] text-[var(--text-primary)]">
            <Package className="h-5 w-5" />
          </div>
          <div>
            <h1 className="text-base font-semibold text-[var(--text-primary)]">
              Shareable Offline Bundle (<code className="font-mono text-xs">atlas-bundle/</code>)
            </h1>
            <p className="mt-0.5 text-xs leading-relaxed text-[var(--text-secondary)]">
              Packages the Code Map, AI instructions, <code>llms.txt</code>, and a
              standalone offline HTML viewer — verified with SHA-256 checksums.
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {status?.viewer_exists && (
            <a
              href="/api/export/viewer"
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1.5 rounded-[5px] border border-[var(--border)] bg-[var(--bg-muted)] px-3 py-1.5 text-xs font-semibold text-[var(--text-primary)] hover:bg-[var(--bg-hover)]"
            >
              Open Offline Viewer
              <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
            </a>
          )}
          {hasGraphAndCodemap && !hasAgents && (
            <button
              type="button"
              onClick={async () => {
                setError(null);
                const created = await onInitAgents();
                if (created) {
                  await onExport();
                  load();
                }
              }}
              disabled={busyAction !== null}
              className="inline-flex items-center gap-1.5 rounded-[5px] bg-[var(--accent)] px-3 py-1.5 text-xs font-semibold text-[var(--accent-fg)] hover:bg-[var(--accent-hover)] disabled:opacity-50"
            >
              <FilePlus2 className="h-3.5 w-3.5" aria-hidden="true" />
              {busyAction === "agents-init"
                ? "Creating AGENTS.md..."
                : busyAction === "export"
                  ? "Exporting..."
                  : "Create AGENTS.md & Export"}
            </button>
          )}
          <button
            type="button"
            onClick={async () => {
              setError(null);
              await onExport();
              load();
            }}
            disabled={busyAction !== null || !readyToExport}
            title={
              readyToExport
                ? "Generate atlas-bundle/"
                : "Complete the prerequisites below before exporting"
            }
            className={`rounded-[5px] px-3 py-1.5 text-xs font-semibold disabled:cursor-not-allowed disabled:opacity-50 ${
              hasGraphAndCodemap && !hasAgents
                ? "border border-[var(--border)] bg-[var(--bg-muted)] text-[var(--text-primary)] hover:bg-[var(--bg-hover)]"
                : "bg-[var(--accent)] text-[var(--accent-fg)] hover:bg-[var(--accent-hover)]"
            }`}
          >
            {busyAction === "export" ? "Exporting..." : "Run atlas export"}
          </button>
        </div>
      </div>

      {error && (
        <div className="rounded-[6px] border border-[var(--danger)]/30 bg-[var(--danger-faint)] p-3 text-xs text-[var(--danger)]">
          {error}
        </div>
      )}

      {!readyToExport && (
        <div className="space-y-3 rounded-[12px] border border-[var(--ochre-border)] bg-[var(--ochre-faint)] p-5 text-xs">
          <div className="font-semibold text-[var(--text-primary)]">
            Prerequisites needed before <code className="font-mono">atlas export</code> can build{" "}
            <code className="font-mono">atlas-bundle/</code>
          </div>
          <div className="grid gap-3 md:grid-cols-2">
            <div className="flex items-center justify-between gap-3 rounded-[8px] border border-[var(--border)] bg-[var(--bg-card)] px-3.5 py-3">
              <div className="flex items-start gap-2.5">
                {hasGraphAndCodemap ? (
                  <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-[var(--success)]" />
                ) : (
                  <XCircle className="mt-0.5 h-4 w-4 shrink-0 text-[var(--danger)]" />
                )}
                <div>
                  <div className="font-semibold text-[var(--text-primary)]">
                    Code Graph &amp; <code className="font-mono">CODEMAP.md</code>
                  </div>
                  <div className="text-[var(--text-secondary)]">
                    {hasGraphAndCodemap
                      ? "Built and ready."
                      : "Generated automatically by atlas build."}
                  </div>
                </div>
              </div>
              {!hasGraphAndCodemap && (
                <button
                  type="button"
                  onClick={onRebuild}
                  disabled={busyAction !== null}
                  className="inline-flex shrink-0 items-center gap-1.5 rounded-[5px] bg-[var(--accent)] px-2.5 py-1.5 text-xs font-semibold text-[var(--accent-fg)] hover:bg-[var(--accent-hover)] disabled:opacity-50"
                >
                  <RefreshCw
                    className={`h-3.5 w-3.5 ${busyAction === "build" ? "animate-spin" : ""}`}
                  />
                  {busyAction === "build" ? "Building..." : "Run atlas build"}
                </button>
              )}
            </div>

            <div className="flex items-center justify-between gap-3 rounded-[8px] border border-[var(--border)] bg-[var(--bg-card)] px-3.5 py-3">
              <div className="flex items-start gap-2.5">
                {hasAgents ? (
                  <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-[var(--success)]" />
                ) : (
                  <XCircle className="mt-0.5 h-4 w-4 shrink-0 text-[var(--danger)]" />
                )}
                <div>
                  <div className="font-semibold text-[var(--text-primary)]">
                    Root <code className="font-mono">AGENTS.md</code>
                  </div>
                  <div className="text-[var(--text-secondary)]">
                    {hasAgents
                      ? "Present in repository root."
                      : "Missing — needed to generate llms.txt and bundle instructions."}
                  </div>
                </div>
              </div>
              {!hasAgents && (
                <button
                  type="button"
                  onClick={() => void onInitAgents()}
                  disabled={busyAction !== null}
                  className="inline-flex shrink-0 items-center gap-1.5 rounded-[5px] bg-[var(--accent)] px-2.5 py-1.5 text-xs font-semibold text-[var(--accent-fg)] hover:bg-[var(--accent-hover)] disabled:opacity-50"
                >
                  <FilePlus2 className="h-3.5 w-3.5" aria-hidden="true" />
                  {busyAction === "agents-init" ? "Creating..." : "Create Lean AGENTS.md"}
                </button>
              )}
            </div>
          </div>
        </div>
      )}

      {status && !status.exists && readyToExport && (
        <div className="rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-6 text-center text-xs text-[var(--text-secondary)]">
          <code>atlas-bundle/</code> has not been exported yet. All prerequisites are ready — click{" "}
          <strong>Run atlas export</strong> above to build it.
        </div>
      )}

      {status && status.exists && (
        <div className="grid gap-6 lg:grid-cols-12">
          <div className="space-y-4 rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-5 lg:col-span-6">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold text-[var(--text-primary)]">
                Bundle Manifest Verification
              </h3>
              <span
                className={`rounded-[4px] border px-2 py-0.5 font-mono text-[11px] font-semibold ${
                  status.valid_manifest && status.matches_graph_hash
                    ? "border-[var(--success)]/30 bg-[var(--success-faint)] text-[var(--success-fg)]"
                    : "border-[var(--warn)]/30 bg-[var(--warn-faint)] text-[var(--warn)]"
                }`}
              >
                {status.valid_manifest ? "SHA-256 Verified" : "Mismatch"}
              </span>
            </div>

            <div className="space-y-1.5">
              {(status.verified_files ?? []).map((f) => (
                <div
                  key={f.path}
                  className="flex items-center justify-between gap-2 rounded-[6px] border border-[var(--border)] bg-[var(--code-bg)] px-3 py-2 font-mono text-xs"
                >
                  <div className="flex min-w-0 items-center gap-2">
                    {f.verified ? (
                      <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-[var(--success)]" />
                    ) : (
                      <XCircle className="h-3.5 w-3.5 shrink-0 text-[var(--danger)]" />
                    )}
                    <span className="truncate font-medium text-[var(--text-primary)]">
                      {f.path}
                    </span>
                  </div>
                  <span className="shrink-0 text-[11px] text-[var(--text-muted)]">
                    {f.size_bytes.toLocaleString()} B
                  </span>
                </div>
              ))}
            </div>
          </div>

          <div className="space-y-4 rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-5 lg:col-span-6">
            <h3 className="text-sm font-semibold text-[var(--text-primary)]">
              Generated <code className="font-mono text-xs">llms.txt</code>
            </h3>
            {status.llms_txt ? (
              <pre className="max-h-96 overflow-auto rounded-[6px] border border-[var(--code-border)] bg-[var(--code-bg)] p-3 font-mono text-xs text-[var(--code-text)]">
                {status.llms_txt}
              </pre>
            ) : (
              <p className="text-xs text-[var(--text-muted)]">llms.txt missing.</p>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
