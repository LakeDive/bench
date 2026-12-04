import { ReactNode, useMemo, useState } from 'react';
import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { Download } from 'lucide-react';
import { ConfigDiffRow, LoadAnalysis, LoadEntry, LoadLevel, Latency } from '../types';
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

function entriesOf(sources: LoadSource[]): Entry[] {
  const multi = sources.length > 1;
  return sources.flatMap((s) =>
    s.analysis.entries.map((e) => ({
      ...e,
      basePath: s.basePath,
      key: `${e.run_id}/${e.config_id}`,
      label: multi ? `${shortRun(e.run_id)} ${e.labels?.length ? e.labels.join('+') : e.config_id}` : e.label,
    })),
  );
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
      data: ((at(e)?.timeline?.[src] || []) as Array<Record<string, number | null | undefined>>).map((p) => ({ x: p.t as number, y: pick(p) })),
    }));
  const gseries = (key: 'running' | 'queued') =>
    entries
      .filter((e) => at(e)?.timeline?.groups?.[group || ''])
      .map((e) => ({ name: e.label, data: (at(e)!.timeline!.groups[group!] || []).map((p) => ({ x: p.t, y: p[key] })) }));
  const topGroups = [...new Set(entries.flatMap((e, i) => e.sql_groups.slice(0, i === 0 ? 15 : 5).map((g) => g.group)))];

  return (
    <div className="space-y-5">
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
        hint={entries.length > 1 ? 'one row per run and configuration' : undefined}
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
          head={['run', 'executions', 'ok', 'QPS', 'p50 [95% CI]', 'p95 [95% CI]', 'p99', 'queued p95', 'lag p95', 'peak run / queue', 'CPU', 'heap', 'GC', 'spill']}
          rows={levelRows}
        />
        {verdicts.length > 0 && (
          <ul className="text-xs text-warn space-y-1 list-disc pl-5">
            {verdicts.map((v) => (
              <li key={v}>{v}</li>
            ))}
          </ul>
        )}
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4 pt-2">
          <SeriesChart title="Running queries" series={tl((p) => p.running)} />
          <SeriesChart title="Queued queries" series={tl((p) => p.queued)} />
          <SeriesChart title="CPU load (mean of nodes)" yFormat={(v) => pct(v)} series={tl((p) => p.cpu)} />
          <SeriesChart title="Heap used (max node)" yFormat={(v) => pct(v)} series={tl((p) => p.heap)} />
          <SeriesChart title="Completed queries per minute" series={tl((p) => p.done, 'latency')} />
          <SeriesChart title="p95 wall time" yFormat={(v) => fmtTime(v)} series={tl((p) => p.p95, 'latency')} />
        </div>
      </Card>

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
