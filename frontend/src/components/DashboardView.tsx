import { useEffect, useState } from "react";
import {
  ArrowRight,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Compass,
  FileCode2,
  FolderTree,
  GitFork,
  Layers,
  Package,
  Play,
  RefreshCw,
  Search,
  ShieldCheck,
  Sparkles,
  XCircle,
} from "lucide-react";
import { api } from "../api";
import type {
  EntriesResponse,
  OverviewResponse,
  SymbolRecord,
  TabId,
} from "../types";

interface DashboardViewProps {
  overview: OverviewResponse;
  onNavigate: (tab: TabId) => void;
  onInspectSymbol: (sym: SymbolRecord) => void;
  onOpenGraphForSymbol: (symbolId: string) => void;
  onRebuild: () => Promise<void>;
  onExport: () => Promise<void>;
  onInitAgents: () => Promise<boolean>;
  busyAction: string | null;
}

const ENTRY_KIND_LABELS: Record<string, string> = {
  cli: "Command",
  route: "Web Route",
  export: "Public API",
};

function BudgetBar({
  label,
  value,
  max,
  unit,
  accent = false,
}: {
  label: string;
  value: number;
  max: number;
  unit: string;
  accent?: boolean;
}) {
  const safeVal = Number.isFinite(value) ? value : 0;
  const safeMax = Number.isFinite(max) && max > 0 ? max : 1;
  const pct = Math.min(100, Math.round((safeVal / safeMax) * 100));
  const over = safeVal > safeMax;
  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between text-xs">
        <span className="font-medium text-[var(--text-secondary)]">{label}</span>
        <span
          className={`font-mono font-semibold ${
            over ? "text-[var(--danger)]" : "text-[var(--text-primary)]"
          }`}
        >
          {safeVal.toLocaleString()} / {safeMax.toLocaleString()} {unit}
        </span>
      </div>
      <div className="h-2 overflow-hidden rounded-full border border-[var(--border)] bg-[var(--bg-muted)]">
        <div
          className={`h-full rounded-full transition-all ${
            over
              ? "bg-[var(--danger)]"
              : accent
              ? "bg-[var(--ochre)]"
              : "bg-[var(--accent)]"
          }`}
          style={{ width: `${pct}%` }}
        />
      </div>
    </div>
  );
}

