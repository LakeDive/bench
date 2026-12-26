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
  plan_changes: number | null;
  failed: number;
  verified: boolean;
  pr?: PrInfo | null;
  issue?: number | null;
  requested_by?: string | null;
  duration_seconds?: number | null;
  // load tests and replays (kind 'load' / 'replay'): runs with the same workload_id did the same work
  workload_id?: string | null;
  labels?: string[];
  load?: LoadRunSummary | null;
}

export interface LoadLevelSummary {
  config_id: string;
  level: string;
  users?: number | null;
  speed?: number | null;
  multiplier?: number | null;
  executions?: number | null;
  qps?: number | null;
  success_rate?: number | null;
  refused?: number | null;
  refused_share?: number | null;
  failed?: number | null;
  failed_share?: number | null;
  stopped_early?: string | null;
  skipped_users?: number[] | null;
  p50_ms?: number | null;
  p95_ms?: number | null;
  queued_p95_ms?: number | null;
  peak_running?: number | null;
  peak_queued?: number | null;
  peak_cpu?: number | null;
}

export interface LoadRunSummary {
  levels: LoadLevelSummary[];
  users?: number[] | null;
  replay?: { table?: string; from?: string; to?: string; selected?: number } | null;
}

export const LOAD_KINDS = ['load', 'replay'];
export const isLoadKind = (kind?: string | null) => LOAD_KINDS.includes(kind || '');

export interface CommunityRun extends RunSummary {
  has_pr: boolean;
  ci_passed: boolean;
  interesting: boolean;
  rank_score: number;
}

