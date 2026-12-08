import { useEffect, useRef, useState } from "react";
import { ArrowRight, Code2, FileCode2, GitFork, X } from "lucide-react";
import { api } from "../api";
import type { SourceSliceResponse, SymbolRecord } from "../types";

interface SymbolDrawerProps {
  symbol: SymbolRecord | null;
  filePath: string | null;
  highlightLine?: number;
  onClose: () => void;
  onTraceSymbol: (symbolId: string, direction: "callees" | "callers") => void;
}

export function SymbolDrawer({
  symbol,
  filePath,
  highlightLine,
  onClose,
  onTraceSymbol,
}: SymbolDrawerProps) {
  const targetPath = symbol?.path ?? filePath;
  const [slice, setSlice] = useState<SourceSliceResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const highlightRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!targetPath) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [targetPath, onClose]);

  useEffect(() => {
    if (!targetPath) {
      setSlice(null);
      return;
    }
    const center = symbol?.line ?? highlightLine ?? 1;
    const start = Math.max(1, center - 15);
    const end = symbol ? Math.max(symbol.end_line + 15, start + 60) : start + 80;
    let cancelled = false;
    setLoading(true);
    setError(null);
    api
      .source(targetPath, start, end)
      .then((res) => {
        if (!cancelled) setSlice(res);
      })
      .catch((err: Error) => {
        if (!cancelled) setError(err.message);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [targetPath, symbol?.id, symbol?.line, symbol?.end_line, highlightLine]);

  useEffect(() => {
    if (slice && highlightRef.current) {
      highlightRef.current.scrollIntoView({ block: "center", behavior: "smooth" });
    }
  }, [slice]);

  if (!targetPath) return null;

  const activeStart = symbol?.line ?? highlightLine;
  const activeEnd = symbol?.end_line ?? highlightLine;

  return (
    <aside className="fixed inset-y-0 right-0 z-50 flex w-full max-w-xl flex-col border-l border-[var(--border)] bg-[var(--bg-card)] shadow-2xl">
      <div className="flex items-start justify-between gap-3 border-b border-[var(--border)] bg-[var(--bg-muted)] px-5 py-4">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <span className="rounded-[3px] border border-[var(--ochre-border)] bg-[var(--ochre-faint)] px-2 py-0.5 font-mono text-[10.5px] font-semibold uppercase text-[var(--ochre)]">
              {symbol ? symbol.kind : "file"}
            </span>
            {symbol?.exported && (
              <span className="rounded-[3px] border border-[var(--success)]/30 bg-[var(--success-faint)] px-2 py-0.5 font-mono text-[10.5px] font-semibold uppercase text-[var(--success-fg)]">
                exported
              </span>
            )}
          </div>
          <h3 className="mt-1.5 truncate font-mono text-sm font-semibold text-[var(--text-primary)]">
            {symbol ? symbol.qualified_name : targetPath}
          </h3>
          <p className="mt-0.5 truncate font-mono text-xs text-[var(--text-muted)]">
            {symbol ? symbol.id : targetPath}
          </p>
        </div>
        <button
          onClick={onClose}
          className="rounded-[5px] border border-[var(--border)] bg-[var(--bg-card)] p-1.5 text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
          aria-label="Close inspector"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      <div className="flex-1 space-y-5 overflow-y-auto p-5">
        {symbol && (
          <div className="space-y-3">
            <div>
              <div className="font-mono text-[10px] font-semibold uppercase tracking-[0.08em] text-[var(--text-muted)]">
                Signature
              </div>
              <pre className="mt-1.5 overflow-x-auto rounded-[6px] border border-[var(--code-border)] bg-[var(--code-bg)] p-3 font-mono text-xs font-medium text-[var(--text-primary)]">
                {symbol.signature}
              </pre>
            </div>

            {symbol.decorators.length > 0 && (
              <div>
                <div className="font-mono text-[10px] font-semibold uppercase tracking-[0.08em] text-[var(--text-muted)]">
                  Decorators
                </div>
                <div className="mt-1.5 flex flex-wrap gap-1.5">
                  {symbol.decorators.map((dec, idx) => (
                    <span
                      key={idx}
                      className="rounded-[4px] border border-[var(--warn)]/30 bg-[var(--warn-faint)] px-2 py-0.5 font-mono text-xs text-[var(--warn)]"
                    >
                      {dec}
                    </span>
                  ))}
                </div>
              </div>
            )}

            <div className="flex flex-wrap gap-2 pt-1">
              <button
                onClick={() => onTraceSymbol(symbol.id, "callees")}
                className="inline-flex items-center gap-1.5 rounded-[5px] bg-[var(--accent)] px-3 py-1.5 text-xs font-semibold text-[var(--accent-fg)] hover:bg-[var(--accent-hover)]"
              >
                <GitFork className="h-3.5 w-3.5" />
                Trace Callees
                <ArrowRight className="h-3 w-3" />
              </button>
              <button
                onClick={() => onTraceSymbol(symbol.id, "callers")}
                className="inline-flex items-center gap-1.5 rounded-[5px] border border-[var(--border)] bg-[var(--bg-card)] px-3 py-1.5 text-xs font-semibold text-[var(--text-primary)] hover:bg-[var(--bg-muted)]"
              >
                <Code2 className="h-3.5 w-3.5" />
                Trace Callers
              </button>
            </div>
          </div>
        )}

        <div>
          <div className="mb-2 flex items-center justify-between">
            <div className="flex items-center gap-1.5 font-mono text-[10px] font-semibold uppercase tracking-[0.08em] text-[var(--text-muted)]">
              <FileCode2 className="h-3.5 w-3.5" />
              Source ({targetPath})
            </div>
            {slice && (
              <span className="font-mono text-[11px] text-[var(--text-muted)]">
                lines {slice.start_line}–{slice.end_line} / {slice.total_lines}
              </span>
            )}
          </div>

          {loading && (
            <div className="rounded-[6px] border border-[var(--border)] bg-[var(--code-bg)] p-4 text-xs text-[var(--text-muted)]">
              Loading source slice...
            </div>
          )}
          {error && (
            <div className="rounded-[6px] border border-[var(--danger)]/30 bg-[var(--danger-faint)] p-3 text-xs text-[var(--danger)]">
              {error}
            </div>
          )}
          {slice && !loading && !error && (
            <div className="overflow-x-auto rounded-[8px] border border-[var(--code-border)] bg-[var(--code-bg)] font-mono text-xs">
              {slice.binary ? (
                <div className="p-4 text-[var(--text-muted)]">Binary file preview unavailable.</div>
              ) : (
                slice.content.split("\n").map((lineText, index) => {
                  const lineNum = slice.start_line + index;
                  const isHighlighted =
                    activeStart !== undefined &&
                    activeEnd !== undefined &&
                    lineNum >= activeStart &&
                    lineNum <= activeEnd;
                  const isFirstHighlight = isHighlighted && lineNum === activeStart;
                  return (
                    <div
                      key={lineNum}
                      ref={isFirstHighlight ? highlightRef : undefined}
                      className={`flex px-3 py-0.5 ${
                        isHighlighted
                          ? "bg-[var(--ochre-faint)] font-medium text-[var(--text-primary)]"
                          : "text-[var(--code-text)]"
                      }`}
                    >
                      <span className="w-10 shrink-0 select-none pr-3 text-right text-[var(--text-muted)]">
                        {lineNum}
                      </span>
                      <span className="whitespace-pre">{lineText || " "}</span>
                    </div>
                  );
                })
              )}
            </div>
          )}
        </div>
      </div>
    </aside>
  );
}
