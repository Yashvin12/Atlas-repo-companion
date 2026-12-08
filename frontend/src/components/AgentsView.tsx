import { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  BookOpen,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Cpu,
  FilePlus2,
  FileText,
  Info,
  Play,
  Sparkles,
  Terminal,
  XCircle,
} from "lucide-react";
import { api } from "../api";
import type { AgentsResponse, SlimPreviewResponse } from "../types";

interface AgentsViewProps {
  onRefreshOverview: () => Promise<void>;
}

type McpToolName =
  | "list_entries"
  | "resolve_symbol"
  | "get_callers"
  | "get_callees"
  | "search_signatures";

interface SlimApplyResult {
  agents_path: string;
  skills: string[];
  kept: string[];
  relocated: string[];
  lines: number;
  estimated_tokens: number;
  estimated_cost_usd: number;
  llm_used: boolean;
  warnings: string[];
}

const MCP_TOOL_INFO: Record<
  McpToolName,
  { label: string; description: string }
> = {
  list_entries: {
    label: "list_entries — Entry Points",
    description:
      "Lists CLI commands, API routes, and exported entry points where execution begins in this repository.",
  },
  resolve_symbol: {
    label: "resolve_symbol — Find Symbol",
    description:
      "Finds the exact file, line number, and signature for a function, class, or method name.",
  },
  get_callers: {
    label: "get_callers — Incoming Calls",
    description:
      "Traces which functions or methods call a given symbol (up to 3 hops deep).",
  },
  get_callees: {
    label: "get_callees — Outgoing Calls",
    description:
      "Traces which functions or methods are called by a given symbol (up to 3 hops deep).",
  },
  search_signatures: {
    label: "search_signatures — Search Signatures",
    description:
      "Searches all parsed function, method, and class signatures using substring or prefix matching.",
  },
};

