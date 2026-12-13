import { ReactNode, useMemo, useState } from 'react';
import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { Download } from 'lucide-react';
import { ConfigDiffRow, DrillGroup, DrillQuery, LevelQueries, LoadAnalysis, LoadEntry, LoadLevel, Latency } from '../types';
import { attributeRows, change, COMPARE_METRICS, highlights, pathNum, Unit } from '../loadCompare';
import { fmtBytes, fmtTime } from '../utils';
import { useChartTheme } from '../ui/chartTheme';
import { Badge, Select, shortId, tableHeadClass } from '../ui/controls';

/** One load test or replay, or several runs of the same workload side by side (one line / row per run and
 * configuration). Everything comes from each run's load.json (src/ldbench/report/loadreport.py `analysis`). */

export interface LoadSource {
  analysis: LoadAnalysis;
  basePath: string;
}

interface Entry extends LoadEntry {
  key: string;
  basePath: string;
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
  return sources.flatMap((s) =>
    s.analysis.entries.map((e) => ({
      ...e,
      basePath: s.basePath,
      key: `${e.run_id}/${e.config_id}`,
      label: multi ? `${shortRun(e.run_id)} ${runTag(e)}` : e.label,
    })),
  );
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
  series: Array<{ name: string; data: Array<{ x: number; y: number | null | undefined }> }>;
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
                stroke={colors[i % colors.length]} dot={s.data.length <= 8} strokeWidth={1.6} type={stepped ? 'stepAfter' : 'monotone'} isAnimationActive={false} />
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
  const diff = sources.length > 1 ? profileDiff(entries) : sources[0]?.analysis.profile_diff || [];
  const isReplay = kind === 'replay';

  if (!entries.length) return <div className="ld-card p-6 text-sm text-muted">This run has no load results.</div>;

  const levelRows = entries.map((e) => {
    const s = at(e)?.summary;
    const cl = (s?.cluster || {}) as Record<string, number>;
    return [
      <span title={e.key}>{e.label}</span>,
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
      data: e.levels
        .filter((l) => !isReplay || (l.multiplier ?? 1) === 1)
        .map((l) => ({ x: xOf(l), y: pick(l) }))
        .sort((a, b) => a.x - b.x),
    }));
  const tl = (pick: (p: Record<string, number | null | undefined>) => number | null | undefined, src: 'telemetry' | 'latency' = 'telemetry') =>
    entries.map((e) => ({
      name: e.label,
      data: ((at(e)?.timeline?.[src] || []) as unknown as Array<Record<string, number | null | undefined>>).map((p) => ({ x: p.t as number, y: pick(p) })),
    }));
  const gseries = (key: 'running' | 'queued') =>
    entries
      .filter((e) => at(e)?.timeline?.groups?.[group || ''])
      .map((e) => ({ name: e.label, data: (at(e)!.timeline!.groups[group!] || []).map((p) => ({ x: p.t, y: p[key] })) }));
  const topGroups = [...new Set(entries.flatMap((e, i) => e.sql_groups.slice(0, i === 0 ? 15 : 5).map((g) => g.group)))];

  return (
    <div className="space-y-5">
      {new Set(sources.map((x) => x.analysis.workload_id)).size > 1 && (
        <div className="ld-card p-3 text-xs text-warn">
          These runs did different work (another window, filters or levels): levels with the same name are compared, but the
          queries behind them differ.
        </div>
      )}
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
        <div className="text-xs text-muted pt-1">Seconds from the start of the level{entries.length > 1 ? ', one line per run' : ''}.</div>
        <h3 className="text-xs font-semibold text-fg-2 pt-1">Throughput and latency</h3>
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
          <SeriesChart title="Queries finished per second" series={tl((p) => p.qps, 'latency')} />
          {entries.length === 1 ? (
            <SeriesChart
              title="Queries started and finished per second"
              series={[
                { name: 'started', data: (at(entries[0])?.timeline?.latency || []).map((p) => ({ x: p.t, y: p.started_qps })) },
                { name: 'finished', data: (at(entries[0])?.timeline?.latency || []).map((p) => ({ x: p.t, y: p.qps })) },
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
          {entries.length === 1 ? (
            <SeriesChart
              title="Read from cache and from storage (cluster)"
              yFormat={(v) => bps(v)}
              series={[
                { name: 'cache', data: (at(entries[0])?.timeline?.telemetry || []).map((p) => ({ x: p.t, y: p.cache_read_bps })) },
                { name: 'storage', data: (at(entries[0])?.timeline?.telemetry || []).map((p) => ({ x: p.t, y: p.external_read_bps })) },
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

      {isReplay && entries.some((e) => at(e)?.compare) && (
        <Card title="Compared with the original executions" hint="the same queries as recorded in the audit table">
          <Table
            head={['run', 'matched', 'wall ratio p50 / p95', '2x slower', 'newly failing', 'failing then and now', 'rows differ', 'other group', 'note']}
            rows={entries.map((e) => {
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
          {entries[0]?.skipped && Object.keys(entries[0].skipped).length > 0 && (
            <p className="text-xs text-muted">
              Not replayed:{' '}
              {Object.entries(entries[0].skipped)
                .map(([k, v]) => `${k} ${v}`)
                .join(', ')}
            </p>
          )}
        </Card>
      )}

      {level && entries.some((e) => at(e)?.queries) && <DrillDown entries={entries} level={level} />}

      {topGroups.length > 0 && (
        <Card title={isReplay ? 'SQL groups with the most CPU' : 'Queries with the most CPU'} hint={isReplay ? 'statements that differ only in literals are one group' : undefined}>
          <Table
            head={[isReplay ? 'group' : 'query', ...entries.map((e) => e.label), ...(isReplay ? ['template'] : [])]}
            rows={topGroups.map((gid) => [
              <code className="font-mono">{gid}</code>,
              ...entries.map((e) => {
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
            head={['field', ...entries.map((e) => e.label)]}
            rows={diff.slice(0, 120).map((d) => [<code className="font-mono text-[11px]">{d.key}</code>, ...entries.map((e) => String(d.values[e.label] ?? '–').slice(0, 80))])}
          />
        </Card>
      )}

      <Card title="Cluster and notes">
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          {entries.map((e) => {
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
                  {['load.json', 'events.csv', 'telemetry.csv', 'resource_groups.csv', 'sql_groups.csv', 'result.json'].map((f) => (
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
function ChangesCard({ entries, level }: { entries: Entry[]; level: string }) {
  const [all, setAll] = useState(false);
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
      actions={<button className="text-xs text-accent-text hover:underline" onClick={() => setAll(!all)}>{all ? 'Largest changes' : 'Every metric'}</button>}>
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
