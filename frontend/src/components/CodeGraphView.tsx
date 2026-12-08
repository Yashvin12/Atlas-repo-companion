import { useEffect, useMemo, useState } from "react";
import {
  Background,
  Controls,
  MarkerType,
  ReactFlow,
  useReactFlow,
  type Edge,
  type Node,
} from "@xyflow/react";
import dagre from "@dagrejs/dagre";
import { GitFork, Maximize2, Minimize2, Network, Search } from "lucide-react";
import { api } from "../api";
import type {
  EntriesResponse,
  ImportGraphResponse,
  SymbolRecord,
  TraversalResponse,
} from "../types";

interface CodeGraphViewProps {
  initialSymbolId: string | null;
  isInspectorOpen?: boolean;
  onInspectSymbol: (sym: SymbolRecord) => void;
  onInspectFile: (path: string) => void;
}

function GraphAutoFit({ fitKey }: { fitKey: string }) {
  const { fitView } = useReactFlow();

  useEffect(() => {
    const timer = window.setTimeout(() => {
      fitView({ padding: 0.12, duration: 180 });
    }, 40);
    return () => window.clearTimeout(timer);
  }, [fitKey, fitView]);

  return null;
}

function layoutGraph(nodes: Node[], edges: Edge[], direction: "LR" | "TB" = "LR") {
  const g = new dagre.graphlib.Graph();
  g.setDefaultEdgeLabel(() => ({}));
  g.setGraph({ rankdir: direction, nodesep: 36, ranksep: 90 });

  for (const node of nodes) {
    g.setNode(node.id, { width: 250, height: 78 });
  }
  for (const edge of edges) {
    g.setEdge(edge.source, edge.target);
  }
  dagre.layout(g);

  return nodes.map((node) => {
    const pos = g.node(node.id);
    return {
      ...node,
      position: {
        x: (pos?.x ?? 0) - 125,
        y: (pos?.y ?? 0) - 39,
      },
    };
  });
}

