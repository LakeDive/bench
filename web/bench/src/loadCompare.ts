import type { DatasetInfo, LoadEntry, LoadLevel, LoadLevelStats, MetricChange, PartialTotal, SqlGroupRow } from './types';

export const DEFAULT_MAX_FAILURE_SHARE = 0.05;

/** How an engine is written; others by their name. The same as ENGINE_LABELS in src/ldbench/report/loadreport.py. */
const ENGINE_LABELS: Record<string, string> = { trino: 'Trino', duckdb: 'DuckDB', datafusion: 'DataFusion' };
export const engineOf = (e: { engine?: string }) => e.engine || 'trino'; // runs from before other engines existed do not say it
export const hasLabel = (engine: string) => Object.hasOwn(ENGINE_LABELS, engine);
export const engineLabel = (engine?: string) => ENGINE_LABELS[engine || 'trino'] ?? engine!;
export const isTrino = (e: { engine?: string }) => engineOf(e) === 'trino';

/** What a comparison of load tests and replays looks at per level: [name, label, path in the level, unit, which way
 * is better]. The same list as COMPARE_METRICS in src/ldbench/report/loadreport.py and the MCP server. */
export type Unit = 'ms' | 'bytes' | 'ratio' | 'qps' | 'count' | 'x';
export const COMPARE_METRICS: Array<[string, string, string, Unit, 'higher' | 'lower' | null]> = [
  ['qps', 'queries per second', 'summary.qps', 'qps', 'higher'],
  ['success_rate', 'succeeded', 'summary.success_rate', 'ratio', 'higher'],
  ['wall_p50_ms', 'wall p50', 'summary.wall_ms.p50', 'ms', 'lower'],
  ['wall_p95_ms', 'wall p95', 'summary.wall_ms.p95', 'ms', 'lower'],
  ['wall_p99_ms', 'wall p99', 'summary.wall_ms.p99', 'ms', 'lower'],
  ['queued_p50_ms', 'queued p50', 'summary.queued_ms.p50', 'ms', 'lower'],
  ['queued_p95_ms', 'queued p95', 'summary.queued_ms.p95', 'ms', 'lower'],
  ['lag_p95_ms', 'harness lag p95', 'summary.lag_ms.p95', 'ms', 'lower'],
  ['between_ms', 'between queries', 'summary.between_ms', 'ms', null],
  ['analysis_p95_ms', 'analysis p95', 'summary.phases.analysis.p95', 'ms', 'lower'],
  ['planning_p95_ms', 'planning p95', 'summary.phases.planning.p95', 'ms', 'lower'],
  ['execution_p95_ms', 'execution p95', 'summary.phases.execution.p95', 'ms', 'lower'],
  ['resource_wait_p95_ms', 'resource wait p95', 'summary.phases.resource_wait.p95', 'ms', 'lower'],
  ['cpu_ms_total', 'CPU time', 'summary.cpu_ms_total', 'ms', 'lower'],
  ['input_bytes_total', 'data read', 'summary.input_bytes_total', 'bytes', null],
  ['input_rows_total', 'rows read', 'summary.input_rows_total', 'count', null],
  ['read_ms_total', 'time reading data', 'summary.read_ms_total', 'ms', 'lower'],
  ['net_bytes_total', 'exchanged between nodes', 'summary.net_bytes_total', 'bytes', null],
  ['out_bytes_total', 'returned to clients', 'summary.out_bytes_total', 'bytes', null],
  ['cache_bytes_total', 'read from cache', 'summary.cache_bytes_total', 'bytes', null],
  ['storage_bytes_total', 'read from storage', 'summary.storage_bytes_total', 'bytes', 'lower'],
  ['cache_hit_ratio', 'cache hit ratio (queries)', 'summary.cache_hit_ratio', 'ratio', 'higher'],
  ['peak_running', 'peak running', 'summary.cluster.peak_running', 'count', null],
  ['peak_queued', 'peak queued', 'summary.cluster.peak_queued', 'count', 'lower'],
  ['mean_queued', 'mean queued', 'summary.cluster.mean_queued', 'count', 'lower'],
  ['mean_cpu_load', 'mean CPU load', 'summary.cluster.mean_cpu_load', 'ratio', null],
  ['peak_cpu_load', 'peak CPU load', 'summary.cluster.peak_cpu_load', 'ratio', null],
  ['peak_heap_frac', 'peak heap', 'summary.cluster.peak_heap_frac', 'ratio', 'lower'],
  ['peak_pool_frac', 'peak memory pool', 'summary.cluster.peak_pool_frac', 'ratio', 'lower'],
  ['peak_cluster_memory_bytes', 'peak query memory', 'summary.cluster.peak_cluster_memory_bytes', 'bytes', 'lower'],
  ['gc_ms', 'GC time', 'summary.cluster.gc_ms', 'ms', 'lower'],
  ['spilled_bytes', 'spilled', 'summary.cluster.spilled_bytes', 'bytes', 'lower'],
  ['cluster_cache_hit_ratio', 'cache hit ratio (cluster)', 'summary.cluster.cache_hit_ratio', 'ratio', 'higher'],
  ['killed_oom', 'killed for memory', 'summary.cluster.killed_oom', 'count', 'lower'],
  ['replay_wall_ratio_p50', 'slowdown vs original p50', 'compare.wall_ratio.p50', 'x', 'lower'],
  ['replay_wall_ratio_p95', 'slowdown vs original p95', 'compare.wall_ratio.p95', 'x', 'lower'],
  ['replay_newly_failed', 'newly failing', 'compare.newly_failed', 'count', 'lower'],
];

