import { useEffect, useMemo, useState } from "react";
import {
  Check,
  ChevronDown,
  ChevronRight,
  Code2,
  Copy,
  ExternalLink,
  FileText,
  FolderTree,
  GitFork,
  Hash,
  Layers,
  Search,
  Sparkles,
  X,
} from "lucide-react";
import { api } from "../api";
import type { FileDetailResponse, ShardMeta, SymbolRecord } from "../types";
import {
  parseCodemap,
  sectionSlug,
  type TopologyNode,
} from "../utils/codemapParser";
import {
  CodemapTree,
  getAllDirPaths,
  getTopLevelDirPaths,
} from "./CodemapTree";

interface CodemapViewProps {
  onInspectSymbol?: (sym: SymbolRecord) => void;
  onInspectFile?: (path: string, line?: number) => void;
  onOpenGraph?: (symbolId: string) => void;
}

function CopyButton({
  value,
  label = "Copy",
}: {
  value: string;
  label?: string;
}) {
  const [copied, setCopied] = useState(false);

  const handleCopy = () => {
    if (!value) return;
    navigator.clipboard?.writeText(value).catch(() => {});
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1500);
  };

  return (
    <button
      type="button"
      onClick={handleCopy}
      disabled={!value}
      className="inline-flex shrink-0 items-center gap-1 rounded-[5px] border border-[var(--border)] bg-[var(--bg-muted)] px-2 py-1 font-mono text-[10.5px] font-medium text-[var(--text-secondary)] transition hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)] disabled:opacity-40"
    >
      {copied ? (
        <>
          <Check className="h-3 w-3 text-[var(--success)]" />
          Copied
        </>
      ) : (
        <>
          <Copy className="h-3 w-3" />
          {label}
        </>
      )}
    </button>
  );
}

