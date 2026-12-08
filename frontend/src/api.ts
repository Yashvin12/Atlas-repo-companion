import type {
  AgentsResponse,
  BundleStatusResponse,
  CheckReport,
  EntriesResponse,
  EvalCompareResponse,
  EvalSuiteResponse,
  FileDetailResponse,
  FileSummary,
  ImportGraphResponse,
  OverviewResponse,
  ShardMeta,
  SlimPreviewResponse,
  SourceSliceResponse,
  SymbolRecord,
  TraversalResponse,
} from "./types";

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const body = await res.json();
      if (body && typeof body.detail === "string") {
        detail = body.detail;
      }
    } catch {
      // ignore non-json error bodies
    }
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

export const api = {
  overview: () => requestJson<OverviewResponse>("/api/overview"),
  files: () => requestJson<{ count: number; files: FileSummary[] }>("/api/files"),
  fileDetail: (path: string) =>
    requestJson<FileDetailResponse>(`/api/file?path=${encodeURIComponent(path)}`),
  source: (path: string, start = 1, end = 250) =>
    requestJson<SourceSliceResponse>(
      `/api/source?path=${encodeURIComponent(path)}&start_line=${start}&end_line=${end}`
    ),
  importGraph: (prefix = "", includeExternal = false) =>
    requestJson<ImportGraphResponse>(
      `/api/graph/imports?prefix=${encodeURIComponent(prefix)}&include_external=${includeExternal}`
    ),
  entries: (includeRpc = false) =>
    requestJson<EntriesResponse>(`/api/serve/entries?include_rpc=${includeRpc}`),
  resolveSymbol: (query: string, includeRpc = false) =>
    requestJson<{
      found: boolean;
      query: string;
      match?: string;
      symbol?: SymbolRecord;
      reason?: string;
      candidates?: { id: string; name: string; qualified_name: string; path: string; line: number }[];
      rpc?: unknown;
    }>(`/api/serve/resolve?query=${encodeURIComponent(query)}&include_rpc=${includeRpc}`),
  neighborhood: (symbol: string, direction: "callees" | "callers" | "both", depth = 2) => {
    if (direction === "callees") {
      return requestJson<TraversalResponse>(
        `/api/serve/callees?symbol=${encodeURIComponent(symbol)}&depth=${depth}`
      );
    }
    if (direction === "callers") {
      return requestJson<TraversalResponse>(
        `/api/serve/callers?symbol=${encodeURIComponent(symbol)}&depth=${depth}`
      );
    }
    return requestJson<TraversalResponse>(
      `/api/serve/neighborhood?symbol=${encodeURIComponent(symbol)}&depth=${depth}`
    );
  },
  callers: (symbol: string, depth = 1, includeRpc = false) =>
    requestJson<TraversalResponse>(
      `/api/serve/callers?symbol=${encodeURIComponent(symbol)}&depth=${depth}&include_rpc=${includeRpc}`
    ),
  callees: (symbol: string, depth = 1, includeRpc = false) =>
    requestJson<TraversalResponse>(
      `/api/serve/callees?symbol=${encodeURIComponent(symbol)}&depth=${depth}&include_rpc=${includeRpc}`
    ),
  signatures: (query: string, mode: "substring" | "prefix" = "substring", includeRpc = false) =>
    requestJson<{
      query: string;
      mode: string;
      count: number;
      matches: SymbolRecord[];
      rpc?: unknown;
    }>(
      `/api/serve/signatures?query=${encodeURIComponent(query)}&mode=${mode}&include_rpc=${includeRpc}`
    ),
  codemap: () =>
    requestJson<{
      content: string;
      stats: {
        exists: boolean;
        lines: number;
        max_lines: number;
        bytes: number;
        max_bytes: number;
      };
      sections: string[];
      shards: ShardMeta[];
    }>("/api/codemap"),
  shard: (key: string) =>
    requestJson<{
      schema_version: number;
      key: string;
      section: string;
      file: string | null;
      records: unknown[];
    }>(`/api/shards/${encodeURIComponent(key)}`),
  check: () => requestJson<CheckReport>("/api/check"),
  agents: () => requestJson<AgentsResponse>("/api/agents"),
  initAgents: () =>
    requestJson<{ ok: boolean; path: string; agents: AgentsResponse }>(
      "/api/agents/init",
      { method: "POST" }
    ),
  slimPreview: (inputPath = "AGENTS.md", maxCostUsd = 1.0) =>
    requestJson<SlimPreviewResponse>("/api/slim/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ input_path: inputPath, max_cost_usd: maxCostUsd }),
    }),
  slimApply: (inputPath = "AGENTS.md", noLlm = true, maxCostUsd = 1.0) =>
    requestJson<{
      agents_path: string;
      skills: string[];
      kept: string[];
      relocated: string[];
      lines: number;
      estimated_tokens: number;
      estimated_cost_usd: number;
      llm_used: boolean;
      warnings: string[];
    }>("/api/slim/apply", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        input_path: inputPath,
        no_llm: noLlm,
        max_cost_usd: maxCostUsd,
      }),
    }),
  evalSuite: () => requestJson<EvalSuiteResponse>("/api/eval"),
  evalCompare: (params: {
    question: string;
    provider?: "gemini" | "groq" | "anthropic" | "openai";
    model_id: string;
    api_key?: string;
    modes?: "atlas" | "grep_only" | "both";
    max_steps?: number;
    scope?: string;
  }) =>
    requestJson<EvalCompareResponse>("/api/eval/compare", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(params),
    }),
  exportStatus: () => requestJson<BundleStatusResponse>("/api/export/status"),
  runExport: () =>
    requestJson<{
      ok: boolean;
      files: string[];
      source_sha: string;
      graph_hash: string;
      status: BundleStatusResponse;
    }>("/api/export", { method: "POST" }),
  runBuild: () =>
    requestJson<{ ok: boolean; summary: string; warnings: string[] }>("/api/build", {
      method: "POST",
    }),
};