export function pathNum(d: unknown, path: string): number | null {
  let cur: unknown = d;
  for (const part of path.split('.')) {
    if (!cur || typeof cur !== 'object') return null;
    cur = (cur as Record<string, unknown>)[part];
  }
  return typeof cur === 'number' && Number.isFinite(cur) ? cur : null;
}

export function change(base: number | null, other: number | null, better: 'higher' | 'lower' | null): MetricChange {
  const out: MetricChange = { baseline: base, value: other };
  if (base === null || other === null) return out;
  out.delta = other - base;
  if (base) out.change = (other - base) / Math.abs(base);
  if (better && other !== base) out.better = other > base === (better === 'higher');
  return out;
}

/** Whether these SQL groups are ranked by CPU, else by wall time: every group with a query that worked has CPU time
 * (sorted_by_cpu in src/ldbench/sqlgroups.py). */
export function sortedByCpu(groups: SqlGroupRow[]): boolean {
  const has = (g: SqlGroupRow) => g.cpu_ms !== undefined && g.cpu_ms !== null;
  return groups.every((g) => has(g) || g.errors >= g.count) && groups.some(has);
}

export interface FailureStats {
  executions: number;
  ok: number;
  refused: number;
  failed: number;
  refusedShare: number;
  failedShare: number;
  notOkShare: number;
}

export function failureStats(s?: LoadLevelStats | null): FailureStats {
  if (!s) return { executions: 0, ok: 0, refused: 0, failed: 0, refusedShare: 0, failedShare: 0, notOkShare: 0 };
  const executions = s.executions ?? 0;
  const ok = s.ok ?? executions;
  const st = s.status || {};
  const refused = s.refused ?? st.rejected ?? 0;
  const notOk = Math.max(0, executions - ok);
  const failed = s.failed ?? Math.max(0, notOk - refused);
  if (executions <= 0) return { executions: 0, ok: 0, refused: 0, failed: 0, refusedShare: 0, failedShare: 0, notOkShare: 0 };
  return {
    executions,
    ok,
    refused,
    failed,
    refusedShare: refused / executions,
    failedShare: failed / executions,
    notOkShare: notOk / executions,
  };
}

/** Why a level's latency is not comparable because too many statements were refused or failed.
 * Passing null disables the check (used for replays where original failures are expected). */
export function failureIncomparable(s?: LoadLevelStats | null, maxFailureShare: number | null = DEFAULT_MAX_FAILURE_SHARE): string | null {
  if (maxFailureShare === null) return null;
  const f = failureStats(s);
  if (f.executions <= 0 || f.notOkShare <= maxFailureShare) return null;
  const limitPct = `${+(maxFailureShare * 100).toFixed(2)}%`;
  if (f.refused && f.failed) {
    return `${f.refused} of ${f.executions} refused (${(f.refusedShare * 100).toFixed(1)}%) and ${f.failed} failed (${(f.failedShare * 100).toFixed(1)}%) — exceeds ${limitPct} limit`;
  }
  if (f.refused) {
    return `${f.refused} of ${f.executions} refused (${(f.refusedShare * 100).toFixed(1)}%) — exceeds ${limitPct} limit`;
  }
  return `${f.failed} of ${f.executions} failed (${(f.failedShare * 100).toFixed(1)}%) — exceeds ${limitPct} limit`;
}

