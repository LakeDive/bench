import type { CSSProperties } from 'react';
import { RawQueryEntry, RawQueryMetric, RawResult } from './types';
import { fmtBytes, fmtTime } from './utils';

export type CoreMetricKey = 'wall' | 'cpu' | 'input' | 'mem';
export type MetricKey = CoreMetricKey | string;
export type MetricKind = 'time' | 'bytes' | 'count';
export type MetricGroup = 'Core' | 'Timing' | 'Iceberg & Scan' | 'Memory & I/O' | 'Access Control';

export interface MetricDef {
  key: string;
  summaryKeys: string[];
  label: string;
  short: string;
  kind: MetricKind;
  group: MetricGroup;
  bootstrap?: boolean;
}

export function fmtCount(v?: number | null): string {
  if (v === null || v === undefined || Number.isNaN(v)) return '–';
  for (const [unit, scale] of [
    ['B', 1e9],
    ['M', 1e6],
    ['k', 1e3],
  ] as const) {
    if (v >= scale) return `${(v / scale).toFixed(1)}${unit}`;
  }
  return Math.round(v).toLocaleString();
}

export function fmtMetric(v: number | null | undefined, kind: MetricKind): string {
  if (kind === 'time') return fmtTime(v);
  if (kind === 'bytes') return fmtBytes(v);
  return fmtCount(v);
}

