import { useMemo, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { ArrowRight, ChevronRight, Clock, Code2, Cpu, Database, GitCompare, HardDrive, History, List, MemoryStick, Tag } from 'lucide-react';
import { QueryHistorySeries, RunSummary, SiteMeta, isLoadKind } from '../types';
import { fmtBytes, fmtTime, useJson } from '../utils';
import { usePageTitle } from '../export';
import { useEngineChoice } from '../components/EngineChoice';
import { reported } from '../releases';
import { SqlBlock } from '../components/SqlBlock';
import { useChartTheme } from '../ui/chartTheme';
import { Badge, Button, PageHeader, SegmentedControl, buttonClass, tableHeadClass } from '../ui/controls';
import { Delta } from '../ui/Delta';
import { EmptyState, Skeleton } from '../ui/states';
import { Arrow } from '../ui/Arrow';

type HistMetric = 'wall_ms' | 'cpu_ms' | 'input_bytes' | 'peak_memory_bytes';

const METRICS: Array<{ key: HistMetric; label: string; kind: 'time' | 'bytes'; series: 0 | 1 | 2 | 3; icon: typeof Clock }> = [
  { key: 'wall_ms', label: 'Wall time', kind: 'time', series: 0, icon: Clock },
  { key: 'cpu_ms', label: 'CPU time', kind: 'time', series: 1, icon: Cpu },
  { key: 'input_bytes', label: 'Input bytes', kind: 'bytes', series: 2, icon: HardDrive },
  { key: 'peak_memory_bytes', label: 'Peak memory', kind: 'bytes', series: 3, icon: MemoryStick },
];

/** Plan-change markers use the warn token so they read the same in both themes. */
const PLAN_CHANGE_COLOR = 'var(--ld-warn)';

export function QueryTimelinePage() {
  const { benchmark, query } = useParams();
  usePageTitle(benchmark && query ? `${benchmark} ${query}` : 'Query Details');
  const chart = useChartTheme();

  const { data: meta } = useJson<SiteMeta | null>('/data/meta.json', null);
  const { data: runs } = useJson<RunSummary[]>('/data/runs.json', []);
  const { data: historyMap, loading, error } = useJson<Record<string, QueryHistorySeries[]> | null>(
    benchmark ? `/data/query-history/${encodeURIComponent(benchmark)}.json` : null,
    null,
  );
  const [showSql, setShowSql] = useState(false);
  const { data: sqlMap, error: sqlError } = useJson<Record<string, string> | null>(
    showSql && benchmark ? `/data/benchmarks/${encodeURIComponent(benchmark)}/sql.json` : null,
    null,
  );
  const [wanted, setMetric] = useState<HistMetric>('wall_ms');

  const benchMeta = benchmark ? meta?.benchmarks?.[benchmark] : undefined;
  const qMeta = query ? benchMeta?.queries?.[query] : undefined;
  const allSeries = useMemo(() => (query && historyMap ? historyMap[query] || [] : []), [historyMap, query]);
  const { series: seriesList, label: engine, choice: engineChoice } = useEngineChoice(allSeries);
  const metrics = reported(METRICS, seriesList);
  const metric = metrics.some((m) => m.key === wanted) ? wanted : 'wall_ms';
  const benchRuns = useMemo(() => runs.filter((r) => r.benchmark_id === benchmark && !isLoadKind(r.kind)), [runs, benchmark]);
  const activeMetric = METRICS.find((m) => m.key === metric) || METRICS[0];
  const color = chart.series[activeMetric.series];
  const fmtVal = (v?: number | null) => (activeMetric.kind === 'time' ? fmtTime(v) : fmtBytes(v));
  const canonicalSql = query ? sqlMap?.[query] : undefined;
  const benchHref = `/benchmarks/${encodeURIComponent(benchmark || '')}`;

  return (
    <div className="space-y-6">
      {/* Breadcrumb & title */}
      <div className="space-y-3">
        <nav aria-label="Breadcrumb" className="flex flex-wrap items-center gap-1 text-xs text-muted min-w-0">
          <Link to="/benchmarks" className="hover:text-fg transition-colors">
            Benchmarks
          </Link>
          <ChevronRight className="w-3 h-3 text-faint shrink-0" aria-hidden />
          <Link to={benchHref} className="hover:text-fg transition-colors truncate">
            {benchMeta?.title || benchmark}
          </Link>
          <ChevronRight className="w-3 h-3 text-faint shrink-0" aria-hidden />
          <span className="font-mono text-fg break-all" aria-current="page">
            {query}
          </span>
        </nav>

        <PageHeader
          icon={<History />}
          title={<span className="font-mono break-all">{query}</span>}
          actions={
            <Button variant="secondary" aria-pressed={showSql} onClick={() => setShowSql((v) => !v)}>
              <Code2 className="w-3.5 h-3.5" />
              {showSql ? 'Hide canonical SQL' : 'View canonical SQL'}
            </Button>
          }
        >
          <div className="mt-2">
            <Link to={benchHref} className="inline-flex rounded-md hover:opacity-80 transition-opacity">
              <Badge tone="accent" icon={<Database className="w-3 h-3" />}>
                {benchMeta?.title || benchmark}
              </Badge>
            </Link>
          </div>
        </PageHeader>
      </div>

      {/* What this query examines */}
      <section className="ld-card p-4 sm:p-5 space-y-3" aria-labelledby="q-about">
        <h2 id="q-about" className="text-sm font-semibold text-fg">
          What this query examines
        </h2>
        <p className="text-sm text-fg-2 leading-relaxed">
          {qMeta?.about || 'No plain-English description recorded for this query.'}
        </p>
        {qMeta?.tags && qMeta.tags.length > 0 && (
          <ul className="flex flex-wrap gap-1.5 pt-0.5">
            {qMeta.tags.map((t) => (
              <li key={t} className="min-w-0 max-w-full">
                <Link
                  to={`${benchHref}?tag=${encodeURIComponent(t)}`}
                  title={meta?.tags?.[t] || t}
                  className="inline-flex items-center gap-1.5 max-w-full h-6 px-2 rounded-md bg-raised text-xs text-fg-2 ring-1 ring-inset ring-line hover:text-fg hover:ring-line-strong transition-colors"
                >
                  <Tag className="w-3 h-3 text-faint shrink-0" aria-hidden />
                  <span className="font-medium shrink-0">{t}</span>
                  {meta?.tags?.[t] && <span className="text-faint hidden sm:inline truncate">{meta.tags[t]}</span>}
                </Link>
              </li>
            ))}
          </ul>
        )}
        {benchMeta?.short && (
          <p className="pt-3 border-t border-line text-xs text-muted leading-relaxed">
            Part of{' '}
            <Link to={benchHref} className="text-accent-text hover:underline font-medium">
              {benchMeta.title}
            </Link>
            : {benchMeta.short}
          </p>
        )}
      </section>

      {/* Canonical SQL */}
      {showSql && (
        <section className="ld-card p-4 sm:p-5 space-y-3 animate-fade-in" aria-labelledby="q-sql">
          <h2 id="q-sql" className="text-sm font-semibold text-fg">
            Canonical SQL
          </h2>
          {!sqlMap && !sqlError ? (
            <Skeleton className="h-40 w-full" />
          ) : canonicalSql ? (
            <SqlBlock sql={canonicalSql} maxHeight="max-h-[480px]" />
          ) : (
            <p className="text-[13px] text-muted py-2">Canonical SQL not available for this query.</p>
          )}
        </section>
      )}

      {/* Release history */}
      <section className="space-y-4" aria-labelledby="q-history">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 id="q-history" className="text-base font-semibold text-fg">
            Performance across official releases
          </h2>
          {engineChoice}
          <div className="ld-scroll-x max-w-full">
            <SegmentedControl
              ariaLabel="Metric"
              value={metric}
              onChange={setMetric}
              options={metrics.map(({ key, label, icon: Icon }) => ({ value: key, label, icon: <Icon className="w-3.5 h-3.5" /> }))}
            />
          </div>
        </div>

        {loading ? (
          <div className="ld-card p-5 space-y-4">
            <Skeleton className="h-4 w-40" />
            <Skeleton className="h-3 w-72 max-w-full" />
            <Skeleton className="h-60 w-full" />
          </div>
        ) : error || seriesList.length === 0 ? (
          <div className="ld-card">
            <EmptyState title={`No release history yet for ${benchmark} ${query}`}>
              Publish official release runs for <code className="font-mono text-fg">{benchmark}</code> to track this
              query across Trino versions.
            </EmptyState>
          </div>
        ) : (
          <div className="space-y-4">
            {seriesList.map((s) => {
              const first = s.points[0];
              const last = s.points[s.points.length - 1];
              const firstVal = first?.[metric];
              const lastVal = last?.[metric];
              const change = firstVal && lastVal ? lastVal / firstVal : null;
              const enriched = s.points.map((p, i) => ({
                ...p,
                planChanged: i > 0 && Boolean(p.plan_hash && s.points[i - 1].plan_hash && p.plan_hash !== s.points[i - 1].plan_hash),
              }));

              return (
                <article key={`${s.fingerprint}-${s.sf}-${s.layout}`} className="ld-card p-4 sm:p-5 space-y-4 min-w-0">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div className="flex items-center gap-2 flex-wrap">
                        <h3 className="text-[15px] font-semibold text-fg">SF{s.sf}</h3>
                        <Badge>{s.layout}</Badge>
                        <span className="text-xs text-muted">{s.profile || s.machine}</span>
                      </div>
                      <div className="text-xs text-faint mt-1 flex flex-wrap items-center gap-x-1.5 gap-y-0.5">
                        <span className="tabular-nums">{s.points.length} releases</span>
                        <span aria-hidden>·</span>
                        <span className="tabular-nums inline-flex items-center gap-1">
                          {engine} {first.version} <Arrow /> {last.version}
                        </span>
                        <span aria-hidden>·</span>
                        <span className="inline-flex items-center gap-1.5">
                          <span className="w-2 h-2 rounded-full bg-warn shrink-0" aria-hidden />
                          amber dots indicate a query plan change
                        </span>
                      </div>
                    </div>
                    <div className="shrink-0 flex flex-col items-end gap-1">
                      <Delta ratio={change} size="xl" />
                      <div className="text-xs text-faint tabular-nums inline-flex items-center gap-1 whitespace-nowrap">
                        {fmtVal(firstVal)} <Arrow /> {fmtVal(lastVal)}
                      </div>
                    </div>
                  </div>

                  <div className="h-60 w-full -ml-1">
                    <ResponsiveContainer width="100%" height="100%">
                      <LineChart data={enriched} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
                        <CartesianGrid stroke={chart.grid} vertical={false} />
                        <XAxis
                          dataKey="version"
                          stroke={chart.grid}
                          tick={chart.tick}
                          tickLine={false}
                          axisLine={{ stroke: chart.grid }}
                          interval="preserveStartEnd"
                          minTickGap={8}
                        />
                        <YAxis
                          stroke={chart.grid}
                          tick={chart.tick}
                          tickLine={false}
                          axisLine={false}
                          width={64}
                          tickFormatter={(v) => fmtVal(Number(v))}
                        />
                        <Tooltip
                          contentStyle={chart.tooltip}
                          labelStyle={chart.tooltipLabel}
                          itemStyle={chart.tooltipItem}
                          cursor={{ stroke: chart.ref, strokeDasharray: '3 3' }}
                          formatter={(v) => [v == null ? '–' : fmtVal(Number(v)), activeMetric.label]}
                          labelFormatter={(v) => `${engine} ${v}`}
                        />
                        <Line
                          type="monotone"
                          dataKey={metric}
                          stroke={color}
                          strokeWidth={2}
                          isAnimationActive={false}
                          activeDot={{ r: 5, fill: color, stroke: chart.tooltipBg, strokeWidth: 2 }}
                          dot={(props: { cx?: number; cy?: number; payload?: (typeof enriched)[number] }) => {
                            if (props.cx == null || props.cy == null) return <g key={`empty-${props.payload?.version}`} />;
                            const ch = props.payload?.planChanged;
                            return (
                              <circle
                                key={`dot-${props.payload?.version}`}
                                cx={props.cx}
                                cy={props.cy}
                                r={ch ? 5 : 3}
                                fill={ch ? PLAN_CHANGE_COLOR : chart.tooltipBg}
                                stroke={ch ? chart.tooltipBg : color}
                                strokeWidth={1.5}
                              />
                            );
                          }}
                        />
                      </LineChart>
                    </ResponsiveContainer>
                  </div>

                  <div className="overflow-x-auto rounded-lg border border-line">
                    <table className="w-full min-w-[560px] text-left text-[13px]">
                      <thead className={tableHeadClass}>
                        <tr className="text-muted">
                          <th scope="col" className="px-3 h-9 font-medium">{engine}</th>
                          <th scope="col" className="px-3 h-9 font-medium text-right">Wall</th>
                          <th scope="col" className="px-3 h-9 font-medium text-right">CPU</th>
                          <th scope="col" className="px-3 h-9 font-medium text-right">Input</th>
                          <th scope="col" className="px-3 h-9 font-medium">Plan</th>
                          <th scope="col" className="px-3 h-9 font-medium text-right">
                            <span className="sr-only">Actions</span>
                          </th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-line">
                        {enriched.map((p, i) => {
                          const prev = i > 0 ? enriched[i - 1] : null;
                          return (
                            <tr key={p.version} className="hover:bg-raised/50 transition-colors">
                              <td className="px-3 py-2 font-medium text-fg tabular-nums">{p.version}</td>
                              <td className="px-3 py-2 text-right text-fg">{fmtTime(p.wall_ms)}</td>
                              <td className="px-3 py-2 text-right text-fg-2">{fmtTime(p.cpu_ms)}</td>
                              <td className="px-3 py-2 text-right text-fg-2">{fmtBytes(p.input_bytes)}</td>
                              <td className="px-3 py-2">
                                {p.planChanged ? (
                                  <Badge tone="warn">Changed</Badge>
                                ) : (
                                  <span className="font-mono text-[12px] text-faint" title={p.plan_hash || undefined}>
                                    {p.plan_hash ? p.plan_hash.slice(0, 8) : '–'}
                                  </span>
                                )}
                              </td>
                              <td className="px-3 py-1.5 text-right whitespace-nowrap">
                                <div className="inline-flex items-center gap-0.5">
                                  {prev && (
                                    <Link
                                      to={`/compare?a=${encodeURIComponent(prev.run_id)}&ca=${encodeURIComponent(
                                        prev.config_id || `trino-${prev.version}`,
                                      )}&b=${encodeURIComponent(p.run_id)}&cb=${encodeURIComponent(
                                        p.config_id || `trino-${p.version}`,
                                      )}&q=${encodeURIComponent(query || '')}`}
                                      className={buttonClass('ghost', 'sm', 'tabular-nums')}
                                    >
                                      <GitCompare className="w-3.5 h-3.5" /> vs {prev.version}
                                    </Link>
                                  )}
                                  <Link
                                    to={`/runs/${encodeURIComponent(p.run_id)}?q=${encodeURIComponent(query || '')}`}
                                    className={buttonClass('ghost', 'sm')}
                                  >
                                    Run <ArrowRight className="w-3.5 h-3.5" />
                                  </Link>
                                </div>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </section>

      {/* All published runs for this benchmark */}
      {benchRuns.length > 0 && (
        <section className="ld-card overflow-hidden" aria-labelledby="q-runs">
          <div className="flex items-center justify-between gap-3 px-4 py-3 border-b border-line">
            <h2 id="q-runs" className="text-sm font-semibold text-fg flex items-center gap-2 min-w-0">
              <List className="w-3.5 h-3.5 text-muted shrink-0" />
              <span className="truncate">Published runs including {benchMeta?.title || benchmark}</span>
            </h2>
            <span className="text-xs text-faint tabular-nums shrink-0">{benchRuns.length} runs</span>
          </div>
          <ul className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-1 p-1.5">
            {benchRuns.slice(0, 9).map((r) => (
              <li key={r.run_id} className="min-w-0">
                <Link
                  to={`/runs/${encodeURIComponent(r.run_id)}?q=${encodeURIComponent(query || '')}`}
                  className="block h-full px-3 py-2.5 rounded-lg hover:bg-raised/60 transition-colors"
                >
                  <div className="flex items-center justify-between gap-2 min-w-0">
                    <span className="text-[13px] font-medium text-fg truncate">{r.name}</span>
                    <Delta ratio={r.geomean} size="sm" className="shrink-0" />
                  </div>
                  <div className="text-xs text-faint mt-1 flex items-center gap-1.5 min-w-0">
                    <span className="shrink-0">SF{r.scale_factor}</span>
                    <span aria-hidden>·</span>
                    <span className="truncate">{r.layout}</span>
                    <span className="ml-auto shrink-0 tabular-nums">{(r.started_at || '').slice(0, 10)}</span>
                  </div>
                </Link>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
