import { ReactNode, useMemo, useState } from 'react';
import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { Download } from 'lucide-react';
import { ConfigDiffRow, DrillGroup, DrillQuery, LevelQueries, LoadAnalysis, LoadEntry, LoadLevel, Latency, PhaseName, TableRead } from '../types';
import { attributeRows, change, COMPARE_METRICS, highlights, pathNum, Unit } from '../loadCompare';
import { fmtBytes, fmtTime } from '../utils';
import { useChartTheme } from '../ui/chartTheme';
import { Badge, MonoId, Select, shortId, tableHeadClass } from '../ui/controls';
import { Delta } from '../ui/Delta';

/** One load test or replay, or several runs of the same workload side by side (one line / row per run and
 * configuration). Everything comes from each run's load.json (src/ldbench/report/loadreport.py `analysis`). */

export interface LoadSource {
  analysis: LoadAnalysis;
  basePath: string;
}

interface Entry extends LoadEntry {
  key: string;
  basePath: string;
  /** position among all entries, so a run keeps its color in every chart */
  color: number;
}

const pct = (v?: number | null) => (v === null || v === undefined ? '–' : `${(v * 100).toFixed(0)}%`);
const num = (v?: number | null, digits = 0) => (v === null || v === undefined ? '–' : v.toLocaleString(undefined, { maximumFractionDigits: digits }));
const ci = (l?: Latency, p: 50 | 95 = 95) => {
  if (!l) return '–';
  const v = fmtTime(l[`p${p}`]);
  const c = l[`p${p}_ci`];
  return c ? `${v} [${fmtTime(c[0])}, ${fmtTime(c[1])}]` : v;
};
const shortRun = (id: string) => id.split('-')[0].slice(4, 13);
const bps = (v?: number | null) => (v === null || v === undefined ? '–' : `${fmtBytes(v)}/s`);
const fmtUnit = (v: number | null | undefined, unit: Unit) => {
  if (v === null || v === undefined) return '–';
  if (unit === 'ms') return fmtTime(v);
  if (unit === 'bytes') return fmtBytes(v);
  if (unit === 'ratio') return pct(v);
  if (unit === 'x') return `${num(v, 2)}x`;
  return num(v, unit === 'qps' ? 2 : 0);
};
const signed = (c?: number) => (c === undefined ? '' : `${c > 0 ? '+' : ''}${(c * 100).toFixed(Math.abs(c) < 0.1 ? 1 : 0)}%`);
const toneOf = (better?: boolean) => (better === undefined ? 'text-fg-2' : better ? 'text-good' : 'text-bad');
const when = (iso?: string | null) => (iso ? iso.replace('T', ' ').replace(/(:\d\d)(\.\d+)?(\+00:00|Z)$/, '$1 UTC').slice(0, 23) : '–');

function entriesOf(sources: LoadSource[]): Entry[] {
  const multi = sources.length > 1;
  const orig = originalOf(sources[0]?.analysis.entries[0], sources);
  const runs = sources.flatMap((s) =>
    s.analysis.entries.map((e) => ({
      ...e,
      basePath: s.basePath,
      key: `${e.run_id}/${e.config_id}`,
      // next to the original window, a lone run is "replay" (with its attributes), not its configuration id
      label: multi ? `${shortRun(e.run_id)} ${runTag(e)}` : orig && s.analysis.entries.length === 1 ? `replay ${Object.keys(e.attributes || {}).length ? runTag(e) : ''}`.trim() : e.label,
      color: 0,
    })),
  );
  return (orig ? [orig, ...runs] : runs).map((e, i) => ({ ...e, color: i }));
}

/** Replays of one window: that window as it originally ran (from the audit table), shaped as the first entry so
 * that every table, chart and comparison puts the replays next to it. */
function originalOf(first: LoadEntry | undefined, sources: LoadSource[]): Entry | null {
  if (!first || sources.some((s) => s.analysis.kind !== 'replay')) return null;
  const windows = new Set(sources.flatMap((s) => s.analysis.entries.map((e) => JSON.stringify(e.replay_window ?? null))));
  if (windows.size !== 1) return null;
  const levels = first.levels
    .filter((l) => l.summary?.original)
    .map((l) => ({ name: l.name, start: 0, end: 0, speed: 1, multiplier: 1, window_from: l.window_from, window_to: l.window_to,
                   summary: { ...l.summary!.original!, level: l.name, status: {}, qps: l.summary!.original!.qps ?? 0 } }));
  if (!levels.length) return null;
  return {
    label: 'original', run_id: first.run_id, config_id: 'original', key: 'original', basePath: '', color: 0, original: true,
    labels: [], attributes: {}, notes: 'The window as it originally ran, from the audit table. Cluster metrics exist only for the replays.',
    replay_window: first.replay_window, started_at: first.replay_window?.from || '', levels, sql_groups: [],
  };
}

/** What tells a run apart in a comparison: its key=value attributes, else its labels, else its configuration. */
function runTag(e: LoadEntry): string {
  const attrs = Object.entries(e.attributes || {}).map(([k, v]) => `${k}=${v}`);
  if (attrs.length) return attrs.join(' ');
  return e.labels?.length ? e.labels.join('+') : e.config_id;
}

function profileDiff(entries: Entry[]): ConfigDiffRow[] {
  const keys = [...new Set(entries.flatMap((e) => Object.keys(e.cluster_profile_flat || {})))].sort();
  return keys
    .map((key) => ({ key, values: Object.fromEntries(entries.map((e) => [e.label, e.cluster_profile_flat?.[key] ?? null])) }))
    .filter((row) => new Set(Object.values(row.values)).size > 1);
}

function Card({ title, hint, children, actions }: { title: string; hint?: ReactNode; children: ReactNode; actions?: ReactNode }) {
  return (
    <section className="ld-card p-4 space-y-3 min-w-0">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-sm font-semibold text-fg">
          {title} {hint && <span className="ml-1 text-xs font-normal text-muted">{hint}</span>}
        </h2>
        {actions}
      </div>
      {children}
    </section>
  );
}