export const METRIC_CATALOG: MetricDef[] = [
  // Core
  { key: 'wall', summaryKeys: ['wall_ms'], label: 'Wall time', short: 'Wall', kind: 'time', group: 'Core', bootstrap: true },
  { key: 'cpu', summaryKeys: ['total_cpu_ms'], label: 'CPU time', short: 'CPU', kind: 'time', group: 'Core', bootstrap: true },
  { key: 'engine_cpu', summaryKeys: ['engine_cpu_ms'], label: 'Engine CPU (cgroup)', short: 'Engine CPU', kind: 'time', group: 'Core', bootstrap: true },
  { key: 'input', summaryKeys: ['physical_input_bytes'], label: 'Input bytes', short: 'Input', kind: 'bytes', group: 'Core' },
  {
    key: 'mem',
    summaryKeys: ['peak_total_memory_reservation_bytes', 'peak_user_memory_reservation_bytes', 'peak_memory_bytes'],
    label: 'Peak memory',
    short: 'Memory',
    kind: 'bytes',
    group: 'Core',
  },
  // Timing breakdown
  { key: 'total_scheduled_ms', summaryKeys: ['total_scheduled_ms'], label: 'Scheduled time', short: 'Sched', kind: 'time', group: 'Timing', bootstrap: true },
  { key: 'elapsed_ms', summaryKeys: ['elapsed_ms'], label: 'Elapsed (engine)', short: 'Elapsed', kind: 'time', group: 'Timing', bootstrap: true },
  { key: 'planning_ms', summaryKeys: ['planning_ms'], label: 'Planning time', short: 'Plan', kind: 'time', group: 'Timing' },
  { key: 'analysis_ms', summaryKeys: ['analysis_ms'], label: 'Analysis time', short: 'Analysis', kind: 'time', group: 'Timing' },
  { key: 'execution_ms', summaryKeys: ['execution_ms'], label: 'Execution time', short: 'Exec', kind: 'time', group: 'Timing' },
  { key: 'queued_ms', summaryKeys: ['queued_ms'], label: 'Queued time', short: 'Queued', kind: 'time', group: 'Timing' },
  { key: 'total_blocked_ms', summaryKeys: ['total_blocked_ms'], label: 'Blocked time', short: 'Blocked', kind: 'time', group: 'Timing' },
  { key: 'physical_input_read_ms', summaryKeys: ['physical_input_read_ms'], label: 'Input read time', short: 'Read', kind: 'time', group: 'Timing' },
  // Iceberg & Scan
  { key: 'physical_input_positions', summaryKeys: ['physical_input_positions'], label: 'Input rows', short: 'In rows', kind: 'count', group: 'Iceberg & Scan' },
  { key: 'processed_input_bytes', summaryKeys: ['processed_input_bytes'], label: 'Processed input', short: 'Proc B', kind: 'bytes', group: 'Iceberg & Scan' },
  { key: 'processed_input_positions', summaryKeys: ['processed_input_positions'], label: 'Processed rows', short: 'Proc rows', kind: 'count', group: 'Iceberg & Scan' },
  { key: 'scan_data_files', summaryKeys: ['scan_data_files'], label: 'Data files scanned', short: 'Files', kind: 'count', group: 'Iceberg & Scan' },
  { key: 'scan_data_file_bytes', summaryKeys: ['scan_data_file_bytes'], label: 'Data file bytes', short: 'File B', kind: 'bytes', group: 'Iceberg & Scan' },
  { key: 'scan_data_manifests', summaryKeys: ['scan_data_manifests'], label: 'Manifests scanned', short: 'Manifests', kind: 'count', group: 'Iceberg & Scan' },
  { key: 'scan_skipped_data_manifests', summaryKeys: ['scan_skipped_data_manifests'], label: 'Manifests skipped', short: 'Skipped', kind: 'count', group: 'Iceberg & Scan' },
  { key: 'scan_bytes_read_storage', summaryKeys: ['scan_bytes_read_storage'], label: 'Storage bytes read', short: 'Storage', kind: 'bytes', group: 'Iceberg & Scan' },
  { key: 'scan_bytes_read_cache', summaryKeys: ['scan_bytes_read_cache'], label: 'Cache bytes read', short: 'Cache', kind: 'bytes', group: 'Iceberg & Scan' },
  { key: 'scan_parquet_selected_positions_pushdowns', summaryKeys: ['scan_parquet_selected_positions_pushdowns'], label: 'Parquet row pushdowns', short: 'Pushdowns', kind: 'count', group: 'Iceberg & Scan' },
  { key: 'scan_positional_delete_files', summaryKeys: ['scan_positional_delete_files'], label: 'Positional delete files', short: 'Pos del', kind: 'count', group: 'Iceberg & Scan' },
  { key: 'scan_equality_delete_files', summaryKeys: ['scan_equality_delete_files'], label: 'Equality delete files', short: 'Eq del', kind: 'count', group: 'Iceberg & Scan' },
  { key: 'dynamic_filters', summaryKeys: ['dynamic_filters'], label: 'Dynamic filters', short: 'Dyn filt', kind: 'count', group: 'Iceberg & Scan' },
  // Memory & Exchange
  { key: 'peak_user_memory_reservation_bytes', summaryKeys: ['peak_user_memory_reservation_bytes'], label: 'Peak user memory', short: 'User mem', kind: 'bytes', group: 'Memory & I/O' },
  { key: 'internal_network_input_bytes', summaryKeys: ['internal_network_input_bytes'], label: 'Exchange data', short: 'Exchange', kind: 'bytes', group: 'Memory & I/O' },
  { key: 'spilled_bytes', summaryKeys: ['spilled_bytes'], label: 'Spilled bytes', short: 'Spilled', kind: 'bytes', group: 'Memory & I/O' },
  { key: 'output_positions', summaryKeys: ['output_positions'], label: 'Output rows', short: 'Out rows', kind: 'count', group: 'Memory & I/O' },
  { key: 'total_drivers', summaryKeys: ['total_drivers'], label: 'Drivers', short: 'Drivers', kind: 'count', group: 'Memory & I/O' },
  // Access Control
  { key: 'opa_requests', summaryKeys: ['opa_requests'], label: 'OPA requests', short: 'OPA reqs', kind: 'count', group: 'Access Control' },
  { key: 'opa_memory_bytes', summaryKeys: ['opa_memory_bytes'], label: 'OPA memory', short: 'OPA mem', kind: 'bytes', group: 'Access Control' },
];

const CATALOG_BY_KEY = new Map<string, MetricDef>(METRIC_CATALOG.map((m) => [m.key, m]));

export const CORE_METRIC_KEYS: CoreMetricKey[] = ['wall', 'cpu', 'input', 'mem'];

export function getMetricDef(key: MetricKey): MetricDef {
  return CATALOG_BY_KEY.get(key) || METRIC_CATALOG[0];
}

export function fmtMetricValue(key: MetricKey, v?: number | null): string {
  return fmtMetric(v, getMetricDef(key).kind);
}

/** Backwards-compatible map for core metrics + dynamic lookup helper. */
export const METRICS: Record<CoreMetricKey, { label: string; short: string; fmt: (v?: number | null) => string }> = {
  wall: { label: 'Wall time', short: 'Wall', fmt: fmtTime },
  cpu: { label: 'CPU time', short: 'CPU', fmt: fmtTime },
  input: { label: 'Input bytes', short: 'Input', fmt: fmtBytes },
  mem: { label: 'Peak memory', short: 'Memory', fmt: fmtBytes },
};

