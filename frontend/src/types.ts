export type TabId =
  | "dashboard"
  | "graph"
  | "explorer"
  | "codemap"
  | "validation"
  | "agents"
  | "eval"
  | "export";

export interface SymbolRecord {
  id: string;
  kind: "function" | "class" | "method" | string;
  name: string;
  qualified_name: string;
  path: string;
  line: number;
  end_line: number;
  signature: string;
  exported: boolean;
  decorators: string[];
  depth?: number;
}

export interface EntryRecord {
  id: string;
  kind: "cli" | "route" | "export" | string;
  name: string;
  target: string | null;
  path: string;
  line: number;
  target_symbol?: SymbolRecord | null;
}

export interface CheckFinding {
  gate: "paths" | "signatures" | "triggers" | "drift";
  path?: string;
  symbol_id?: string;
  line?: number;
  recorded_signature?: string;
  current_signature?: string;
  recorded_hash?: string | null;
  current_hash?: string | null;
  message: string;
}

export interface CheckGate {
  id: "paths" | "signatures" | "triggers" | "drift";
  label: string;
  status: "pass" | "fail" | "warn" | "skipped";
  findings: CheckFinding[];
  warnings?: string[];
}

export interface CheckReport {
  ok: boolean;
  built: boolean;
  recorded_hash: string | null;
  current_hash: string | null;
  warnings: string[];
  errors: string[];
  gates: CheckGate[];
}

export interface LanguageStat {
  language: string;
  files: number;
  opaque: number;
  unparseable: number;
  symbols: number;
}

export interface ShardMeta {
  key: string;
  path: string;
  section: string;
  file: string | null;
  records: number;
}

export interface OverviewResponse {
  repo_name: string;
  atlas_version: string;
  built: boolean;
  load_error: string | null;
  warnings: string[];
  source_sha: string | null;
  graph_hash: string | null;
  counts: {
    files_total: number;
    files_parsed: number;
    files_opaque: number;
    files_unparseable: number;
    symbols_total: number;
    symbols_by_kind: Record<string, number>;
    symbols_exported: number;
    entries_total: number;
    entries_by_kind: Record<string, number>;
    edges_total: number;
    edges_by_kind: Record<string, number>;
    data_flow_total: number;
    shards_count: number;
  } | null;
  languages: LanguageStat[];
  unparseable_files: { path: string; language: string; reason: string }[];
  shards: ShardMeta[];
  codemap: {
    exists: boolean;
    lines: number;
    max_lines: number;
    bytes: number;
    max_bytes: number;
  };
  agents: {
    exists: boolean;
    lines: number;
    max_lines: number;
    estimated_tokens: number;
    max_tokens: number;
    within_budget: boolean;
    fixed_sections: Record<string, boolean>;
    skills_total: number;
    skills_generated: number;
    skills_user: number;
    llm_configured: boolean;
    llm_model: string;
    default_max_cost_usd: number;
  };
  bundle: {
    exists: boolean;
    valid_manifest: boolean;
    matches_graph_hash: boolean;
    file_count: number;
    viewer_exists: boolean;
  };
  check: CheckReport;
}

export interface FileSummary {
  id: string;
  path: string;
  language: string | null;
  opaque: boolean;
  unparseable: boolean;
  reason: string | null;
  lines: number;
  symbol_count: number;
  import_count: number;
  resolved_import_count: number;
  entry_count: number;
  data_flow_count: number;
}

export interface ImportItem {
  module: string;
  names: string[];
  line: number;
  resolved: string | null;
}

export interface DataFlowItem {
  path: string;
  caller: string;
  callee: string;
  arguments: string[];
  line: number;
}

export interface FileDetailResponse {
  file: {
    id: string;
    path: string;
    language: string | null;
    opaque: boolean;
    unparseable?: boolean;
    reason?: string;
    lines: number;
    symbols: string[];
    imports: ImportItem[];
  };
  symbols: SymbolRecord[];
  entries: EntryRecord[];
  data_flow: DataFlowItem[];
}

export interface SourceSliceResponse {
  path: string;
  binary: boolean;
  start_line: number;
  end_line: number;
  total_lines: number;
  content: string;
}

export interface TraversalResponse {
  found: boolean;
  query: string;
  reason?: string;
  candidates?: {
    id: string;
    name: string;
    qualified_name: string;
    path: string;
    line: number;
  }[];
  direction?: "callers" | "callees" | "both";
  depth: number;
  symbol: SymbolRecord | null;
  nodes: SymbolRecord[];
  edges?: { from: string; to: string; line: number; depth: number }[];
  caller_edges?: { from: string; to: string; line: number; depth: number }[];
  callee_edges?: { from: string; to: string; line: number; depth: number }[];
  truncated?: boolean;
  callers_truncated?: boolean;
  callees_truncated?: boolean;
  rpc?: unknown;
}

export interface ImportGraphResponse {
  prefix: string;
  include_external: boolean;
  nodes: {
    id: string;
    path: string;
    label: string;
    language: string | null;
    opaque: boolean;
    unparseable: boolean;
    external: boolean;
    lines: number;
    symbol_count: number;
  }[];
  edges: {
    from: string;
    to: string;
    line: number;
    module: string;
    external: boolean;
  }[];
}

export interface EntriesResponse {
  count: number;
  groups: {
    cli: EntryRecord[];
    route: EntryRecord[];
    export: EntryRecord[];
  };
  rpc?: unknown;
}

export interface SkillItem {
  name: string;
  path: string;
  trigger: string;
  has_trigger: boolean;
  generated: boolean;
  back_pointer: string | null;
  lines: number;
  tokens: number;
  content: string;
}

