import { useJson } from './utils';

/**
 * The common query profile, `ldbench.query_profile/v1` (docs/query-profile.md has the meaning of every field).
 * Null: the engine does not report it. 0: measured, and it was zero. Fields can be added later, so a missing one is
 * read like null.
 */
export const PROFILE_FORMAT = 'ldbench.query_profile/v1';

type Num = number | null;

export interface ProfileTime {
  units: Num;
  total_ms: Num;
  queued_ms: Num;
  scheduled_ms: Num;
  cpu_ms: Num;
  blocked_ms: Num;
  unaccounted_ms: Num;
}

export interface ProfileIo {
  input_bytes: Num;
  input_rows: Num;
  read_ms: Num;
  cache_read_bytes: Num;
  cache_loaded_bytes: Num;
  storage_bytes: Num;
  written_bytes: Num;
  written_rows: Num;
}

export interface ProfileTask {
  worker: string;
  start_ms: Num;
  end_ms: Num;
  time: ProfileTime;
  rows_in: Num;
  rows_out: Num;
  input_bytes: Num;
  exchange_bytes_in: Num;
  peak_memory_bytes: Num;
  spilled_bytes: Num;
}

export interface ProfileStage {
  id: string;
  inputs: string[];
  tasks: Num;
  failed_tasks: Num;
  start_ms: Num;
  end_ms: Num;
  time: ProfileTime;
  rows_in: Num;
  rows_out: Num;
  bytes_out: Num;
  input_bytes: Num;
  peak_memory_bytes: Num;
  spilled_bytes: Num;
  task_list: ProfileTask[] | null;
}

export interface Pruning {
  total: Num;
  read: Num;
}

export interface ProfileScan {
  table: string | null;
  io: ProfileIo;
  planning_ms: Num;
  manifests: Pruning;
  files: Pruning;
  row_groups: Pruning;
  delete_files: { position: Num; equality: Num; deletion_vector: Num };
}

export interface ProfileOperator {
  id: string;
  stage: string;
  parent: string | null;
  from_stages: string[] | null;
  name: string;
  kind: string;
  plan_node: string | null;
  units: Num;
  time: {
    scheduled_ms: Num;
    cpu_ms: Num;
    blocked_ms: Num;
    blocked_on: string | null;
    tasks: { count: number; min_ms: number; median_ms: number; max_ms: number; max_worker: string } | null;
  };
  rows_in: Num;
  rows_out: Num;
  estimated_rows_out: Num;
  bytes_in: Num;
  bytes_out: Num;
  peak_memory_bytes: Num;
  spilled_bytes: Num;
  join: { type: string | null; distribution: string | null } | null;
  keys: string[] | null;
  scan: ProfileScan | null;
}

export interface ProfileExchange {
  from_stages: string[];
  to_stage: string;
  from_worker: string | null;
  to_worker: string | null;
  rows: Num;
  wire_bytes: Num;
  raw_bytes: Num;
}

export interface ProfileWorker {
  id: string;
  tasks: Num;
  time: ProfileTime;
  input_bytes: Num;
  exchange_bytes_in: Num;
}

export interface StorageRequests {
  op: string;
  purpose: string;
  count: Num;
  bytes: Num;
  ms: { p50: Num; p95: Num };
  retries: Num;
  throttled: Num;
}

export interface ProfileTimeline {
  start_ms: number;
  bucket_ms: number;
  buckets: number;
  series: Array<{ stage: string; cpu_ms: number[] | null; scheduled_ms: number[] | null }>;
}

export const PHASES = ['queued', 'analysis', 'planning', 'starting', 'running', 'finishing', 'result', 'client', 'unaccounted'] as const;
export type Phase = (typeof PHASES)[number];

export interface QueryProfile {
  format: string;
  engine: { name: string | null; version: string | null };
  query_id: string | null;
  statement: { index: number; count: number };
  wall_ms: number;
  engine_ms: Num;
  phases_ms: Partial<Record<Phase, Num>>;
  planning: { cpu_ms: Num; steps: Array<{ name: string; ms: Num; calls: Num }> | null };
  time: ProfileTime;
  rows_out: Num;
  memory: { peak_user_bytes: Num; peak_total_bytes: Num };
  spilled_bytes: Num;
  io: ProfileIo;
  storage: { source: string; requests: StorageRequests[] } | null;
  workers: ProfileWorker[] | null;
  stages: ProfileStage[];
  operators: ProfileOperator[] | null;
  exchanges: ProfileExchange[] | null;
  timeline: ProfileTimeline | null;
  cut: Array<{ what: string; kept: number; total: number }>;
  not_reported: string[];
}

/** One thing that stands out (src/ldbench/findings.py), computed when the site is built. */
export interface Finding {
  rule: string;
  text: string;
  time: { ms: number; kind: 'wall' | 'scheduled' | 'blocked'; share: number; of: string; what?: string | null } | null;
  stage: string | null;
  operator: string | null;
  numbers: Record<string, number>;
}

/** Entry of a query in `profile.json`: a file, or the reason why there is none. */
export interface ProfileEntry {
  file?: string;
  bytes?: number;
  findings?: Finding[] | null;
  error?: string;
}

export type ProfileIndex = Record<string, { dir?: string; query_profiles?: { queries?: Record<string, ProfileEntry> } }>;

/** The query profiles a run has: `profile.json`, loaded only when `basePath` is given. */
export function useProfileIndex(basePath: string | null) {
  return useJson<ProfileIndex | null>(basePath ? `${basePath}/profile.json` : null, null);
}

export function profileEntry(index: ProfileIndex | null, configId: string, query: string): ProfileEntry | undefined {
  const queries = index?.[configId]?.query_profiles?.queries;
  return queries && Object.hasOwn(queries, query) ? queries[query] : undefined;
}

/** Where the document of a query is. The names come from the run, so nothing may lead out of its folder. */
export function profileUrl(basePath: string, index: ProfileIndex | null, configId: string, query: string): string | null {
  const file = profileEntry(index, configId, query)?.file;
  const dir = index?.[configId]?.dir;
  if (!file || !dir) return null;
  const parts = `${dir}/${file}`.split('/').filter(Boolean);
  if (parts.some((p) => p === '.' || p === '..') || !file.endsWith('.json')) return null;
  return `${basePath}/${parts.map(encodeURIComponent).join('/')}`;
}

/** The page of one query, for one configuration or two side by side. */
export function profilePage(basePath: string, query: string, configId: string, versus?: string): string {
  const params = new URLSearchParams({ c: configId, ...(versus ? { vs: versus } : {}) });
  return `${basePath}/queries/${encodeURIComponent(query)}?${params}`;
}

/** Sum of the numbers; null as soon as one is not known. */
export function sum(values: Num[]): Num {
  let total = 0;
  for (const v of values) {
    if (v == null) return null;
    total += v;
  }
  return values.length ? total : null;
}

/** Whether some entries of one of these lists are missing because of the size. */
export const isCut = (p: QueryProfile, ...lists: string[]) => p.cut.some((c) => lists.includes(c.what));

/** Received from other tasks, over all workers; not known when some of them were cut. */
export const networkBytes = (p: QueryProfile): Num =>
  isCut(p, 'workers') ? null : sum((p.workers || []).map((w) => w.exchange_bytes_in));