/** Return all catalog metrics that have at least one value across the given results. */
export function availableMetrics(...results: Array<RawResult | null | undefined>): MetricDef[] {
  const present = new Set<string>();
  for (const r of results) {
    for (const q of r?.queries || []) {
      if (!q?.summary) continue;
      for (const k of Object.keys(q.summary)) {
        if (typeof q.summary[k]?.median === 'number') present.add(k);
      }
    }
  }
  return METRIC_CATALOG.filter((m) => m.group === 'Core' || m.summaryKeys.some((k) => present.has(k)));
}

export function metricSummary(q: RawQueryEntry | undefined, m: MetricKey): RawQueryMetric | null {
  if (!q?.summary) return null;
  const def = CATALOG_BY_KEY.get(m);
  const keys = def ? def.summaryKeys : [m];
  for (const k of keys) {
    const s = q.summary[k];
    if (s && typeof s.median === 'number' && Number.isFinite(s.median)) return s;
  }
  return null;
}

export function metricValue(q: RawQueryEntry | undefined, m: MetricKey): number | null {
  const s = metricSummary(q, m);
  return s && typeof s.median === 'number' ? s.median : null;
}

export function metricCv(q: RawQueryEntry | undefined, m: MetricKey): number | null {
  const s = metricSummary(q, m);
  return s && typeof s.cv === 'number' && Number.isFinite(s.cv) ? s.cv : null;
}

export interface RatioCi {
  ratio: number;
  low: number | null;
  high: number | null;
  significant: boolean | null; // null when bootstrap CI cannot be computed (< 3 runs or non-timing metric)
}

function medianOf(xs: number[]): number {
  const s = [...xs].sort((a, b) => a - b);
  const n = s.length;
  return n % 2 ? s[(n - 1) / 2] : (s[n / 2 - 1] + s[n / 2]) / 2;
}

const ciCache = new Map<string, RatioCi | null>();

/**
 * Ratio target/base with deterministic 1000-sample percentile bootstrap 95% CI
 * whenever both entries carry ≥3 measured runs for a bootstrap timing metric.
 */
export function ratioCi(a: RawQueryEntry | undefined, b: RawQueryEntry | undefined, m: MetricKey): RatioCi | null {
  const va = metricValue(a, m);
  const vb = metricValue(b, m);
  const r = changeRatio(va, vb);
  if (r == null) return null;

  const def = CATALOG_BY_KEY.get(m);
  const sa = metricSummary(a, m);
  const sb = metricSummary(b, m);
  const ra = sa?.runs;
  const rb = sb?.runs;
  if (!def?.bootstrap || !ra || !rb || ra.length < 3 || rb.length < 3) {
    return { ratio: r, low: null, high: null, significant: null };
  }

  const cacheKey = `${m}|${ra.join(',')}|${rb.join(',')}`;
  const hit = ciCache.get(cacheKey);
  if (hit !== undefined) return hit;

  let seed = 1234;
  const rnd = () => {
    seed = (seed * 1664525 + 1013904223) % 4294967296;
    return seed / 4294967296;
  };
  const samples: number[] = [];
  const na = ra.length;
  const nb = rb.length;
  const drawA = new Array<number>(na);
  const drawB = new Array<number>(nb);
  for (let i = 0; i < 1000; i++) {
    for (let j = 0; j < na; j++) drawA[j] = ra[Math.floor(rnd() * na)];
    for (let j = 0; j < nb; j++) drawB[j] = rb[Math.floor(rnd() * nb)];
    const ma = medianOf(drawA);
    if (ma > 0) samples.push(medianOf(drawB) / ma);
  }
  if (!samples.length) {
    const out: RatioCi = { ratio: r, low: null, high: null, significant: null };
    ciCache.set(cacheKey, out);
    return out;
  }
  samples.sort((x, y) => x - y);
  const low = samples[Math.floor(0.025 * samples.length)];
  const high = samples[Math.min(samples.length - 1, Math.floor(0.975 * samples.length))];
  const out: RatioCi = {
    ratio: r,
    low,
    high,
    significant: high < 1 || low > 1,
  };
  if (ciCache.size > 20_000) ciCache.clear();
  ciCache.set(cacheKey, out);
  return out;
}

export function fmtCiRange(ci: RatioCi | null | undefined): string | null {
  if (!ci || ci.low == null || ci.high == null) return null;
  const lo = (ci.low - 1) * 100;
  const hi = (ci.high - 1) * 100;
  return `[${lo > 0 ? '+' : ''}${lo.toFixed(0)}%, ${hi > 0 ? '+' : ''}${hi.toFixed(0)}%]`;
}