export interface AgentsResponse {
  exists: boolean;
  content: string;
  lines: number;
  max_lines: number;
  estimated_tokens: number;
  max_tokens: number;
  within_budget: boolean;
  fixed_sections: Record<string, boolean>;
  skills: SkillItem[];
  llm_configured: boolean;
  llm_model: string;
  default_max_cost_usd: number;
}

export interface SlimPreviewResponse {
  input_path: string;
  current_lines: number;
  current_tokens: number;
  projected_lines: number;
  projected_tokens: number;
  max_lines: number;
  max_tokens: number;
  within_budget: boolean;
  kept: string[];
  projected_agents_text: string;
  relocated_blocks: {
    index: number;
    heading: string;
    anchor: string;
    slug: string;
    trigger: string;
    lines: number;
    tokens: number;
  }[];
  cost_estimate: {
    input_tokens: number;
    output_tokens: number;
    cost_usd: number;
  };
  llm_configured: boolean;
  llm_model: string;
  max_cost_usd: number;
  within_max_cost: boolean;
}

export interface EvalRepoInfo {
  name: string;
  upstream: string;
  url: string;
  language: string;
  sha: string;
  fallback_for?: string;
  fallback_reason?: string;
  atlas_build: {
    exit_code: number;
    files: number;
    symbols: number;
    entries: number;
    graph_shards: number;
    codemap_capped: boolean;
    opaque_files: number;
    unparseable_files: number;
    graph_hash: string;
  };
  atlas_check: {
    exit_code: number;
    status: string;
  };
}

export interface EvalTaskItem {
  id: string;
  repo: string;
  repo_sha: string;
  category: "symbol" | "call_chain" | "signature" | string;
  start_entry: {
    id: string;
    name: string;
    kind: string;
    target: string | null;
    path: string;
    line: number;
  };
  question: string;
  expected_evidence: {
    kind: string;
    call_chain?: string[];
    signatures?: Record<string, string>;
    symbols?: string[];
    file_paths?: string[];
  };
}

export interface EvalSuiteResponse {
  available: boolean;
  source: "repo" | "builtin" | "unavailable";
  freeze?: {
    ok: boolean;
    status: string;
    freeze_hash: string | null;
    errors: string[];
    drifted_files: string[];
  };
  runner?: {
    default_provider: "gemini" | "groq" | "anthropic" | "openai";
    default_gemini_model: string;
    gemini_models: string[];
    default_groq_model?: string;
    groq_models?: string[];
    gemini_configured: boolean;
    groq_configured?: boolean;
    anthropic_configured: boolean;
    openai_configured: boolean;
  };
  repos?: Record<string, EvalRepoInfo>;
  fallback?: {
    adr: string;
    from: string;
    to: string;
    rejection_metrics: {
      upstream: string;
      sha: string;
      total_files: number;
      svg_files: number;
      error: string;
      reason: string;
    };
    selection_rationale: string;
  };
  prompts?: {
    fixed_model_version: string;
    max_steps: number;
    temperature: number;
    modes: Record<
      string,
      {
        allowed_tools: string[];
        forbidden_paths: string[];
        system_prompt: string;
      }
    >;
  };
  rubric?: {
    pass_threshold: number;
    required_scoreboard_metrics: string[];
    categories: Record<
      string,
      {
        description: string;
        weights: Record<string, number>;
      }
    >;
  };
  summary?: {
    total_tasks: number;
    by_repo: Record<string, number>;
    by_category: Record<string, number>;
  };
  tasks?: EvalTaskItem[];
}

export interface EvalCompareModeResult {
  mode: "atlas" | "grep_only";
  run_id?: string;
  isolated_context?: boolean;
  steps: number;
  api_requests?: number;
  input_tokens: number;
  output_tokens: number;
  reasoning_tokens?: number;
  cached_tokens?: number;
  total_tokens: number;
  tool_calls_count?: number;
  tool_input_tokens?: number | null;
  tool_output_tokens?: number | null;
  tool_call_args_chars?: number;
  tool_result_chars?: number;
  usage_source?: "actual" | "estimated" | "mixed" | string;
  duration_ms?: number;
  tool_calls: {
    step: number;
    id: string;
    name: string;
    arguments: Record<string, unknown>;
    response_chars?: number;
    error: string | null;
  }[];
  raw_answer: string;
  parsed: Record<string, unknown> | null;
  parse_error: string | null;
  error: string | null;
}

export interface EvalCompareResponse {
  comparison_id?: string;
  isolated_context?: boolean;
  repo_name: string;
  source_sha?: string | null;
  graph_hash?: string | null;
  provider: string;
  model: string;
  max_steps?: number;
  question: string;
  scope?: string | null;
  usage_source?: "actual" | "estimated" | "mixed" | string;
  modes: {
    atlas?: EvalCompareModeResult;
    grep_only?: EvalCompareModeResult;
  };
  deltas: {
    steps: number;
    api_requests?: number;
    tool_calls?: number;
    input_tokens: number;
    output_tokens: number;
    reasoning_tokens?: number;
    cached_tokens?: number;
    total_tokens: number;
    total_tokens_pct?: number | null;
  } | null;
}

export interface BundleStatusResponse {
  exists: boolean;
  valid_manifest: boolean;
  matches_graph_hash: boolean;
  file_count: number;
  manifest: {
    schema_version: number;
    bundle_version: string;
    atlas_version: string;
    source_sha: string;
    graph_hash: string;
    file_count: number;
    files: Record<string, string>;
  } | null;
  verified_files: {
    path: string;
    expected_sha256: string;
    actual_sha256: string | null;
    verified: boolean;
    size_bytes: number;
  }[];
  llms_txt: string | null;
  viewer_exists: boolean;
}
