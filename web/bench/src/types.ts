export interface ConfigSummary {
  id: string;
  version?: string | null;
  spec?: string | null;
  layout?: string | null;
  variant?: string | null;
  total_ms?: number | null;
  cpu_ms?: number | null;
  peak_memory_bytes?: number | null;
  physical_input_bytes?: number | null;
  geomean?: number | null;
  failed: number;
}

export interface PrInfo {
  pull_request?: string | null;
  pr_url?: string | null;
  pr_title?: string | null;
  pr_state?: 'open' | 'merged' | 'closed' | string | null;
  pr_author?: string | null;
  ci_status?: 'passed' | 'failed' | 'pending' | 'unknown' | string;
  repo?: string | null;
  branch?: string | null;
  spec?: string | null;
  commits_ahead?: number | null;
}

export interface RunSummary {
  run_id: string;
  name: string;
  description?: string | null;
  started_at: string;
  kind: string;
  profile?: string | null;
  benchmark: string;
  benchmark_id: string;
  scale_factor: string | number;
  layout: string;
  machine: string;
  fingerprint: string;
  queries: number;
  baseline?: string | null;
  configs: ConfigSummary[];
  geomean?: number | null;
  cpu_ratio?: number | null;
  input_ratio?: number | null;
  mem_ratio?: number | null;
  improvements: number;
  regressions: number;
  plan_changes: number;
  failed: number;
  verified: boolean;
  pr?: PrInfo | null;
  issue?: number | null;
  requested_by?: string | null;
  duration_seconds?: number | null;
}

export interface CommunityRun extends RunSummary {
  has_pr: boolean;
  ci_passed: boolean;
  interesting: boolean;
  rank_score: number;
}

export interface ReleasePoint {
  version: number;
  run_id: string;
  config_id?: string | null;
  started_at: string;
  total_ms: number;
  cpu_ms?: number | null;
  input_bytes?: number | null;
  peak_memory_bytes?: number | null;
  vs_first?: number | null;
}

export interface ReleaseSeries {
  machine: string;
  fingerprint: string;
  profile?: string | null;
  benchmark: string;
  benchmark_id: string;
  scale_factor: string | number;
  layout: string;
  points: ReleasePoint[];
  common_queries: number;
  same_run: boolean;
}

export interface QueryRow {
  run_id: string;
  started_at: string;
  kind: string;
  benchmark: string;
  sf: string | number;
  profile?: string | null;
  query: string;
  tags?: string[];
  baseline: string;
  target: string;
  status: string;
  base_ms?: number | null;
  ms?: number | null;
  ratio?: number | null;
  low?: number | null;
  high?: number | null;
  significant: boolean;
  cpu_ratio?: number | null;
  input_ratio?: number | null;
  plan_changed: boolean;
  validation?: string | { status?: string; [k: string]: unknown } | null;
}

export interface BenchmarkMeta {
  title: string;
  short?: string;
  intro?: string;
  validation?: string;
  disclaimer?: string;
  spec?: string | null;
  tables?: string[];
  scale_factors: Array<number | string>;
  layouts: string[];
  layout_details?: Record<string, { description: string; validated: boolean; basis: string }>;
  subsets: string[];
  subset_details?: Record<string, { description: string; queries: string[] }>;
  queries: Record<string, { tags: string[]; about?: string }>;
}

export interface SiteMeta {
  tags: Record<string, string>;
  benchmarks: Record<string, BenchmarkMeta>;
  profiles: Record<string, { description: string; scale_factors: Record<string, Array<number | string>> }>;
  presets: Record<string, { description: string; warmup?: number; repetitions?: number; rounds?: number }>;
}

export interface QueryHistoryPoint {
  version: number;
  run_id: string;
  config_id?: string | null;
  started_at: string;
  wall_ms: number;
  cpu_ms?: number | null;
  input_bytes?: number | null;
  peak_memory_bytes?: number | null;
  plan_hash?: string | null;
}

export interface QueryHistorySeries {
  machine: string;
  fingerprint: string;
  profile?: string | null;
  sf: string | number;
  layout: string;
  points: QueryHistoryPoint[];
}

export interface SiteIndex {
  schema_version: number;
  generated_at: string;
  repo: string;
  query_shards?: string[];
  stats: {
    runs: number;
    verified: number;
    community: number;
    community_prs: number;
    queries: number;
    releases: number;
  };
}

export interface RawQueryMetric {
  median?: number | null;
  mean?: number | null;
  min?: number | null;
  max?: number | null;
  cv?: number | null;
  n?: number | null;
  runs?: number[] | null;
}

export interface RawQueryEntry {
  config_id: string;
  query: string;
  status: string;
  validation?: string | { status?: string; detail?: string; [k: string]: unknown } | null;
  plan_hash?: string | null;
  has_plan?: boolean;
  plan?: string | null;
  sql?: string | null;
  error?: string | null;
  summary?: Record<string, RawQueryMetric>;
}

export interface DatasetTableInfo {
  rows?: number;
  data_files?: number;
  data_bytes?: number;
}

export interface DatasetInfo {
  id?: string;
  built_at?: string;
  generator?: { tool?: string; version?: string };
  loader?: { version?: string };
  layout?: {
    name?: string;
    validated?: boolean;
    description?: string;
    basis?: string;
    sources?: Array<{ name: string; url: string }>;
    tables?: Record<string, Record<string, unknown>>;
  };
  tables?: Record<string, DatasetTableInfo>;
}

export interface ConfigDiffRow {
  key: string;
  values: Record<string, string | null | undefined>;
}

export interface RawResult {
  run_id: string;
  name: string;
  started_at: string;
  duration_seconds?: number | null;
  settings?: { repetitions?: number; warmup?: number; rounds?: number } | null;
  benchmark: { name: string; title: string; scale_factor: string | number; layout: string };
  machine: { display: string; fingerprint: string; profile?: string | null };
  dataset?: DatasetInfo | null;
  datasets?: Record<string, DatasetInfo> | null;
  configurations: Array<{
    id: string;
    version?: string | null;
    target_spec?: string | null;
    layout?: string | null;
    variant?: string | null;
    start_error?: string | null;
    session?: Record<string, unknown>;
    effective_config?: Record<string, unknown>;
  }>;
  config_diff?: ConfigDiffRow[];
  has_profile?: boolean;
  queries: RawQueryEntry[];
  run_config?: {
    kind?: string;
    description?: string | null;
    request?: {
      issue?: number | null;
      repo?: string | null;
      requested_by?: string | null;
    } | null;
    manifest?: {
      targets?: Array<{
        role?: string;
        name?: string;
        spec?: string;
        label?: string;
        repo?: string;
        commit?: string;
        pull_request?: string;
        pr_url?: string;
        pr_title?: string;
        pr_state?: string;
        ci_status?: string;
        ahead_by?: number;
        behind_by?: number;
        total_commits?: number;
        commits?: Array<{ sha: string; title: string }>;
      }>;
    };
  };
}
