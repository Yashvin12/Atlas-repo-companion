import { useCallback, useEffect, useState } from "react";
import {
  Bot,
  CheckCircle2,
  ClipboardCheck,
  FileText,
  FolderTree,
  GitFork,
  LayoutDashboard,
  Moon,
  Package,
  RefreshCw,
  ShieldCheck,
  Sun,
  XCircle,
} from "lucide-react";
import { api } from "./api";
import { AgentsView } from "./components/AgentsView";
import { CodeGraphView } from "./components/CodeGraphView";
import { CodemapView } from "./components/CodemapView";
import { DashboardView } from "./components/DashboardView";
import { EvalView } from "./components/EvalView";
import { ExplorerView } from "./components/ExplorerView";
import { ExportView } from "./components/ExportView";
import { SymbolDrawer } from "./components/SymbolDrawer";
import { ValidationView } from "./components/ValidationView";
import type { OverviewResponse, SymbolRecord, TabId } from "./types";

const NAV_ITEMS: { id: TabId; label: string; icon: typeof LayoutDashboard }[] = [
  { id: "dashboard", label: "Overview", icon: LayoutDashboard },
  { id: "codemap", label: "Code Map", icon: FileText },
  { id: "graph", label: "Connections", icon: GitFork },
  { id: "explorer", label: "Explorer", icon: FolderTree },
  { id: "validation", label: "Health Checks", icon: ShieldCheck },
  { id: "agents", label: "AI Setup", icon: Bot },
  { id: "eval", label: "Evaluations", icon: ClipboardCheck },
  { id: "export", label: "Export", icon: Package },
];