export interface ReleasePoint {
  /** Trino's number, or the text of a version such as 2.0.1 */
  version: number | string;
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
  /** absent in data from before other engines had a history: Trino */
  engine?: string;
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
  /** null: a side has no plan. */
  plan_changed: boolean | null;
  /** of the target; absent: Trino */
  engine?: string;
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

export interface ProfileMeta {
  title?: string;
  description: string;
  status?: string;
  scale_factors: Record<string, Array<number | string>> | Array<number | string>;
  cluster_type?: string;
  auto_approve?: boolean;
  max_targets?: number;
  access_control?: string[];
  load?: { max_users?: number; max_users_by_benchmark?: Record<string, number> } | null;
  replay?: { tables: string[]; identity: string[] } | null;
}

export interface SiteMeta {
  tags: Record<string, string>;
  benchmarks: Record<string, BenchmarkMeta>;
  profiles: Record<string, ProfileMeta>;
  presets: Record<string, { description: string; warmup?: number; repetitions?: number; rounds?: number }>;
  load_presets?: Record<string, { title: string; users: number[]; duration?: string; ramp?: string; think_time?: string }>;
  variants?: Record<string, { title: string; description?: string; variants: string[] }>;
  access_controls?: Record<string, { title: string }>;
  replay_filters?: string[];
  form_options?: Record<string, string[]>;
}

export interface QueryHistoryPoint {
  version: number | string;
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
  engine?: string;
  points: QueryHistoryPoint[];
}

export interface Forge {
  provider: 'github' | 'gitlab';
  repo_url: string;
  new_issue?: string | null;
  run_workflow?: string | null;
  writers_start?: boolean;
}

export interface SiteIndex {
  schema_version: number;
  generated_at: string;
  repo: string | null;
  /** Where this site's requests go; null: nowhere (a private site without a repository). `run_workflow`:
   * a private GitHub install without the request form starts runs from this workflow. `writers_start`: with the form, a
   * request starts at once when its author has write access to the repository, and otherwise not at all. */
  forge?: Forge | null;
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
  translated?: { from: string; to: string; by: string } | null;
  error?: string | null;
  summary?: Record<string, RawQueryMetric>;
}

export interface DatasetTableInfo {
  rows?: number;
  data_files?: number;
  data_bytes?: number;
  snapshot_id?: number | string | null;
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

/** A run whose S3 responses were delayed on purpose (storage proxy); absent on every other run. */
export interface SimulatedStorage {
  simulated: true;
  delay: string;
  first_byte_ms: Record<string, number>;
  bandwidth_mib_s: number;
  source: string;
}

/** Seconds per part; the parts add up to `seconds`. */
export interface TimeParts {
  seconds: number;
  parts: Record<string, number>;
}

/** Where the time of a run went; older results have none. */
export interface TimeUse extends TimeParts {
  configurations: Array<TimeParts & { id: string; round: number }>;
  deployments?: Array<{ configurations: string[]; seconds: number }>;
  up_seconds: number;
  busy_share?: number;
}

export interface RawResult {
  run_id: string;
  name: string;
  started_at: string;
  duration_seconds?: number | null;
  time_use?: TimeUse;
  settings?: { repetitions?: number; warmup?: number; rounds?: number; storage?: SimulatedStorage | null } | null;
  benchmark: { name: string; title: string; scale_factor: string | number; layout: string };
  machine: { display: string; fingerprint: string; profile?: string | null };
  dataset?: DatasetInfo | null;
  datasets?: Record<string, DatasetInfo> | null;
  configurations: Array<{
    id: string;
    engine?: string;
    version?: string | null;
    target_spec?: string | null;
    layout?: string | null;
    variant?: string | null;
    start_error?: string | null;
    session?: Record<string, unknown>;
    effective_config?: Record<string, unknown>;
  }>;
  config_diff?: ConfigDiffRow[];
  /** Runs with several engines: query id -> where their results differ, or why they were not compared. */
  engine_results?: { difference?: Record<string, string[]>; not_compared?: Record<string, string[]> };
  has_profile?: boolean;
  visibility?: string;
  queries: RawQueryEntry[];
  workload_id?: string | null;
  annotations?: { name?: string; notes?: string; labels?: string[]; caching?: string } | null;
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

/* ------------------------------------------------------------------ load tests and replays (load.json) */

export interface Latency {
  n: number;
  mean?: number;
  max?: number;
  p50?: number;
  p90?: number;
  p95?: number;
  p99?: number;
  p50_ci?: [number, number];
  p95_ci?: [number, number];
}

export interface PartialTotal {
  covered: number;
  total: number;
}

export interface LoadLevelStats {
  level: string;
  executions: number;
  ok: number;
  status: Record<string, number>;
  success_rate?: number;
  refused?: number;
  refused_share?: number;
  failed?: number;
  failed_share?: number;
  stopped_early?: string;
  skipped_users?: number[];
  partial_totals?: Record<string, PartialTotal>;
  qps: number;
  wall_ms?: Latency;
  queued_ms?: Latency;
  lag_ms?: Latency;
  /** what a virtual user waits between two queries besides the think time (median), and its share of the time */
  between_ms?: number;
  between_share?: number;
  /** why the numbers of the level say nothing about the engine, e.g. it restarted */
  disturbed?: string;
  /** absent when the engine does not report CPU time */
  cpu_ms_total?: number;
  started_qps?: number;
  span_s?: number;
  input_bytes_total?: number | null;
  input_rows_total?: number | null;
  cache_bytes_total?: number | null;
  storage_bytes_total?: number | null;
  spilled_bytes_total?: number | null;
  /** share of the bytes read from the file system cache (null: the cluster reported no cache metrics) */
  cache_hit_ratio?: number | null;
  users?: number;
  speed?: number;
  multiplier?: number;
  cluster?: Record<string, number | Record<string, { peak_running: number; peak_queued: number }>>;
  read_ms_total?: number | null;
  net_bytes_total?: number | null;
  out_bytes_total?: number | null;
  /** where the wall time went: p50 / p95 / mean per phase (reading is summed over parallel scans) */
  phases?: Partial<Record<PhaseName, { p50?: number; p95?: number; mean?: number }>> | null;
  /** what the queries read per table, largest first */
  tables?: TableRead[] | null;
  /** replays: the same window as it originally ran, from the audit table (no cluster metrics) */
  original?: OriginalStats | null;
}

export type PhaseName = 'queued' | 'resource_wait' | 'analysis' | 'planning' | 'execution' | 'reading';

export interface TableRead {
  table: string;
  catalog?: string;
  schema?: string;
  queries: number;
  bytes?: number;
  rows?: number;
  read_ms?: number;
  cache_bytes?: number;
  storage_bytes?: number;
  /** share of all bytes read at the level */
  share?: number;
  cache_hit_ratio?: number;
  wall_p95_ms?: number;
}

export interface OriginalStats {
  executions: number;
  ok: number;
  success_rate?: number;
  qps?: number;
  wall_ms?: Latency;
  queued_ms?: Latency;
  cpu_ms_total?: number;
  input_bytes_total?: number;
  input_rows_total?: number;
  cache_bytes_total?: number;
  storage_bytes_total?: number;
  net_bytes_total?: number;
  out_bytes_total?: number;
  read_ms_total?: number;
  cache_hit_ratio?: number | null;
  phases?: LoadLevelStats['phases'];
  tables?: TableRead[] | null;
}

export interface ResourceGroupRow {
  group: string;
  limits?: Record<string, string | number>;
  samples?: number;
  peak_running?: number;
  mean_running?: number;
  peak_queued?: number;
  mean_queued?: number;
  time_with_queue?: number;
  time_at_limit?: number;
  queries: number;
  ok: number;
  rejected?: number;
  queued_ms?: Latency;
  wall_ms?: Latency;
  cpu_ms?: number;
  partial_totals?: Record<string, PartialTotal>;
  from_other_group?: number;
}

export interface ReplayCompare {
  events: number;
  matched: number;
  slower_2x: number;
  newly_failed: number;
  still_failing: number;
  rows_differ: number;
  resource_group_differs?: number;
  wall_ratio?: { p50?: number; p95?: number; geomean?: number };
  note?: string;
}

export interface TimelinePoint {
  t: number;
  running?: number | null;
  queued?: number | null;
  blocked?: number | null;
  cpu?: number | null;
  cpu_max?: number | null;
  heap?: number | null;
  pool?: number | null;
  memory?: number | null;
  splits?: number | null;
  cache_hit?: number | null;
  cache_read_bps?: number | null;
  external_read_bps?: number | null;
}

export interface LatencyPoint {
  t: number;
  done: number;
  p95?: number | null;
  qps?: number | null;
  started_qps?: number | null;
  failed?: number | null;
  queued_p95?: number | null;
  input_bps?: number | null;
  cache_bps?: number | null;
  storage_bps?: number | null;
  cpu_cores?: number | null;
  cache_hit?: number | null;
}

/** One query of a level's drill-down (loadreport.drilldown). */
export interface DrillQuery {
  /** seconds from the level start */
  t: number;
  key?: string;
  group?: string;
  user?: string;
  source?: string;
  resource_group?: string;
  status?: string;
  error_name?: string;
  wall_ms?: number;
  queued_ms?: number;
  cpu_ms?: number;
  input_bytes?: number;
  cache_bytes?: number;
  storage_bytes?: number;
  peak_mem?: number;
  rows?: number;
  orig_wall_ms?: number;
  orig_queued_ms?: number;
  orig_resource_group?: string;
  query_ids?: string[] | string;
  wall_ratio?: number;
}

export interface DrillGroup {
  name: string;
  queries: number;
  failed?: number;
  wall_p50_ms?: number | null;
  wall_p95_ms?: number | null;
  queued_p95_ms?: number | null;
  cpu_ms?: number;
  input_bytes?: number;
  cache_hit_ratio?: number | null;
  [k: string]: unknown;
}

export interface LevelQueries {
  slowest?: DrillQuery[];
  longest_queued?: DrillQuery[];
  most_input?: DrillQuery[];
  most_cpu?: DrillQuery[];
  failed?: DrillQuery[];
  slower_than_original?: DrillQuery[];
  by_user?: DrillGroup[];
  by_source?: DrillGroup[];
  by_resource_group?: DrillGroup[];
  by_status?: DrillGroup[];
  by_sql_group?: DrillGroup[];
}

/** Percentiles of one measure (loadreport.experience); cpu and memory carry p50 and p95 only. */
export interface Pcts {
  p50?: number | null;
  p90?: number | null;
  p95?: number | null;
  p99?: number | null;
  mean?: number | null;
  max?: number | null;
}

/** What one user, source, resource group or SQL group went through at a level. */
export interface ExperienceRow {
  name: string;
  queries: number;
  failed?: number;
  wall_ms?: Pcts;
  queued_ms?: Pcts;
  /** wall minus queued: the time the query ran once it left the queue */
  run_ms?: Pcts;
  cpu_ms?: Pcts;
  peak_mem?: Pcts;
  cpu_ms_total?: number;
  input_bytes_total?: number;
  cpu_share?: number;
  queued_share?: number;
  /** replays: each query's wall time over its own original wall time */
  slowdown_vs_original?: Pcts;
}

export type ExperienceDim = 'user' | 'source' | 'resource_group' | 'sql_group';
export type ExperiencePoint = { t: number; n: number; p50?: number; p95?: number; queued_p95?: number };

export interface LevelExperience {
  by: Partial<Record<ExperienceDim, ExperienceRow[]>>;
  /** per name, by arrival time (a replay's scheduled time, so runs of one window line up) */
  over_time: Partial<Record<ExperienceDim, Record<string, ExperiencePoint[]>>>;
  bucket_s: number;
  /** [percentile, value] from p1 to p99 */
  distribution: Partial<Record<'wall_ms' | 'queued_ms' | 'run_ms', Array<[number, number | null]>>>;
}

/** Every run against the first, level by level (loadreport.compare_entries). */
export interface MetricChange {
  baseline?: number | null;
  value?: number | null;
  unit?: string;
  delta?: number;
  change?: number;
  better?: boolean;
}

export interface LoadCompare {
  baseline: string;
  others: Array<{
    label: string;
    run_id: string;
    config_id?: string;
    attributes?: Record<string, string>;
    levels: Array<{ level: string; not_comparable?: string; note?: string; metrics: Record<string, MetricChange>; resource_groups: Array<Record<string, MetricChange | string>> }>;
    highlights: Array<{ level: string; metric: string; baseline: number | null; value: number | null; unit?: string; change: number; better?: boolean }>;
  }>;
}

export interface LoadLevel {
  name: string;
  start: number;
  end: number;
  users?: number;
  speed?: number;
  multiplier?: number;
  stopped_early?: string;
  skipped_users?: number[];
  summary?: LoadLevelStats | null;
  verdict?: string[];
  resource_groups?: ResourceGroupRow[];
  window_s?: number;
  window_from?: string;
  window_to?: string;
  compare?: ReplayCompare | null;
  timeline?: {
    bucket_s?: number;
    telemetry: TimelinePoint[];
    latency: LatencyPoint[];
    groups: Record<string, Array<{ t: number; running: number; queued: number }>>;
    group_waits?: Record<string, Array<{ t: number; queued_p95?: number | null; n: number }>>;
    /** a replay's window as it originally ran, on the replay's time axis (same arrivals, original times) */
    original?: LatencyPoint[];
  };
  queries?: LevelQueries;
  experience?: LevelExperience | null;
  /** a replay's window as it originally ran, from the audit table */
  experience_original?: LevelExperience | null;
}

export interface SqlGroupRow {
  group: string;
  count: number;
  errors: number;
  rejected?: number;
  partial_totals?: Record<string, PartialTotal>;
  cpu_ms?: number;
  cpu_share?: number;
  wall_ms_total?: number;
  wall_ms_p50?: number | null;
  wall_ms_p95?: number | null;
  peak_mem?: number;
  input_bytes?: number;
  spilled?: number;
  queued_ms?: number;
  orig_cpu_ms?: number;
  orig_cpu_share?: number;
  orig_count?: number;
}

export interface LoadEntry {
  label: string;
  run_id: string;
  config_id: string;
  /** absent in runs from before other engines existed: Trino */
  engine?: string;
  /** "in-process": the engine runs in the harness's process or in a child of it, without a network in between.
   *  "network": a library engine on a server of its own; its times include sending the rows */
  client?: string;
  version?: string | null;
  labels: string[];
  /** key=value attributes of the run (e.g. cache=on), lined up by key when runs are compared */
  attributes?: Record<string, string>;
  notes?: string | null;
  replay_window?: { from?: string | null; to?: string | null } | null;
  started_at: string;
  levels: LoadLevel[];
  resource_group_limits?: Record<string, Record<string, string | number>>;
  sql_groups: SqlGroupRow[];
  skipped?: Record<string, number> | null;
  warmup_errors?: Record<string, string> | null;
  cluster_profile?: { discovered?: Record<string, unknown>; provided?: Record<string, unknown> } | null;
  cluster_profile_flat?: Record<string, string>;
  effective_config?: Record<string, unknown> | null;
  /** the window of a replay as it originally ran (made on the site from summary.original, not a run) */
  original?: boolean;
}

/** A query that no user of a load test runs, because a configuration cannot. */
export interface LeftOut {
  query: string;
  configuration: string;
  reason: string;
}

export interface LoadAnalysis {
  schema: string;
  kind: 'load' | 'replay';
  workload_id?: string | null;
  runs: string[];
  names: string[];
  benchmark?: { name?: string; title?: string; scale_factor?: string; layout?: string } | null;
  dataset?: DatasetInfo | null;
  datasets?: Record<string, DatasetInfo> | null;
  dataset_diff?: string | null;
  load?: {
    users?: number[];
    duration?: number;
    ramp?: number;
    think_time?: number;
    seed?: number;
    mix?: Record<string, number>;
    distinct_users?: string | number;
    max_failure_share?: number;
    stop_early?: boolean;
    stop_early_share?: number;
    left_out?: LeftOut[];
  } | null;
  replay?: { table?: string; from?: string; to?: string; selected?: number; window_queries?: number; identity?: string; source_from?: string; client_tags_from?: string; speeds?: number[]; multipliers?: number[]; removed_by_filters?: Record<string, number> } | null;
  machine?: { display?: string } | null;
  entries: LoadEntry[];
  profile_diff: ConfigDiffRow[];
  attributes_diff?: Array<{ key: string; values: Record<string, string | null>; differs: boolean }>;
  compare?: LoadCompare;
  sql_templates: Record<string, string>;
  files: Record<string, string>;
}