function Table({ head, rows }: { head: ReactNode[]; rows: ReactNode[][] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-[12.5px]">
        <thead className={tableHeadClass}>
          <tr>
            {head.map((h, i) => (
              <th key={i} scope="col" className={`px-2.5 h-8 font-medium text-muted whitespace-nowrap ${i ? 'text-right' : ''}`}>
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {rows.map((r, i) => (
            <tr key={i} className="hover:bg-raised/40">
              {r.map((c, j) => (
                <td key={j} className={`px-2.5 py-2 align-top tabular-nums ${j ? 'text-right whitespace-nowrap' : 'text-fg'}`}>
                  {c}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function SeriesChart({
  title,
  series,
  xLabel = 's',
  yFormat,
  stepped,
}: {
  title: string;
  series: Array<{ name: string; color?: number; data: Array<{ x: number; y: number | null | undefined }> }>;
  xLabel?: string;
  yFormat?: (v: number) => string;
  stepped?: boolean;
}) {
  const chart = useChartTheme();
  const colors = [...chart.series, chart.good, chart.bad];
  return (
    <div className="min-w-0">
      <div className="text-xs font-medium text-fg-2 mb-1">{title}</div>
      <div className="h-[210px]">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart margin={{ top: 6, right: 12, bottom: 4, left: 0 }}>
            <CartesianGrid stroke={chart.grid} strokeDasharray="3 3" />
            <XAxis type="number" dataKey="x" tick={chart.tick} stroke={chart.axis} domain={[0, 'dataMax']} unit={xLabel} allowDuplicatedCategory={false} />
            <YAxis tick={chart.tick} stroke={chart.axis} width={52} tickFormatter={yFormat} />
            <Tooltip contentStyle={chart.tooltip} labelStyle={chart.tooltipLabel} itemStyle={chart.tooltipItem}
              formatter={(v: number) => (yFormat ? yFormat(v) : num(v, 2))} labelFormatter={(l) => `${l} ${xLabel}`} />
            <Legend wrapperStyle={{ fontSize: 11 }} />
            {series.map((s, i) => (
              <Line key={s.name} name={s.name} data={s.data.filter((p) => p.y !== null && p.y !== undefined)} dataKey="y"
                stroke={colors[(s.color ?? i) % colors.length]} dot={s.data.length <= 8} strokeWidth={1.6} type={stepped ? 'stepAfter' : 'monotone'} isAnimationActive={false} />
            ))}
          </LineChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}

export function LoadView({ sources }: { sources: LoadSource[] }) {
  const entries = useMemo(() => entriesOf(sources), [sources]);
  const levelNames = useMemo(() => [...new Set(entries.flatMap((e) => e.levels.map((l) => l.name)))], [entries]);
  const [levelPick, setLevel] = useState<string | null>(null);
  const level = levelPick && levelNames.includes(levelPick) ? levelPick : levelNames[0];
  const at = (e: Entry): LoadLevel | undefined => e.levels.find((l) => l.name === level);
  const groups = useMemo(
    () => [...new Set(entries.flatMap((e) => (at(e)?.resource_groups || []).map((g) => g.group)))].sort(),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [entries, level],
  );
  const [groupPick, setGroup] = useState<string | null>(null);
  const group = groupPick && groups.includes(groupPick) ? groupPick : groups[0];
  const kind = sources[0]?.analysis.kind;
  const templates = Object.assign({}, ...sources.map((s) => s.analysis.sql_templates || {}));
  const diff = sources.length > 1 ? profileDiff(entries.filter((e) => !e.original)) : sources[0]?.analysis.profile_diff || [];
  const isReplay = kind === 'replay';

  if (!entries.length) return <div className="ld-card p-6 text-sm text-muted">This run has no load results.</div>;

  const runs = entries.filter((e) => !e.original);
  const levelRows = entries.map((e) => {
    const s = at(e)?.summary;
    const cl = (s?.cluster || {}) as Record<string, number>;
    return [
      e.original ? <span className="font-medium">original</span> : <span title={e.key}>{e.label}</span>,
      num(s?.executions),
      pct(s?.success_rate),
      num(s?.qps, 2),
      ci(s?.wall_ms, 50),
      ci(s?.wall_ms, 95),
      fmtTime(s?.wall_ms?.p99),
      fmtTime(s?.queued_ms?.p95),
      fmtTime(s?.lag_ms?.p95),
      `${num(cl.peak_running)} / ${num(cl.peak_queued)}`,
      pct(cl.peak_cpu_load),
      pct(cl.peak_heap_frac),
      fmtTime(cl.gc_ms),
      fmtBytes(cl.spilled_bytes),
      fmtBytes(s?.input_bytes_total),
      pct(s?.cache_hit_ratio ?? (typeof cl.cache_hit_ratio === 'number' ? cl.cache_hit_ratio : null)),
    ];
  });
  const verdicts = entries.flatMap((e) => (at(e)?.verdict || []).map((v) => `${e.label}: ${v}`));
  const xOf = (l: LoadLevel) => (isReplay ? l.speed ?? 1 : l.users ?? 0);
  const overview = (pick: (l: LoadLevel) => number | null | undefined) =>
    entries.map((e) => ({
      name: e.label,
      color: e.color,
      data: e.levels
        .filter((l) => !isReplay || (l.multiplier ?? 1) === 1)
        .map((l) => ({ x: xOf(l), y: pick(l) }))
        .sort((a, b) => a.x - b.x),
    }));
  const tl = (pick: (p: Record<string, number | null | undefined>) => number | null | undefined, src: 'telemetry' | 'latency' = 'telemetry') =>
    runs.map((e) => ({
      name: e.label,
      color: e.color,
      data: ((at(e)?.timeline?.[src] || []) as unknown as Array<Record<string, number | null | undefined>>).map((p) => ({ x: p.t as number, y: pick(p) })),
    }));
  const gseries = (key: 'running' | 'queued') =>
    entries
      .filter((e) => at(e)?.timeline?.groups?.[group || ''])
      .map((e) => ({ name: e.label, color: e.color, data: (at(e)!.timeline!.groups[group!] || []).map((p) => ({ x: p.t, y: p[key] })) }));
  const topGroups = [...new Set(runs.flatMap((e, i) => e.sql_groups.slice(0, i === 0 ? 15 : 5).map((g) => g.group)))];

  return (
    <div className="space-y-5">
      {new Set(sources.map((x) => x.analysis.workload_id)).size > 1 && (
        <div className="ld-card p-3 text-xs text-warn">
          These runs did different work (another window, filters or levels): levels with the same name are compared, but the
          queries behind them differ.
        </div>
      )}
      {level && <VerdictCard entries={entries} level={level} />}

      <RunsCard entries={entries} isReplay={isReplay} />

      {levelNames.length > 1 && (
        <Card title={isReplay ? 'Speed levels' : 'User levels'} hint={isReplay ? 'multiplier 1x, by speed' : 'where throughput stops growing and latency grows'}>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <SeriesChart title="Queries per second" xLabel={isReplay ? 'x' : ' users'} series={overview((l) => l.summary?.qps)} />
            <SeriesChart title="p95 wall time" xLabel={isReplay ? 'x' : ' users'} yFormat={(v) => fmtTime(v)} series={overview((l) => l.summary?.wall_ms?.p95)} />
          </div>
        </Card>
      )}

      <Card
        title="Level"
        hint={[
          isReplay && level ? levelText(entries.map(at).find(Boolean)) : '',
          entries.length > 1 ? 'one row per run and configuration' : '',
        ].filter(Boolean).join(' · ') || undefined}
        actions={
          <Select aria-label="Level" value={level} onChange={(e) => setLevel(e.target.value)}>
            {levelNames.map((n) => (
              <option key={n} value={n}>
                {n}
              </option>
            ))}
          </Select>
        }
      >
        <Table
          head={['run', 'executions', 'ok', 'QPS', 'p50 [95% CI]', 'p95 [95% CI]', 'p99', 'queued p95', 'lag p95', 'peak run / queue', 'CPU', 'heap', 'GC', 'spill', 'data read', 'cache hit']}
          rows={levelRows}
        />
        {verdicts.length > 0 && (
          <ul className="text-xs text-warn space-y-1 list-disc pl-5">
            {verdicts.map((v) => (
              <li key={v}>{v}</li>
            ))}
          </ul>
        )}
        <div className="text-xs text-muted pt-1">Seconds from the start of the level{runs.length > 1 ? ', one line per run' : ''}.</div>
        <h3 className="text-xs font-semibold text-fg-2 pt-1">Throughput and latency</h3>
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
          <SeriesChart title="Queries finished per second" series={tl((p) => p.qps, 'latency')} />
          {runs.length === 1 ? (
            <SeriesChart
              title="Queries started and finished per second"
              series={[
                { name: 'started', data: (at(runs[0])?.timeline?.latency || []).map((p) => ({ x: p.t, y: p.started_qps })) },
                { name: 'finished', data: (at(runs[0])?.timeline?.latency || []).map((p) => ({ x: p.t, y: p.qps })) },
              ]}
            />
          ) : (
            <SeriesChart title="Queries started per second" series={tl((p) => p.started_qps, 'latency')} />
          )}
          <SeriesChart title="p95 wall time" yFormat={(v) => fmtTime(v)} series={tl((p) => p.p95, 'latency')} />
          <SeriesChart title="p95 time in queue" yFormat={(v) => fmtTime(v)} series={tl((p) => p.queued_p95, 'latency')} />
          <SeriesChart title="Failed queries" series={tl((p) => p.failed, 'latency')} />
          <SeriesChart title="Completed queries per minute" series={tl((p) => p.done, 'latency')} />
        </div>
        <h3 className="text-xs font-semibold text-fg-2 pt-1">Cluster</h3>
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
          <SeriesChart title="Running queries" series={tl((p) => p.running)} />
          <SeriesChart title="Queued queries" series={tl((p) => p.queued)} />
          <SeriesChart title="Blocked queries" series={tl((p) => p.blocked)} />
          <SeriesChart title="CPU load (mean of nodes)" yFormat={(v) => pct(v)} series={tl((p) => p.cpu)} />
          <SeriesChart title="CPU cores used by the queries" yFormat={(v) => num(v, 1)} series={tl((p) => p.cpu_cores, 'latency')} />
          <SeriesChart title="Heap used (max node)" yFormat={(v) => pct(v)} series={tl((p) => p.heap)} />
          <SeriesChart title="Memory pool used" yFormat={(v) => pct(v)} series={tl((p) => p.pool)} />
          <SeriesChart title="Query memory" yFormat={(v) => fmtBytes(v)} series={tl((p) => p.memory)} />
          <SeriesChart title="Running splits" series={tl((p) => p.splits)} />
        </div>
        <h3 className="text-xs font-semibold text-fg-2 pt-1">Data and cache</h3>
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
          <SeriesChart title="Data read by the queries" yFormat={(v) => bps(v)} series={tl((p) => p.input_bps, 'latency')} />
          <SeriesChart title="File system cache hit ratio (cluster)" yFormat={(v) => pct(v)} series={tl((p) => p.cache_hit)} />
          {runs.length === 1 ? (
            <SeriesChart
              title="Read from cache and from storage (cluster)"
              yFormat={(v) => bps(v)}
              series={[
                { name: 'cache', data: (at(runs[0])?.timeline?.telemetry || []).map((p) => ({ x: p.t, y: p.cache_read_bps })) },
                { name: 'storage', data: (at(runs[0])?.timeline?.telemetry || []).map((p) => ({ x: p.t, y: p.external_read_bps })) },
              ]}
            />
          ) : (
            <SeriesChart title="Read from storage (cluster)" yFormat={(v) => bps(v)} series={tl((p) => p.external_read_bps)} />
          )}
        </div>
        <p className="text-xs text-muted">
          Cache charts stay empty when the cluster reports no file system cache (the cache is off, or the Trino version has no
          cache metrics).
        </p>
      </Card>

      {entries.length > 1 && level && <ChangesCard entries={entries} level={level} />}

      {level && entries.some((e) => at(e)?.summary?.phases) && <PhasesCard entries={entries} level={level} />}

      {level && entries.some((e) => at(e)?.summary?.tables?.length) && <TablesCard entries={entries} level={level} />}

      {groups.length > 0 && (
        <Card
          title="Resource groups"
          hint="running and queued from cluster samples; queries from the query events"
          actions={
            <Select aria-label="Resource group" value={group} onChange={(e) => setGroup(e.target.value)}>
              {groups.map((g) => (
                <option key={g} value={g}>
                  {g}
                </option>
              ))}
            </Select>
          }
        >
          <Table
            head={['run', 'group', 'limits', 'peak / mean running', 'at limit', 'peak / mean queued', 'with queue', 'queries', 'rejected', 'queued p50 / p95', 'wall p95', 'CPU']}
            rows={entries.flatMap((e) =>
              (at(e)?.resource_groups || []).map((g) => [
                e.label,
                <code className="font-mono">{g.group}</code>,
                <span className="text-fg-2">{limitsText(g.limits)}</span>,
                `${num(g.peak_running)} / ${num(g.mean_running, 1)}`,
                pct(g.time_at_limit),
                `${num(g.peak_queued)} / ${num(g.mean_queued, 1)}`,
                pct(g.time_with_queue),
                `${num(g.queries)}${g.from_other_group ? ` (${g.from_other_group} moved)` : ''}`,
                num(g.rejected ?? 0),
                `${fmtTime(g.queued_ms?.p50)} / ${fmtTime(g.queued_ms?.p95)}`,
                fmtTime(g.wall_ms?.p95),
                fmtTime(g.cpu_ms),
              ]),
            )}
          />
          {group && (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <SeriesChart title={`Running in ${group}`} stepped series={gseries('running')} />
              <SeriesChart title={`Queued in ${group}`} stepped series={gseries('queued')} />
              <SeriesChart
                title={`p95 time in queue in ${group} (by start time)`}
                yFormat={(v) => fmtTime(v)}
                series={entries
                  .filter((e) => at(e)?.timeline?.group_waits?.[group])
                  .map((e) => ({ name: e.label, data: (at(e)!.timeline!.group_waits![group] || []).map((p) => ({ x: p.t, y: p.queued_p95 })) }))}
              />
            </div>
          )}
        </Card>
      )}

      {isReplay && runs.some((e) => at(e)?.compare) && (
        <Card title="Compared with the original executions" hint="the same queries as recorded in the audit table">
          <Table
            head={['run', 'matched', 'wall ratio p50 / p95', '2x slower', 'newly failing', 'failing then and now', 'rows differ', 'other group', 'note']}
            rows={runs.filter((e) => at(e)?.compare).map((e) => {
              const c = at(e)?.compare;
              return [
                e.label,
                num(c?.matched),
                `${num(c?.wall_ratio?.p50, 2)} / ${num(c?.wall_ratio?.p95, 2)}`,
                num(c?.slower_2x),
                num(c?.newly_failed),
                num(c?.still_failing),
                num(c?.rows_differ),
                num(c?.resource_group_differs),
                <span className="text-warn">{c?.note || ''}</span>,
              ];
            })}
          />
          {runs[0]?.skipped && Object.keys(runs[0].skipped).length > 0 && (
            <p className="text-xs text-muted">
              Not replayed:{' '}
              {Object.entries(runs[0].skipped)
                .map(([k, v]) => `${k} ${v}`)
                .join(', ')}
            </p>
          )}
        </Card>
      )}

      {level && runs.some((e) => at(e)?.queries) && <DrillDown entries={runs} level={level} />}

      {topGroups.length > 0 && (
        <Card title={isReplay ? 'SQL groups with the most CPU' : 'Queries with the most CPU'} hint={isReplay ? 'statements that differ only in literals are one group' : undefined}>
          <Table
            head={[isReplay ? 'group' : 'query', ...runs.map((e) => e.label), ...(isReplay ? ['template'] : [])]}
            rows={topGroups.map((gid) => [
              <code className="font-mono">{gid}</code>,
              ...runs.map((e) => {
                const g = e.sql_groups.find((x) => x.group === gid);
                if (!g) return '–';
                const orig = g.orig_cpu_share !== undefined ? `, orig ${pct(g.orig_cpu_share)}` : '';
                return `${g.count}x · CPU ${fmtTime(g.cpu_ms)} (${pct(g.cpu_share)}${orig}) · p95 ${fmtTime(g.wall_ms_p95)}${g.errors ? ` · ${g.errors} err` : ''}`;
              }),
              ...(isReplay ? [<code className="font-mono text-[11px] text-fg-2 whitespace-normal block max-w-[520px] text-left">{(templates[gid] || '').slice(0, 300)}</code>] : []),
            ])}
          />
        </Card>
      )}

      {diff.length > 0 && (
        <Card title="Cluster profile and settings that differ" hint="discovered from the cluster or provided with the run">
          <Table
            head={['field', ...runs.map((e) => e.label)]}
            rows={diff.slice(0, 120).map((d) => [<code className="font-mono text-[11px]">{d.key}</code>, ...runs.map((e) => String(d.values[e.label] ?? '–').slice(0, 80))])}
          />
        </Card>
      )}

      <Card title="Cluster and notes">
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          {runs.map((e) => {
            const prov = (e.cluster_profile?.provided || {}) as Record<string, unknown>;
            const disc = (e.cluster_profile?.discovered || {}) as Record<string, unknown>;
            const rg = prov.resource_groups as { text?: string } | undefined;
            return (
              <div key={e.key} className="rounded-lg border border-line p-3 space-y-1.5 text-xs min-w-0">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="font-medium text-fg">{e.label}</span>
                  {e.version && <Badge>Trino {e.version}</Badge>}
                  {(e.labels || []).map((l) => (
                    <Badge key={l} tone="accent">
                      {l}
                    </Badge>
                  ))}
                </div>
                {e.notes && <p className="text-fg-2 whitespace-pre-wrap">{e.notes}</p>}
                <p className="text-muted">
                  {String(disc.environment || '')} {disc.workers !== undefined ? `· ${disc.workers} workers` : ''}
                  {prov.caching ? ` · caching: ${String(prov.caching)}` : ''}
                </p>
                {rg?.text && (
                  <details>
                    <summary className="cursor-pointer text-accent-text">Resource group configuration</summary>
                    <pre className="mt-1 p-2 rounded bg-surface-2 overflow-x-auto max-h-64">{rg.text}</pre>
                  </details>
                )}
                <div className="flex flex-wrap gap-2 pt-1">
                  {['load.json', 'events.csv', 'telemetry.csv', 'resource_groups.csv', 'sql_groups.csv', 'tables.csv', 'result.json'].map((f) => (
                    <a key={f} href={`${e.basePath}/${f}`} className="inline-flex items-center gap-1 text-accent-text hover:underline" download>
                      <Download className="w-3 h-3" /> {f}
                    </a>
                  ))}
                </div>
                <div className="text-faint font-mono">{shortId(e.run_id, 20)}</div>
              </div>
            );
          })}
        </div>
      </Card>
    </div>
  );
}

/** The verdict first, the way a benchmark run opens: for several runs (the original window first for replays)
 * how much faster or slower the p95 wall time got and what else moved; for one run, its key numbers. */
const KPIS: Array<[string, string, Unit, 'higher' | 'lower' | null]> = [
  ['queries per second', 'summary.qps', 'qps', 'higher'],
  ['wall p50', 'summary.wall_ms.p50', 'ms', 'lower'],
  ['wall p95', 'summary.wall_ms.p95', 'ms', 'lower'],
  ['queued p95', 'summary.queued_ms.p95', 'ms', 'lower'],
  ['data read', 'summary.input_bytes_total', 'bytes', null],
  ['time reading data', 'summary.read_ms_total', 'ms', 'lower'],
  ['cache hit', 'summary.cache_hit_ratio', 'ratio', 'higher'],
  ['succeeded', 'summary.success_rate', 'ratio', 'higher'],
];

function VerdictCard({ entries, level }: { entries: Entry[]; level: string }) {
  const at = (e: Entry) => e.levels.find((l) => l.name === level);
  const base = entries[0];
  const others = entries.slice(1).filter((e) => at(e));
  const kpis = KPIS.filter(([, path]) => entries.some((e) => pathNum(at(e), path) !== null));
  const tile = (label: string, value: ReactNode, sub?: ReactNode) => (
    <div key={label} className="rounded-lg border border-line px-3 py-2.5 min-w-0">
      <div className="text-xs text-muted">{label}</div>
      <div className="text-lg font-semibold text-fg tabular-nums leading-snug">{value}</div>
      {sub && <div className="text-[11.5px] tabular-nums leading-snug mt-0.5 space-y-0.5">{sub}</div>}
    </div>
  );
  if (!others.length) {
    return (
      <section className="ld-card p-4 grid grid-cols-2 sm:grid-cols-4 xl:grid-cols-8 gap-2.5" aria-label={`Level ${level}`}>
        {kpis.map(([label, path, unit]) => tile(label, fmtUnit(pathNum(at(base), path), unit)))}
      </section>
    );
  }
  const p95 = (e: Entry) => pathNum(at(e), 'summary.wall_ms.p95');
  return (
    <section className="ld-card px-4 sm:px-5 py-4 space-y-3.5" aria-label="Verdict">
      {others.map((o) => {
        const b = p95(base), v = p95(o);
        const ratio = b && v !== null ? v / b : null;
        const words = ratio === null ? 'not comparable' : Math.abs(ratio - 1) < 0.05 ? 'about the same' : ratio < 1 ? `${(1 / ratio).toFixed(2)}x faster` : `${ratio.toFixed(2)}x slower`;
        return (
          <div key={o.key} className="flex flex-col sm:flex-row sm:items-center gap-2 sm:gap-5">
            <Delta neutralBand={0.05} ratio={ratio} size="xl" className="shrink-0 sm:w-28" title={words} />
            <div className="text-sm font-semibold text-fg leading-relaxed min-w-0">
              <MonoId value={o.label} className="text-[13px]" /> is{' '}
              <span className={ratio === null || Math.abs(ratio - 1) < 0.05 ? 'text-fg-2' : ratio < 1 ? 'text-good' : 'text-bad'}>{words}</span> than{' '}
              <MonoId value={base.label} className="text-[13px]" /> <span className="font-normal text-muted">(p95 wall time at {level})</span>
            </div>
          </div>
        );
      })}
      <div className="grid grid-cols-2 sm:grid-cols-4 xl:grid-cols-8 gap-2.5">
        {kpis.map(([label, path, unit, better]) => {
          const bv = pathNum(at(base), path);
          const cs = others.map((o) => ({ o, c: change(bv, pathNum(at(o), path), better) }));
          const chip = (c: ReturnType<typeof change>) =>
            c.change !== undefined && Math.abs(c.change) >= 0.005 ? <span className={`text-xs font-semibold ${toneOf(c.better)}`}>{signed(c.change)}</span> : null;
          return others.length === 1
            ? tile(
                label,
                <span className="inline-flex items-baseline gap-1.5">{fmtUnit(cs[0].c.value, unit)} {chip(cs[0].c)}</span>,
                <span className="text-faint">{base.original ? 'originally' : 'was'} {fmtUnit(bv, unit)}</span>,
              )
            : tile(
                label,
                fmtUnit(bv, unit),
                <>
                  <div className="text-faint">{base.original ? 'originally' : shortLabel(base, entries)}</div>
                  {cs.map(({ o, c }) => (
                    <div key={o.key} className="truncate" title={o.label}>
                      <span className="text-muted">{shortLabel(o, entries)} </span>
                      <span className="text-fg-2">{fmtUnit(c.value, unit)}</span> {chip(c)}
                    </div>
                  ))}
                </>,
              );
        })}
      </div>
    </section>
  );
}

/** What tells a run apart from the others in a few characters: the values of the attributes that differ. */
function shortLabel(e: Entry, entries: Entry[]): string {
  if (e.original) return 'original';
  const differ = attributeRows(entries.filter((x) => !x.original)).filter((a) => a.differs).map((a) => a.key);
  const vals = differ.map((k) => (e.attributes?.[k] ? `${k}=${e.attributes[k]}` : null)).filter(Boolean);
  return vals.length ? vals.join(' ') : shortRun(e.run_id);
}

function levelText(l?: LoadLevel): string {
  if (!l) return '';
  const parts = [`speed ${l.speed ?? 1}x`, `${l.multiplier ?? 1}x copies`];
  if (l.window_from) parts.push(`window ${when(l.window_from)} to ${when(l.window_to).slice(11)}`);
  return parts.join(', ');
}

/** Every run: when, the replayed window and speeds, its notes, and its key=value attributes lined up by key. */
function RunsCard({ entries, isReplay }: { entries: Entry[]; isReplay: boolean }) {
  const attrs = attributeRows(entries);
  const multi = entries.length > 1;
  if (!multi && !attrs.length && !isReplay) return null;
  const windowOf = (e: Entry) => {
    const w = e.replay_window || {};
    return w.from ? `${when(w.from)} to ${when(w.to).slice(11)}` : '–';
  };
  const speeds = (e: Entry) => [...new Set(e.levels.map((l) => `${l.speed ?? 1}x${(l.multiplier ?? 1) > 1 ? `·${l.multiplier}` : ''}`))].join(', ');
  const rows: ReactNode[][] = [
    ['started', ...entries.map((e) => when(e.started_at))],
    ...(isReplay ? [['replayed window', ...entries.map(windowOf)], ['speeds', ...entries.map(speeds)]] : []),
    ...attrs.map((a) => [
      <code className={`font-mono ${a.differs ? 'text-accent-text font-semibold' : ''}`}>{a.key}</code>,
      ...a.values.map((v) => <span className={a.differs ? 'font-semibold text-fg' : 'text-fg-2'}>{v ?? '–'}</span>),
    ]),
    ['notes', ...entries.map((e) => <span className="whitespace-normal block max-w-[340px] text-left text-fg-2">{e.notes || '–'}</span>)],
  ];
  return (
    <Card
      title={multi ? 'Runs' : 'Run'}
      hint={attrs.length ? 'attributes (key=value) side by side by key, the ones that differ first' : 'add --attr key=value (or key=value run labels) to compare runs by key'}
    >
      <Table head={['', ...entries.map((e) => e.label)]} rows={rows} />
    </Card>
  );
}

/** What changed against the first run at one level: the largest changes, then every metric. */
function ChangesCard({ entries: all0, level }: { entries: Entry[]; level: string }) {
  const [all, setAll] = useState(false);
  const [baseKey, setBase] = useState(all0[0].key);
  const baseEntry = all0.find((e) => e.key === baseKey) || all0[0];
  const entries = [baseEntry, ...all0.filter((e) => e !== baseEntry)];
  const top = highlights(entries, level);
  const at = (e: Entry) => e.levels.find((l) => l.name === level);
  const base = at(entries[0]);
  const rows = COMPARE_METRICS.filter(([, , path]) => entries.some((e) => pathNum(at(e), path) !== null)).map(([, label, path, unit, better]) => [
    label,
    fmtUnit(pathNum(base, path), unit),
    ...entries.slice(1).map((e) => {
      const c = change(pathNum(base, path), pathNum(at(e), path), better);
      return (
        <span className={toneOf(c.better)}>
          {fmtUnit(c.value, unit)} {c.change !== undefined && <span className="text-[11px]">({signed(c.change)})</span>}
        </span>
      );
    }),
  ]);
  return (
    <Card title={`What changed at ${level}`} hint={`against ${entries[0].label}; green is better, red is worse`}
      actions={
        <div className="flex flex-wrap items-center gap-2">
          {all0.length > 2 && (
            <Select aria-label="Compare against" value={baseEntry.key} onChange={(ev) => setBase(ev.target.value)}>
              {all0.map((e) => (
                <option key={e.key} value={e.key}>
                  against {e.label}
                </option>
              ))}
            </Select>
          )}
          <button className="text-xs text-accent-text hover:underline" onClick={() => setAll(!all)}>{all ? 'Largest changes' : 'Every metric'}</button>
        </div>
      }>
      {!all ? (
        top.length ? (
          <ul className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-2">
            {top.map((h) => (
              <li key={`${h.run}/${h.metric}`} className="rounded-lg border border-line p-2.5 text-xs">
                <div className="text-muted">{entries.length > 2 ? `${h.run} · ` : ''}{h.label}</div>
                <div className="tabular-nums">
                  <span className="text-fg-2">{fmtUnit(h.baseline, h.unit)}</span> → <span className={`font-semibold ${toneOf(h.better)}`}>{fmtUnit(h.value, h.unit)}</span>{' '}
                  <span className={toneOf(h.better)}>{signed(h.change)}</span>
                </div>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-xs text-muted">No metric changed by 10% or more at this level.</p>
        )
      ) : (
        <Table head={['metric', entries[0].label, ...entries.slice(1).map((e) => e.label)]} rows={rows} />
      )}
    </Card>
  );
}

const PHASES: Array<[PhaseName, string]> = [
  ['queued', 'queued'],
  ['resource_wait', 'waiting for resources'],
  ['analysis', 'analysis'],
  ['planning', 'planning'],
  ['execution', 'execution'],
];

/** Where the time of a query went, per run: the mean of each phase as one bar, then p50 / p95 per phase. */
function PhasesCard({ entries, level }: { entries: Entry[]; level: string }) {
  const chart = useChartTheme();
  const colors = [...chart.series, chart.good, chart.bad];
  const at = (e: Entry) => e.levels.find((l) => l.name === level)?.summary?.phases || {};
  const shown = entries.filter((e) => Object.keys(at(e)).length);
  const data = shown.map((e) => ({ name: e.label, ...Object.fromEntries(PHASES.map(([k]) => [k, at(e)[k]?.mean ?? 0])) }));
  const base = at(shown[0]);
  const row = (k: PhaseName, label: string, p: 'p50' | 'p95') => [
    `${label} ${p}`,
    ...shown.map((e, i) => {
      const v = at(e)[k]?.[p];
      if (!i) return fmtTime(v);
      const c = change(base[k]?.[p] ?? null, v ?? null, 'lower');
      return (
        <span className={toneOf(c.better)}>
          {fmtTime(v)} {c.change !== undefined && <span className="text-[11px]">({signed(c.change)})</span>}
        </span>
      );
    }),
  ];
  return (
    <Card title="Where the time went" hint="mean per query; reading is the time scans spent reading data, summed over parallel scans">
      <div style={{ height: 36 + shown.length * 34 }}>
        <ResponsiveContainer width="100%" height="100%">
          <BarChart layout="vertical" data={data} margin={{ top: 4, right: 12, bottom: 4, left: 0 }} barCategoryGap={6}>
            <CartesianGrid stroke={chart.grid} strokeDasharray="3 3" horizontal={false} />
            <XAxis type="number" tick={chart.tick} stroke={chart.axis} tickFormatter={(v) => fmtTime(v)} />
            <YAxis type="category" dataKey="name" tick={chart.tick} stroke={chart.axis} width={170} />
            <Tooltip contentStyle={chart.tooltip} labelStyle={chart.tooltipLabel} itemStyle={chart.tooltipItem} formatter={(v: number) => fmtTime(v)} />
            <Legend wrapperStyle={{ fontSize: 11 }} />
            {PHASES.map(([k, label], i) => (
              <Bar key={k} dataKey={k} name={label} stackId="t" fill={colors[i % colors.length]} isAnimationActive={false} />
            ))}
          </BarChart>
        </ResponsiveContainer>
      </div>
      <details>
        <summary className="cursor-pointer text-xs text-accent-text">p50 and p95 of every phase{shown.length > 1 ? `, against ${shown[0].label}` : ''}</summary>
        <Table
          head={['phase', ...shown.map((e) => e.label)]}
          rows={[...PHASES, ['reading', 'reading'] as [PhaseName, string]].flatMap(([k, label]) =>
            shown.some((e) => at(e)[k]) ? [row(k, label, 'p50'), row(k, label, 'p95')] : [],
          )}
        />
      </details>
    </Card>
  );
}

type Rollup = 'table' | 'schema' | 'catalog';

/** Rows of `tables` summed per schema or catalog (the cache hit ratio and share follow from the sums). */
function rollup(rows: TableRead[], by: Rollup): TableRead[] {
  if (by === 'table') return rows;
  const acc = new Map<string, TableRead>();
  const total = rows.reduce((t, r) => t + (r.bytes || 0), 0) || null;
  for (const r of rows) {
    const name = (by === 'schema' ? r.schema : r.catalog) || r.table.split('.').slice(0, by === 'schema' ? 2 : 1).join('.');
    const cur = acc.get(name) || { table: name, queries: 0 };
    cur.queries = Math.max(cur.queries, r.queries);
    for (const k of ['bytes', 'rows', 'read_ms', 'cache_bytes', 'storage_bytes'] as const) {
      if (typeof r[k] === 'number') cur[k] = (cur[k] || 0) + r[k]!;
    }
    acc.set(name, cur);
  }
  return [...acc.values()]
    .map((r) => {
      const seen = (r.cache_bytes || 0) + (r.storage_bytes || 0);
      return { ...r, share: total ? (r.bytes || 0) / total : undefined, cache_hit_ratio: seen ? (r.cache_bytes || 0) / seen : undefined };
    })
    .sort((a, b) => (b.bytes || 0) - (a.bytes || 0));
}

/** What the queries read, per table (or schema, or catalog): the hot tables, how much of them came from the
 * file system cache, and for several runs (the original window first, for replays) how that changed. */
function TablesCard({ entries, level }: { entries: Entry[]; level: string }) {
  const chart = useChartTheme();
  const colors = [...chart.series, chart.good, chart.bad];
  const [by, setBy] = useState<Rollup>('table');
  const [more, setMore] = useState(false);
  const shown = entries.filter((e) => e.levels.find((l) => l.name === level)?.summary?.tables?.length);
  const rowsOf = (e: Entry) => rollup(e.levels.find((l) => l.name === level)?.summary?.tables || [], by);
  const per = shown.map((e) => new Map(rowsOf(e).map((r) => [r.table, r])));
  const names = [...new Set(shown.flatMap((e) => rowsOf(e).map((r) => r.table)))].sort(
    (a, b) => Math.max(...per.map((m) => m.get(b)?.bytes || 0)) - Math.max(...per.map((m) => m.get(a)?.bytes || 0)),
  );
  const top = names.slice(0, more ? 40 : 10);
  const short = (n: string) => (by === 'table' ? n.split('.').slice(-2).join('.') : n);
  const data = top.slice(0, 10).map((n) => ({ name: short(n), ...Object.fromEntries(shown.map((e, i) => [e.label, per[i].get(n)?.bytes ?? 0])) }));
  const single = shown.length === 1;
  const cell = (r: TableRead | undefined, b: TableRead | undefined, i: number) => {
    if (!r) return <span className="text-faint">not read</span>;
    const c = i && b ? change(b.bytes ?? null, r.bytes ?? null, null) : null;
    const rt = i && b ? change(b.read_ms ?? null, r.read_ms ?? null, 'lower') : null;
    return (
      <span className="inline-flex flex-col items-end leading-tight">
        <span>
          {fmtBytes(r.bytes)}
          {c?.change !== undefined && Math.abs(c.change) >= 0.01 && <span className="text-[11px] text-fg-2"> ({signed(c.change)})</span>}
        </span>
        <span className="text-[11px] text-muted">
          {num(r.queries)} q · {r.cache_hit_ratio !== undefined ? `cache ${pct(r.cache_hit_ratio)}` : 'cache –'} ·{' '}
          <span className={rt ? toneOf(rt.better) : ''}>read {fmtTime(r.read_ms)}</span>
        </span>
      </span>
    );
  };
  const bar = (share?: number) => (
    <span className="inline-flex items-center gap-1.5">
      <span className="inline-block h-1.5 w-16 rounded bg-surface-2 overflow-hidden align-middle">
        <span className="block h-full bg-accent" style={{ width: `${Math.round((share || 0) * 100)}%` }} />
      </span>
      {pct(share)}
    </span>
  );
  return (
    <Card
      title="Data read per source"
      hint={single ? 'the tables read most, and how much of them came from the file system cache' : `per ${by}, against ${shown[0].label}`}
      actions={
        <Select aria-label="Group by" value={by} onChange={(e) => setBy(e.target.value as Rollup)}>
          <option value="table">per table</option>
          <option value="schema">per schema</option>
          <option value="catalog">per catalog</option>
        </Select>
      }
    >
      <div style={{ height: 40 + data.length * (single ? 26 : 16 + shown.length * 10) }}>
        <ResponsiveContainer width="100%" height="100%">
          <BarChart layout="vertical" data={data} margin={{ top: 4, right: 12, bottom: 4, left: 0 }} barCategoryGap={4}>
            <CartesianGrid stroke={chart.grid} strokeDasharray="3 3" horizontal={false} />
            <XAxis type="number" tick={chart.tick} stroke={chart.axis} tickFormatter={(v) => fmtBytes(v)} />
            <YAxis type="category" dataKey="name" tick={chart.tick} stroke={chart.axis} width={170} />
            <Tooltip contentStyle={chart.tooltip} labelStyle={chart.tooltipLabel} itemStyle={chart.tooltipItem} formatter={(v: number) => fmtBytes(v)} />
            {!single && <Legend wrapperStyle={{ fontSize: 11 }} />}
            {shown.map((e) => (
              <Bar key={e.key} dataKey={e.label} name={e.label} fill={colors[e.color % colors.length]} isAnimationActive={false} />
            ))}
          </BarChart>
        </ResponsiveContainer>
      </div>
      {single ? (
        <Table
          head={[by, 'queries', 'data read', 'share', 'rows', 'time reading', 'from cache', 'from storage', 'cache hit', 'p95 wall']}
          rows={top.map((n) => {
            const r = per[0].get(n)!;
            return [
              <code className="font-mono text-[11.5px]" title={n}>{short(n)}</code>,
              num(r.queries),
              fmtBytes(r.bytes),
              bar(r.share),
              num(r.rows),
              fmtTime(r.read_ms),
              fmtBytes(r.cache_bytes),
              fmtBytes(r.storage_bytes),
              pct(r.cache_hit_ratio),
              fmtTime(r.wall_p95_ms),
            ];
          })}
        />
      ) : (
        <Table
          head={[by, ...shown.map((e) => e.label)]}
          rows={top.map((n) => [<code className="font-mono text-[11.5px]" title={n}>{short(n)}</code>, ...shown.map((_, i) => cell(per[i].get(n), per[0].get(n), i))])}
        />
      )}
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted">
        <span>
          {shown.some((e) => e.original) ? 'The original window reads the same tables; read time is not in the audit table. ' : ''}
          The cache hit ratio is empty when the catalog reported no file system cache.
        </span>
        {names.length > 10 && (
          <button className="text-accent-text hover:underline" onClick={() => setMore(!more)}>
            {more ? 'Top 10' : `All ${Math.min(names.length, 40)}`}
          </button>
        )}
      </div>
    </Card>
  );
}

const DRILL_LISTS: Array<[keyof LevelQueries, string]> = [
  ['slowest', 'Slowest'],
  ['longest_queued', 'Longest in queue'],
  ['most_input', 'Most data read'],
  ['most_cpu', 'Most CPU'],
  ['failed', 'Failed'],
  ['slower_than_original', 'Slower than originally'],
];
const DRILL_GROUPS: Array<[keyof LevelQueries, string]> = [
  ['by_resource_group', 'By resource group'],
  ['by_source', 'By source'],
  ['by_user', 'By user'],
  ['by_sql_group', 'By SQL group'],
  ['by_status', 'By status'],
];

/** The queries of one level to look into, for one run at a time. Every query is in events.csv. */
function DrillDown({ entries, level }: { entries: Entry[]; level: string }) {
  const [runKey, setRun] = useState(entries[0].key);
  const [view, setView] = useState<keyof LevelQueries>('slowest');
  const e = entries.find((x) => x.key === runKey) || entries[0];
  const q = e.levels.find((l) => l.name === level)?.queries || {};
  const isGroup = DRILL_GROUPS.some(([k]) => k === view);
  const rows = (q[view] || []) as Array<DrillQuery | DrillGroup>;
  return (
    <Card
      title="Drill down"
      hint={`level ${level}; every query is in events.csv`}
      actions={
        <div className="flex flex-wrap gap-2">
          {entries.length > 1 && (
            <Select aria-label="Run" value={e.key} onChange={(ev) => setRun(ev.target.value)}>
              {entries.map((x) => (
                <option key={x.key} value={x.key}>
                  {x.label}
                </option>
              ))}
            </Select>
          )}
          <Select aria-label="View" value={view} onChange={(ev) => setView(ev.target.value as keyof LevelQueries)}>
            {[...DRILL_LISTS, ...DRILL_GROUPS].map(([k, label]) => (
              <option key={k} value={k}>
                {label}
              </option>
            ))}
          </Select>
        </div>
      }
    >
      {!rows.length ? (
        <p className="text-xs text-muted">Nothing to show.</p>
      ) : isGroup ? (
        <Table
          head={['name', 'queries', 'failed', 'wall p50 / p95', 'queued p95', 'CPU', 'data read', 'cache hit']}
          rows={(rows as DrillGroup[]).map((g) => [
            <code className="font-mono">{g.name}</code>,
            num(g.queries),
            num(g.failed ?? 0),
            `${fmtTime(g.wall_p50_ms)} / ${fmtTime(g.wall_p95_ms)}`,
            fmtTime(g.queued_p95_ms),
            fmtTime(g.cpu_ms),
            fmtBytes(g.input_bytes),
            pct(g.cache_hit_ratio),
          ])}
        />
      ) : (
        <Table
          head={['query', 'at', 'group', 'source', 'status', 'wall', 'queued', 'CPU', 'data read', 'originally', 'slowdown']}
          rows={(rows as DrillQuery[]).map((r) => [
            <span className="font-mono text-[11px]" title={Array.isArray(r.query_ids) ? r.query_ids.join(', ') : String(r.query_ids || '')}>
              {shortId(r.key || '', 28)}
              {r.group && <span className="text-faint"> · {r.group}</span>}
            </span>,
            `${num(r.t, 1)} s`,
            r.resource_group || '–',
            r.source || r.user || '–',
            <span className={r.status === 'ok' ? '' : 'text-bad'} title={r.error_name}>
              {r.status || '–'}
            </span>,
            fmtTime(r.wall_ms),
            fmtTime(r.queued_ms),
            fmtTime(r.cpu_ms),
            fmtBytes(r.input_bytes),
            fmtTime(r.orig_wall_ms),
            r.wall_ratio !== undefined ? `${num(r.wall_ratio, 1)}x` : '–',
          ])}
        />
      )}
    </Card>
  );
}

function limitsText(lim?: Record<string, string | number>): string {
  if (!lim || !Object.keys(lim).length) return '–';
  const parts = [];
  if (lim.hardConcurrencyLimit !== undefined) parts.push(`run ≤${lim.hardConcurrencyLimit}`);
  if (lim.maxQueued !== undefined) parts.push(`queue ≤${lim.maxQueued}`);
  const mem = lim.softMemoryLimit || (lim.softMemoryLimitBytes ? fmtBytes(Number(lim.softMemoryLimitBytes)) : null);
  if (mem) parts.push(`mem ${mem}`);
  if (lim.schedulingPolicy) parts.push(String(lim.schedulingPolicy).toLowerCase());
  return parts.join(', ');
}