export function DashboardView({
  overview,
  onNavigate,
  onInspectSymbol,
  onOpenGraphForSymbol,
  onRebuild,
  onExport,
  onInitAgents,
  busyAction,
}: DashboardViewProps) {
  const [entries, setEntries] = useState<EntriesResponse | null>(null);
  const [sigQuery, setSigQuery] = useState("");
  const [sigMatches, setSigMatches] = useState<SymbolRecord[]>([]);
  const [searching, setSearching] = useState(false);
  const [showTechnical, setShowTechnical] = useState(false);

  useEffect(() => {
    if (!overview.built) {
      setEntries(null);
      return;
    }
    api
      .entries()
      .then(setEntries)
      .catch(() => setEntries(null));
  }, [overview.built, overview.graph_hash]);

  useEffect(() => {
    if (!overview.built || !sigQuery.trim()) {
      setSigMatches([]);
      return;
    }
    const timer = setTimeout(() => {
      setSearching(true);
      api
        .signatures(sigQuery.trim(), "substring")
        .then((res) => setSigMatches(res.matches.slice(0, 6)))
        .catch(() => setSigMatches([]))
        .finally(() => setSearching(false));
    }, 180);
    return () => clearTimeout(timer);
  }, [overview.built, sigQuery]);

  if (!overview.built || !overview.counts) {
    return (
      <div className="mx-auto max-w-2xl py-10">
        <section
          aria-labelledby="unbuilt-heading"
          className="rounded-[14px] border border-[var(--border)] bg-[var(--bg-card)] p-8"
        >
          <span className="inline-flex items-center gap-2 rounded-full border border-[var(--ochre-border)] bg-[var(--ochre-faint)] px-3 py-1 text-xs font-semibold text-[var(--ochre)]">
            First-Time Setup
          </span>
          <h1
            id="unbuilt-heading"
            className="mt-4 text-2xl font-semibold tracking-[-0.015em] text-[var(--text-primary)] sm:text-[28px]"
          >
            Welcome to Atlas for {overview.repo_name}
          </h1>
          <p className="mt-2.5 text-sm leading-relaxed text-[var(--text-secondary)]">
            Atlas hasn&apos;t scanned this project yet. Click below to create a clear,
            offline map of all files, functions, and starting points — no internet or
            API keys required.
          </p>
          {overview.load_error && (
            <p className="mt-4 rounded-[8px] border border-[var(--warn)]/30 bg-[var(--warn-faint)] px-3.5 py-2.5 text-xs text-[var(--warn)]">
              {overview.load_error}
            </p>
          )}
          <div className="mt-6 flex flex-wrap items-center gap-3">
            <button
              type="button"
              onClick={onRebuild}
              disabled={busyAction !== null}
              className="inline-flex items-center gap-2 rounded-[8px] bg-[var(--accent)] px-5 py-2.5 text-sm font-semibold text-[var(--accent-fg)] transition hover:bg-[var(--accent-hover)] disabled:opacity-50"
            >
              <Play className="h-4 w-4" />
              {busyAction === "build" ? "Scanning Project..." : "Scan Project & Build Map"}
            </button>
          </div>
        </section>
      </div>
    );
  }

  const { counts } = overview;
  const totalLangFiles = overview.languages.reduce((acc, l) => acc + l.files, 0) || 1;
  const langColors = [
    "bg-[#e06c4f]",
    "bg-[#3fb950]",
    "bg-[#d29922]",
    "bg-[#a371f7]",
    "bg-[#8b949e]",
    "bg-[#6e7681]",
  ];

  const featuredEntries = entries
    ? [
        ...entries.groups.cli.slice(0, 3),
        ...entries.groups.route.slice(0, 3),
        ...entries.groups.export.slice(0, 3),
      ].slice(0, 6)
    : [];

  const passedGatesCount = overview.check.gates.filter(
    (g) => g.status === "pass" || g.status === "warn"
  ).length;
  const totalGatesCount = overview.check.gates.length || 4;

  return (
    <div className="space-y-8">
      {/* 1. Friendly Welcome & Health Hero */}
      <section
        aria-labelledby="overview-title"
        className="rounded-[14px] border border-[var(--border)] bg-[var(--bg-card)] p-6 sm:p-8"
      >
        <div className="flex flex-col justify-between gap-6 lg:flex-row lg:items-center">
          <div className="max-w-2xl space-y-3">
            <div className="flex flex-wrap items-center gap-2">
              <span
                className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-semibold ${
                  overview.check.ok
                    ? "border-[var(--success)]/30 bg-[var(--success-faint)] text-[var(--success-fg)]"
                    : "border-[var(--warn)]/30 bg-[var(--warn-faint)] text-[var(--warn)]"
                }`}
              >
                {overview.check.ok ? (
                  <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                ) : (
                  <XCircle className="h-3.5 w-3.5" aria-hidden="true" />
                )}
                {overview.check.ok
                  ? "Project Map Up to Date"
                  : "Updates Needed — Rescan Recommended"}
              </span>
              <span className="inline-flex items-center gap-1.5 rounded-full border border-[var(--border)] bg-[var(--bg-muted)] px-3 py-1 text-xs font-medium text-[var(--text-secondary)]">
                100% Offline &amp; Local
              </span>
            </div>

            <h1
              id="overview-title"
              className="text-2xl font-semibold tracking-[-0.02em] text-[var(--text-primary)] sm:text-[28px]"
            >
              {overview.repo_name}
            </h1>
            <p className="text-sm leading-relaxed text-[var(--text-secondary)] sm:text-[15px]">
              Atlas scanned this repository and created an easy-to-follow guide of its{" "}
              <strong className="font-semibold text-[var(--text-primary)]">
                {counts.files_total.toLocaleString()} files
              </strong>
              ,{" "}
              <strong className="font-semibold text-[var(--text-primary)]">
                {counts.symbols_total.toLocaleString()} functions &amp; classes
              </strong>
              , and{" "}
              <strong className="font-semibold text-[var(--text-primary)]">
                {counts.entries_total.toLocaleString()} main starting points
              </strong>{" "}
              so anyone can explore how the software fits together.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2.5 lg:justify-end">
            <button
              type="button"
              onClick={() => onNavigate("codemap")}
              className="inline-flex items-center gap-2 rounded-[8px] bg-[var(--accent)] px-4 py-2.5 text-sm font-semibold text-[var(--accent-fg)] transition hover:bg-[var(--accent-hover)]"
            >
              <FolderTree className="h-4 w-4" aria-hidden="true" />
              Browse Code Map
            </button>
            <button
              type="button"
              onClick={() => onNavigate("graph")}
              className="inline-flex items-center gap-2 rounded-[8px] border border-[var(--border)] bg-[var(--bg-muted)] px-4 py-2.5 text-sm font-semibold text-[var(--text-primary)] transition hover:bg-[var(--bg-hover)]"
            >
              <GitFork className="h-4 w-4 text-[var(--ochre)]" aria-hidden="true" />
              View Connections
            </button>
            {!overview.check.ok && (
              <button
                type="button"
                onClick={onRebuild}
                disabled={busyAction !== null}
                className="inline-flex items-center gap-2 rounded-[8px] border border-[var(--ochre-border)] bg-[var(--ochre-faint)] px-4 py-2.5 text-sm font-semibold text-[var(--ochre)] transition hover:opacity-90 disabled:opacity-50"
              >
                <RefreshCw
                  className={`h-4 w-4 ${busyAction === "build" ? "animate-spin" : ""}`}
                  aria-hidden="true"
                />
                {busyAction === "build" ? "Updating..." : "Refresh Map"}
              </button>
            )}
          </div>
        </div>
      </section>

      {/* 2. Four Plain-English At-a-Glance Cards */}
      <section aria-label="Project Summary Numbers">
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <button
            type="button"
            onClick={() => onNavigate("explorer")}
            className="group rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-5 text-left transition hover:border-[var(--border-strong)] hover:bg-[var(--bg-muted)]"
          >
            <div className="flex items-center justify-between text-xs font-semibold text-[var(--text-secondary)]">
              <span>Files in Project</span>
              <ArrowRight
                className="h-4 w-4 text-[var(--text-muted)] transition group-hover:translate-x-0.5 group-hover:text-[var(--text-primary)]"
                aria-hidden="true"
              />
            </div>
            <div className="mt-2.5 text-3xl font-semibold tracking-[-0.02em] text-[var(--text-primary)]">
              {counts.files_total.toLocaleString()}
            </div>
            <p className="mt-2 text-xs leading-relaxed text-[var(--text-muted)]">
              {counts.files_parsed} deeply analyzed
              {counts.files_opaque > 0 ? ` · ${counts.files_opaque} summarized` : ""}
              {counts.files_unparseable > 0 ? ` · ${counts.files_unparseable} unreadable` : ""}
            </p>
          </button>

          <button
            type="button"
            onClick={() => onNavigate("explorer")}
            className="group rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-5 text-left transition hover:border-[var(--border-strong)] hover:bg-[var(--bg-muted)]"
          >
            <div className="flex items-center justify-between text-xs font-semibold text-[var(--text-secondary)]">
              <span>Code Building Blocks</span>
              <ArrowRight
                className="h-4 w-4 text-[var(--text-muted)] transition group-hover:translate-x-0.5 group-hover:text-[var(--text-primary)]"
                aria-hidden="true"
              />
            </div>
            <div className="mt-2.5 text-3xl font-semibold tracking-[-0.02em] text-[var(--text-primary)]">
              {counts.symbols_total.toLocaleString()}
            </div>
            <p className="mt-2 text-xs leading-relaxed text-[var(--text-muted)]">
              {counts.symbols_by_kind.function ?? 0} functions ·{" "}
              {counts.symbols_by_kind.class ?? 0} classes ·{" "}
              {counts.symbols_by_kind.method ?? 0} methods
            </p>
          </button>

          <button
            type="button"
            onClick={() => onNavigate("graph")}
            className="group rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-5 text-left transition hover:border-[var(--border-strong)] hover:bg-[var(--bg-muted)]"
          >
            <div className="flex items-center justify-between text-xs font-semibold text-[var(--text-secondary)]">
              <span>Main Starting Points</span>
              <ArrowRight
                className="h-4 w-4 text-[var(--text-muted)] transition group-hover:translate-x-0.5 group-hover:text-[var(--text-primary)]"
                aria-hidden="true"
              />
            </div>
            <div className="mt-2.5 text-3xl font-semibold tracking-[-0.02em] text-[var(--ochre)]">
              {counts.entries_total.toLocaleString()}
            </div>
            <p className="mt-2 text-xs leading-relaxed text-[var(--text-muted)]">
              {counts.entries_by_kind.cli ?? 0} commands ·{" "}
              {counts.entries_by_kind.route ?? 0} routes ·{" "}
              {counts.entries_by_kind.export ?? 0} public APIs
            </p>
          </button>

          <button
            type="button"
            onClick={() => onNavigate("validation")}
            className="group rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-5 text-left transition hover:border-[var(--border-strong)] hover:bg-[var(--bg-muted)]"
          >
            <div className="flex items-center justify-between text-xs font-semibold text-[var(--text-secondary)]">
              <span>Health &amp; Verification</span>
              <ArrowRight
                className="h-4 w-4 text-[var(--text-muted)] transition group-hover:translate-x-0.5 group-hover:text-[var(--text-primary)]"
                aria-hidden="true"
              />
            </div>
            <div
              className={`mt-2.5 text-3xl font-semibold tracking-[-0.02em] ${
                overview.check.ok ? "text-[var(--success-fg)]" : "text-[var(--danger)]"
              }`}
            >
              {overview.check.ok
                ? `${passedGatesCount} / ${totalGatesCount}`
                : `${overview.check.errors.length} ${
                    overview.check.errors.length === 1 ? "Issue" : "Issues"
                  }`}
            </div>
            <p className="mt-2 text-xs leading-relaxed text-[var(--text-muted)]">
              {overview.check.ok
                ? "All accuracy & freshness checks passed"
                : "Click to inspect what changed"}
            </p>
          </button>
        </div>
      </section>

      {/* 3. Two Calm Middle Cards: Languages + Where to Start */}
      <div className="grid gap-6 lg:grid-cols-12">
        {/* Left: Languages */}
        <section
          aria-labelledby="languages-heading"
          className="flex flex-col justify-between rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-6 lg:col-span-5"
        >
          <div>
            <div className="flex items-center gap-2">
              <FileCode2 className="h-4 w-4 text-[var(--ochre)]" aria-hidden="true" />
              <h2
                id="languages-heading"
                className="text-base font-semibold tracking-[-0.01em] text-[var(--text-primary)]"
              >
                What This Project Is Built With
              </h2>
            </div>
            <p className="mt-1 text-xs leading-relaxed text-[var(--text-secondary)]">
              Python and TypeScript/JavaScript files are traced down to individual
              functions and calls.
            </p>

            <div
              className="mt-5 flex h-3 overflow-hidden rounded-full bg-[var(--bg-muted)]"
              role="img"
              aria-label="Language breakdown bar"
            >
              {overview.languages.map((lang, idx) => (
                <div
                  key={lang.language}
                  className={langColors[idx % langColors.length]}
                  style={{ width: `${(lang.files / totalLangFiles) * 100}%` }}
                  title={`${lang.language}: ${lang.files} files`}
                />
              ))}
            </div>

            <div className="mt-5 space-y-2">
              {overview.languages.map((lang, idx) => (
                <div
                  key={lang.language}
                  className="flex items-center justify-between rounded-[8px] border border-[var(--border)] bg-[var(--bg-muted)] px-3.5 py-2.5 text-xs"
                >
                  <div className="flex items-center gap-2.5">
                    <span
                      className={`h-2.5 w-2.5 rounded-full ${
                        langColors[idx % langColors.length]
                      }`}
                      aria-hidden="true"
                    />
                    <span className="font-semibold capitalize text-[var(--text-primary)]">
                      {lang.language}
                    </span>
                    {lang.opaque > 0 && (
                      <span
                        title="Listed by file & imports without deep symbol tracing"
                        className="rounded-full border border-[var(--ochre-border)] bg-[var(--ochre-faint)] px-2 py-0.5 text-[11px] font-medium text-[var(--ochre)]"
                      >
                        {lang.opaque} summarized
                      </span>
                    )}
                  </div>
                  <span className="font-mono text-xs text-[var(--text-secondary)]">
                    {lang.files} {lang.files === 1 ? "file" : "files"}
                    {lang.symbols > 0 ? ` · ${lang.symbols} items` : ""}
                  </span>
                </div>
              ))}
            </div>
          </div>

          {counts.files_opaque > 0 && (
            <p className="mt-4 rounded-[8px] border border-[var(--border)] bg-[var(--bg-muted)] px-3.5 py-2.5 text-xs leading-relaxed text-[var(--text-secondary)]">
              <strong className="font-semibold text-[var(--text-primary)]">Note:</strong>{" "}
              &ldquo;Summarized&rdquo; (Opaque) files in other languages are included in
              the project map by file name and imports without deep function parsing.
            </p>
          )}
        </section>

        {/* Right: Quick Search & Starting Points */}
        <section
          aria-labelledby="start-exploring-heading"
          className="rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-6 lg:col-span-7"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Compass className="h-4 w-4 text-[var(--ochre)]" aria-hidden="true" />
              <h2
                id="start-exploring-heading"
                className="text-base font-semibold tracking-[-0.01em] text-[var(--text-primary)]"
              >
                Where to Start Exploring
              </h2>
            </div>
            <button
              type="button"
              onClick={() => onNavigate("explorer")}
              className="text-xs font-semibold text-[var(--ochre)] hover:underline"
            >
              Browse all files →
            </button>
          </div>
          <p className="mt-1 text-xs leading-relaxed text-[var(--text-secondary)]">
            Search for a function by name, or pick one of the main starting points below
            to see what it connects to.
          </p>

          <div className="relative mt-4">
            <label htmlFor="dashboard-sig-search" className="sr-only">
              Search functions or signatures
            </label>
            <Search
              className="pointer-events-none absolute left-3.5 top-3 h-4 w-4 text-[var(--text-muted)]"
              aria-hidden="true"
            />
            <input
              id="dashboard-sig-search"
              name="dashboard-sig-search"
              type="text"
              value={sigQuery}
              onChange={(e) => setSigQuery(e.target.value)}
              placeholder="Search for a function or feature (e.g. build, check, export)..."
              className="w-full rounded-[8px] border border-[var(--border)] bg-[var(--bg-muted)] py-2.5 pl-10 pr-4 text-sm text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--border-strong)] focus:bg-[var(--bg-card)] focus:outline-none"
            />
          </div>

          {sigQuery.trim() ? (
            <div className="mt-4 space-y-2">
              {searching && (
                <div className="text-xs text-[var(--text-muted)]">Searching...</div>
              )}
              {!searching && sigMatches.length === 0 && (
                <div className="rounded-[8px] border border-[var(--border)] bg-[var(--bg-muted)] p-4 text-xs text-[var(--text-secondary)]">
                  No matching functions found for &ldquo;{sigQuery.trim()}&rdquo;. Note
                  that search is case-sensitive.
                </div>
              )}
              {sigMatches.map((sym) => (
                <div
                  key={sym.id}
                  className="flex items-center justify-between gap-3 rounded-[8px] border border-[var(--border)] bg-[var(--bg-muted)] px-3.5 py-2.5"
                >
                  <button
                    type="button"
                    onClick={() => onInspectSymbol(sym)}
                    className="min-w-0 flex-1 text-left"
                  >
                    <div className="truncate font-mono text-xs font-semibold text-[var(--text-primary)]">
                      {sym.signature}
                    </div>
                    <div className="mt-0.5 truncate text-xs text-[var(--text-muted)]">
                      {sym.path} · line {sym.line}
                    </div>
                  </button>
                  <button
                    type="button"
                    onClick={() => onOpenGraphForSymbol(sym.id)}
                    className="shrink-0 rounded-[6px] border border-[var(--ochre-border)] bg-[var(--ochre-faint)] px-3 py-1.5 text-xs font-semibold text-[var(--ochre)] hover:opacity-90"
                  >
                    View Flow
                  </button>
                </div>
              ))}
            </div>
          ) : (
            <div className="mt-4 space-y-2">
              {featuredEntries.length === 0 ? (
                <div className="rounded-[8px] border border-[var(--border)] bg-[var(--bg-muted)] p-4 text-xs text-[var(--text-muted)]">
                  No starting points detected in this repository yet.
                </div>
              ) : (
                featuredEntries.map((entry) => (
                  <div
                    key={entry.id}
                    className="flex items-center justify-between gap-3 rounded-[8px] border border-[var(--border)] bg-[var(--bg-muted)] px-3.5 py-2.5 text-xs"
                  >
                    <div className="flex min-w-0 items-center gap-2.5">
                      <span className="shrink-0 rounded-full border border-[var(--border)] bg-[var(--bg-card)] px-2.5 py-0.5 text-[11px] font-semibold text-[var(--text-secondary)]">
                        {ENTRY_KIND_LABELS[entry.kind] ?? entry.kind}
                      </span>
                      <span className="truncate font-mono text-xs font-semibold text-[var(--text-primary)]">
                        {entry.name}
                      </span>
                      <span className="hidden truncate font-mono text-xs text-[var(--text-muted)] sm:inline">
                        {entry.path}:{entry.line}
                      </span>
                    </div>
                    {entry.target && entry.target.startsWith("symbol:") && (
                      <button
                        type="button"
                        onClick={() => onOpenGraphForSymbol(entry.target!)}
                        className="shrink-0 text-xs font-semibold text-[var(--ochre)] hover:underline"
                      >
                        Trace Flow →
                      </button>
                    )}
                  </div>
                ))
              )}
            </div>
          )}
        </section>
      </div>

      {/* 4. Simple 3-Step Guide for External Visitors */}
      <section aria-labelledby="how-it-works-heading">
        <div className="mb-3 flex items-center justify-between">
          <h2
            id="how-it-works-heading"
            className="text-base font-semibold tracking-[-0.01em] text-[var(--text-primary)]"
          >
            How Atlas Helps Teams &amp; AI Assistants
          </h2>
        </div>
        <div className="grid gap-4 md:grid-cols-3">
          <button
            type="button"
            onClick={() => onNavigate("codemap")}
            className="rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-5 text-left transition hover:border-[var(--border-strong)] hover:bg-[var(--bg-muted)]"
          >
            <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-[var(--ochre)]">
              <Layers className="h-4 w-4" aria-hidden="true" />
              Step 1 · Visual Code Map
            </div>
            <div className="mt-2 text-sm font-semibold text-[var(--text-primary)]">
              Deterministic Folder &amp; Symbol Map
            </div>
            <p className="mt-1.5 text-xs leading-relaxed text-[var(--text-secondary)]">
              Builds a compact, predictable map of the project without guessing or sending
              code to the cloud.
            </p>
          </button>

          <button
            type="button"
            onClick={() => onNavigate("agents")}
            className="rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-5 text-left transition hover:border-[var(--border-strong)] hover:bg-[var(--bg-muted)]"
          >
            <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-[var(--ochre)]">
              <Sparkles className="h-4 w-4" aria-hidden="true" />
              Step 2 · Lean AI Context
            </div>
            <div className="mt-2 text-sm font-semibold text-[var(--text-primary)]">
              Keeps AI Instructions Focused
            </div>
            <p className="mt-1.5 text-xs leading-relaxed text-[var(--text-secondary)]">
              Keeps root instructions concise and moves detailed guides into on-demand
              Skills so AI tools stay accurate.
            </p>
          </button>

          <button
            type="button"
            onClick={() => onNavigate("export")}
            className="rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-5 text-left transition hover:border-[var(--border-strong)] hover:bg-[var(--bg-muted)]"
          >
            <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-[var(--ochre)]">
              <Package className="h-4 w-4" aria-hidden="true" />
              Step 3 · Verify &amp; Share
            </div>
            <div className="mt-2 text-sm font-semibold text-[var(--text-primary)]">
              Verified Checks &amp; Offline Bundle
            </div>
            <p className="mt-1.5 text-xs leading-relaxed text-[var(--text-secondary)]">
              Verifies nothing is outdated and packages a standalone offline viewer and{" "}
              <code>llms.txt</code> anyone can open.
            </p>
          </button>
        </div>
      </section>

      {/* 5. Collapsible Technical Details & Budgets (Progressive Disclosure) */}
      <section className="rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)]">
        <button
          type="button"
          onClick={() => setShowTechnical((prev) => !prev)}
          aria-expanded={showTechnical}
          className="flex w-full items-center justify-between px-6 py-4 text-left transition hover:bg-[var(--bg-muted)]"
        >
          <div className="flex items-center gap-2.5">
            {showTechnical ? (
              <ChevronDown className="h-4 w-4 text-[var(--text-muted)]" aria-hidden="true" />
            ) : (
              <ChevronRight className="h-4 w-4 text-[var(--text-muted)]" aria-hidden="true" />
            )}
            <span className="text-sm font-semibold text-[var(--text-primary)]">
              Technical Details, Size Budgets &amp; Bundle Status
            </span>
            <span className="text-xs text-[var(--text-muted)]">
              (For developers &amp; CI verification)
            </span>
          </div>
          <span className="font-mono text-xs text-[var(--text-muted)]">
            {showTechnical ? "Hide" : "Show"}
          </span>
        </button>

        {showTechnical && (
          <div className="grid gap-6 border-t border-[var(--border)] p-6 md:grid-cols-3">
            {/* CODEMAP Budget */}
            <div className="space-y-4">
              <div className="flex items-center justify-between">
                <h3 className="text-xs font-semibold uppercase tracking-wider text-[var(--text-secondary)]">
                  CODEMAP Size Cap
                </h3>
                <button
                  type="button"
                  onClick={() => onNavigate("codemap")}
                  className="text-xs font-semibold text-[var(--ochre)] hover:underline"
                >
                  Inspect →
                </button>
              </div>
              <BudgetBar
                label="Lines"
                value={overview.codemap.lines}
                max={overview.codemap.max_lines}
                unit="lines"
              />
              <BudgetBar
                label="File Size"
                value={Math.round((overview.codemap.bytes / 1024) * 10) / 10}
                max={Math.round(overview.codemap.max_bytes / 1024)}
                unit="KB"
                accent
              />
              <div className="text-xs text-[var(--text-muted)]">
                Overflow Shards: <strong className="text-[var(--text-primary)]">{overview.shards.length}</strong>
              </div>
            </div>

            {/* Lean AGENTS Budget */}
            <div className="space-y-4">
              <div className="flex items-center justify-between">
                <h3 className="text-xs font-semibold uppercase tracking-wider text-[var(--text-secondary)]">
                  Lean AGENTS Budget
                </h3>
                <button
                  type="button"
                  onClick={() => onNavigate("agents")}
                  className="text-xs font-semibold text-[var(--ochre)] hover:underline"
                >
                  Configure →
                </button>
              </div>
              {overview.agents.exists ? (
                <>
                  <BudgetBar
                    label="AGENTS.md Lines"
                    value={overview.agents.lines}
                    max={overview.agents.max_lines}
                    unit="lines"
                  />
                  <BudgetBar
                    label="Estimated Tokens"
                    value={overview.agents.estimated_tokens}
                    max={overview.agents.max_tokens}
                    unit="tokens"
                    accent
                  />
                </>
              ) : (
                <div className="space-y-2.5">
                  <p className="text-xs text-[var(--text-muted)]">
                    No root <code>AGENTS.md</code> file found. Create one with Atlas&apos;s Lean
                    template to enable AI instructions and bundle export.
                  </p>
                  <button
                    type="button"
                    onClick={() => void onInitAgents()}
                    disabled={busyAction !== null}
                    className="rounded-[6px] border border-[var(--border)] bg-[var(--bg-muted)] px-3 py-1.5 text-xs font-semibold text-[var(--text-primary)] transition hover:border-[var(--border-strong)] hover:bg-[var(--bg-hover)] disabled:opacity-50"
                  >
                    {busyAction === "agents-init" ? "Creating..." : "Create Lean AGENTS.md"}
                  </button>
                </div>
              )}
              <div className="text-xs text-[var(--text-muted)]">
                Triggered Skills:{" "}
                <strong className="text-[var(--text-primary)]">
                  {overview.agents.skills_total}
                </strong>{" "}
                ({overview.agents.skills_generated} generated · {overview.agents.skills_user} custom)
              </div>
            </div>

            {/* Export & Deterministic Hashes */}
            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <h3 className="text-xs font-semibold uppercase tracking-wider text-[var(--text-secondary)]">
                  Build Fingerprints &amp; Export
                </h3>
                <button
                  type="button"
                  onClick={() => onNavigate("validation")}
                  className="inline-flex items-center gap-1 text-xs font-semibold text-[var(--ochre)] hover:underline"
                >
                  <ShieldCheck className="h-3.5 w-3.5" aria-hidden="true" />
                  Checks
                </button>
              </div>
              <dl className="space-y-2 text-xs">
                <div className="flex justify-between gap-2">
                  <dt className="text-[var(--text-muted)]">Source SHA</dt>
                  <dd className="font-mono font-medium text-[var(--text-primary)]">
                    {overview.source_sha
                      ? overview.source_sha.replace(/^sha256:/, "").slice(0, 12)
                      : "—"}
                  </dd>
                </div>
                <div className="flex justify-between gap-2">
                  <dt className="text-[var(--text-muted)]">Graph Hash</dt>
                  <dd className="font-mono font-medium text-[var(--text-primary)]">
                    {overview.graph_hash
                      ? overview.graph_hash.replace(/^sha256:/, "").slice(0, 12)
                      : "—"}
                  </dd>
                </div>
                <div className="flex justify-between gap-2">
                  <dt className="text-[var(--text-muted)]">Export Bundle</dt>
                  <dd
                    className={`font-semibold ${
                      !overview.bundle.exists
                        ? "text-[var(--text-muted)]"
                        : overview.bundle.valid_manifest &&
                          overview.bundle.matches_graph_hash
                        ? "text-[var(--success-fg)]"
                        : "text-[var(--warn)]"
                    }`}
                  >
                    {!overview.bundle.exists
                      ? "Not exported"
                      : overview.bundle.valid_manifest &&
                        overview.bundle.matches_graph_hash
                      ? `Verified (${overview.bundle.file_count} files)`
                      : "Needs re-export"}
                  </dd>
                </div>
              </dl>
              <button
                type="button"
                onClick={onExport}
                disabled={busyAction !== null || !overview.agents.exists}
                className="w-full rounded-[6px] border border-[var(--border)] bg-[var(--bg-muted)] px-3 py-2 text-xs font-semibold text-[var(--text-primary)] transition hover:border-[var(--border-strong)] hover:bg-[var(--bg-hover)] disabled:opacity-50"
              >
                {busyAction === "export"
                  ? "Exporting..."
                  : overview.agents.exists
                  ? "Export Shareable Bundle"
                  : "Requires AGENTS.md to Export"}
              </button>
            </div>
          </div>
        )}
      </section>
    </div>
  );
}