export function CodemapView({
  onInspectSymbol,
  onInspectFile,
  onOpenGraph,
}: CodemapViewProps) {
  const [content, setContent] = useState<string>("");
  const [lines, setLines] = useState(0);
  const [maxLines, setMaxLines] = useState(2000);
  const [bytes, setBytes] = useState(0);
  const [maxBytes, setMaxBytes] = useState(61440);
  const [sections, setSections] = useState<string[]>([]);
  const [shards, setShards] = useState<ShardMeta[]>([]);
  const [activeShard, setActiveShard] = useState<{
    key: string;
    section: string;
    records: unknown[];
  } | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [viewMode, setViewMode] = useState<"visual" | "raw">("visual");
  const [activeSectionId, setActiveSectionId] = useState<string>("metadata");

  const [searchQuery, setSearchQuery] = useState("");
  const [expandedPaths, setExpandedPaths] = useState<Set<string>>(new Set());
  const [selectedNode, setSelectedNode] = useState<TopologyNode | null>(null);
  const [selectedFileDetail, setSelectedFileDetail] =
    useState<FileDetailResponse | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);

  const [activeEntryGroup, setActiveEntryGroup] = useState<string>("");
  const [expandedSigFiles, setExpandedSigFiles] = useState<Set<string>>(
    new Set()
  );
  const [sigFilter, setSigFilter] = useState("");

  useEffect(() => {
    api
      .codemap()
      .then((res) => {
        setContent(res.content);
        setLines(res.stats?.lines ?? 0);
        setMaxLines(res.stats?.max_lines ?? 2000);
        setBytes(res.stats?.bytes ?? 0);
        setMaxBytes(res.stats?.max_bytes ?? 61440);
        setSections(res.sections ?? []);
        setShards(res.shards ?? []);
      })
      .catch((err: Error) => setError(err.message));
  }, []);

  const parsed = useMemo(() => parseCodemap(content), [content]);

  useEffect(() => {
    if (parsed.topology.tree.length > 0) {
      setExpandedPaths(new Set(getTopLevelDirPaths(parsed.topology.tree)));
    }
    if (parsed.entries.groups.length > 0 && !activeEntryGroup) {
      setActiveEntryGroup(parsed.entries.groups[0].label);
    }
    if (parsed.signatures.files.length > 0) {
      setExpandedSigFiles(new Set([parsed.signatures.files[0].file]));
    }
  }, [parsed]);

  const loadShard = (key: string) => {
    api
      .shard(key)
      .then((res) =>
        setActiveShard({
          key: res.key,
          section: res.section,
          records: res.records,
        })
      )
      .catch((err: Error) => setError(err.message));
  };

  const handleSelectFile = (node: TopologyNode) => {
    setSelectedNode(node);
    setSelectedFileDetail(null);
    setDetailLoading(true);
    api
      .fileDetail(node.path)
      .then((detail) => setSelectedFileDetail(detail))
      .catch(() => setSelectedFileDetail(null))
      .finally(() => setDetailLoading(false));
  };

  const toggleDir = (dirPath: string) => {
    setExpandedPaths((prev) => {
      const next = new Set(prev);
      if (next.has(dirPath)) next.delete(dirPath);
      else next.add(dirPath);
      return next;
    });
  };

  const jumpToSection = (id: string) => {
    setActiveSectionId(id);
    if (viewMode !== "visual") {
      setViewMode("visual");
      window.setTimeout(() => {
        document
          .getElementById(`section-${id}`)
          ?.scrollIntoView({ behavior: "smooth", block: "start" });
      }, 60);
    } else {
      document
        .getElementById(`section-${id}`)
        ?.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  };

  const toggleSigFile = (file: string) => {
    setExpandedSigFiles((prev) => {
      const next = new Set(prev);
      if (next.has(file)) next.delete(file);
      else next.add(file);
      return next;
    });
  };

  if (error) {
    return (
      <div className="rounded-[8px] border border-[var(--danger)]/30 bg-[var(--danger-faint)] p-4 text-xs text-[var(--danger)]">
        {error}
      </div>
    );
  }

  const linePct = maxLines > 0 ? Math.min(100, Math.round((lines / maxLines) * 100)) : 0;
  const bytePct = maxBytes > 0 ? Math.min(100, Math.round((bytes / maxBytes) * 100)) : 0;

  const filteredSigFiles = parsed.signatures.files.filter((group) => {
    const q = sigFilter.trim().toLowerCase();
    if (!q) return true;
    return (
      group.file.toLowerCase().includes(q) ||
      group.items.some(
        (item) =>
          item.symbolId.toLowerCase().includes(q) ||
          item.signature.toLowerCase().includes(q)
      )
    );
  });

  const currentEntryGroup =
    parsed.entries.groups.find((g) => g.label === activeEntryGroup) ??
    parsed.entries.groups[0] ??
    null;

  const navItems = [
    { id: "metadata", label: "Metadata" },
    ...sections.map((s) => ({ id: sectionSlug(s), label: s })),
  ];

  const renderShardRefList = (refs: { key: string; description: string }[]) => {
    if (refs.length === 0) return null;
    return (
      <div className="mt-3 space-y-2">
        {refs.map((ref) => (
          <button
            key={ref.key}
            type="button"
            onClick={() => loadShard(ref.key)}
            className="flex w-full items-center justify-between gap-3 rounded-[8px] border border-[var(--border)] bg-[var(--bg-muted)] px-3.5 py-2.5 text-left transition hover:border-[var(--ochre-border)] hover:bg-[var(--bg-hover)]"
          >
            <div className="flex min-w-0 items-center gap-2.5">
              <Layers className="h-3.5 w-3.5 shrink-0 text-[var(--ochre)]" />
              <span className="font-mono text-xs font-semibold text-[var(--text-primary)]">
                {ref.key}
              </span>
              <span className="truncate text-xs text-[var(--text-secondary)]">
                {ref.description}
              </span>
            </div>
            <span className="shrink-0 font-mono text-[10.5px] font-semibold text-[var(--ochre)]">
              Inspect shard →
            </span>
          </button>
        ))}
      </div>
    );
  };

  return (
    <div className="grid gap-6 lg:grid-cols-12">
      {/* Left Sidebar */}
      <aside className="space-y-4 lg:col-span-3">
        <div className="space-y-3 rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-4">
          <div className="flex items-center gap-2 font-mono text-[10.5px] font-semibold uppercase tracking-[0.07em] text-[var(--text-muted)]">
            <FileText className="h-3.5 w-3.5 text-[var(--ochre)]" />
            CODEMAP Budget
          </div>

          <div className="space-y-2.5 text-xs">
            <div>
              <div className="flex justify-between">
                <span className="text-[var(--text-secondary)]">Lines</span>
                <span className="font-mono font-semibold text-[var(--text-primary)]">
                  {lines} / {maxLines}
                </span>
              </div>
              <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-[var(--bg-muted)]">
                <div
                  className="h-full rounded-full bg-[var(--ochre)] transition-all"
                  style={{ width: `${linePct}%` }}
                />
              </div>
            </div>

            <div>
              <div className="flex justify-between">
                <span className="text-[var(--text-secondary)]">Size</span>
                <span className="font-mono font-semibold text-[var(--text-primary)]">
                  {(bytes / 1024).toFixed(1)} / {(maxBytes / 1024).toFixed(0)} KB
                </span>
              </div>
              <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-[var(--bg-muted)]">
                <div
                  className="h-full rounded-full bg-[var(--success)] transition-all"
                  style={{ width: `${bytePct}%` }}
                />
              </div>
            </div>
          </div>

          <div className="border-t border-[var(--border)] pt-3">
            <div className="font-mono text-[10.5px] font-semibold uppercase tracking-[0.07em] text-[var(--text-muted)]">
              Sections
            </div>
            <nav className="mt-2 space-y-1">
              {navItems.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => jumpToSection(item.id)}
                  className={`flex w-full items-center justify-between rounded-[6px] px-2.5 py-1.5 text-left text-xs font-medium transition ${
                    activeSectionId === item.id && viewMode === "visual"
                      ? "bg-[var(--ochre-faint)] font-semibold text-[var(--ochre)]"
                      : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                  }`}
                >
                  <span className="truncate">{item.label}</span>
                </button>
              ))}
            </nav>
          </div>
        </div>

        <div className="space-y-2 rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-4">
          <div className="flex items-center gap-2 font-mono text-[10.5px] font-semibold uppercase tracking-[0.07em] text-[var(--text-muted)]">
            <Layers className="h-3.5 w-3.5 text-[var(--text-primary)]" />
            Graph Shards ({shards.length})
          </div>
          {shards.length === 0 ? (
            <p className="text-xs text-[var(--text-muted)]">
              No overflow shards spilled.
            </p>
          ) : (
            <div className="space-y-1.5">
              {shards.map((shard) => (
                <button
                  key={shard.key}
                  type="button"
                  onClick={() => loadShard(shard.key)}
                  className={`flex w-full items-center justify-between rounded-[5px] border px-2.5 py-2 text-left font-mono text-[11px] transition ${
                    activeShard?.key === shard.key
                      ? "border-[var(--ochre)] bg-[var(--ochre-faint)] font-semibold text-[var(--ochre)]"
                      : "border-[var(--border)] bg-[var(--bg-muted)] text-[var(--text-primary)] hover:bg-[var(--bg-hover)]"
                  }`}
                >
                  <span className="truncate">{shard.key}</span>
                  <span className="text-[var(--text-muted)]">{shard.records}</span>
                </button>
              ))}
            </div>
          )}
        </div>
      </aside>

      {/* Main Content Area */}
      <div className="min-w-0 space-y-5 lg:col-span-9">
        {/* Top Bar with Visual / Raw Toggle */}
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] px-4 py-3">
          <div className="flex items-center gap-2.5">
            <FileText className="h-4 w-4 text-[var(--ochre)]" />
            <div>
              <div className="text-sm font-semibold tracking-tight text-[var(--text-primary)]">
                CODEMAP.md
              </div>
              <div className="text-[11px] text-[var(--text-muted)]">
                Deterministic repository topology, entries, and symbol index
              </div>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <div className="inline-flex rounded-[7px] border border-[var(--border)] bg-[var(--bg-muted)] p-0.5">
              <button
                type="button"
                onClick={() => setViewMode("visual")}
                className={`inline-flex items-center gap-1.5 rounded-[5px] px-3 py-1.5 text-xs font-semibold transition ${
                  viewMode === "visual"
                    ? "bg-[var(--bg-card)] text-[var(--text-primary)] shadow-sm"
                    : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                }`}
              >
                <FolderTree className="h-3.5 w-3.5" />
                Visual View
              </button>
              <button
                type="button"
                onClick={() => setViewMode("raw")}
                className={`inline-flex items-center gap-1.5 rounded-[5px] px-3 py-1.5 text-xs font-semibold transition ${
                  viewMode === "raw"
                    ? "bg-[var(--bg-card)] text-[var(--text-primary)] shadow-sm"
                    : "text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                }`}
              >
                <Code2 className="h-3.5 w-3.5" />
                Raw Markdown
              </button>
            </div>
            <CopyButton value={content} label="Copy MD" />
          </div>
        </div>

        {/* Active Shard Inspector */}
        {activeShard && (
          <div className="rounded-[12px] border border-[var(--ochre-border)] bg-[var(--bg-card)] p-4">
            <div className="flex items-center justify-between">
              <div className="font-mono text-xs font-semibold text-[var(--ochre)]">
                Shard: {activeShard.key} ({activeShard.records.length} records)
              </div>
              <button
                type="button"
                onClick={() => setActiveShard(null)}
                className="inline-flex items-center gap-1 text-xs font-semibold text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
              >
                <X className="h-3.5 w-3.5" />
                Close
              </button>
            </div>
            <pre className="mt-3 max-h-72 overflow-auto rounded-[6px] border border-[var(--code-border)] bg-[var(--code-bg)] p-3 font-mono text-[11px] text-[var(--code-text)]">
              {JSON.stringify(activeShard.records.slice(0, 50), null, 2)}
            </pre>
          </div>
        )}

        {viewMode === "raw" ? (
          <div className="rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-4">
            <div className="mb-3 flex items-center justify-between border-b border-[var(--border)] pb-2.5 text-xs text-[var(--text-muted)]">
              <span className="font-mono">
                Original generated CODEMAP.md · {lines} lines ·{" "}
                {(bytes / 1024).toFixed(1)} KB
              </span>
              <CopyButton value={content} label="Copy All" />
            </div>
            <pre className="max-h-[75vh] overflow-auto rounded-[8px] border border-[var(--code-border)] bg-[var(--code-bg)] p-4 font-mono text-[12px] leading-relaxed text-[var(--code-text)]">
              {content}
            </pre>
          </div>
        ) : (
          <>
            {/* A. CODEMAP Metadata */}
            <section
              id="section-metadata"
              className="scroll-mt-20 rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-5"
            >
              <div className="mb-3 flex items-center gap-2 font-mono text-[10.5px] font-semibold uppercase tracking-[0.07em] text-[var(--text-muted)]">
                <Hash className="h-3.5 w-3.5 text-[var(--ochre)]" />
                CODEMAP Metadata
              </div>
              <div className="grid gap-3 md:grid-cols-2">
                <div className="rounded-[8px] border border-[var(--border)] bg-[var(--bg-muted)] p-3">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                      Source SHA
                    </span>
                    <CopyButton value={parsed.metadata.sourceSha} />
                  </div>
                  <div className="mt-1.5 overflow-x-auto whitespace-nowrap font-mono text-xs text-[var(--text-primary)] select-all">
                    {parsed.metadata.sourceSha || "—"}
                  </div>
                </div>

                <div className="rounded-[8px] border border-[var(--border)] bg-[var(--bg-muted)] p-3">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                      Graph Hash
                    </span>
                    <CopyButton value={parsed.metadata.graphHash} />
                  </div>
                  <div className="mt-1.5 overflow-x-auto whitespace-nowrap font-mono text-xs text-[var(--text-primary)] select-all">
                    {parsed.metadata.graphHash || "—"}
                  </div>
                </div>

                <div className="rounded-[8px] border border-[var(--border)] bg-[var(--bg-muted)] p-3">
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                    Atlas Version
                  </div>
                  <div className="mt-1.5 font-mono text-xs font-semibold text-[var(--text-primary)]">
                    {parsed.metadata.atlasVersion || "—"}
                  </div>
                </div>

                <div className="rounded-[8px] border border-[var(--border)] bg-[var(--bg-muted)] p-3">
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                    Coverage
                  </div>
                  <div className="mt-1.5 text-xs leading-relaxed text-[var(--text-secondary)]">
                    {parsed.metadata.coverage || "—"}
                  </div>
                </div>
              </div>
            </section>

            {/* B. Repository Topology (Priority) */}
            <section
              id="section-topology"
              className="scroll-mt-20 rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-5"
            >
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border)] pb-3.5">
                <div>
                  <div className="flex items-center gap-2">
                    <FolderTree className="h-4 w-4 text-[var(--ochre)]" />
                    <h2 className="text-sm font-semibold tracking-tight text-[var(--text-primary)]">
                      Repository Topology
                    </h2>
                  </div>
                  <p className="mt-0.5 font-mono text-[11px] text-[var(--text-muted)]">
                    {parsed.topology.folderCount} folders · {parsed.topology.fileCount} files
                  </p>
                </div>

                {parsed.topology.hasTree && (
                  <div className="flex flex-wrap items-center gap-2">
                    <div className="relative">
                      <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
                      <input
                        type="text"
                        value={searchQuery}
                        onChange={(e) => setSearchQuery(e.target.value)}
                        placeholder="Search files & folders..."
                        className="w-52 rounded-[6px] border border-[var(--border)] bg-[var(--bg-muted)] py-1.5 pr-7 pl-8 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--ochre)] focus:outline-none"
                      />
                      {searchQuery && (
                        <button
                          type="button"
                          onClick={() => setSearchQuery("")}
                          className="absolute top-1/2 right-2 -translate-y-1/2 text-[var(--text-muted)] hover:text-[var(--text-primary)]"
                          aria-label="Clear search"
                        >
                          <X className="h-3 w-3" />
                        </button>
                      )}
                    </div>

                    <button
                      type="button"
                      onClick={() =>
                        setExpandedPaths(
                          new Set(getAllDirPaths(parsed.topology.tree))
                        )
                      }
                      className="rounded-[6px] border border-[var(--border)] bg-[var(--bg-muted)] px-2.5 py-1.5 text-xs font-medium text-[var(--text-secondary)] transition hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                    >
                      Expand all
                    </button>
                    <button
                      type="button"
                      onClick={() => setExpandedPaths(new Set())}
                      className="rounded-[6px] border border-[var(--border)] bg-[var(--bg-muted)] px-2.5 py-1.5 text-xs font-medium text-[var(--text-secondary)] transition hover:bg-[var(--bg-hover)] hover:text-[var(--text-primary)]"
                    >
                      Collapse all
                    </button>
                  </div>
                )}
              </div>

              <div className="mt-3">
                {parsed.topology.hasTree ? (
                  <CodemapTree
                    nodes={parsed.topology.tree}
                    expandedPaths={expandedPaths}
                    selectedPath={selectedNode?.path ?? null}
                    searchQuery={searchQuery}
                    onToggleDir={toggleDir}
                    onSelectFile={handleSelectFile}
                  />
                ) : (
                  <pre className="max-h-96 overflow-auto rounded-[8px] border border-[var(--code-border)] bg-[var(--code-bg)] p-3 font-mono text-xs text-[var(--code-text)]">
                    {parsed.sections.find((s) => s.id === "topology")?.rawBody ||
                      "No topology section found."}
                  </pre>
                )}
              </div>

              {renderShardRefList(parsed.topology.shardRefs)}

              {/* Selected File Path & Metadata Panel */}
              {selectedNode && (
                <div className="mt-4 rounded-[10px] border border-[var(--border-strong)] bg-[var(--bg-muted)] p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="min-w-0 flex-1">
                      <div className="text-[10.5px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                        Selected File
                      </div>
                      <div className="mt-0.5 overflow-x-auto whitespace-nowrap font-mono text-xs font-semibold text-[var(--text-primary)] select-all">
                        {selectedNode.path}
                      </div>
                    </div>
                    <div className="flex items-center gap-2">
                      <CopyButton value={selectedNode.path} label="Copy Path" />
                      {onInspectFile && (
                        <button
                          type="button"
                          onClick={() => onInspectFile(selectedNode.path, 1)}
                          className="inline-flex items-center gap-1 rounded-[5px] border border-[var(--ochre-border)] bg-[var(--ochre-faint)] px-2.5 py-1 text-[11px] font-semibold text-[var(--ochre)] transition hover:opacity-90"
                        >
                          <ExternalLink className="h-3 w-3" />
                          View Source
                        </button>
                      )}
                    </div>
                  </div>

                  {selectedNode.stats && (
                    <div className="mt-3 flex flex-wrap gap-3 text-xs">
                      <span className="rounded-[5px] border border-[var(--border)] bg-[var(--bg-card)] px-2.5 py-1 font-mono text-[11px] text-[var(--text-secondary)]">
                        Language:{" "}
                        <strong className="text-[var(--text-primary)]">
                          {selectedNode.stats.language}
                        </strong>
                      </span>
                      <span className="rounded-[5px] border border-[var(--border)] bg-[var(--bg-card)] px-2.5 py-1 font-mono text-[11px] text-[var(--text-secondary)]">
                        Lines:{" "}
                        <strong className="text-[var(--text-primary)]">
                          {selectedNode.stats.lines}
                        </strong>
                      </span>
                      <span className="rounded-[5px] border border-[var(--border)] bg-[var(--bg-card)] px-2.5 py-1 font-mono text-[11px] text-[var(--text-secondary)]">
                        Symbols:{" "}
                        <strong className="text-[var(--text-primary)]">
                          {selectedNode.stats.symbols}
                        </strong>
                      </span>
                      <span className="rounded-[5px] border border-[var(--border)] bg-[var(--bg-card)] px-2.5 py-1 font-mono text-[11px] text-[var(--text-secondary)]">
                        Opaque:{" "}
                        <strong className="text-[var(--text-primary)]">
                          {selectedNode.stats.opaque ? "yes" : "no"}
                        </strong>
                      </span>
                    </div>
                  )}

                  {detailLoading && (
                    <div className="mt-3 text-xs text-[var(--text-muted)]">
                      Loading symbol metadata...
                    </div>
                  )}

                  {selectedFileDetail && selectedFileDetail.symbols.length > 0 && (
                    <div className="mt-3 border-t border-[var(--border)] pt-3">
                      <div className="mb-2 font-mono text-[10.5px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">
                        Symbols in file ({selectedFileDetail.symbols.length})
                      </div>
                      <div className="max-h-48 space-y-1 overflow-y-auto pr-1">
                        {selectedFileDetail.symbols.map((sym) => (
                          <div
                            key={sym.id}
                            className="flex items-center justify-between gap-2 rounded-[6px] border border-[var(--border)] bg-[var(--bg-card)] px-2.5 py-1.5 text-xs"
                          >
                            <button
                              type="button"
                              onClick={() => onInspectSymbol?.(sym)}
                              className="min-w-0 flex-1 truncate text-left font-mono text-[11.5px] text-[var(--text-primary)] hover:text-[var(--ochre)]"
                              title={sym.signature}
                            >
                              <span className="text-[var(--text-muted)]">
                                [{sym.kind}]{" "}
                              </span>
                              {sym.qualified_name}
                              <span className="text-[var(--text-muted)]">
                                {" "}
                                :L{sym.line}
                              </span>
                            </button>
                            {onOpenGraph && (
                              <button
                                type="button"
                                onClick={() => onOpenGraph(sym.id)}
                                className="inline-flex shrink-0 items-center gap-1 rounded-[4px] border border-[var(--border)] bg-[var(--bg-muted)] px-2 py-0.5 font-mono text-[10px] font-semibold text-[var(--text-secondary)] hover:border-[var(--ochre-border)] hover:text-[var(--ochre)]"
                              >
                                <GitFork className="h-3 w-3" />
                                Graph
                              </button>
                            )}
                          </div>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </section>

            {/* C. Entries Section */}
            {parsed.sections.some((s) => s.id === "entries") && (
              <section
                id="section-entries"
                className="scroll-mt-20 rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-5"
              >
                <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border)] pb-3">
                  <div className="flex items-center gap-2">
                    <Sparkles className="h-4 w-4 text-[var(--ochre)]" />
                    <h2 className="text-sm font-semibold tracking-tight text-[var(--text-primary)]">
                      Entries
                    </h2>
                  </div>

                  {parsed.entries.groups.length > 0 && (
                    <div className="flex flex-wrap gap-1.5">
                      {parsed.entries.groups.map((g) => (
                        <button
                          key={g.label}
                          type="button"
                          onClick={() => setActiveEntryGroup(g.label)}
                          className={`rounded-[6px] border px-2.5 py-1 text-xs font-semibold transition ${
                            currentEntryGroup?.label === g.label
                              ? "border-[var(--ochre-border)] bg-[var(--ochre-faint)] text-[var(--ochre)]"
                              : "border-[var(--border)] bg-[var(--bg-muted)] text-[var(--text-secondary)] hover:text-[var(--text-primary)]"
                          }`}
                        >
                          {g.label} ({g.items.length})
                        </button>
                      ))}
                    </div>
                  )}
                </div>

                {currentEntryGroup ? (
                  <div className="mt-3 max-h-80 overflow-auto rounded-[8px] border border-[var(--border)]">
                    <table className="w-full border-collapse text-left text-xs">
                      <thead className="sticky top-0 bg-[var(--bg-muted)] font-mono text-[10.5px] uppercase tracking-wider text-[var(--text-muted)]">
                        <tr>
                          <th className="border-b border-[var(--border)] px-3 py-2">
                            Entry
                          </th>
                          <th className="border-b border-[var(--border)] px-3 py-2">
                            Target
                          </th>
                          <th className="border-b border-[var(--border)] px-3 py-2">
                            Location
                          </th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[var(--border)]">
                        {currentEntryGroup.items.map((item, idx) => (
                          <tr
                            key={`${item.name}-${item.location}-${idx}`}
                            className="hover:bg-[var(--bg-hover)]"
                          >
                            <td className="whitespace-nowrap px-3 py-2 font-mono font-semibold text-[var(--text-primary)]">
                              {item.name}
                            </td>
                            <td className="whitespace-nowrap px-3 py-2 font-mono">
                              {item.resolved &&
                              item.target.startsWith("symbol:") &&
                              onOpenGraph ? (
                                <button
                                  type="button"
                                  onClick={() => onOpenGraph(item.target)}
                                  className="text-[var(--ochre)] hover:underline"
                                >
                                  {item.target}
                                </button>
                              ) : (
                                <span
                                  className={
                                    item.resolved
                                      ? "text-[var(--text-secondary)]"
                                      : "text-[var(--text-muted)]"
                                  }
                                >
                                  {item.target}
                                </span>
                              )}
                            </td>
                            <td className="whitespace-nowrap px-3 py-2 font-mono text-[var(--text-muted)]">
                              {item.location}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : null}

                {renderShardRefList(parsed.entries.shardRefs)}
              </section>
            )}

            {/* C. Signatures Section */}
            {parsed.sections.some((s) => s.id === "signatures") && (
              <section
                id="section-signatures"
                className="scroll-mt-20 rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-5"
              >
                <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--border)] pb-3">
                  <div>
                    <h2 className="text-sm font-semibold tracking-tight text-[var(--text-primary)]">
                      Signatures ({parsed.signatures.files.length} files inline)
                    </h2>
                  </div>
                  {parsed.signatures.files.length > 0 && (
                    <div className="relative">
                      <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-[var(--text-muted)]" />
                      <input
                        type="text"
                        value={sigFilter}
                        onChange={(e) => setSigFilter(e.target.value)}
                        placeholder="Filter signatures..."
                        className="w-52 rounded-[6px] border border-[var(--border)] bg-[var(--bg-muted)] py-1.5 pr-3 pl-8 text-xs text-[var(--text-primary)] placeholder:text-[var(--text-muted)] focus:border-[var(--ochre)] focus:outline-none"
                      />
                    </div>
                  )}
                </div>

                {filteredSigFiles.length > 0 && (
                  <div className="mt-3 max-h-[420px] space-y-2 overflow-y-auto pr-1">
                    {filteredSigFiles.map((group) => {
                      const isOpen =
                        Boolean(sigFilter.trim()) ||
                        expandedSigFiles.has(group.file);
                      return (
                        <div
                          key={group.file}
                          className="rounded-[8px] border border-[var(--border)] bg-[var(--bg-muted)]"
                        >
                          <button
                            type="button"
                            onClick={() => toggleSigFile(group.file)}
                            className="flex w-full items-center justify-between gap-2 px-3 py-2 text-left transition hover:bg-[var(--bg-hover)]"
                          >
                            <span className="flex min-w-0 items-center gap-2 font-mono text-xs font-semibold text-[var(--text-primary)]">
                              {isOpen ? (
                                <ChevronDown className="h-3.5 w-3.5 shrink-0 text-[var(--text-muted)]" />
                              ) : (
                                <ChevronRight className="h-3.5 w-3.5 shrink-0 text-[var(--text-muted)]" />
                              )}
                              <span className="truncate">{group.file}</span>
                            </span>
                            <span className="shrink-0 font-mono text-[10.5px] text-[var(--text-muted)]">
                              {group.items.length}
                            </span>
                          </button>

                          {isOpen && (
                            <div className="divide-y divide-[var(--border)] border-t border-[var(--border)] bg-[var(--bg-card)]">
                              {group.items.map((item) => (
                                <div
                                  key={item.symbolId}
                                  className="overflow-x-auto px-3 py-2 font-mono text-[11.5px]"
                                >
                                  <div className="flex items-center justify-between gap-3">
                                    <span className="whitespace-nowrap font-semibold text-[var(--ochre)]">
                                      {item.symbolId}
                                    </span>
                                    {item.line !== null && (
                                      <span className="shrink-0 text-[10.5px] text-[var(--text-muted)]">
                                        L{item.line}
                                      </span>
                                    )}
                                  </div>
                                  <div className="mt-1 whitespace-nowrap text-[var(--code-text)]">
                                    {item.signature}
                                  </div>
                                </div>
                              ))}
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                )}

                {renderShardRefList(parsed.signatures.shardRefs)}
              </section>
            )}

            {/* C. Remaining Sections (Call chains, Data flow, Opaque files, etc.) */}
            {parsed.sections
              .filter(
                (s) =>
                  s.id !== "topology" &&
                  s.id !== "entries" &&
                  s.id !== "signatures"
              )
              .map((sec) => {
                const detail = parsed.otherSections[sec.id] ?? {
                  shardRefs: [],
                  lines: [],
                };
                return (
                  <section
                    key={sec.id}
                    id={`section-${sec.id}`}
                    className="scroll-mt-20 rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-5"
                  >
                    <h2 className="text-sm font-semibold tracking-tight text-[var(--text-primary)]">
                      {sec.title}
                    </h2>

                    {renderShardRefList(detail.shardRefs)}

                    {detail.lines.length > 0 && (
                      <div className="mt-3 max-h-72 overflow-auto rounded-[8px] border border-[var(--code-border)] bg-[var(--code-bg)] p-3 font-mono text-[11.5px] leading-relaxed text-[var(--code-text)]">
                        {detail.lines.map((line, i) => (
                          <div key={i} className="whitespace-nowrap">
                            {line}
                          </div>
                        ))}
                      </div>
                    )}
                  </section>
                );
              })}
          </>
        )}
      </div>
    </div>
  );
}