export function validationStatus(q: RawQueryEntry | undefined): string | null {
  const v = q?.validation;
  if (!v) return null;
  if (typeof v === 'string') return v;
  return typeof v.status === 'string' ? v.status : null;
}

export function validationDetail(q: RawQueryEntry | undefined): string | null {
  const v = q?.validation;
  if (!v || typeof v === 'string') return null;
  return typeof v.detail === 'string' ? v.detail : null;
}

/** True when the query did not run cleanly or its answer did not match. */
export function isProblem(q: RawQueryEntry | undefined): boolean {
  if (!q) return false;
  return q.status !== 'ok' || validationStatus(q) === 'mismatch';
}

export const queryOrder = (a: string, b: string) => a.localeCompare(b, undefined, { numeric: true });

/** config id -> query id -> entry */
export function indexQueries(res: RawResult | null | undefined): Map<string, Map<string, RawQueryEntry>> {
  const out = new Map<string, Map<string, RawQueryEntry>>();
  for (const q of res?.queries || []) {
    if (!q || !q.config_id || !q.query) continue;
    if (!out.has(q.config_id)) out.set(q.config_id, new Map());
    out.get(q.config_id)!.set(q.query, q);
  }
  return out;
}

/** The SQL an entry ran. The compact result stores it with the first configuration and with those that ran another text. */
export function sqlFor(res: RawResult | null | undefined, query: string, entry?: RawQueryEntry): string | null {
  if (entry?.sql != null) return entry.sql;
  for (const q of res?.queries || []) if (q.query === query && q.sql) return q.sql;
  return null;
}

/** Ratio target/base, null when either side is missing. */
export function changeRatio(base: number | null, target: number | null): number | null {
  if (base == null || target == null || base <= 0 || target < 0) return null;
  if (target === 0) return null;
  return target / base;
}

export function geomean(ratios: Array<number | null>): number | null {
  const xs = ratios.filter((r): r is number => r != null && r > 0);
  if (!xs.length) return null;
  return Math.exp(xs.reduce((a, r) => a + Math.log(r), 0) / xs.length);
}

/** Tailwind classes for a ratio: green faster/smaller, red slower/larger, muted under 5%. */
export function toneClass(r: number | null, significant?: boolean | null): string {
  if (r == null) return 'text-faint';
  if (Math.abs(r - 1) < 0.05) return 'text-muted';
  const dim = significant === false ? ' opacity-55' : '';
  return (r < 1 ? 'text-good' : 'text-bad') + dim;
}

export function isPeakMetric(key: MetricKey): boolean {
  return key === 'mem' || key === 'peak_user_memory_reservation_bytes' || key === 'peak_total_memory_reservation_bytes';
}

export function aggregateMetric(values: Array<number | null | undefined>, key: MetricKey): number {
  const valid = values.filter((v): v is number => typeof v === 'number' && Number.isFinite(v));
  if (!valid.length) return 0;
  return isPeakMetric(key) ? Math.max(...valid) : valid.reduce((a, b) => a + b, 0);
}

/** Background tint for heat-map cells, strength grows with |log2 ratio| up to 2x. */
export function tintStyle(r: number | null, significant?: boolean | null): CSSProperties | undefined {
  if (r == null || !Number.isFinite(r) || r <= 0 || Math.abs(r - 1) < 0.05) return undefined;
  const s = Math.min(1, Math.abs(Math.log2(r)));
  const alpha = (0.08 + 0.32 * s) * (significant === false ? 0.45 : 1);
  const pct = Math.round(alpha * 100);
  return { backgroundColor: `color-mix(in oklab, var(${r < 1 ? '--ld-good' : '--ld-bad'}) ${pct}%, transparent)` };
}

export function fmtChange(r: number | null): string {
  if (r == null) return '–';
  if (r >= 10) return `${r.toFixed(0)}x`;
  const pct = (r - 1) * 100;
  if (Math.abs(pct) < 0.05) return '0%';
  return `${pct > 0 ? '+' : ''}${pct.toFixed(Math.abs(pct) >= 100 ? 0 : 1)}%`;
}

/** Human wording of a ratio: "1.8x faster" / "2.1x slower" for time metrics. */
export function fmtTimes(r: number | null, m: MetricKey): string {
  if (r == null) return '';
  if (Math.abs(r - 1) < 0.05) return 'about the same';
  const time = getMetricDef(m).kind === 'time';
  if (r < 1) return `${(1 / r).toFixed(2)}x ${time ? 'faster' : 'smaller'}`;
  return `${r.toFixed(2)}x ${time ? 'slower' : 'larger'}`;
}
