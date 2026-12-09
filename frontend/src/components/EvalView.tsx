import { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  ClipboardCheck,
  Database,
  GitCommit,
  KeyRound,
  Lock,
  Play,
  RefreshCw,
  ShieldCheck,
  Sparkles,
  XCircle,
} from "lucide-react";
import { api } from "../api";
import type { EvalCompareResponse, EvalSuiteResponse } from "../types";

const CATEGORY_LABELS: Record<string, { title: string; summary: string }> = {
  symbol: {
    title: "Symbol Lookup",
    summary: "Find the exact function or class and the file where it lives.",
  },
  call_chain: {
    title: "Call Chain Trace",
    summary: "Follow step-by-step function calls from a starting point.",
  },
  signature: {
    title: "Exact Signature",
    summary: "Retrieve the exact parameter list and return type of a symbol.",
  },
};

interface EvalViewProps {
  repoName?: string;
  sourceSha?: string | null;
  graphHash?: string | null;
  onRefreshOverview?: () => Promise<void> | void;
}

function formatSignedNumber(value: number): string {
  if (value > 0) return `+${value.toLocaleString()}`;
  return value.toLocaleString();
}

function formatUsageLabel(source?: string): string {
  if (source === "estimated") return "Estimated (provider metadata unavailable)";
  if (source === "mixed") return "Mixed (actual + estimated steps)";
  return "Actual (provider usage metadata)";
}