/** Concise refused/failed count and share text, or null when every statement succeeded. */
export function formatRefusals(s?: LoadLevelStats | null): string | null {
  const f = failureStats(s);
  if (f.executions <= 0 || (f.refused === 0 && f.failed === 0)) return null;
  const parts: string[] = [];
  if (f.refused) parts.push(`${f.refused} refused (${(f.refusedShare * 100).toFixed(1)}%)`);
  if (f.failed) parts.push(`${f.failed} failed (${(f.failedShare * 100).toFixed(1)}%)`);
  return parts.join(', ');
}

/** Coverage label ("7/10") when a total only covers part of the executions, else null. */
export function formatPartial(d?: { partial_totals?: Record<string, PartialTotal> } | null, key?: string): string | null {
  const pt = key ? d?.partial_totals?.[key] : undefined;
  return pt ? `${pt.covered}/${pt.total}` : null;
}

/** Whether ldbench actually inspected this engine's cache state (so an absent cache means "no cache", not unknown). */
export function cacheKnown(e: Pick<LoadEntry, 'cluster_profile' | 'cluster_profile_flat'>): boolean {
  const disc = e.cluster_profile?.discovered as Record<string, unknown> | undefined;
  if (disc && typeof disc.caches_detected === 'object' && disc.caches_detected !== null) return true;
  return Object.keys(e.cluster_profile_flat || {}).some((k) => k.startsWith('discovered.caches_detected.'));
}

/** Cache label for a catalog: the detected cache, "no cache" when caches were inspected, else "not reported". */
export function catalogCacheLabel(e: Pick<LoadEntry, 'cluster_profile' | 'cluster_profile_flat'>, detected?: string): string {
  if (detected) return detected;
  return cacheKnown(e) ? 'no cache' : 'not reported';
}

/** Why a level of two runs cannot be compared, e.g. the engine restarted or too many statements were refused/failed
 * (not_comparable in loadreport.py). */
export function notComparable(a?: LoadLevel, b?: LoadLevel, maxFailureShare: number | null = DEFAULT_MAX_FAILURE_SHARE): string | null {
  const why: string[] = [];
  for (const l of [a, b]) {
    if (l?.summary?.disturbed) why.push(l.summary.disturbed);
    const f = failureIncomparable(l?.summary, maxFailureShare);
    if (f) why.push(f);
  }
  return [...new Set(why)].join('; ') || null;
}

/** What else makes queries per second of different engines different (between_note in loadreport.py). */
export function betweenNote(entries: Array<LoadEntry & { label: string }>, level: string): string | null {
  const known = entries
    .map((e) => ({ label: e.label, ms: e.levels.find((l) => l.name === level)?.summary?.between_ms }))
    .filter((x) => typeof x.ms === 'number');
  if (new Set(entries.map(engineOf)).size < 2 || !known.length) return null;
  return `Different engines: queries per second include what a user waits between two queries (${known.map((x) => `${x.label} ${x.ms} ms`).join(', ')}), wall times do not.`;
}

export interface Highlight {
  run: string;
  metric: string;
  label: string;
  unit: Unit;
  baseline: number | null;
  value: number | null;
  change: number;
  better?: boolean;
}

/** The largest changes of every run against the first at one level (|change| >= minChange, metrics with a direction). */
export function highlights(entries: Array<LoadEntry & { label: string }>, level: string, minChange = 0.1, limit = 12, maxFailureShare: number | null = DEFAULT_MAX_FAILURE_SHARE): Highlight[] {
  const at = (e: LoadEntry): LoadLevel | undefined => e.levels.find((l) => l.name === level);
  const base = entries[0] && at(entries[0]);
  if (!base) return [];
  const out: Highlight[] = [];
  for (const e of entries.slice(1)) {
    const lv = at(e);
    if (!lv || notComparable(base, lv, maxFailureShare)) continue;
    for (const [metric, label, path, unit, better] of COMPARE_METRICS) {
      const c = change(pathNum(base, path), pathNum(lv, path), better);
      if (better && typeof c.change === 'number' && Math.abs(c.change) >= minChange) {
        out.push({ run: e.label, metric, label, unit, baseline: c.baseline ?? null, value: c.value ?? null, change: c.change, better: c.better });
      }
    }
  }
  return out.sort((a, b) => Math.abs(b.change) - Math.abs(a.change)).slice(0, limit);
}