export default function App() {
  const [tab, setTab] = useState<TabId>("dashboard");
  const [dark, setDark] = useState<boolean>(() => {
    const saved = localStorage.getItem("atlas-theme");
    return saved ? saved === "dark" : true;
  });
  const [overview, setOverview] = useState<OverviewResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [refreshTick, setRefreshTick] = useState(0);
  const [banner, setBanner] = useState<{ kind: "ok" | "error"; text: string } | null>(
    null
  );

  const [graphSeedSymbol, setGraphSeedSymbol] = useState<string | null>(null);
  const [drawerSymbol, setDrawerSymbol] = useState<SymbolRecord | null>(null);
  const [drawerFile, setDrawerFile] = useState<string | null>(null);
  const [drawerLine, setDrawerLine] = useState<number | undefined>(undefined);

  useEffect(() => {
    const root = document.documentElement;
    if (dark) root.classList.add("dark");
    else root.classList.remove("dark");
    localStorage.setItem("atlas-theme", dark ? "dark" : "light");
  }, [dark]);

  const loadOverview = useCallback(async () => {
    try {
      const res = await api.overview();
      setOverview(res);
    } catch (err) {
      setBanner({ kind: "error", text: (err as Error).message });
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadOverview();
  }, [loadOverview]);

  useEffect(() => {
    if (tab === "eval") {
      loadOverview();
    }
  }, [tab, loadOverview]);

  const handleRebuild = async () => {
    setBusyAction("build");
    setBanner(null);
    try {
      const res = await api.runBuild();
      setBanner({ kind: "ok", text: res.summary || "atlas build completed" });
      await loadOverview();
      setRefreshTick((n) => n + 1);
    } catch (err) {
      setBanner({ kind: "error", text: (err as Error).message });
    } finally {
      setBusyAction(null);
    }
  };

  const handleExport = async () => {
    setBusyAction("export");
    setBanner(null);
    try {
      const res = await api.runExport();
      setBanner({
        kind: "ok",
        text: `Exported ${res.files.length} files to atlas-bundle/`,
      });
      await loadOverview();
      setRefreshTick((n) => n + 1);
    } catch (err) {
      setBanner({ kind: "error", text: (err as Error).message });
    } finally {
      setBusyAction(null);
    }
  };

  const handleInitAgents = async (): Promise<boolean> => {
    setBusyAction("agents-init");
    setBanner(null);
    try {
      const res = await api.initAgents();
      setBanner({
        kind: "ok",
        text: `Created Lean ${res.path} (${res.agents.lines} lines, ~${res.agents.estimated_tokens} tokens)`,
      });
      await loadOverview();
      setRefreshTick((n) => n + 1);
      return true;
    } catch (err) {
      setBanner({ kind: "error", text: (err as Error).message });
      return false;
    } finally {
      setBusyAction(null);
    }
  };

  const openGraphForSymbol = (symbolId: string) => {
    setGraphSeedSymbol(symbolId);
    setDrawerSymbol(null);
    setDrawerFile(null);
    setTab("graph");
  };

  return (
    <div className="min-h-[100dvh] bg-[var(--bg)] text-[var(--text-primary)]">
      {/* Sticky Frosted Nav */}
      <header className="sticky top-0 z-30 border-b border-[var(--border)] bg-[var(--nav-bg)] backdrop-blur-md">
        <div className="mx-auto flex h-14 max-w-[1280px] items-center justify-between gap-4 px-6">
          <div className="flex items-center gap-6">
            <button
              onClick={() => setTab("dashboard")}
              className="flex items-center gap-2 text-[15px] font-semibold tracking-[-0.015em] text-[var(--text-primary)]"
            >
              <svg width="22" height="22" viewBox="0 0 24 24" fill="none" aria-hidden="true">
                <rect width="24" height="24" rx="5" fill="#161b22" stroke="#30363d" />
                <path
                  d="M7 17L12 7L17 17"
                  stroke="#e6edf3"
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
                <circle cx="12" cy="7" r="1.5" fill="#e6edf3" />
                <circle cx="7" cy="17" r="1.4" fill="#e06c4f" />
                <circle cx="17" cy="17" r="1.4" fill="#e06c4f" />
              </svg>
              <span>Atlas</span>
            </button>

            <nav
              aria-label="Main sections"
              role="tablist"
              className="hidden items-center gap-1 lg:flex"
            >
              {NAV_ITEMS.map((item) => {
                const Icon = item.icon;
                const active = tab === item.id;
                const disabled =
                  !overview?.built &&
                  (item.id === "graph" ||
                    item.id === "explorer" ||
                    item.id === "codemap");
                return (
                  <button
                    key={item.id}
                    type="button"
                    role="tab"
                    aria-selected={active}
                    disabled={disabled}
                    onClick={() => setTab(item.id)}
                    className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-[6px] px-2.5 py-1.5 text-[13px] font-medium transition ${
                      active
                        ? "bg-[var(--bg-muted)] font-semibold text-[var(--text-primary)]"
                        : disabled
                        ? "cursor-not-allowed text-[var(--text-muted)] opacity-50"
                        : "text-[var(--text-secondary)] hover:bg-[var(--bg-muted)] hover:text-[var(--text-primary)]"
                    }`}
                  >
                    <Icon className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
                    <span>{item.label}</span>
                  </button>
                );
              })}
            </nav>
          </div>

          <div className="flex items-center gap-2">
            {overview && (
              <button
                type="button"
                onClick={() => setTab("validation")}
                title="View Health & Accuracy Checks"
                aria-label={
                  overview.check.ok
                    ? "All health checks pass — click to view details"
                    : "Health checks need attention — click to view details"
                }
                className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-[6px] border px-2.5 py-1 text-xs font-semibold transition ${
                  overview.check.ok
                    ? "border-[var(--success)]/30 bg-[var(--success-faint)] text-[var(--success-fg)]"
                    : "border-[var(--danger)]/30 bg-[var(--danger-faint)] text-[var(--danger)]"
                }`}
              >
                {overview.check.ok ? (
                  <CheckCircle2 className="h-3.5 w-3.5" strokeWidth={2} aria-hidden="true" />
                ) : (
                  <XCircle className="h-3.5 w-3.5" strokeWidth={2} aria-hidden="true" />
                )}
                {overview.check.ok ? "Healthy" : "Needs Sync"}
              </button>
            )}

            <button
              type="button"
              onClick={() => setDark((prev) => !prev)}
              aria-label={dark ? "Switch to light mode" : "Switch to dark mode"}
              title={dark ? "Switch to light mode" : "Switch to dark mode"}
              className="inline-flex h-8 w-8 items-center justify-center rounded-[6px] border border-[var(--border)] bg-[var(--bg-card)] text-[var(--text-secondary)] transition hover:bg-[var(--bg-muted)] hover:text-[var(--text-primary)]"
            >
              {dark ? (
                <Sun className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <Moon className="h-3.5 w-3.5" aria-hidden="true" />
              )}
            </button>

            <button
              type="button"
              onClick={handleRebuild}
              disabled={busyAction !== null}
              title="Re-scan repository files and update the code map"
              className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-[6px] bg-[var(--accent)] px-3 py-1.5 text-[12.5px] font-semibold text-[var(--accent-fg)] transition hover:bg-[var(--accent-hover)] active:scale-[0.98] disabled:opacity-50"
            >
              <RefreshCw
                className={`h-3.5 w-3.5 ${busyAction === "build" ? "animate-spin" : ""}`}
                strokeWidth={2}
                aria-hidden="true"
              />
              {busyAction === "build" ? "Scanning..." : "Refresh Map"}
            </button>
          </div>
        </div>

        {/* Mobile / Tablet nav row */}
        <div
          role="tablist"
          aria-label="Mobile sections"
          className="flex gap-1 overflow-x-auto border-t border-[var(--border)] bg-[var(--bg-card)] px-4 py-2 lg:hidden"
        >
          {NAV_ITEMS.map((item) => {
            const disabled =
              !overview?.built &&
              (item.id === "graph" ||
                item.id === "explorer" ||
                item.id === "codemap");
            return (
              <button
                key={item.id}
                type="button"
                role="tab"
                aria-selected={tab === item.id}
                disabled={disabled}
                onClick={() => setTab(item.id)}
                className={`shrink-0 rounded-[5px] px-2.5 py-1 text-xs font-medium ${
                  tab === item.id
                    ? "bg-[var(--bg-muted)] font-semibold text-[var(--text-primary)]"
                    : disabled
                    ? "cursor-not-allowed text-[var(--text-muted)] opacity-50"
                    : "text-[var(--text-secondary)] hover:bg-[var(--bg-muted)]"
                }`}
              >
                {item.label}
              </button>
            );
          })}
        </div>
      </header>

      {/* Main Content */}
      <main className="mx-auto max-w-[1280px] px-6 py-8">
        {banner && (
          <div
            role="status"
            aria-live="polite"
            className={`mb-6 flex items-center justify-between rounded-[8px] border px-4 py-2.5 text-xs font-medium ${
              banner.kind === "ok"
                ? "border-[var(--success)]/30 bg-[var(--success-faint)] text-[var(--success-fg)]"
                : "border-[var(--danger)]/30 bg-[var(--danger-faint)] text-[var(--danger)]"
            }`}
          >
            <span className="font-mono">{banner.text}</span>
            <button
              onClick={() => setBanner(null)}
              className="ml-4 text-[11px] font-semibold underline"
            >
              Dismiss
            </button>
          </div>
        )}

        {loading || !overview ? (
          <div className="rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-12 text-center text-sm text-[var(--text-muted)]">
            Loading Atlas Workbench...
          </div>
        ) : (
          <>
            {tab === "dashboard" && (
              <DashboardView
                overview={overview}
                onNavigate={setTab}
                onInspectSymbol={(sym) => {
                  setDrawerSymbol(sym);
                  setDrawerFile(sym.path);
                  setDrawerLine(sym.line);
                }}
                onOpenGraphForSymbol={openGraphForSymbol}
                onRebuild={handleRebuild}
                onExport={handleExport}
                onInitAgents={handleInitAgents}
                busyAction={busyAction}
              />
            )}
            {tab === "graph" && (
              <CodeGraphView
                key={`graph-${refreshTick}`}
                initialSymbolId={graphSeedSymbol}
                isInspectorOpen={Boolean(drawerSymbol || drawerFile)}
                onInspectSymbol={(sym) => {
                  setDrawerSymbol(sym);
                  setDrawerFile(sym.path);
                  setDrawerLine(sym.line);
                }}
                onInspectFile={(path) => {
                  setDrawerSymbol(null);
                  setDrawerFile(path);
                  setDrawerLine(1);
                }}
              />
            )}
            {tab === "explorer" && (
              <ExplorerView
                key={`explorer-${refreshTick}`}
                onInspectSymbol={(sym) => {
                  setDrawerSymbol(sym);
                  setDrawerFile(sym.path);
                  setDrawerLine(sym.line);
                }}
                onInspectFile={(path, line) => {
                  setDrawerSymbol(null);
                  setDrawerFile(path);
                  setDrawerLine(line);
                }}
                onOpenGraph={openGraphForSymbol}
              />
            )}
            {tab === "codemap" && (
              <CodemapView
                key={`codemap-${refreshTick}`}
                onInspectSymbol={(sym) => {
                  setDrawerSymbol(sym);
                  setDrawerFile(sym.path);
                  setDrawerLine(sym.line);
                }}
                onInspectFile={(path, line) => {
                  setDrawerSymbol(null);
                  setDrawerFile(path);
                  setDrawerLine(line);
                }}
                onOpenGraph={openGraphForSymbol}
              />
            )}
            {tab === "validation" && (
              <ValidationView
                key={`validation-${refreshTick}`}
                onRebuild={handleRebuild}
                busyAction={busyAction}
              />
            )}
            {tab === "agents" && (
              <AgentsView
                key={`agents-${refreshTick}`}
                onRefreshOverview={loadOverview}
              />
            )}
            {tab === "eval" && (
              <EvalView
                key={`eval-${refreshTick}`}
                repoName={overview.repo_name}
                sourceSha={overview.source_sha}
                graphHash={overview.graph_hash}
                onRefreshOverview={loadOverview}
              />
            )}
            {tab === "export" && (
              <ExportView
                key={`export-${refreshTick}`}
                overview={overview}
                onExport={handleExport}
                onRebuild={handleRebuild}
                onInitAgents={handleInitAgents}
                busyAction={busyAction}
              />
            )}
          </>
        )}
      </main>

      {/* Shared Symbol / Source Drawer */}
      <SymbolDrawer
        symbol={drawerSymbol}
        filePath={drawerFile}
        highlightLine={drawerLine}
        onClose={() => {
          setDrawerSymbol(null);
          setDrawerFile(null);
        }}
        onTraceSymbol={(symId) => openGraphForSymbol(symId)}
      />
    </div>
  );
}
