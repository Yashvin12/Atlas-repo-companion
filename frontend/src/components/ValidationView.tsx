import { useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, RefreshCw, ShieldCheck, XCircle } from "lucide-react";
import { api } from "../api";
import type { CheckReport } from "../types";

interface ValidationViewProps {
  onRebuild: () => Promise<void>;
  busyAction: string | null;
}

const GATE_DESCRIPTIONS: Record<string, string> = {
  paths: "Checks that every file recorded in the code map still exists on disk.",
  signatures:
    "Checks whether any function or class signature changed since the last scan.",
  triggers:
    "Checks that every Skill guide file has a valid one-line Trigger header.",
  drift:
    "Checks that CODEMAP.md and Graph Shards match the latest source files.",
};

export function ValidationView({ onRebuild, busyAction }: ValidationViewProps) {
  const [report, setReport] = useState<CheckReport | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const runCheck = () => {
    setLoading(true);
    setError(null);
    api
      .check()
      .then(setReport)
      .catch((err: Error) => setError(err.message))
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    runCheck();
  }, []);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-5">
        <div className="flex items-center gap-3">
          <div
            className={`flex h-10 w-10 items-center justify-center rounded-[8px] border ${
              report?.ok
                ? "border-[var(--success)]/30 bg-[var(--success-faint)] text-[var(--success)]"
                : "border-[var(--danger)]/30 bg-[var(--danger-faint)] text-[var(--danger)]"
            }`}
          >
            <ShieldCheck className="h-5 w-5" />
          </div>
          <div>
            <h1 className="text-base font-semibold text-[var(--text-primary)]">
              Health &amp; Accuracy Checks (<code className="font-mono text-xs">atlas check</code>)
            </h1>
            <p className="mt-0.5 text-xs leading-relaxed text-[var(--text-secondary)]">
              {report?.ok
                ? "All 4 automated checks passed — the code map matches the current files."
                : "One or more checks detected changes since the last scan. Refresh the map to sync."}
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <button
            onClick={runCheck}
            disabled={loading}
            className="inline-flex items-center gap-1.5 rounded-[5px] border border-[var(--border)] bg-[var(--bg-muted)] px-3 py-1.5 text-xs font-semibold text-[var(--text-primary)] hover:bg-[var(--bg-hover)]"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            Re-run Check
          </button>
          <button
            onClick={async () => {
              await onRebuild();
              runCheck();
            }}
            disabled={busyAction !== null}
            className="inline-flex items-center gap-1.5 rounded-[5px] bg-[var(--accent)] px-3 py-1.5 text-xs font-semibold text-[var(--accent-fg)] hover:bg-[var(--accent-hover)] disabled:opacity-50"
          >
            {busyAction === "build" ? "Rebuilding..." : "Rebuild Graph"}
          </button>
        </div>
      </div>

      {error && (
        <div className="rounded-[6px] border border-[var(--danger)]/30 bg-[var(--danger-faint)] p-3 text-xs text-[var(--danger)]">
          {error}
        </div>
      )}

      {report && (
        <div className="space-y-4">
          {report.gates.map((gate) => {
            const Icon =
              gate.status === "pass"
                ? CheckCircle2
                : gate.status === "warn"
                ? AlertTriangle
                : XCircle;
            const color =
              gate.status === "pass"
                ? "text-[var(--success-fg)]"
                : gate.status === "warn"
                ? "text-[var(--warn)]"
                : "text-[var(--danger)]";
            return (
              <div
                key={gate.id}
                className="rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-5"
              >
                <div className="flex items-start justify-between gap-3">
                  <div className="flex items-start gap-2.5">
                    <Icon className={`mt-0.5 h-4 w-4 shrink-0 ${color}`} aria-hidden="true" />
                    <div>
                      <h2 className="text-sm font-semibold text-[var(--text-primary)]">
                        {gate.label}
                      </h2>
                      <p className="mt-0.5 text-xs text-[var(--text-secondary)]">
                        {GATE_DESCRIPTIONS[gate.id] ?? ""}
                      </p>
                    </div>
                  </div>
                  <span className={`shrink-0 font-mono text-xs font-semibold uppercase ${color}`}>
                    {gate.status}
                  </span>
                </div>

                {gate.warnings && gate.warnings.length > 0 && (
                  <div className="mt-3 space-y-1">
                    {gate.warnings.map((w, idx) => (
                      <div
                        key={idx}
                        className="rounded-[6px] border border-[var(--warn)]/30 bg-[var(--warn-faint)] px-3 py-2 text-xs text-[var(--warn)]"
                      >
                        {w}
                      </div>
                    ))}
                  </div>
                )}

                {gate.findings.length > 0 && (
                  <div className="mt-3 space-y-2">
                    {gate.findings.map((finding, idx) => (
                      <div
                        key={idx}
                        className="rounded-[6px] border border-[var(--danger)]/30 bg-[var(--danger-faint)] p-3 text-xs"
                      >
                        <div className="font-mono font-semibold text-[var(--danger)]">
                          {finding.message}
                        </div>
                        {finding.recorded_signature && finding.current_signature && (
                          <div className="mt-2 grid gap-2 font-mono text-[11px] sm:grid-cols-2">
                            <div className="rounded-[4px] border border-[var(--danger)]/30 bg-[var(--bg-card)] p-2 text-[var(--danger)]">
                              <div className="text-[10px] font-semibold uppercase">
                                Recorded
                              </div>
                              {finding.recorded_signature}
                            </div>
                            <div className="rounded-[4px] border border-[var(--success)]/30 bg-[var(--success-faint)] p-2 text-[var(--success-fg)]">
                              <div className="text-[10px] font-semibold uppercase">
                                Current Source
                              </div>
                              {finding.current_signature}
                            </div>
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