export function CodeGraphView({
  initialSymbolId,
  isInspectorOpen = false,
  onInspectSymbol,
  onInspectFile,
}: CodeGraphViewProps) {
  const [mode, setMode] = useState<"calls" | "imports">("calls");
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [entries, setEntries] = useState<EntriesResponse | null>(null);
  const [symbolQuery, setSymbolQuery] = useState(initialSymbolId ?? "");
  const [direction, setDirection] = useState<"callees" | "callers" | "both">("callees");
  const [depth, setDepth] = useState<number>(2);
  const [traversal, setTraversal] = useState<TraversalResponse | null>(null);

  const [importPrefix, setImportPrefix] = useState("");
  const [includeExternal, setIncludeExternal] = useState(false);
  const [importData, setImportData] = useState<ImportGraphResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    api
      .entries()
      .then(async (res) => {
        if (cancelled) return;
        setEntries(res);
        if (symbolQuery || initialSymbolId) return;

        const ordered = [
          ...res.groups.cli,
          ...res.groups.route,
          ...res.groups.export,
        ]
          .map((e) => e.target)
          .filter((t): t is string => Boolean(t && t.startsWith("symbol:")));
        const candidates = Array.from(new Set(ordered)).slice(0, 20);
        if (candidates.length === 0) return;

        const probes = await Promise.all(
          candidates.map(async (id) => {
            try {
              const nb = await api.neighborhood(id, "callees", 1);
              return { id, count: nb.nodes.length };
            } catch {
              return { id, count: 0 };
            }
          })
        );
        if (cancelled) return;

        const best = probes.reduce((acc, cur) =>
          cur.count > acc.count ? cur : acc
        );
        setSymbolQuery(best.count > 1 ? best.id : candidates[0]);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!isFullscreen || isInspectorOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setIsFullscreen(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [isFullscreen, isInspectorOpen]);

  useEffect(() => {
    if (initialSymbolId) {
      setMode("calls");
      setSymbolQuery(initialSymbolId);
    }
  }, [initialSymbolId]);

  useEffect(() => {
    if (mode !== "calls" || !symbolQuery.trim()) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    api
      .neighborhood(symbolQuery.trim(), direction, depth)
      .then((res) => {
        if (!cancelled) setTraversal(res);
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
  }, [mode, symbolQuery, direction, depth]);

  useEffect(() => {
    if (mode !== "imports") return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    api
      .importGraph(importPrefix, includeExternal)
      .then((res) => {
        if (!cancelled) setImportData(res);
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
  }, [mode, importPrefix, includeExternal]);

  const callElements = useMemo(() => {
    if (!traversal || !traversal.found) return { nodes: [] as Node[], edges: [] as Edge[] };
    const rawNodes: Node[] = traversal.nodes.map((sym) => {
      const isRoot = sym.id === traversal.symbol?.id;
      return {
        id: sym.id,
        data: {
          label: (
            <div className="text-left">
              <div className="flex items-center justify-between gap-1">
                <span
                  className={`rounded-[3px] px-1.5 py-0.5 font-mono text-[10px] font-semibold uppercase ${
                    isRoot
                      ? "bg-[var(--ochre)] text-white"
                      : "border border-[var(--border)] bg-[var(--bg-muted)] text-[var(--text-secondary)]"
                  }`}
                >
                  {sym.kind}
                </span>
                <span className="font-mono text-[10px] text-[var(--text-muted)]">
                  depth {sym.depth ?? 0}
                </span>
              </div>
              <div className="mt-1 truncate font-mono text-xs font-semibold text-[var(--text-primary)]">
                {sym.qualified_name}
              </div>
              <div className="truncate font-mono text-[10px] text-[var(--text-muted)]">
                {sym.path}:{sym.line}
              </div>
            </div>
          ),
          symbol: sym,
        },
        position: { x: 0, y: 0 },
        style: {
          width: 250,
          background: isRoot ? "var(--ochre-faint)" : "var(--bg-card)",
          border: isRoot ? "1.5px solid var(--ochre)" : "1px solid var(--border-strong)",
          borderRadius: 8,
          padding: 10,
          color: "var(--text-primary)",
        },
      };
    });

    const edgeList =
      traversal.edges ??
      [...(traversal.caller_edges ?? []), ...(traversal.callee_edges ?? [])];

    const rawEdges: Edge[] = edgeList.map((edge, idx) => ({
      id: `${edge.from}->${edge.to}:${edge.line}:${idx}`,
      source: edge.from,
      target: edge.to,
      label: `:${edge.line}`,
      labelStyle: {
        fill: "var(--text-secondary)",
        fontSize: 10,
        fontFamily: "monospace",
        fontWeight: 600,
      },
      labelBgStyle: { fill: "var(--bg-card)", fillOpacity: 0.9 },
      style: { stroke: "var(--ochre)", strokeWidth: 1.5 },
      markerEnd: { type: MarkerType.ArrowClosed, color: "#e06c4f" },
    }));

    return { nodes: layoutGraph(rawNodes, rawEdges, "LR"), edges: rawEdges };
  }, [traversal]);

  const importElements = useMemo(() => {
    if (!importData) return { nodes: [] as Node[], edges: [] as Edge[] };
    const limitedNodes = importData.nodes.slice(0, 120);
    const allowedIds = new Set(limitedNodes.map((n) => n.id));
    const rawNodes: Node[] = limitedNodes.map((n) => ({
      id: n.id,
      data: {
        label: (
          <div className="text-left">
            <div className="flex items-center justify-between gap-1">
              <span
                className={`rounded-[3px] px-1.5 py-0.5 font-mono text-[10px] font-semibold ${
                  n.external
                    ? "bg-[var(--bg-muted)] text-[var(--text-muted)]"
                    : n.opaque
                    ? "bg-[var(--ochre-faint)] text-[var(--ochre)]"
                    : "bg-[var(--success-faint)] text-[var(--success-fg)]"
                }`}
              >
                {n.external ? "external" : n.opaque ? `${n.language} (opaque)` : n.language}
              </span>
              {!n.external && (
                <span className="font-mono text-[10px] text-[var(--text-muted)]">
                  {n.symbol_count} sym
                </span>
              )}
            </div>
            <div className="mt-1 truncate font-mono text-xs font-semibold text-[var(--text-primary)]">
              {n.label}
            </div>
            <div className="truncate font-mono text-[10px] text-[var(--text-muted)]">
              {n.path}
            </div>
          </div>
        ),
        filePath: n.external ? null : n.path,
      },
      position: { x: 0, y: 0 },
      style: {
        width: 250,
        background: n.external ? "var(--bg)" : "var(--bg-card)",
        border: n.opaque
          ? "1.5px dashed var(--ochre)"
          : n.external
          ? "1px dashed var(--border)"
          : "1px solid var(--border-strong)",
        borderRadius: 8,
        padding: 10,
        color: "var(--text-primary)",
      },
    }));

    const rawEdges: Edge[] = importData.edges
      .filter((e) => allowedIds.has(e.from) && allowedIds.has(e.to))
      .map((e, idx) => ({
        id: `${e.from}->${e.to}:${idx}`,
        source: e.from,
        target: e.to,
        style: {
          stroke: e.external ? "var(--text-muted)" : "var(--text-secondary)",
          strokeDasharray: e.external ? "4 4" : undefined,
        },
        markerEnd: {
          type: MarkerType.ArrowClosed,
          color: e.external ? "#7d8590" : "#9198a1",
        },
      }));

    return { nodes: layoutGraph(rawNodes, rawEdges, "LR"), edges: rawEdges };
  }, [importData]);

  const activeElements = mode === "calls" ? callElements : importElements;

  const entryOptions = useMemo(() => {
    if (!entries) return [];
    return [
      ...entries.groups.cli,
      ...entries.groups.route,
      ...entries.groups.export,
    ].filter((e) => e.target?.startsWith("symbol:"));
  }, [entries]);

  return (
    <div
      className={
        isFullscreen
          ? "fixed inset-0 z-40 flex flex-col gap-3 bg-[var(--bg)] p-4"
          : "flex h-[calc(100vh-9.5rem)] flex-col gap-3"
      }
    >
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-[10px] border border-[var(--border)] bg-[var(--bg-card)] px-4 py-2.5 text-xs text-[var(--text-secondary)]">
        <span>
          <strong className="font-semibold text-[var(--text-primary)]">
            Interactive Connections:
          </strong>{" "}
          {mode === "calls"
            ? "Pick a starting point or search a function to trace what it calls. Click any card to inspect its code."
            : "Shows how files import each other. Dashed borders indicate summarized (opaque) or external modules."}
        </span>
        {isFullscreen && (
          <span className="font-mono text-[11px] text-[var(--text-muted)]">
            Press Esc to exit full screen
          </span>
        )}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-[10px] border border-[var(--border)] bg-[var(--bg-card)] p-3">
        <div className="flex items-center gap-1 rounded-[6px] border border-[var(--border)] bg-[var(--bg-muted)] p-1">
          <button
            onClick={() => setMode("calls")}
            className={`inline-flex items-center gap-1.5 rounded-[4px] px-3 py-1.5 text-xs font-semibold ${
              mode === "calls"
                ? "bg-[var(--accent)] text-[var(--accent-fg)]"
                : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
            }`}
          >
            <GitFork className="h-3.5 w-3.5" />
            Call Graph
          </button>
          <button
            onClick={() => setMode("imports")}
            className={`inline-flex items-center gap-1.5 rounded-[4px] px-3 py-1.5 text-xs font-semibold ${
              mode === "imports"
                ? "bg-[var(--accent)] text-[var(--accent-fg)]"
                : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
            }`}
          >
            <Network className="h-3.5 w-3.5" />
            Module Imports
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {mode === "calls" ? (
            <>
              <select
                id="graph-entry-select"
                name="graph-entry-select"
                value={entryOptions.some((e) => e.target === symbolQuery) ? symbolQuery : ""}
                onChange={(e) => {
                  if (e.target.value) setSymbolQuery(e.target.value);
                }}
                className="max-w-52 rounded-[5px] border border-[var(--border)] bg-[var(--code-bg)] px-2.5 py-1.5 text-xs text-[var(--text-primary)]"
              >
                <option value="">Jump to Entry...</option>
                {entryOptions.map((entry) => (
                  <option key={entry.id} value={entry.target ?? ""}>
                    [{entry.kind}] {entry.name}
                  </option>
                ))}
              </select>

              <div className="relative">
                <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-[var(--text-muted)]" />
                <input
                  id="graph-symbol-input"
                  name="graph-symbol-input"
                  type="text"
                  value={symbolQuery}
                  onChange={(e) => setSymbolQuery(e.target.value)}
                  placeholder="Symbol ID, qualified name, or name"
                  className="w-60 rounded-[5px] border border-[var(--border)] bg-[var(--code-bg)] py-1.5 pl-8 pr-2.5 font-mono text-xs text-[var(--text-primary)] focus:border-[var(--border-strong)] focus:outline-none"
                />
              </div>

              <select
                id="graph-direction"
                name="graph-direction"
                aria-label="Trace direction"
                value={direction}
                onChange={(e) => setDirection(e.target.value as "callees" | "callers" | "both")}
                className="rounded-[5px] border border-[var(--border)] bg-[var(--code-bg)] px-2.5 py-1.5 text-xs text-[var(--text-primary)]"
              >
                <option value="callees">What this calls (outgoing)</option>
                <option value="callers">Who calls this (incoming)</option>
                <option value="both">Both directions</option>
              </select>

              <select
                id="graph-depth"
                name="graph-depth"
                value={depth}
                onChange={(e) => setDepth(Number(e.target.value))}
                className="rounded-[5px] border border-[var(--border)] bg-[var(--code-bg)] px-2.5 py-1.5 text-xs text-[var(--text-primary)]"
              >
                <option value={1}>Depth 1</option>
                <option value={2}>Depth 2</option>
                <option value={3}>Depth 3 (max)</option>
              </select>
            </>
          ) : (
            <>
              <input
                id="graph-import-prefix"
                name="graph-import-prefix"
                type="text"
                value={importPrefix}
                onChange={(e) => setImportPrefix(e.target.value)}
                placeholder="Filter prefix (e.g. atlas/)"
                className="w-64 rounded-[5px] border border-[var(--border)] bg-[var(--code-bg)] px-3 py-1.5 font-mono text-xs text-[var(--text-primary)] focus:border-[var(--border-strong)] focus:outline-none"
              />
              <label className="flex items-center gap-1.5 text-xs font-medium text-[var(--text-secondary)]">
                <input
                  id="graph-external-toggle"
                  name="graph-external-toggle"
                  type="checkbox"
                  checked={includeExternal}
                  onChange={(e) => setIncludeExternal(e.target.checked)}
                  className="rounded border-[var(--border)]"
                />
                Show external modules
              </label>
            </>
          )}

          <button
            type="button"
            onClick={() => setIsFullscreen((prev) => !prev)}
            aria-label={isFullscreen ? "Exit full screen" : "Enter full screen"}
            title={isFullscreen ? "Exit full screen (Esc)" : "Expand graph to full screen"}
            className="inline-flex items-center gap-1.5 rounded-[5px] border border-[var(--border)] bg-[var(--bg-muted)] px-2.5 py-1.5 text-xs font-semibold text-[var(--text-primary)] transition hover:bg-[var(--bg-hover)]"
          >
            {isFullscreen ? (
              <>
                <Minimize2 className="h-3.5 w-3.5 text-[var(--ochre)]" aria-hidden="true" />
                Exit Full Screen
              </>
            ) : (
              <>
                <Maximize2 className="h-3.5 w-3.5 text-[var(--ochre)]" aria-hidden="true" />
                Full Screen
              </>
            )}
          </button>
        </div>
      </div>

      {mode === "calls" && traversal && !traversal.found && (
        <div className="rounded-[8px] border border-[var(--ochre-border)] bg-[var(--ochre-faint)] p-4 text-xs text-[var(--text-primary)]">
          {traversal.reason === "ambiguous" && traversal.candidates ? (
            <div>
              <div className="font-semibold">
                Ambiguous symbol &ldquo;{traversal.query}&rdquo; — select a canonical ID:
              </div>
              <div className="mt-2 flex flex-wrap gap-2">
                {traversal.candidates.map((c) => (
                  <button
                    key={c.id}
                    onClick={() => setSymbolQuery(c.id)}
                    className="rounded-[4px] border border-[var(--ochre-border)] bg-[var(--bg-card)] px-2.5 py-1 font-mono text-[11px] font-semibold text-[var(--ochre)] hover:opacity-85"
                  >
                    {c.id} (line {c.line})
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div>Symbol &ldquo;{traversal.query}&rdquo; not found in Code Graph.</div>
          )}
        </div>
      )}

      {mode === "calls" &&
        traversal?.found &&
        (traversal.truncated || traversal.callers_truncated || traversal.callees_truncated) && (
          <div className="flex items-center justify-between rounded-[6px] border border-[var(--ochre-border)] bg-[var(--ochre-faint)] px-3 py-1.5 text-xs text-[var(--text-primary)]">
            <span>
              Graph truncated at depth {traversal.depth}. Click any node to inspect its source
              slice.
            </span>
            {depth < 3 && (
              <button
                onClick={() => setDepth(3)}
                className="rounded-[4px] bg-[var(--ochre)] px-2.5 py-0.5 font-semibold text-white hover:opacity-90"
              >
                Expand to Depth 3
              </button>
            )}
          </div>
        )}

      {error && (
        <div className="rounded-[6px] border border-[var(--danger)]/30 bg-[var(--danger-faint)] p-3 text-xs text-[var(--danger)]">
          {error}
        </div>
      )}

      <div className="relative flex-1 overflow-hidden rounded-[12px] border border-[var(--border)] bg-[var(--code-bg)]">
        {loading && (
          <div className="absolute left-3 top-3 z-10 rounded-[4px] border border-[var(--border)] bg-[var(--bg-card)] px-2.5 py-1 font-mono text-xs text-[var(--text-secondary)]">
            Computing layout...
          </div>
        )}
        <button
          type="button"
          onClick={() => setIsFullscreen((prev) => !prev)}
          aria-label={isFullscreen ? "Exit full screen canvas" : "Expand graph canvas to full screen"}
          title={isFullscreen ? "Exit full screen (Esc)" : "Full screen"}
          className="absolute right-3 top-3 z-10 inline-flex items-center gap-1.5 rounded-[6px] border border-[var(--border)] bg-[var(--bg-card)]/95 px-2.5 py-1.5 text-xs font-semibold text-[var(--text-primary)] shadow-sm backdrop-blur-sm transition hover:bg-[var(--bg-muted)]"
        >
          {isFullscreen ? (
            <>
              <Minimize2 className="h-3.5 w-3.5 text-[var(--ochre)]" aria-hidden="true" />
              <span>Exit</span>
            </>
          ) : (
            <>
              <Maximize2 className="h-3.5 w-3.5 text-[var(--ochre)]" aria-hidden="true" />
              <span>Full Screen</span>
            </>
          )}
        </button>
        <ReactFlow
          key={`${mode}-${importPrefix}-${includeExternal}`}
          nodes={activeElements.nodes}
          edges={activeElements.edges}
          fitView
          minZoom={0.05}
          maxZoom={1.8}
          onNodeClick={(_evt, node) => {
            const sym = node.data?.symbol as SymbolRecord | undefined;
            const fp = node.data?.filePath as string | null | undefined;
            if (sym) onInspectSymbol(sym);
            else if (fp) onInspectFile(fp);
          }}
        >
          <GraphAutoFit
            fitKey={`${isFullscreen}-${mode}-${activeElements.nodes.length}-${traversal?.symbol?.id ?? ""}-${direction}-${depth}`}
          />
          <Background color="var(--border)" gap={24} />
          <Controls />
        </ReactFlow>
      </div>
    </div>
  );
}
