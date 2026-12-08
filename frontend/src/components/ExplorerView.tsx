import { useEffect, useMemo, useState } from "react";
import { AlertTriangle, Code2, FileCode2, Search } from "lucide-react";
import { api } from "../api";
import type { FileDetailResponse, FileSummary, SymbolRecord } from "../types";

interface ExplorerViewProps {
  onInspectSymbol: (sym: SymbolRecord) => void;
  onInspectFile: (path: string, line?: number) => void;
  onOpenGraph: (symbolId: string) => void;
}

const FILTER_LABELS: Record<"all" | "parsed" | "opaque" | "entries", string> = {
  all: "All",
  parsed: "Analyzed",
  opaque: "Summarized",
  entries: "Starting Points",
};

export function ExplorerView({
  onInspectSymbol,
  onInspectFile,
  onOpenGraph,
}: ExplorerViewProps) {
  const [files, setFiles] = useState<FileSummary[]>([]);
  const [filterText, setFilterText] = useState("");
  const [filterMode, setFilterMode] = useState<"all" | "parsed" | "opaque" | "entries">(
    "all"
  );
  const [selectedPath, setSelectedPath] = useState<string | null>(null);
  const [detail, setDetail] = useState<FileDetailResponse | null>(null);
  const [sigQuery, setSigQuery] = useState("");
  const [sigMode, setSigMode] = useState<"substring" | "prefix">("substring");
  const [sigResults, setSigResults] = useState<SymbolRecord[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .files()
      .then((res) => {
        setFiles(res.files);
        if (res.files.length > 0 && !selectedPath) {
          setSelectedPath(res.files[0].path);
        }
      })
      .catch((err: Error) => setError(err.message));
  }, []);

  useEffect(() => {
    if (!selectedPath) return;
    api
      .fileDetail(selectedPath)
      .then(setDetail)
      .catch((err: Error) => setError(err.message));
  }, [selectedPath]);

  useEffect(() => {
    if (!sigQuery.trim()) {
      setSigResults(null);
      return;
    }
    const timer = setTimeout(() => {
      api
        .signatures(sigQuery.trim(), sigMode)
        .then((res) => setSigResults(res.matches))
        .catch(() => setSigResults([]));
    }, 180);
    return () => clearTimeout(timer);
  }, [sigQuery, sigMode]);

  const filteredFiles = useMemo(() => {
    const q = filterText.trim().toLowerCase();
    return files.filter((f) => {
      if (q && !f.path.toLowerCase().includes(q)) return false;
      if (filterMode === "parsed" && f.opaque) return false;
      if (filterMode === "opaque" && !f.opaque) return false;
      if (filterMode === "entries" && f.entry_count === 0) return false;
      return true;
    });
  }, [files, filterText, filterMode]);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2 rounded-[10px] border border-[var(--border)] bg-[var(--bg-card)] p-3">
        <div className="relative min-w-60 flex-1">
          <label htmlFor="explorer-sig-search" className="sr-only">
            Search function and class signatures
          </label>
          <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-[var(--text-muted)]" />
          <input
            id="explorer-sig-search"
            name="explorer-sig-search"
            type="text"
            value={sigQuery}
            onChange={(e) => setSigQuery(e.target.value)}
            placeholder="Search functions, classes, and signatures across the project (case-sensitive)..."
            className="w-full rounded-[5px] border border-[var(--border)] bg-[var(--code-bg)] py-1.5 pl-9 pr-3 font-mono text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--border-strong)] focus:outline-none"
          />
        </div>
        <select
          id="explorer-sig-mode"
          name="explorer-sig-mode"
          value={sigMode}
          onChange={(e) => setSigMode(e.target.value as "substring" | "prefix")}
          className="rounded-[5px] border border-[var(--border)] bg-[var(--code-bg)] px-3 py-1.5 text-xs font-medium text-[var(--text-primary)]"
        >
          <option value="substring">Substring</option>
          <option value="prefix">Prefix</option>
        </select>
        {sigResults !== null && (
          <button
            onClick={() => setSigQuery("")}
            className="rounded-[5px] border border-[var(--border)] px-3 py-1.5 text-xs font-medium text-[var(--text-secondary)] hover:bg-[var(--bg-muted)]"
          >
            Clear ({sigResults.length})
          </button>
        )}
      </div>

      {error && (
        <div className="rounded-[6px] border border-[var(--danger)]/30 bg-[var(--danger-faint)] p-3 text-xs text-[var(--danger)]">
          {error}
        </div>
      )}

      {sigResults !== null ? (
        <div className="rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-5">
          <h3 className="text-sm font-semibold text-[var(--text-primary)]">
            Signature Matches ({sigResults.length})
          </h3>
          <div className="mt-3 max-h-[65vh] space-y-2 overflow-y-auto">
            {sigResults.length === 0 ? (
              <p className="text-xs text-[var(--text-muted)]">No signatures matched.</p>
            ) : (
              sigResults.map((sym) => (
                <div
                  key={sym.id}
                  className="flex items-center justify-between gap-3 rounded-[6px] border border-[var(--border)] bg-[var(--code-bg)] px-3 py-2"
                >
                  <button
                    onClick={() => onInspectSymbol(sym)}
                    className="min-w-0 flex-1 text-left"
                  >
                    <div className="truncate font-mono text-xs font-semibold text-[var(--text-primary)]">
                      {sym.signature}
                    </div>
                    <div className="mt-0.5 truncate font-mono text-[11px] text-[var(--text-muted)]">
                      {sym.id} (line {sym.line})
                    </div>
                  </button>
                  <button
                    onClick={() => onOpenGraph(sym.id)}
                    className="shrink-0 rounded-[4px] border border-[var(--ochre-border)] bg-[var(--ochre-faint)] px-2.5 py-1 font-mono text-xs font-semibold text-[var(--ochre)] hover:opacity-85"
                  >
                    Graph
                  </button>
                </div>
              ))
            )}
          </div>
        </div>
      ) : (
        <div className="grid gap-4 lg:grid-cols-12">
          {/* File list */}
          <div className="flex h-[calc(100vh-14rem)] flex-col rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] lg:col-span-4">
            <div className="space-y-2 border-b border-[var(--border)] bg-[var(--bg-muted)] p-3">
              <input
                id="explorer-file-filter"
                name="explorer-file-filter"
                type="text"
                value={filterText}
                onChange={(e) => setFilterText(e.target.value)}
                placeholder="Filter file paths..."
                className="w-full rounded-[5px] border border-[var(--border)] bg-[var(--bg-card)] px-3 py-1.5 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--border-strong)] focus:outline-none"
              />
              <div className="flex flex-wrap gap-1">
                {(["all", "parsed", "opaque", "entries"] as const).map((m) => (
                  <button
                    key={m}
                    type="button"
                    onClick={() => setFilterMode(m)}
                    className={`rounded-[4px] px-2 py-1 text-[11px] font-semibold ${
                      filterMode === m
                        ? "bg-[var(--accent)] text-[var(--accent-fg)]"
                        : "border border-[var(--border)] bg-[var(--bg-card)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                    }`}
                  >
                    {FILTER_LABELS[m]}
                  </button>
                ))}
              </div>
            </div>
            <div className="flex-1 space-y-1 overflow-y-auto p-2">
              {filteredFiles.map((file) => (
                <button
                  key={file.id}
                  onClick={() => setSelectedPath(file.path)}
                  className={`flex w-full items-center justify-between gap-2 rounded-[5px] px-2.5 py-2 text-left text-xs transition ${
                    selectedPath === file.path
                      ? "bg-[var(--ochre-faint)] font-semibold text-[var(--ochre)]"
                      : "text-[var(--text-secondary)] hover:bg-[var(--bg-muted)] hover:text-[var(--text-primary)]"
                  }`}
                >
                  <div className="flex min-w-0 items-center gap-2">
                    <FileCode2 className="h-3.5 w-3.5 shrink-0 opacity-70" />
                    <span className="truncate font-mono">{file.path}</span>
                  </div>
                  <div className="flex shrink-0 items-center gap-1.5">
                    {file.opaque && (
                      <span className="rounded-[3px] border border-[var(--ochre-border)] bg-[var(--ochre-faint)] px-1.5 py-0.5 font-mono text-[10px] font-semibold text-[var(--ochre)]">
                        opaque
                      </span>
                    )}
                    <span className="font-mono text-[10px] text-[var(--text-muted)]">
                      {file.symbol_count}
                    </span>
                  </div>
                </button>
              ))}
            </div>
          </div>

          {/* File details */}
          <div className="h-[calc(100vh-14rem)] overflow-y-auto rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-5 lg:col-span-8">
            {detail ? (
              <div className="space-y-6">
                <div className="flex flex-wrap items-start justify-between gap-3 border-b border-[var(--border)] pb-4">
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="rounded-[3px] border border-[var(--border)] bg-[var(--bg-muted)] px-2 py-0.5 font-mono text-xs font-semibold text-[var(--text-primary)]">
                        {detail.file.language ?? "unknown"}
                      </span>
                      {detail.file.opaque && (
                        <span className="inline-flex items-center gap-1 rounded-[3px] border border-[var(--ochre-border)] bg-[var(--ochre-faint)] px-2 py-0.5 font-mono text-xs font-semibold text-[var(--ochre)]">
                          <AlertTriangle className="h-3 w-3" />
                          Opaque File{detail.file.reason ? ` (${detail.file.reason})` : ""}
                        </span>
                      )}
                    </div>
                    <h3 className="mt-1.5 font-mono text-base font-semibold text-[var(--text-primary)]">
                      {detail.file.path}
                    </h3>
                    <p className="mt-0.5 font-mono text-xs text-[var(--text-muted)]">
                      {detail.file.lines} lines · {detail.symbols.length} symbols ·{" "}
                      {detail.file.imports.length} imports
                    </p>
                  </div>
                  <button
                    onClick={() => onInspectFile(detail.file.path, 1)}
                    className="rounded-[5px] border border-[var(--border)] bg-[var(--bg-muted)] px-3 py-1.5 text-xs font-semibold text-[var(--text-primary)] hover:bg-[var(--bg-hover)]"
                  >
                    View Source
                  </button>
                </div>

                {/* Symbols */}
                <div>
                  <h4 className="flex items-center gap-1.5 font-mono text-[10.5px] font-semibold uppercase tracking-[0.07em] text-[var(--text-muted)]">
                    <Code2 className="h-3.5 w-3.5" />
                    Symbols ({detail.symbols.length})
                  </h4>
                  {detail.symbols.length === 0 ? (
                    <p className="mt-2 text-xs text-[var(--text-muted)]">
                      {detail.file.opaque
                        ? "Opaque Files intentionally record imports only, without symbols."
                        : "No symbols extracted in this file."}
                    </p>
                  ) : (
                    <div className="mt-2 space-y-1.5">
                      {detail.symbols.map((sym) => (
                        <div
                          key={sym.id}
                          className="flex items-center justify-between gap-2 rounded-[6px] border border-[var(--border)] bg-[var(--code-bg)] px-3 py-2"
                        >
                          <button
                            onClick={() => onInspectSymbol(sym)}
                            className="min-w-0 flex-1 text-left"
                          >
                            <div className="flex items-center gap-2">
                              <span className="rounded-[3px] border border-[var(--border)] bg-[var(--bg-card)] px-1.5 py-0.5 font-mono text-[10px] font-semibold uppercase text-[var(--text-secondary)]">
                                {sym.kind}
                              </span>
                              <span className="truncate font-mono text-xs font-semibold text-[var(--text-primary)]">
                                {sym.signature}
                              </span>
                            </div>
                            <div className="mt-0.5 font-mono text-[11px] text-[var(--text-muted)]">
                              lines {sym.line}–{sym.end_line}
                            </div>
                          </button>
                          <button
                            onClick={() => onOpenGraph(sym.id)}
                            className="shrink-0 rounded-[4px] border border-[var(--ochre-border)] bg-[var(--ochre-faint)] px-2 py-1 font-mono text-[11px] font-semibold text-[var(--ochre)] hover:opacity-85"
                          >
                            Graph
                          </button>
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                {/* Imports */}
                <div>
                  <h4 className="font-mono text-[10.5px] font-semibold uppercase tracking-[0.07em] text-[var(--text-muted)]">
                    Imports ({detail.file.imports.length})
                  </h4>
                  {detail.file.imports.length === 0 ? (
                    <p className="mt-2 text-xs text-[var(--text-muted)]">
                      No imports recorded.
                    </p>
                  ) : (
                    <div className="mt-2 overflow-hidden rounded-[8px] border border-[var(--border)]">
                      <table className="w-full text-left text-xs">
                        <thead className="border-b border-[var(--border)] bg-[var(--bg-muted)] font-mono text-[10px] font-semibold uppercase tracking-[0.07em] text-[var(--text-muted)]">
                          <tr>
                            <th className="px-3 py-2">Module</th>
                            <th className="px-3 py-2">Names</th>
                            <th className="px-3 py-2">Resolved</th>
                            <th className="px-3 py-2">Line</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-[var(--border)] bg-[var(--bg-card)] font-mono">
                          {detail.file.imports.map((imp, idx) => (
                            <tr key={idx} className="hover:bg-[var(--bg-muted)]">
                              <td className="px-3 py-2 font-medium text-[var(--text-primary)]">
                                {imp.module}
                              </td>
                              <td className="px-3 py-2 text-[var(--text-secondary)]">
                                {imp.names.length ? imp.names.join(", ") : "—"}
                              </td>
                              <td className="px-3 py-2">
                                {imp.resolved ? (
                                  <button
                                    onClick={() =>
                                      setSelectedPath(imp.resolved!.replace(/^file:/, ""))
                                    }
                                    className="font-semibold text-[var(--ochre)] hover:underline"
                                  >
                                    {imp.resolved}
                                  </button>
                                ) : (
                                  <span className="text-[var(--text-muted)]">external</span>
                                )}
                              </td>
                              <td className="px-3 py-2 text-[var(--text-muted)]">
                                {imp.line}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>

                {/* Intra-file data flow */}
                {detail.data_flow.length > 0 && (
                  <div>
                    <h4 className="font-mono text-[10.5px] font-semibold uppercase tracking-[0.07em] text-[var(--text-muted)]">
                      Intra-file Data Flow ({detail.data_flow.length})
                    </h4>
                    <div className="mt-2 space-y-1.5 font-mono text-xs">
                      {detail.data_flow.map((flow, idx) => (
                        <div
                          key={idx}
                          className="rounded-[6px] border border-[var(--border)] bg-[var(--code-bg)] px-3 py-2 text-[var(--text-secondary)]"
                        >
                          <span className="text-[var(--text-muted)]">:{flow.line}</span>{" "}
                          <span className="font-semibold text-[var(--text-primary)]">
                            {flow.caller.split("#")[1]}
                          </span>{" "}
                          →{" "}
                          <span className="font-semibold text-[var(--ochre)]">
                            {flow.callee.split("#")[1]}
                          </span>
                          <span className="text-[var(--text-muted)]">
                            ({flow.arguments.join(", ")})
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            ) : (
              <div className="text-xs text-[var(--text-muted)]">
                Select a file to inspect.
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