export function AgentsView({ onRefreshOverview }: AgentsViewProps) {
  const [data, setData] = useState<AgentsResponse | null>(null);
  const [preview, setPreview] = useState<SlimPreviewResponse | null>(null);
  const [applyResult, setApplyResult] = useState<SlimApplyResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [initBusy, setInitBusy] = useState(false);
  const [initSuccess, setInitSuccess] = useState<string | null>(null);

  const [inputPath, setInputPath] = useState("AGENTS.md");
  const [noLlm, setNoLlm] = useState(true);
  const [maxCostUsd, setMaxCostUsd] = useState("1.00");
  const initializedCapRef = useRef(false);

  const [expandedSkills, setExpandedSkills] = useState<Record<string, boolean>>({});
  const [showSlimControls, setShowSlimControls] = useState(false);

  const [tool, setTool] = useState<McpToolName>("list_entries");
  const [argQuery, setArgQuery] = useState("run");
  const [argDepth, setArgDepth] = useState(2);
  const [argMode, setArgMode] = useState<"substring" | "prefix">("substring");
  const [mcpBusy, setMcpBusy] = useState(false);
  const [mcpResult, setMcpResult] = useState<unknown>(null);

  const load = () => {
    api
      .agents()
      .then((res) => {
        setData(res);
        if (!initializedCapRef.current) {
          initializedCapRef.current = true;
          setMaxCostUsd((res.default_max_cost_usd ?? 1.0).toFixed(2));
          if (res.exists && !res.within_budget) {
            setShowSlimControls(true);
          }
        }
        if (!res.llm_configured) {
          setNoLlm(true);
        }
      })
      .catch((err: Error) => setError(err.message));
  };

  useEffect(() => {
    load();
  }, []);

  const parsedMaxCost = (() => {
    const n = Number.parseFloat(maxCostUsd);
    return Number.isFinite(n) && n >= 0 ? n : 1.0;
  })();

  const effectiveInputPath = inputPath.trim() || "AGENTS.md";

  const handleInitAgents = async () => {
    setInitBusy(true);
    setError(null);
    setInitSuccess(null);
    try {
      const res = await api.initAgents();
      setData(res.agents);
      setInputPath(res.path);
      setInitSuccess(
        `Created Lean ${res.path} (${res.agents.lines} lines, ~${res.agents.estimated_tokens} tokens).`
      );
      await onRefreshOverview();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setInitBusy(false);
    }
  };

  const runPreview = async () => {
    setBusy(true);
    setError(null);
    setApplyResult(null);
    try {
      const res = await api.slimPreview(effectiveInputPath, parsedMaxCost);
      setPreview(res);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const applySlim = async () => {
    setBusy(true);
    setError(null);
    try {
      const res = await api.slimApply(effectiveInputPath, noLlm, parsedMaxCost);
      setApplyResult(res);
      setPreview(null);
      load();
      await onRefreshOverview();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const toggleSkill = (skillPath: string) => {
    setExpandedSkills((prev) => ({
      ...prev,
      [skillPath]: !prev[skillPath],
    }));
  };

  const executeMcpQuery = async (
    targetTool: McpToolName,
    query: string,
    depth: number,
    mode: "substring" | "prefix"
  ) => {
    setMcpBusy(true);
    setError(null);
    try {
      let res: unknown;
      if (targetTool === "list_entries") res = await api.entries(true);
      else if (targetTool === "resolve_symbol") res = await api.resolveSymbol(query, true);
      else if (targetTool === "get_callers") res = await api.callers(query, depth, true);
      else if (targetTool === "get_callees") res = await api.callees(query, depth, true);
      else res = await api.signatures(query, mode, true);
      setMcpResult(res);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setMcpBusy(false);
    }
  };

  const runMcpTool = () => {
    void executeMcpQuery(tool, argQuery, argDepth, argMode);
  };

  const runExample = (
    exampleTool: McpToolName,
    query = "",
    depth = 2,
    mode: "substring" | "prefix" = "substring"
  ) => {
    setTool(exampleTool);
    if (query) setArgQuery(query);
    setArgDepth(depth);
    setArgMode(mode);
    void executeMcpQuery(exampleTool, query, depth, mode);
  };

  const llmAvailable = Boolean(data?.llm_configured);
  const applyBlockedByCost = !noLlm && preview !== null && !preview.within_max_cost;
  const applyBlockedByAuth = !noLlm && !llmAvailable;

  return (
    <div className="space-y-6">
      {/* Plain-English Overview Header Card */}
      <div className="rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-5">
        <div className="flex items-start gap-3">
          <div className="mt-0.5 rounded-[8px] border border-[var(--ochre-border)] bg-[var(--ochre-faint)] p-2 text-[var(--ochre)]">
            <BookOpen className="h-5 w-5" />
          </div>
          <div className="space-y-1">
            <h2 className="text-base font-semibold text-[var(--text-primary)]">
              AI Assistant Setup
            </h2>
            <p className="text-sm text-[var(--text-secondary)]">
              Keeps root instructions short so AI tools stay focused, while storing deeper guides in
              on-demand Skill files.
            </p>
          </div>
        </div>
      </div>

      {error && (
        <div
          role="alert"
          className="flex items-start gap-2 rounded-[8px] border border-[var(--danger)]/30 bg-[var(--danger-faint)] p-3.5 text-sm text-[var(--danger)]"
        >
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {data && (
        <div className="grid gap-6 lg:grid-cols-12">
          {/* Lean Root Instructions & Slimmer */}
          <div className="space-y-4 rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-5 lg:col-span-6">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <FileText className="h-4 w-4 text-[var(--ochre)]" />
                <h3 className="text-sm font-semibold text-[var(--text-primary)]">
                  Root Instructions (<code className="font-mono text-xs">AGENTS.md</code>)
                </h3>
              </div>
              <span
                className={`rounded-[5px] border px-2.5 py-1 font-mono text-xs font-semibold ${
                  data.within_budget
                    ? "border-[var(--success)]/30 bg-[var(--success-faint)] text-[var(--success-fg)]"
                    : "border-[var(--warn)]/30 bg-[var(--warn-faint)] text-[var(--warn)]"
                }`}
              >
                {data.lines} / {data.max_lines} lines max ·{" "}
                {data.estimated_tokens.toLocaleString()} / {data.max_tokens.toLocaleString()} tokens
                max
              </span>
            </div>

            {/* Required Sections */}
            <div className="space-y-2 rounded-[8px] border border-[var(--border)] bg-[var(--bg-muted)] p-3.5">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-semibold text-[var(--text-primary)]">
                  Required Sections
                </span>
                <span className="text-xs text-[var(--text-muted)]">
                  Core headings kept in the root file for every AI session
                </span>
              </div>
              <div className="flex flex-wrap gap-2">
                {Object.entries(data.fixed_sections ?? {}).map(([heading, present]) => (
                  <span
                    key={heading}
                    className={`inline-flex items-center gap-1.5 rounded-[5px] border px-2.5 py-1 text-xs font-medium ${
                      present
                        ? "border-[var(--success)]/30 bg-[var(--success-faint)] text-[var(--success-fg)]"
                        : "border-[var(--danger)]/30 bg-[var(--danger-faint)] text-[var(--danger)]"
                    }`}
                  >
                    {present ? (
                      <CheckCircle2 className="h-3.5 w-3.5" />
                    ) : (
                      <XCircle className="h-3.5 w-3.5" />
                    )}
                    {heading}
                  </span>
                ))}
              </div>
            </div>

              {data.exists ? (
              <pre className="max-h-64 overflow-auto rounded-[6px] border border-[var(--code-border)] bg-[var(--code-bg)] p-3 font-mono text-xs leading-relaxed text-[var(--code-text)]">
                {data.content}
              </pre>
            ) : (
              <div className="space-y-3 rounded-[8px] border border-[var(--ochre-border)] bg-[var(--ochre-faint)] p-4 text-xs leading-relaxed text-[var(--text-primary)]">
                <div className="font-semibold">
                  How <code className="font-mono">AGENTS.md</code> works
                </div>
                <p className="text-[var(--text-secondary)]">
                  <code className="font-mono">AGENTS.md</code> is the root instruction file that
                  AI coding assistants read automatically at the start of a session. Atlas keeps it
                  under {data.max_lines} lines / {data.max_tokens.toLocaleString()} tokens with 3
                  core sections (<strong>Map</strong>, <strong>Commands</strong>,{" "}
                  <strong>Query first, then read</strong>), and uses it when exporting{" "}
                  <code className="font-mono">atlas-bundle/</code>.
                </p>
                <div className="flex flex-wrap items-center gap-2 pt-0.5">
                  <button
                    type="button"
                    onClick={handleInitAgents}
                    disabled={initBusy || busy}
                    className="inline-flex items-center gap-1.5 rounded-[5px] bg-[var(--accent)] px-3 py-1.5 text-xs font-semibold text-[var(--accent-fg)] hover:bg-[var(--accent-hover)] disabled:opacity-50"
                  >
                    <FilePlus2 className="h-3.5 w-3.5" aria-hidden="true" />
                    {initBusy ? "Creating..." : "Create Lean AGENTS.md"}
                  </button>
                  <span className="text-[var(--text-muted)]">
                    Or enter an existing file path (e.g. <code className="font-mono">CLAUDE.md</code>) below.
                  </span>
                </div>
              </div>
            )}

            {initSuccess && (
              <div className="flex items-center gap-2 rounded-[8px] border border-[var(--success)]/30 bg-[var(--success-faint)] p-3 text-xs font-medium text-[var(--success-fg)]">
                <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span>{initSuccess}</span>
              </div>
            )}

            {/* Slim Controls (Collapsible) */}
            <div className="rounded-[8px] border border-[var(--border)] bg-[var(--bg-muted)]">
              <button
                type="button"
                aria-expanded={showSlimControls}
                onClick={() => setShowSlimControls((prev) => !prev)}
                className="flex w-full items-center justify-between gap-2 px-4 py-3 text-left transition-colors hover:bg-[var(--bg-hover)]"
              >
                <div className="flex items-center gap-2">
                  <Sparkles className="h-4 w-4 text-[var(--ochre)]" />
                  <h4 className="text-xs font-semibold uppercase tracking-wide text-[var(--text-primary)]">
                    Slim &amp; Relocate Details (<code className="font-mono normal-case">atlas slim</code>)
                  </h4>
                </div>
                <span className="inline-flex items-center gap-1 text-xs font-medium text-[var(--text-muted)]">
                  {showSlimControls ? (
                    <>
                      Hide
                      <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
                    </>
                  ) : (
                    <>
                      Configure
                      <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                    </>
                  )}
                </span>
              </button>

              {showSlimControls && (
                <div className="space-y-4 border-t border-[var(--border)] p-4">

              <div className="grid gap-3 sm:grid-cols-2">
                <div className="space-y-1">
                  <label
                    htmlFor="slim-input-path"
                    className="block text-xs font-semibold text-[var(--text-primary)]"
                  >
                    Instruction File Path
                  </label>
                  <input
                    id="slim-input-path"
                    name="slim-input-path"
                    type="text"
                    value={inputPath}
                    onChange={(e) => {
                      setInputPath(e.target.value);
                      setPreview(null);
                    }}
                    placeholder="AGENTS.md or CLAUDE.md"
                    className="w-full rounded-[5px] border border-[var(--border)] bg-[var(--code-bg)] px-3 py-1.5 font-mono text-xs text-[var(--text-primary)]"
                  />
                </div>

                <div className="space-y-1">
                  <label
                    htmlFor="slim-max-cost"
                    className="block text-xs font-semibold text-[var(--text-primary)]"
                  >
                    Max Cost Cap (USD)
                  </label>
                  <input
                    id="slim-max-cost"
                    name="slim-max-cost"
                    type="number"
                    min="0"
                    step="0.05"
                    value={maxCostUsd}
                    onChange={(e) => setMaxCostUsd(e.target.value)}
                    className="w-full rounded-[5px] border border-[var(--border)] bg-[var(--code-bg)] px-3 py-1.5 font-mono text-xs text-[var(--text-primary)]"
                  />
                </div>
              </div>

              <fieldset className="space-y-2">
                <legend className="text-xs font-semibold text-[var(--text-primary)]">
                  Trigger Phrasing Mode
                </legend>
                <div className="grid gap-2.5 sm:grid-cols-2">
                  <label
                    htmlFor="slim-mode-offline"
                    className={`flex cursor-pointer items-start gap-2.5 rounded-[6px] border p-3 text-xs transition-colors ${
                      noLlm
                        ? "border-[var(--ochre)] bg-[var(--ochre-faint)]"
                        : "border-[var(--border)] bg-[var(--bg-card)] hover:bg-[var(--bg-hover)]"
                    }`}
                  >
                    <input
                      id="slim-mode-offline"
                      name="slim-mode"
                      type="radio"
                      checked={noLlm}
                      onChange={() => setNoLlm(true)}
                      className="mt-0.5"
                    />
                    <div className="space-y-0.5">
                      <div className="font-semibold text-[var(--text-primary)]">
                        Offline Heuristic (Free, No API Key)
                      </div>
                      <div className="text-[var(--text-secondary)]">
                        Deterministic local rules. Zero cost, works completely offline.
                      </div>
                    </div>
                  </label>

                  <label
                    htmlFor="slim-mode-llm"
                    className={`flex items-start gap-2.5 rounded-[6px] border p-3 text-xs transition-colors ${
                      !llmAvailable
                        ? "cursor-not-allowed border-[var(--border)] bg-[var(--bg-card)] opacity-70"
                        : !noLlm
                          ? "cursor-pointer border-[var(--ochre)] bg-[var(--ochre-faint)]"
                          : "cursor-pointer border-[var(--border)] bg-[var(--bg-card)] hover:bg-[var(--bg-hover)]"
                    }`}
                  >
                    <input
                      id="slim-mode-llm"
                      name="slim-mode"
                      type="radio"
                      checked={!noLlm}
                      disabled={!llmAvailable}
                      onChange={() => setNoLlm(false)}
                      className="mt-0.5"
                    />
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-1.5 font-semibold text-[var(--text-primary)]">
                        <Cpu className="h-3.5 w-3.5 text-[var(--ochre)]" />
                        <span>AI Trigger Phrasing (Anthropic)</span>
                      </div>
                      <div className="text-[var(--text-secondary)]">
                        Model: <code className="font-mono">{data.llm_model}</code>
                      </div>
                      <div
                        className={`inline-flex items-center gap-1 rounded-[4px] border px-1.5 py-0.5 font-mono text-[11px] font-medium ${
                          llmAvailable
                            ? "border-[var(--success)]/30 bg-[var(--success-faint)] text-[var(--success-fg)]"
                            : "border-[var(--warn)]/30 bg-[var(--warn-faint)] text-[var(--warn)]"
                        }`}
                      >
                        {llmAvailable
                          ? "ANTHROPIC_API_KEY configured"
                          : "ANTHROPIC_API_KEY not set in environment"}
                      </div>
                    </div>
                  </label>
                </div>
              </fieldset>

              <div className="flex flex-wrap items-center gap-2 pt-1">
                <button
                  type="button"
                  onClick={runPreview}
                  disabled={busy}
                  className="inline-flex items-center gap-1.5 rounded-[5px] border border-[var(--border)] bg-[var(--bg-card)] px-3 py-1.5 text-xs font-semibold text-[var(--text-primary)] hover:bg-[var(--bg-hover)] disabled:opacity-50"
                >
                  <Sparkles className="h-3.5 w-3.5 text-[var(--ochre)]" />
                  {busy ? "Running..." : "Preview Dry-Run"}
                </button>
                {preview && (
                  <button
                    type="button"
                    onClick={applySlim}
                    disabled={busy || applyBlockedByCost || applyBlockedByAuth}
                    className="rounded-[5px] bg-[var(--accent)] px-3 py-1.5 text-xs font-semibold text-[var(--accent-fg)] hover:bg-[var(--accent-hover)] disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    Apply Slim ({preview.relocated_blocks.length} skills)
                  </button>
                )}
                </div>
                </div>
              )}
            </div>

            {preview && (
              <div className="space-y-3 rounded-[8px] border border-[var(--ochre-border)] bg-[var(--ochre-faint)] p-4 text-xs text-[var(--text-primary)]">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="font-semibold">
                    Dry-Run ({preview.input_path}): {preview.current_lines} →{" "}
                    {preview.projected_lines} lines ({preview.current_tokens.toLocaleString()} →{" "}
                    {preview.projected_tokens.toLocaleString()} tokens)
                  </div>
                  <span
                    className={`rounded-[4px] border px-2 py-0.5 font-mono text-xs font-semibold ${
                      preview.within_budget
                        ? "border-[var(--success)]/30 bg-[var(--success-faint)] text-[var(--success-fg)]"
                        : "border-[var(--warn)]/30 bg-[var(--warn-faint)] text-[var(--warn)]"
                    }`}
                  >
                    {preview.within_budget ? "Within budget" : "Over budget"}
                  </span>
                </div>

                {/* Estimated Tokens & USD Cost */}
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-[6px] border border-[var(--border)] bg-[var(--bg-card)] px-3 py-2">
                  <div className="text-[var(--text-secondary)]">
                    AI phrasing estimate ({preview.llm_model}):{" "}
                    <span className="font-mono font-semibold text-[var(--text-primary)]">
                      {preview.cost_estimate.input_tokens.toLocaleString()} in /{" "}
                      {preview.cost_estimate.output_tokens.toLocaleString()} out tokens
                    </span>
                  </div>
                  <div className="font-mono font-semibold text-[var(--text-primary)]">
                    ${preview.cost_estimate.cost_usd.toFixed(4)} USD{" "}
                    <span className="font-normal text-[var(--text-muted)]">
                      (cap ${preview.max_cost_usd.toFixed(2)})
                    </span>
                  </div>
                </div>

                {!preview.within_max_cost && (
                  <div
                    role="alert"
                    className="flex items-start gap-2 rounded-[6px] border border-[var(--warn)]/40 bg-[var(--warn-faint)] p-2.5 text-xs text-[var(--warn)]"
                  >
                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                    <span>
                      Estimated AI phrasing cost (${preview.cost_estimate.cost_usd.toFixed(4)})
                      exceeds your Max Cost Cap (${preview.max_cost_usd.toFixed(2)}). Increase the
                      cap or use Offline Heuristic mode.
                    </span>
                  </div>
                )}

                {preview.relocated_blocks.length === 0 ? (
                  <div className="text-[var(--text-secondary)]">
                    No blocks need relocation; <code className="font-mono">{preview.input_path}</code>{" "}
                    already fits required sections.
                  </div>
                ) : (
                  <ul className="space-y-1.5 font-mono text-xs text-[var(--ochre)]">
                    {preview.relocated_blocks.map((b) => (
                      <li key={b.index}>
                        skills/{b.slug}/SKILL.md — &ldquo;{b.trigger}&rdquo; ({b.lines} lines,{" "}
                        {b.tokens.toLocaleString()} tokens)
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            )}

            {applyResult && (
              <div className="space-y-2 rounded-[8px] border border-[var(--success)]/30 bg-[var(--success-faint)] p-3.5 text-xs text-[var(--success-fg)]">
                <div className="flex items-center gap-2 font-semibold">
                  <CheckCircle2 className="h-4 w-4 shrink-0" />
                  <span>
                    Updated <code className="font-mono">{applyResult.agents_path}</code> (
                    {applyResult.lines} lines, {applyResult.estimated_tokens.toLocaleString()}{" "}
                    tokens) · Relocated {applyResult.relocated.length} skill(s)
                  </span>
                </div>
                <div className="text-[var(--text-secondary)]">
                  Mode used:{" "}
                  <span className="font-semibold text-[var(--text-primary)]">
                    {applyResult.llm_used
                      ? `AI Trigger Phrasing ($${applyResult.estimated_cost_usd.toFixed(4)} USD)`
                      : "Offline Heuristic (Free)"}
                  </span>
                </div>
                {applyResult.warnings.length > 0 && (
                  <ul className="space-y-1 rounded-[5px] border border-[var(--warn)]/40 bg-[var(--warn-faint)] p-2.5 text-[var(--warn)]">
                    {applyResult.warnings.map((w, idx) => (
                      <li key={idx} className="flex items-start gap-1.5">
                        <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                        <span>{w}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            )}
          </div>

          {/* Triggered Skills with Collapsible Content Viewer */}
          <div className="space-y-4 rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-5 lg:col-span-6">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-sm font-semibold text-[var(--text-primary)]">
                On-Demand Skills (<code className="font-mono text-xs">skills/*/SKILL.md</code>) —{" "}
                {data.skills.length}
              </h3>
              <span className="text-xs text-[var(--text-muted)]">
                Click any skill to inspect full contents
              </span>
            </div>

            {data.skills.length === 0 ? (
              <p className="text-sm text-[var(--text-muted)]">
                No Skill files found in <code className="font-mono text-xs">skills/</code>.
              </p>
            ) : (
              <div className="max-h-[34rem] space-y-2.5 overflow-y-auto pr-1">
                {data.skills.map((skill, idx) => {
                  const isExpanded = Boolean(expandedSkills[skill.path]);
                  const panelId = `skill-panel-${idx}`;
                  return (
                    <div
                      key={skill.path}
                      className="overflow-hidden rounded-[8px] border border-[var(--border)] bg-[var(--bg-muted)]"
                    >
                      <button
                        type="button"
                        aria-expanded={isExpanded}
                        aria-controls={panelId}
                        onClick={() => toggleSkill(skill.path)}
                        className="w-full space-y-1.5 p-3.5 text-left transition-colors hover:bg-[var(--bg-hover)]"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="inline-flex items-center gap-1.5 font-mono text-xs font-semibold text-[var(--text-primary)]">
                            {isExpanded ? (
                              <ChevronDown className="h-4 w-4 shrink-0 text-[var(--text-secondary)]" />
                            ) : (
                              <ChevronRight className="h-4 w-4 shrink-0 text-[var(--text-secondary)]" />
                            )}
                            {skill.path}
                          </span>
                          <div className="flex items-center gap-2">
                            <span className="font-mono text-xs text-[var(--text-muted)]">
                              {skill.lines} lines · {skill.tokens.toLocaleString()} tokens
                            </span>
                            <span
                              className={`rounded-[4px] px-2 py-0.5 font-mono text-xs font-semibold ${
                                skill.generated
                                  ? "border border-[var(--ochre-border)] bg-[var(--ochre-faint)] text-[var(--ochre)]"
                                  : "border border-[var(--border)] bg-[var(--bg-card)] text-[var(--text-secondary)]"
                              }`}
                            >
                              {skill.generated ? "atlas-slim" : "user-authored"}
                            </span>
                          </div>
                        </div>
                        <div className="pl-5.5 font-mono text-xs font-medium text-[var(--success-fg)]">
                          Trigger: {skill.trigger || "(missing!)"}
                        </div>
                        {skill.back_pointer && (
                          <div className="pl-5.5 font-mono text-xs text-[var(--text-muted)]">
                            Back-pointer: {skill.back_pointer}
                          </div>
                        )}
                      </button>

                      {isExpanded && (
                        <div
                          id={panelId}
                          className="border-t border-[var(--border)] bg-[var(--code-bg)] p-3.5"
                        >
                          <pre className="max-h-72 overflow-auto font-mono text-xs leading-relaxed text-[var(--code-text)]">
                            {skill.content}
                          </pre>
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      )}

      {/* Read-Only AI Query Tester (Serve MCP Playground) */}
      <div className="overflow-hidden rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)]">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border)] bg-[var(--bg-muted)] px-5 py-3">
          <div className="flex items-center gap-2">
            <Terminal className="h-4 w-4 text-[var(--ochre)]" />
            <h3 className="text-sm font-semibold text-[var(--text-primary)]">
              Read-Only AI Query Tester
            </h3>
            <span className="font-mono text-xs text-[var(--text-muted)]">
              (Serve MCP · 5 tools)
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs text-[var(--text-muted)]">Try example:</span>
            <button
              type="button"
              onClick={() => runExample("list_entries")}
              disabled={mcpBusy}
              className="rounded-[5px] border border-[var(--border)] bg-[var(--bg-card)] px-2.5 py-1 text-xs font-medium text-[var(--text-primary)] hover:bg-[var(--bg-hover)] disabled:opacity-50"
            >
              List starting points
            </button>
            <button
              type="button"
              onClick={() => runExample("search_signatures", "build", 2, "substring")}
              disabled={mcpBusy}
              className="rounded-[5px] border border-[var(--border)] bg-[var(--bg-card)] px-2.5 py-1 text-xs font-medium text-[var(--text-primary)] hover:bg-[var(--bg-hover)] disabled:opacity-50"
            >
              Search functions
            </button>
            <button
              type="button"
              onClick={() => runExample("resolve_symbol", "main")}
              disabled={mcpBusy}
              className="rounded-[5px] border border-[var(--border)] bg-[var(--bg-card)] px-2.5 py-1 text-xs font-medium text-[var(--text-primary)] hover:bg-[var(--bg-hover)] disabled:opacity-50"
            >
              Find symbol &ldquo;main&rdquo;
            </button>
          </div>
        </div>

        <div className="space-y-4 p-5">
          <div className="flex items-start gap-2 rounded-[6px] border border-[var(--border)] bg-[var(--bg-muted)] px-3.5 py-2.5 text-xs text-[var(--text-secondary)]">
            <Info className="mt-0.5 h-4 w-4 shrink-0 text-[var(--ochre)]" />
            <span>{MCP_TOOL_INFO[tool].description}</span>
          </div>

          <div className="flex flex-wrap items-end gap-3">
            <div className="space-y-1">
              <label
                htmlFor="mcp-tool-select"
                className="block text-xs font-semibold text-[var(--text-primary)]"
              >
                Query Tool
              </label>
              <select
                id="mcp-tool-select"
                name="mcp-tool-select"
                value={tool}
                onChange={(e) => setTool(e.target.value as McpToolName)}
                className="rounded-[5px] border border-[var(--border)] bg-[var(--code-bg)] px-3 py-1.5 font-mono text-xs font-semibold text-[var(--text-primary)]"
              >
                {(Object.keys(MCP_TOOL_INFO) as McpToolName[]).map((key) => (
                  <option key={key} value={key}>
                    {MCP_TOOL_INFO[key].label}
                  </option>
                ))}
              </select>
            </div>

            {tool !== "list_entries" && (
              <div className="space-y-1">
                <label
                  htmlFor="mcp-arg-query"
                  className="block text-xs font-semibold text-[var(--text-primary)]"
                >
                  {tool === "search_signatures" ? "Signature Text" : "Symbol Name"}
                </label>
                <input
                  id="mcp-arg-query"
                  name="mcp-arg-query"
                  type="text"
                  value={argQuery}
                  onChange={(e) => setArgQuery(e.target.value)}
                  placeholder={
                    tool === "search_signatures" ? "e.g., build" : "e.g., main"
                  }
                  className="w-60 rounded-[5px] border border-[var(--border)] bg-[var(--code-bg)] px-3 py-1.5 font-mono text-xs text-[var(--text-primary)]"
                />
              </div>
            )}

            {(tool === "get_callers" || tool === "get_callees") && (
              <div className="space-y-1">
                <label
                  htmlFor="mcp-arg-depth"
                  className="block text-xs font-semibold text-[var(--text-primary)]"
                >
                  Traversal Depth
                </label>
                <select
                  id="mcp-arg-depth"
                  name="mcp-arg-depth"
                  value={argDepth}
                  onChange={(e) => setArgDepth(Number(e.target.value))}
                  className="rounded-[5px] border border-[var(--border)] bg-[var(--code-bg)] px-2.5 py-1.5 font-mono text-xs text-[var(--text-primary)]"
                >
                  <option value={1}>1 hop</option>
                  <option value={2}>2 hops</option>
                  <option value={3}>3 hops</option>
                </select>
              </div>
            )}

            {tool === "search_signatures" && (
              <div className="space-y-1">
                <label
                  htmlFor="mcp-arg-mode"
                  className="block text-xs font-semibold text-[var(--text-primary)]"
                >
                  Match Mode
                </label>
                <select
                  id="mcp-arg-mode"
                  name="mcp-arg-mode"
                  value={argMode}
                  onChange={(e) => setArgMode(e.target.value as "substring" | "prefix")}
                  className="rounded-[5px] border border-[var(--border)] bg-[var(--code-bg)] px-2.5 py-1.5 font-mono text-xs text-[var(--text-primary)]"
                >
                  <option value="substring">Substring match</option>
                  <option value="prefix">Prefix match</option>
                </select>
              </div>
            )}

            <button
              type="button"
              onClick={runMcpTool}
              disabled={mcpBusy}
              className="inline-flex items-center gap-1.5 rounded-[5px] bg-[var(--accent)] px-3.5 py-1.5 text-xs font-semibold text-[var(--accent-fg)] hover:bg-[var(--accent-hover)] disabled:opacity-50"
            >
              <Play className="h-3.5 w-3.5" />
              {mcpBusy ? "Querying..." : "Execute Query"}
            </button>
          </div>

          {mcpResult !== null && (
            <pre className="max-h-80 overflow-auto rounded-[6px] border border-[var(--code-border)] bg-[var(--code-bg)] p-3.5 font-mono text-xs leading-relaxed text-[var(--code-text)]">
              {JSON.stringify((mcpResult as { rpc?: unknown }).rpc ?? mcpResult, null, 2)}
            </pre>
          )}
        </div>
      </div>
    </div>
  );
}