/** key=value attributes of the runs side by side by key, the keys whose values differ first. */
export function attributeRows(entries: Array<LoadEntry & { label: string }>): Array<{ key: string; values: Array<string | null>; differs: boolean }> {
  const keys = [...new Set(entries.flatMap((e) => Object.keys(e.attributes || {})))].sort();
  return keys
    .map((key) => {
      const values = entries.map((e) => e.attributes?.[key] ?? null);
      return { key, values, differs: new Set(values).size > 1 };
    })
    .sort((a, b) => Number(b.differs) - Number(a.differs) || a.key.localeCompare(b.key));
}

/** Human label for a load run's distinct_users setting, or "not reported" when absent. */
export function formatDistinctUsers(v?: string | number | null): string {
  if (v === undefined || v === null) return 'not reported';
  if (v === 'per-user') return 'one user name per virtual user';
  if (v === 'one') return 'single user name';
  return `${v} distinct user names`;
}

/** Per-entry "session users" row for RunsCard, or null when no run reports distinct_users. */
export function distinctUsersRow(
  entries: Array<{ original?: boolean; distinct_users?: string | number | null }>,
): { same: boolean; values: string[] } | null {
  const runsOnly = entries.filter((e) => !e.original);
  if (!runsOnly.some((e) => e.distinct_users !== undefined && e.distinct_users !== null)) return null;
  const values = entries.map((e) => (e.original ? 'n/a' : formatDistinctUsers(e.distinct_users)));
  const runVals = runsOnly.map((e) => formatDistinctUsers(e.distinct_users));
  return { same: runsOnly.length > 1 && runVals.every((v) => v === runVals[0]), values };
}

function datasetMapOf(s: { datasets?: Record<string, DatasetInfo> | null; dataset?: DatasetInfo | null; benchmark?: { layout?: string } | null }): Record<string, DatasetInfo> | null {
  if (s.datasets && Object.keys(s.datasets).length > 0) return s.datasets;
  if (s.dataset) return { [s.dataset.layout?.name || s.benchmark?.layout || 'default']: s.dataset };
  return null;
}

/** Clear note when compared load runs read different table states (Iceberg snapshot IDs or dataset IDs). */
export function datasetStateNote(
  sources: Array<{ label: string; datasets?: Record<string, DatasetInfo> | null; dataset?: DatasetInfo | null; benchmark?: { layout?: string } | null }>,
): string | null {
  if (sources.length < 2) return null;
  const maps = sources.map((s) => ({ label: s.label, map: datasetMapOf(s) }));
  const present = maps.filter((x) => x.map !== null) as Array<{ label: string; map: Record<string, DatasetInfo> }>;
  if (!present.length) return null;
  const missing = maps.filter((x) => x.map === null).map((x) => x.label);
  if (missing.length) {
    return `Table state is not reported for ${missing.join(', ')}; cannot confirm the runs read the same Iceberg snapshots.`;
  }
  const layouts = [...new Set(present.flatMap((x) => Object.keys(x.map)))].sort();
  const diffs: string[] = [];
  for (const lay of layouts) {
    const dsIds = present.map((x) => ({ label: x.label, id: x.map[lay]?.id ?? null }));
    const tables = [...new Set(present.flatMap((x) => Object.keys(x.map[lay]?.tables || {})))].sort();
    const tableDiffs: string[] = [];
    for (const t of tables) {
      const snaps = present.map((x) => ({ label: x.label, snap: x.map[lay]?.tables?.[t]?.snapshot_id ?? null }));
      if (new Set(snaps.map((x) => String(x.snap))).size > 1) {
        tableDiffs.push(`${t} (${snaps.map((x) => `${x.label}=${x.snap ?? 'none'}`).join(', ')})`);
      }
    }
    if (tableDiffs.length) {
      const shown = tableDiffs.slice(0, 5).join(', ');
      const more = tableDiffs.length > 5 ? ` and ${tableDiffs.length - 5} more` : '';
      const prefix = layouts.length > 1 ? `layout ${lay}: ` : '';
      diffs.push(`${prefix}${shown}${more}`);
    } else if (new Set(dsIds.map((x) => String(x.id))).size > 1) {
      diffs.push(`layout ${lay} (${dsIds.map((x) => `${x.label}=${x.id ?? 'missing'}`).join(', ')})`);
    }
  }
  return diffs.length ? `These runs read different table states: ${diffs.join('; ')}.` : null;
}