export function EvalView({
  repoName,
  sourceSha,
  graphHash,
  onRefreshOverview,
}: EvalViewProps) {
  const [data, setData] = useState<EvalSuiteResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [repoFilter, setRepoFilter] = useState<string>("all");
  const [categoryFilter, setCategoryFilter] = useState<string>("all");
  const [selectedTaskId, setSelectedTaskId] = useState<string>("");
  const [showReferenceSuite, setShowReferenceSuite] = useState<boolean>(false);

  const [provider, setProvider] = useState<"gemini" | "groq" | "anthropic" | "openai">("gemini");
  const [selectedModel, setSelectedModel] = useState("gemini-3.8-flash");
  const [customModel, setCustomModel] = useState("");
  const [apiKeyInput, setApiKeyInput] = useState("");
  const [runModes, setRunModes] = useState<"atlas" | "both" | "grep_only">("atlas");
  const [maxSteps, setMaxSteps] = useState<number>(6);
  const [scope, setScope] = useState("");
  const [question, setQuestion] = useState(
    "List the main entry points and trace what the primary CLI or route handler calls."
  );
  const [comparing, setComparing] = useState(false);
  const [compareError, setCompareError] = useState<string | null>(null);
  const [compareResult, setCompareResult] = useState<EvalCompareResponse | null>(null);

  const loadEval = () => {
    setLoading(true);
    setError(null);
    api
      .evalSuite()
      .then((res) => {
        setData(res);
        if (res.runner?.default_gemini_model) {
          setSelectedModel(res.runner.default_gemini_model);
        }
      })
      .catch((err: Error) => setError(err.message))
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    loadEval();
  }, []);

  useEffect(() => {
    setCompareResult(null);
    setCompareError(null);
    loadEval();
  }, [repoName, sourceSha, graphHash]);

  const effectiveModelId =
    selectedModel === "__custom__"
      ? customModel.trim() ||
        (provider === "groq"
          ? "meta-llama/llama-4-scout-17b-16e-instruct"
          : "gemini-3.8-flash")
      : selectedModel;

  const runLiveCompare = async () => {
    if (!question.trim()) return;
    const trimmedKey = apiKeyInput.trim();
    if (trimmedKey && !/^[\x21-\x7E]+$/.test(trimmedKey)) {
      setCompareError(
        "Your API key contains spaces or non-ASCII characters (such as '—'). Paste only the raw key (e.g. AIza...) without surrounding text."
      );
      return;
    }
    setComparing(true);
    setCompareError(null);
    setCompareResult(null);
    try {
      const res = await api.evalCompare({
        question: question.trim(),
        provider,
        model_id: effectiveModelId,
        api_key: trimmedKey || undefined,
        modes: runModes,
        max_steps: maxSteps,
        scope: scope.trim() || undefined,
      });
      setCompareResult(res);
      void onRefreshOverview?.();
    } catch (err) {
      setCompareError((err as Error).message);
    } finally {
      setComparing(false);
    }
  };

  const filteredTasks = useMemo(() => {
    const tasks = data?.tasks ?? [];
    return tasks.filter((task) => {
      if (repoFilter !== "all" && task.repo !== repoFilter) return false;
      if (categoryFilter !== "all" && task.category !== categoryFilter) return false;
      return true;
    });
  }, [data?.tasks, repoFilter, categoryFilter]);

  const selectedTask = useMemo(
    () => filteredTasks.find((t) => t.id === selectedTaskId) ?? null,
    [filteredTasks, selectedTaskId]
  );

  if (loading && !data) {
    return (
      <div className="rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-10 text-center text-sm text-[var(--text-muted)]">
        Loading Evaluation Suite...
      </div>
    );
  }

  if (error) {
    return (
      <div
        role="alert"
        className="rounded-[8px] border border-[var(--danger)]/30 bg-[var(--danger-faint)] p-4 text-xs text-[var(--danger)]"
      >
        {error}
      </div>
    );
  }

  if (!data || !data.available) {
    return (
      <div className="rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-8 text-center text-sm text-[var(--text-secondary)]">
        Evaluation Suite files were not found in this workspace.
      </div>
    );
  }

  const reposList = Object.values(data.repos ?? {});
  const freezeOk = Boolean(data.freeze?.ok);
  const activeRepoLabel = repoName || "this repository";

  return (
    <div className="space-y-8">
      {/* Live Evaluation on Active Repository */}
      <section
        aria-labelledby="live-eval-heading"
        className="space-y-4 rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-6"
      >
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex items-start gap-3">
            <div className="mt-0.5 rounded-[8px] border border-[var(--ochre-border)] bg-[var(--ochre-faint)] p-2 text-[var(--ochre)]">
              <Sparkles className="h-5 w-5" aria-hidden="true" />
            </div>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <span className="rounded-full border border-[var(--ochre-border)] bg-[var(--ochre-faint)] px-2.5 py-0.5 font-mono text-[11px] font-semibold text-[var(--ochre)]">
                  Active Repo: {activeRepoLabel}
                </span>
              </div>
              <h1
                id="live-eval-heading"
                className="mt-1.5 text-lg font-semibold tracking-[-0.01em] text-[var(--text-primary)]"
              >
                Evaluate Navigation on {activeRepoLabel}
              </h1>
              <p className="mt-0.5 text-xs leading-relaxed text-[var(--text-secondary)]">
                Run a live navigation check on <strong>{activeRepoLabel}</strong> using Google AI
                Studio (<code className="font-mono">GEMINI_API_KEY</code>) or Groq (
                <code className="font-mono">GROQ_API_KEY</code>). Separate from the 3-repo
                reference benchmark below.
              </p>
            </div>
          </div>

          <span
            className={`inline-flex items-center gap-1.5 rounded-[5px] border px-2.5 py-1 font-mono text-[11px] font-semibold ${
              (provider === "gemini" && data.runner?.gemini_configured) ||
              (provider === "groq" && data.runner?.groq_configured) ||
              (provider === "anthropic" && data.runner?.anthropic_configured) ||
              (provider === "openai" && data.runner?.openai_configured) ||
              apiKeyInput.trim()
                ? "border-[var(--success)]/30 bg-[var(--success-faint)] text-[var(--success-fg)]"
                : "border-[var(--warn)]/30 bg-[var(--warn-faint)] text-[var(--warn)]"
            }`}
          >
            <KeyRound className="h-3.5 w-3.5" aria-hidden="true" />
            {apiKeyInput.trim()
              ? "Using session API key"
              : provider === "gemini"
                ? data.runner?.gemini_configured
                  ? "Google API key detected"
                  : "Set GEMINI_API_KEY or paste key"
                : provider === "groq"
                  ? data.runner?.groq_configured
                    ? "GROQ_API_KEY detected"
                    : "Set GROQ_API_KEY or paste key"
                  : provider === "anthropic"
                    ? data.runner?.anthropic_configured
                      ? "ANTHROPIC_API_KEY detected"
                      : "ANTHROPIC_API_KEY not set"
                    : data.runner?.openai_configured
                      ? "OPENAI_API_KEY detected"
                      : "OPENAI_API_KEY not set"}
          </span>
        </div>

        <div className="grid gap-3 md:grid-cols-12">
          <div className="space-y-1 md:col-span-3">
            <label
              htmlFor="eval-provider-select"
              className="block text-xs font-semibold text-[var(--text-primary)]"
            >
              Provider
            </label>
            <select
              id="eval-provider-select"
              value={provider}
              onChange={(e) => {
                const next = e.target.value as "gemini" | "groq" | "anthropic" | "openai";
                setProvider(next);
                setCustomModel("");
                setCompareResult(null);
                setCompareError(null);
                if (next === "gemini") {
                  setSelectedModel(data.runner?.default_gemini_model ?? "gemini-3.8-flash");
                } else if (next === "groq") {
                  setSelectedModel(
                    data.runner?.default_groq_model ??
                      "meta-llama/llama-4-scout-17b-16e-instruct"
                  );
                } else if (next === "anthropic") {
                  setSelectedModel(data.prompts?.fixed_model_version ?? "claude-sonnet-4-20250514");
                } else {
                  setSelectedModel("gpt-4o");
                }
              }}
              className="w-full rounded-[6px] border border-[var(--border)] bg-[var(--code-bg)] px-2.5 py-1.5 text-xs font-medium text-[var(--text-primary)]"
            >
              <option value="gemini">Google AI Studio (Gemini)</option>
              <option value="groq">Groq (Fast &amp; Cost-Efficient)</option>
              <option value="anthropic">Anthropic</option>
              <option value="openai">OpenAI</option>
            </select>
          </div>

          <div className="space-y-1 md:col-span-4">
            <label
              htmlFor="eval-model-select"
              className="block text-xs font-semibold text-[var(--text-primary)]"
            >
              Model
            </label>
            {provider === "gemini" || provider === "groq" ? (
              <div className="flex gap-2">
                <select
                  id="eval-model-select"
                  value={selectedModel}
                  onChange={(e) => {
                    setSelectedModel(e.target.value);
                    setCompareResult(null);
                    setCompareError(null);
                  }}
                  className="w-full rounded-[6px] border border-[var(--border)] bg-[var(--code-bg)] px-2.5 py-1.5 font-mono text-xs text-[var(--text-primary)]"
                >
                  {(provider === "groq"
                    ? (data.runner?.groq_models ?? [
                        "meta-llama/llama-4-scout-17b-16e-instruct",
                        "openai/gpt-oss-20b",
                        "qwen/qwen3-32b",
                        "openai/gpt-oss-120b",
                        "llama-3.3-70b-versatile",
                        "llama-3.1-8b-instant",
                      ])
                    : (data.runner?.gemini_models ?? [
                        "gemini-3.8-flash",
                        "gemini-4-hydrogen",
                        "gemini-4-argon",
                        "gemini-4-neon",
                        "gemini-4-carbon",
                        "gemini-3.5-flash-lite",
                      ])
                  ).map((m) => (
                    <option key={m} value={m}>
                      {m}
                    </option>
                  ))}
                  <option value="__custom__">Custom model ID...</option>
                </select>
                {selectedModel === "__custom__" && (
                  <input
                    type="text"
                    value={customModel}
                    onChange={(e) => setCustomModel(e.target.value)}
                    placeholder={provider === "groq" ? "e.g. qwen/qwen3-32b" : "e.g. gemini-3.8-flash"}
                    aria-label="Custom model ID"
                    className="w-44 rounded-[6px] border border-[var(--border)] bg-[var(--code-bg)] px-2.5 py-1.5 font-mono text-xs text-[var(--text-primary)]"
                  />
                )}
              </div>
            ) : (
              <input
                id="eval-model-select"
                type="text"
                value={selectedModel === "__custom__" ? customModel : selectedModel}
                onChange={(e) => setSelectedModel(e.target.value)}
                className="w-full rounded-[6px] border border-[var(--border)] bg-[var(--code-bg)] px-2.5 py-1.5 font-mono text-xs text-[var(--text-primary)]"
              />
            )}
          </div>

          <div className="space-y-1 md:col-span-5">
            <label
              htmlFor="eval-api-key"
              className="block text-xs font-semibold text-[var(--text-primary)]"
            >
              API Key (optional if set in environment — never saved to disk)
            </label>
            <input
              id="eval-api-key"
              type="password"
              value={apiKeyInput}
              onChange={(e) => setApiKeyInput(e.target.value)}
              placeholder={
                provider === "gemini"
                  ? "AIza... or AQ.... (or use GEMINI_API_KEY env var)"
                  : provider === "groq"
                    ? "gsk_... (or use GROQ_API_KEY env var)"
                    : "Optional session API key"
              }
              autoComplete="new-password"
              className="w-full rounded-[6px] border border-[var(--border)] bg-[var(--code-bg)] px-3 py-1.5 font-mono text-xs text-[var(--text-primary)]"
            />
          </div>
        </div>

        <div className="grid gap-3 md:grid-cols-12">
          <div className="space-y-1 md:col-span-4">
            <label
              htmlFor="eval-live-modes"
              className="block text-xs font-semibold text-[var(--text-primary)]"
            >
              Run Scope &amp; Mode
            </label>
            <select
              id="eval-live-modes"
              value={runModes}
              onChange={(e) => {
                setRunModes(e.target.value as "atlas" | "both" | "grep_only");
                setCompareResult(null);
                setCompareError(null);
              }}
              className="w-full rounded-[6px] border border-[var(--border)] bg-[var(--code-bg)] px-2.5 py-1.5 text-xs font-medium text-[var(--text-primary)]"
            >
              <option value="atlas">With Atlas only (fast · uses Code Graph)</option>
              <option value="both">Side-by-Side (Atlas vs. Grep-Only)</option>
              <option value="grep_only">Grep-Only (ignores node_modules)</option>
            </select>
          </div>

          <div className="space-y-1 md:col-span-3">
            <label
              htmlFor="eval-live-steps"
              className="block text-xs font-semibold text-[var(--text-primary)]"
            >
              Max Steps per Run
            </label>
            <select
              id="eval-live-steps"
              value={maxSteps}
              onChange={(e) => setMaxSteps(Number(e.target.value))}
              className="w-full rounded-[6px] border border-[var(--border)] bg-[var(--code-bg)] px-2.5 py-1.5 text-xs font-medium text-[var(--text-primary)]"
            >
              <option value={4}>4 steps (quick)</option>
              <option value={6}>6 steps (recommended)</option>
              <option value={10}>10 steps</option>
              <option value={15}>15 steps (max)</option>
            </select>
          </div>

          <div className="space-y-1 md:col-span-5">
            <label
              htmlFor="eval-live-scope"
              className="block text-xs font-semibold text-[var(--text-primary)]"
            >
              Focus Folder / Module (optional)
            </label>
            <input
              id="eval-live-scope"
              type="text"
              value={scope}
              onChange={(e) => setScope(e.target.value)}
              placeholder="e.g. backend/ or src/ (leave blank for repo entries)"
              className="w-full rounded-[6px] border border-[var(--border)] bg-[var(--code-bg)] px-3 py-1.5 font-mono text-xs text-[var(--text-primary)]"
            />
          </div>
        </div>

        <div className="flex flex-wrap items-end gap-3">
          <div className="min-w-[260px] flex-1 space-y-1">
            <label
              htmlFor="eval-live-question"
              className="block text-xs font-semibold text-[var(--text-primary)]"
            >
              Navigation Question for {activeRepoLabel}
            </label>
            <input
              id="eval-live-question"
              type="text"
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              placeholder="Ask a symbol, call-chain, or signature question..."
              className="w-full rounded-[6px] border border-[var(--border)] bg-[var(--code-bg)] px-3 py-1.5 text-xs text-[var(--text-primary)]"
            />
          </div>

          <button
            type="button"
            onClick={runLiveCompare}
            disabled={comparing || !question.trim()}
            className="inline-flex items-center gap-1.5 rounded-[6px] bg-[var(--accent)] px-4 py-1.5 text-xs font-semibold text-[var(--accent-fg)] hover:bg-[var(--accent-hover)] disabled:opacity-50"
          >
            <Play className="h-3.5 w-3.5" aria-hidden="true" />
            {comparing
              ? "Running..."
              : runModes === "both"
                ? "Run Atlas vs. Grep Comparison"
                : runModes === "atlas"
                  ? "Run With Atlas"
                  : "Run Grep-Only"}
          </button>
        </div>

        {compareError && (
          <div
            role="alert"
            className="rounded-[8px] border border-[var(--danger)]/30 bg-[var(--danger-faint)] p-3 text-xs text-[var(--danger)]"
          >
            {compareError}
          </div>
        )}

        {compareResult && (() => {
          const atlasRes = compareResult.modes.atlas;
          const grepRes = compareResult.modes.grep_only;
          const hasBoth = Boolean(atlasRes && grepRes);
          const deltas = compareResult.deltas;
          const pctLabel =
            deltas && deltas.total_tokens_pct !== null && deltas.total_tokens_pct !== undefined
              ? `${deltas.total_tokens_pct > 0 ? "+" : ""}${deltas.total_tokens_pct.toFixed(1)}%`
              : "—";
          const metricRows: {
            label: string;
            atlasVal?: number;
            grepVal?: number;
            deltaVal?: number;
            highlight?: boolean;
          }[] = [
            {
              label: "Input tokens",
              atlasVal: atlasRes?.input_tokens,
              grepVal: grepRes?.input_tokens,
              deltaVal: deltas?.input_tokens,
            },
            {
              label: "Output tokens",
              atlasVal: atlasRes?.output_tokens,
              grepVal: grepRes?.output_tokens,
              deltaVal: deltas?.output_tokens,
            },
            {
              label: "Reasoning tokens",
              atlasVal: atlasRes?.reasoning_tokens ?? 0,
              grepVal: grepRes?.reasoning_tokens ?? 0,
              deltaVal: deltas?.reasoning_tokens,
            },
            {
              label: "Cached tokens",
              atlasVal: atlasRes?.cached_tokens ?? 0,
              grepVal: grepRes?.cached_tokens ?? 0,
              deltaVal: deltas?.cached_tokens,
            },
            {
              label: "Total tokens",
              atlasVal: atlasRes?.total_tokens,
              grepVal: grepRes?.total_tokens,
              deltaVal: deltas?.total_tokens,
              highlight: true,
            },
            {
              label: "API requests",
              atlasVal: atlasRes ? (atlasRes.api_requests ?? atlasRes.steps) : undefined,
              grepVal: grepRes ? (grepRes.api_requests ?? grepRes.steps) : undefined,
              deltaVal: deltas?.api_requests,
            },
            {
              label: "Tool calls",
              atlasVal: atlasRes ? (atlasRes.tool_calls_count ?? atlasRes.tool_calls.length) : undefined,
              grepVal: grepRes ? (grepRes.tool_calls_count ?? grepRes.tool_calls.length) : undefined,
              deltaVal: deltas?.tool_calls,
            },
            {
              label: "Navigation steps",
              atlasVal: atlasRes?.steps,
              grepVal: grepRes?.steps,
              deltaVal: deltas?.steps,
            },
          ];

          return (
          <div className="space-y-4 border-t border-[var(--border)] pt-4">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-semibold text-[var(--text-primary)]">
                  Results on <code className="font-mono">{compareResult.repo_name}</code> (
                  <code className="font-mono">{compareResult.model}</code>)
                </span>
                {compareResult.source_sha && (
                  <span className="rounded border border-[var(--border)] bg-[var(--bg-muted)] px-2 py-0.5 font-mono text-[11px] text-[var(--text-muted)]">
                    SHA {compareResult.source_sha.slice(0, 8)}
                  </span>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <span
                  className={`inline-flex items-center gap-1 rounded-[4px] border px-2 py-0.5 font-mono text-[11px] font-medium ${
                    compareResult.isolated_context !== false
                      ? "border-[var(--success)]/30 bg-[var(--success-faint)] text-[var(--success-fg)]"
                      : "border-[var(--warn)]/30 bg-[var(--warn-faint)] text-[var(--warn)]"
                  }`}
                >
                  Isolated context: {compareResult.isolated_context !== false ? "Yes" : "No"}
                  {compareResult.comparison_id ? ` · #${compareResult.comparison_id.slice(0, 6)}` : ""}
                </span>
                <span className="rounded-[4px] border border-[var(--border)] bg-[var(--bg-muted)] px-2 py-0.5 font-mono text-[11px] text-[var(--text-secondary)]">
                  {formatUsageLabel(compareResult.usage_source)}
                </span>
                {deltas && (
                  <span className="rounded-[4px] border border-[var(--ochre-border)] bg-[var(--ochre-faint)] px-2.5 py-0.5 font-mono text-[11px] font-semibold text-[var(--ochre)]">
                    Diff (Atlas − Grep): {formatSignedNumber(deltas.total_tokens)} tokens ({pctLabel}) ·{" "}
                    {formatSignedNumber(deltas.steps)} steps
                  </span>
                )}
              </div>
            </div>

            <div className="overflow-x-auto rounded-[8px] border border-[var(--border)] bg-[var(--bg-muted)]">
              <table className="w-full border-collapse text-left text-xs">
                <thead>
                  <tr className="border-b border-[var(--border)] bg-[var(--bg-card)] text-[11px] font-semibold uppercase tracking-wide text-[var(--text-secondary)]">
                    <th className="px-3.5 py-2.5">Metric</th>
                    {atlasRes && <th className="px-3.5 py-2.5 text-right">Atlas</th>}
                    {grepRes && <th className="px-3.5 py-2.5 text-right">Grep</th>}
                    {hasBoth && <th className="px-3.5 py-2.5 text-right">Difference (Atlas − Grep)</th>}
                  </tr>
                </thead>
                <tbody>
                  {metricRows.map((row) => (
                    <tr
                      key={row.label}
                      className={`border-b border-[var(--border)] last:border-b-0 ${
                        row.highlight ? "bg-[var(--bg-card)]/60 font-semibold" : ""
                      }`}
                    >
                      <td className="px-3.5 py-2 text-[var(--text-primary)]">{row.label}</td>
                      {atlasRes && (
                        <td className="px-3.5 py-2 text-right font-mono text-[var(--text-primary)]">
                          {row.atlasVal !== undefined ? row.atlasVal.toLocaleString() : "—"}
                        </td>
                      )}
                      {grepRes && (
                        <td className="px-3.5 py-2 text-right font-mono text-[var(--text-primary)]">
                          {row.grepVal !== undefined ? row.grepVal.toLocaleString() : "—"}
                        </td>
                      )}
                      {hasBoth && (
                        <td className="px-3.5 py-2 text-right font-mono text-[var(--text-secondary)]">
                          {row.deltaVal !== undefined ? formatSignedNumber(row.deltaVal) : "—"}
                          {row.highlight && pctLabel !== "—" ? ` (${pctLabel})` : ""}
                        </td>
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 rounded-[6px] border border-[var(--border)] bg-[var(--bg-muted)] px-3 py-2 text-[11px] text-[var(--text-secondary)]">
              <span>
                Token accounting: <strong className="text-[var(--text-primary)]">{formatUsageLabel(compareResult.usage_source)}</strong> ·
                Context isolation: <strong className="text-[var(--text-primary)]">{compareResult.isolated_context !== false ? "Fresh per-run messages & state" : "Shared"}</strong>
              </span>
              {deltas && (
                <span className="font-mono">
                  Absolute diff: {formatSignedNumber(deltas.total_tokens)} tokens · Percentage diff: {pctLabel}
                </span>
              )}
            </div>

            <div
              className={`grid gap-4 ${
                atlasRes && grepRes
                  ? "md:grid-cols-2"
                  : ""
              }`}
            >
              {(["atlas", "grep_only"] as const)
                .filter((mKey) => Boolean(compareResult.modes[mKey]))
                .map((mKey) => {
                  const modeRes = compareResult.modes[mKey]!;
                  const toolPayloadInfo = [
                    modeRes.tool_input_tokens != null
                      ? `tool prompt tokens: ${modeRes.tool_input_tokens.toLocaleString()}`
                      : null,
                    modeRes.tool_call_args_chars !== undefined
                      ? `call args: ${modeRes.tool_call_args_chars.toLocaleString()} chars`
                      : null,
                    modeRes.tool_result_chars !== undefined
                      ? `tool output: ${modeRes.tool_result_chars.toLocaleString()} chars`
                      : null,
                  ]
                    .filter(Boolean)
                    .join(" · ");

                  return (
                    <div
                      key={mKey}
                      className="space-y-2.5 rounded-[8px] border border-[var(--border)] bg-[var(--bg-muted)] p-4 text-xs"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="font-semibold text-[var(--text-primary)]">
                          {mKey === "atlas" ? "With Atlas" : "Keyword Search (Grep-Only)"}
                        </span>
                        <span className="font-mono text-[11px] text-[var(--text-secondary)]">
                          {modeRes.steps} steps · {modeRes.api_requests ?? modeRes.steps} reqs ·{" "}
                          {modeRes.total_tokens.toLocaleString()} tokens ({modeRes.usage_source ?? "actual"})
                        </span>
                      </div>
                      {toolPayloadInfo && (
                        <div className="font-mono text-[11px] text-[var(--text-muted)]">
                          Tool payload: {toolPayloadInfo}
                        </div>
                      )}
                      {modeRes.error && (
                        <div className="rounded bg-[var(--danger-faint)] px-2.5 py-1.5 text-[11px] text-[var(--danger)]">
                          {modeRes.error}
                        </div>
                      )}
                      <div className="text-[11px] text-[var(--text-muted)]">
                        Tool calls ({modeRes.tool_calls_count ?? modeRes.tool_calls.length}):{" "}
                        <span className="font-mono text-[var(--text-secondary)]">
                          {modeRes.tool_calls.map((c) => c.name).join(" → ") || "none"}
                        </span>
                      </div>
                      <pre className="max-h-56 overflow-auto rounded-[6px] border border-[var(--code-border)] bg-[var(--code-bg)] p-2.5 font-mono text-[11px] text-[var(--code-text)]">
                        {modeRes.parsed
                          ? JSON.stringify(modeRes.parsed, null, 2)
                          : modeRes.raw_answer || "(empty response)"}
                      </pre>
                    </div>
                  );
                })}
            </div>
          </div>
          );
        })()}
      </section>

      {/* Built-In Reference Benchmark (Separate from Active Repository) */}
      <section
        aria-labelledby="eval-heading"
        className="rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-6"
      >
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="max-w-2xl space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <span
                className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-semibold ${
                  freezeOk
                    ? "border-[var(--success)]/30 bg-[var(--success-faint)] text-[var(--success-fg)]"
                    : "border-[var(--danger)]/30 bg-[var(--danger-faint)] text-[var(--danger)]"
                }`}
              >
                {freezeOk ? (
                  <Lock className="h-3.5 w-3.5" aria-hidden="true" />
                ) : (
                  <AlertTriangle className="h-3.5 w-3.5" aria-hidden="true" />
                )}
                {freezeOk
                  ? `Reference Suite Locked (${data.freeze?.status ?? "frozen"})`
                  : "Benchmark Integrity Warning"}
              </span>
              <span className="rounded-full border border-[var(--border)] bg-[var(--bg-muted)] px-3 py-1 text-xs font-medium text-[var(--text-secondary)]">
                {data.summary?.total_tasks ?? 0} Built-In Tasks · Not {activeRepoLabel}
              </span>
            </div>

            <h2
              id="eval-heading"
              className="text-base font-semibold tracking-[-0.01em] text-[var(--text-primary)]"
            >
              Atlas Reference Benchmark (3 Open-Source Projects)
            </h2>
            <p className="text-xs leading-relaxed text-[var(--text-secondary)] sm:text-sm">
              This is Atlas&apos;s built-in, SHA-256 locked benchmark across{" "}
              <code className="font-mono">typer</code>, <code className="font-mono">zod</code>, and{" "}
              <code className="font-mono">hono</code> (used to verify Atlas itself, separate from{" "}
              <strong>{activeRepoLabel}</strong> above).
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => setShowReferenceSuite((prev) => !prev)}
              aria-expanded={showReferenceSuite}
              className="inline-flex items-center gap-1.5 rounded-[6px] border border-[var(--border)] bg-[var(--bg-muted)] px-3.5 py-2 text-xs font-semibold text-[var(--text-primary)] hover:bg-[var(--bg-hover)]"
            >
              {showReferenceSuite ? (
                <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              {showReferenceSuite ? "Hide Reference Details" : "Inspect 30 Questions & Setup"}
            </button>
            <button
              type="button"
              onClick={loadEval}
              disabled={loading}
              className="inline-flex items-center gap-1.5 rounded-[6px] border border-[var(--border)] bg-[var(--bg-muted)] px-3.5 py-2 text-xs font-semibold text-[var(--text-primary)] hover:bg-[var(--bg-hover)] disabled:opacity-50"
            >
              <RefreshCw
                className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`}
                aria-hidden="true"
              />
              Verify Lock
            </button>
          </div>
        </div>

        {data.freeze && (
          <div className="mt-4 flex flex-wrap items-center gap-4 rounded-[8px] border border-[var(--border)] bg-[var(--bg-muted)] px-4 py-2.5 text-xs">
            <div className="flex items-center gap-1.5 text-[var(--text-secondary)]">
              <ShieldCheck
                className={`h-4 w-4 ${
                  freezeOk ? "text-[var(--success)]" : "text-[var(--danger)]"
                }`}
                aria-hidden="true"
              />
              <span>
                Tasks, prompts, and scoring rubric are SHA-256 locked so test criteria
                cannot be altered to fit the code.
              </span>
            </div>
            {data.freeze.freeze_hash && (
              <span className="font-mono text-[11px] text-[var(--text-muted)]">
                Hash: {data.freeze.freeze_hash.replace(/^sha256:/, "").slice(0, 14)}
              </span>
            )}
          </div>
        )}

        {data.freeze && !freezeOk && data.freeze.errors.length > 0 && (
          <div className="mt-3 rounded-[8px] border border-[var(--danger)]/30 bg-[var(--danger-faint)] p-3 text-xs text-[var(--danger)]">
            {data.freeze.errors.map((err, i) => (
              <div key={i}>{err}</div>
            ))}
          </div>
        )}
      </section>

      {showReferenceSuite && (
        <>
          {/* Benchmark Questions Dropdown Picker */}
          <section
            aria-labelledby="eval-tasks-heading"
            className="space-y-4 rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-5"
          >
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-2">
                <ClipboardCheck className="h-4 w-4 text-[var(--ochre)]" aria-hidden="true" />
                <div>
                  <h2
                    id="eval-tasks-heading"
                    className="text-sm font-semibold text-[var(--text-primary)]"
                  >
                    Benchmark Questions ({filteredTasks.length} of{" "}
                    {data.summary?.total_tasks ?? 0})
                  </h2>
                  <p className="text-xs text-[var(--text-muted)]">
                    Pick a question from the dropdown to inspect its starting entry and
                    ground-truth answer.
                  </p>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <label htmlFor="eval-repo-filter" className="sr-only">
                  Filter by repository
                </label>
                <select
                  id="eval-repo-filter"
                  value={repoFilter}
                  onChange={(e) => {
                    setRepoFilter(e.target.value);
                    setSelectedTaskId("");
                  }}
                  className="rounded-[6px] border border-[var(--border)] bg-[var(--bg-muted)] px-2.5 py-1.5 text-xs font-medium text-[var(--text-primary)]"
                >
                  <option value="all">All Repos</option>
                  {reposList.map((r) => (
                    <option key={r.name} value={r.name}>
                      {r.name}
                    </option>
                  ))}
                </select>

                <label htmlFor="eval-cat-filter" className="sr-only">
                  Filter by category
                </label>
                <select
                  id="eval-cat-filter"
                  value={categoryFilter}
                  onChange={(e) => {
                    setCategoryFilter(e.target.value);
                    setSelectedTaskId("");
                  }}
                  className="rounded-[6px] border border-[var(--border)] bg-[var(--bg-muted)] px-2.5 py-1.5 text-xs font-medium text-[var(--text-primary)]"
                >
                  <option value="all">All Categories</option>
                  <option value="symbol">Symbol Lookup</option>
                  <option value="call_chain">Call Chain</option>
                  <option value="signature">Signature</option>
                </select>
              </div>
            </div>

            <div className="space-y-1.5">
              <label
                htmlFor="eval-question-select"
                className="block text-xs font-semibold text-[var(--text-primary)]"
              >
                Select Question
              </label>
              <select
                id="eval-question-select"
                value={selectedTaskId}
                onChange={(e) => setSelectedTaskId(e.target.value)}
                className="w-full rounded-[6px] border border-[var(--border)] bg-[var(--code-bg)] px-3 py-2 text-xs text-[var(--text-primary)]"
              >
                <option value="">Choose one of {filteredTasks.length} benchmark questions...</option>
                {filteredTasks.map((task) => (
                  <option key={task.id} value={task.id}>
                    [{task.repo} · {CATEGORY_LABELS[task.category]?.title ?? task.category}]{" "}
                    {task.id}: {task.question}
                  </option>
                ))}
              </select>
            </div>

            {selectedTask && (
              <div className="space-y-3 rounded-[8px] border border-[var(--border)] bg-[var(--bg-muted)] p-4 text-xs">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-mono font-semibold text-[var(--text-primary)]">
                    {selectedTask.id}
                  </span>
                  <span className="rounded-full border border-[var(--border)] bg-[var(--bg-card)] px-2 py-0.5 text-[11px] font-semibold text-[var(--text-secondary)]">
                    {selectedTask.repo}
                  </span>
                  <span className="rounded-full border border-[var(--ochre-border)] bg-[var(--ochre-faint)] px-2 py-0.5 text-[11px] font-semibold text-[var(--ochre)]">
                    {CATEGORY_LABELS[selectedTask.category]?.title ?? selectedTask.category}
                  </span>
                </div>
                <p className="leading-relaxed text-[var(--text-primary)]">
                  {selectedTask.question}
                </p>
                <div>
                  <span className="font-semibold text-[var(--text-secondary)]">
                    Starting Entry:{" "}
                  </span>
                  <code className="rounded bg-[var(--bg-card)] px-1.5 py-0.5 font-mono text-[var(--text-primary)]">
                    [{selectedTask.start_entry.kind}] {selectedTask.start_entry.name} (
                    {selectedTask.start_entry.path}:{selectedTask.start_entry.line})
                  </code>
                </div>

                {selectedTask.expected_evidence.call_chain &&
                  selectedTask.expected_evidence.call_chain.length > 0 && (
                    <div>
                      <div className="font-semibold text-[var(--text-secondary)]">
                        Expected Call Chain:
                      </div>
                      <div className="mt-1 flex flex-wrap items-center gap-1.5 font-mono text-[11px]">
                        {selectedTask.expected_evidence.call_chain.map((step, idx) => (
                          <span key={step} className="inline-flex items-center gap-1.5">
                            {idx > 0 && <span className="text-[var(--text-muted)]">→</span>}
                            <code className="rounded border border-[var(--border)] bg-[var(--bg-card)] px-2 py-0.5 text-[var(--text-primary)]">
                              {step}
                            </code>
                          </span>
                        ))}
                      </div>
                    </div>
                  )}

                {selectedTask.expected_evidence.symbols &&
                  selectedTask.expected_evidence.symbols.length > 0 && (
                    <div>
                      <div className="font-semibold text-[var(--text-secondary)]">
                        Expected Symbols:
                      </div>
                      <div className="mt-1 flex flex-wrap gap-1.5">
                        {selectedTask.expected_evidence.symbols.map((sym) => (
                          <code
                            key={sym}
                            className="rounded border border-[var(--border)] bg-[var(--bg-card)] px-2 py-0.5 font-mono text-[11px] text-[var(--text-primary)]"
                          >
                            {sym}
                          </code>
                        ))}
                      </div>
                    </div>
                  )}

                {selectedTask.expected_evidence.signatures && (
                  <div>
                    <div className="font-semibold text-[var(--text-secondary)]">
                      Expected Signatures:
                    </div>
                    <pre className="mt-1 overflow-x-auto rounded border border-[var(--border)] bg-[var(--code-bg)] p-2.5 font-mono text-[11px] text-[var(--code-text)]">
                      {JSON.stringify(selectedTask.expected_evidence.signatures, null, 2)}
                    </pre>
                  </div>
                )}

                {selectedTask.expected_evidence.file_paths &&
                  selectedTask.expected_evidence.file_paths.length > 0 && (
                    <div>
                      <span className="font-semibold text-[var(--text-secondary)]">
                        Expected Files:{" "}
                      </span>
                      <span className="font-mono text-[11px] text-[var(--text-muted)]">
                        {selectedTask.expected_evidence.file_paths.join(", ")}
                      </span>
                    </div>
                  )}
              </div>
            )}
          </section>

          {/* Pinned Benchmark Repositories */}
          <section aria-labelledby="eval-repos-heading" className="space-y-3">
            <div className="flex items-center gap-2">
              <Database className="h-4 w-4 text-[var(--ochre)]" aria-hidden="true" />
              <h2
                id="eval-repos-heading"
                className="text-sm font-semibold text-[var(--text-primary)]"
              >
                Pinned Open-Source Test Repositories
              </h2>
            </div>

            <div className="grid gap-4 md:grid-cols-3">
              {reposList.map((repo) => (
                <div
                  key={repo.name}
                  className="flex flex-col justify-between rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-5"
                >
                  <div>
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-base font-semibold text-[var(--text-primary)]">
                        {repo.name}
                      </span>
                      <span className="rounded-full border border-[var(--border)] bg-[var(--bg-muted)] px-2.5 py-0.5 text-[11px] font-semibold capitalize text-[var(--text-secondary)]">
                        {repo.language}
                      </span>
                    </div>
                    <div className="mt-1 font-mono text-xs text-[var(--text-muted)]">
                      {repo.upstream}
                    </div>
                    <div className="mt-2 inline-flex items-center gap-1 font-mono text-[11px] text-[var(--text-muted)]">
                      <GitCommit className="h-3 w-3" aria-hidden="true" />
                      {repo.sha.slice(0, 10)}
                    </div>

                    <dl className="mt-4 grid grid-cols-2 gap-2 rounded-[8px] border border-[var(--border)] bg-[var(--bg-muted)] p-3 text-xs">
                      <div>
                        <dt className="text-[11px] text-[var(--text-muted)]">Files</dt>
                        <dd className="font-mono font-semibold text-[var(--text-primary)]">
                          {repo.atlas_build.files.toLocaleString()}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-[11px] text-[var(--text-muted)]">Symbols</dt>
                        <dd className="font-mono font-semibold text-[var(--text-primary)]">
                          {repo.atlas_build.symbols.toLocaleString()}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-[11px] text-[var(--text-muted)]">Entries</dt>
                        <dd className="font-mono font-semibold text-[var(--text-primary)]">
                          {repo.atlas_build.entries.toLocaleString()}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-[11px] text-[var(--text-muted)]">Shards</dt>
                        <dd className="font-mono font-semibold text-[var(--text-primary)]">
                          {repo.atlas_build.graph_shards}
                        </dd>
                      </div>
                    </dl>
                  </div>

                  <div className="mt-3 flex items-center gap-1.5 text-xs font-medium text-[var(--success-fg)]">
                    <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>atlas check: exit {repo.atlas_check.exit_code}</span>
                  </div>
                </div>
              ))}
            </div>

            {data.fallback && (
              <div className="rounded-[10px] border border-[var(--ochre-border)] bg-[var(--ochre-faint)] p-4 text-xs leading-relaxed text-[var(--text-primary)]">
                <strong className="font-semibold">
                  Repository Selection Note ({data.fallback.from} → {data.fallback.to}):
                </strong>{" "}
                {data.fallback.selection_rationale}{" "}
                <span className="text-[var(--text-secondary)]">
                  ({data.fallback.rejection_metrics.upstream} had{" "}
                  {data.fallback.rejection_metrics.total_files.toLocaleString()} files including{" "}
                  {data.fallback.rejection_metrics.svg_files.toLocaleString()} SVGs, exceeding
                  the 2,000-line CODEMAP cap.)
                </span>
              </div>
            )}
          </section>

          {/* Comparison Modes & Scoring */}
          {data.prompts && data.rubric && (
            <section className="grid gap-6 lg:grid-cols-12">
              <div className="space-y-3 rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-5 lg:col-span-6">
                <h2 className="text-sm font-semibold text-[var(--text-primary)]">
                  Side-by-Side Test Setup
                </h2>
                <p className="text-xs text-[var(--text-secondary)]">
                  Frozen spec baseline uses{" "}
                  <code className="font-mono">{data.prompts.fixed_model_version}</code> with a
                  limit of <strong>{data.prompts.max_steps} steps</strong> per question (overridable
                  with Google AI Studio / Gemini via the runner above or{" "}
                  <code className="font-mono">--provider gemini</code>).
                </p>
                <div className="grid gap-3 sm:grid-cols-2">
                  {Object.entries(data.prompts.modes).map(([modeKey, cfg]) => {
                    const isAtlas = modeKey === "atlas";
                    return (
                      <div
                        key={modeKey}
                        className={`rounded-[8px] border p-3.5 text-xs ${
                          isAtlas
                            ? "border-[var(--ochre-border)] bg-[var(--ochre-faint)]"
                            : "border-[var(--border)] bg-[var(--bg-muted)]"
                        }`}
                      >
                        <div className="font-semibold text-[var(--text-primary)]">
                          {isAtlas ? "With Atlas Mode" : "Keyword Search (Grep-Only)"}
                        </div>
                        <div className="mt-2 text-[11px] font-semibold text-[var(--text-secondary)]">
                          Allowed Tools ({cfg.allowed_tools.length})
                        </div>
                        <div className="mt-1 flex flex-wrap gap-1">
                          {cfg.allowed_tools.map((t) => (
                            <span
                              key={t}
                              className="rounded border border-[var(--border)] bg-[var(--bg-card)] px-1.5 py-0.5 font-mono text-[10.5px] text-[var(--text-primary)]"
                            >
                              {t}
                            </span>
                          ))}
                        </div>
                        {cfg.forbidden_paths.length > 0 && (
                          <div className="mt-2 flex items-center gap-1 text-[11px] text-[var(--text-muted)]">
                            <XCircle className="h-3 w-3 shrink-0" aria-hidden="true" />
                            Blocked: {cfg.forbidden_paths.join(", ")}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              </div>

              <div className="space-y-3 rounded-[12px] border border-[var(--border)] bg-[var(--bg-card)] p-5 lg:col-span-6">
                <h2 className="text-sm font-semibold text-[var(--text-primary)]">
                  Task Categories &amp; Scoring Rubric
                </h2>
                <p className="text-xs text-[var(--text-secondary)]">
                  Every task requires 100% deterministic evidence match (pass threshold:{" "}
                  <strong>{Math.round((data.rubric.pass_threshold ?? 1) * 100)}%</strong>),
                  scored alongside step count and token usage.
                </p>
                <div className="space-y-2">
                  {Object.entries(data.rubric.categories).map(([catKey, cat]) => {
                    const info = CATEGORY_LABELS[catKey];
                    return (
                      <div
                        key={catKey}
                        className="rounded-[8px] border border-[var(--border)] bg-[var(--bg-muted)] p-3 text-xs"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-semibold text-[var(--text-primary)]">
                            {info?.title ?? catKey}
                          </span>
                          <span className="font-mono text-[11px] text-[var(--ochre)]">
                            {data.summary?.by_category?.[catKey] ?? 0} tasks
                          </span>
                        </div>
                        <p className="mt-1 text-[var(--text-secondary)]">
                          {info?.summary ?? cat.description}
                        </p>
                      </div>
                    );
                  })}
                </div>
              </div>
            </section>
          )}

          <div className="rounded-[6px] border border-[var(--border)] bg-[var(--bg-muted)] px-3 py-2 font-mono text-[11px] text-[var(--text-secondary)]">
            Optional CLI for the 3-repo reference suite:{" "}
            <span className="text-[var(--text-primary)]">
              python -m eval.runner --repos-dir &lt;path&gt; --provider gemini --model{" "}
              {effectiveModelId} --allow-model-override
            </span>
          </div>
        </>
      )}
    </div>
  );
}
