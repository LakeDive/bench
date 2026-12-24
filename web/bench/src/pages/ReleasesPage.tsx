import { useMemo, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import {
  ResponsiveContainer,
  AreaChart,
  Area,
  XAxis,
  YAxis,
  Tooltip,
  CartesianGrid,
  ReferenceLine,
} from 'recharts';
import { RequestLink } from '../components/RequestLink';
import { Activity, ArrowRight, CheckCircle2, Clock, Columns2, Cpu, GitPullRequest, HardDrive, Layers, MemoryStick, Search, Zap } from 'lucide-react';
import { CommunityRun, ReleasePoint, ReleaseSeries, SiteIndex } from '../types';
import { fmtBytes, fmtDelta, fmtTime, makeAxisBytesFormatter, makeAxisTimeFormatter, useJson } from '../utils';
import { usePageTitle } from '../export';
import { useEngineChoice } from '../components/EngineChoice';
import { isTrino } from '../loadCompare';
import { reported, versionRange } from '../releases';
import { useChartTheme } from '../ui/chartTheme';
import { Badge, Checkbox, chipClass, Select, SegmentedControl, SortHeader, buttonClass, tableHeadClass } from '../ui/controls';
import { Delta, DeltaBar, deltaRange } from '../ui/Delta';
import { Sparkline } from '../ui/Sparkline';
import { EmptyState, ErrorState, Skeleton, SkeletonRows } from '../ui/states';
import { Arrow } from '../ui/Arrow';

type MetricKey = 'total_ms' | 'cpu_ms' | 'input_bytes' | 'peak_memory_bytes';
type SortKey = 'suite' | 'latest' | 'change' | 'step';

const METRICS: Array<{ key: MetricKey; label: string; kind: 'time' | 'bytes'; series: 0 | 1 | 2 | 3; icon: typeof Clock }> = [
  { key: 'total_ms', label: 'Wall time', kind: 'time', series: 0, icon: Clock },
  { key: 'cpu_ms', label: 'CPU time', kind: 'time', series: 1, icon: Cpu },
  { key: 'input_bytes', label: 'Input bytes', kind: 'bytes', series: 2, icon: HardDrive },
  { key: 'peak_memory_bytes', label: 'Peak memory', kind: 'bytes', series: 3, icon: MemoryStick },
];

const seriesKey = (s: ReleaseSeries) => `${s.fingerprint}-${s.benchmark_id}-${s.scale_factor}-${s.layout}`;
const anchorId = (s: ReleaseSeries) => `trend-${seriesKey(s)}`.replace(/[^a-zA-Z0-9_-]/g, '_');
const cfgOf = (p: ReleasePoint) => p.config_id || `trino-${p.version}`;
const compareHref = (a: ReleasePoint, b: ReleasePoint) =>
  `/compare?a=${encodeURIComponent(a.run_id)}&ca=${encodeURIComponent(cfgOf(a))}&b=${encodeURIComponent(b.run_id)}&cb=${encodeURIComponent(cfgOf(b))}`;

interface SeriesStats {
  s: ReleaseSeries;
  first: ReleasePoint;
  last: ReleasePoint;
  firstVal: number | null;
  lastVal: number | null;
  change: number | null;
  best: ReleasePoint | null;
  step: { from: ReleasePoint; to: ReleasePoint; ratio: number } | null;
  values: Array<number | null>;
}

function statsFor(s: ReleaseSeries, metric: MetricKey): SeriesStats | null {
  if (!s.points.length) return null;
  const first = s.points[0];
  const last = s.points[s.points.length - 1];
  const firstWithVal = s.points.find((p) => p[metric] != null && p[metric]! > 0);
  const firstVal = firstWithVal?.[metric] ?? null;
  const lastVal = last[metric] ?? null;
  let best: ReleasePoint | null = null;
  let step: SeriesStats['step'] = null;
  for (let i = 0; i < s.points.length; i++) {
    const p = s.points[i];
    const v = p[metric];
    if (v != null && v > 0 && (best == null || v < (best[metric] ?? Infinity))) best = p;
    if (i > 0) {
      const a = s.points[i - 1][metric];
      if (a && v && a > 0) {
        const r = v / a;
        if (!step || Math.abs(Math.log(r)) > Math.abs(Math.log(step.ratio))) step = { from: s.points[i - 1], to: p, ratio: r };
      }
    }
  }
  return {
    s,
    first,
    last,
    firstVal,
    lastVal,
    change: firstVal && lastVal ? lastVal / firstVal : null,
    best,
    step,
    values: s.points.map((p) => p[metric] ?? null),
  };
}

export function ReleasesPage() {
  usePageTitle('Releases');
  const navigate = useNavigate();
  const chart = useChartTheme();
  const { data: index } = useJson<SiteIndex | null>('/data/index.json', null);
  const { data: allSeries, loading, error } = useJson<ReleaseSeries[]>('/data/releases.json', []);
  const { series, engine: engineId, label: engine, choice: engineChoice } = useEngineChoice(allSeries);
  const { data: community, loading: communityLoading } = useJson<CommunityRun[]>('/data/community.json', []);
  const [params, setParams] = useSearchParams();
  const [sort, setSort] = useState<{ key: SortKey; desc: boolean }>({ key: 'suite', desc: false });

  const selectedBench = params.get('bench') || 'all';
  const selectedSf = params.get('sf') || 'all';
  const selectedLayout = params.get('layout') || 'all';
  const normalized = params.get('norm') === '1';
  const metricParam = params.get('m') as MetricKey | null;
  const metrics = reported(METRICS, series);
  const metric: MetricKey = metrics.some((m) => m.key === metricParam) ? metricParam! : 'total_ms';

  const set = (patch: Record<string, string | null>) => {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(patch)) {
      if (v === null || v === '' || v === 'all') next.delete(k);
      else next.set(k, v);
    }
    setParams(next, { replace: true });
  };
  const setSelectedBench = (v: string) => set({ bench: v });
  const setSelectedSf = (v: string) => set({ sf: v });
  const setSelectedLayout = (v: string) => set({ layout: v });
  const setMetric = (v: MetricKey) => set({ m: v === 'total_ms' ? null : v });

  const benchmarks = useMemo(() => [...new Set(series.map((s) => s.benchmark))], [series]);
  const scaleFactors = useMemo(
    () => [...new Set(series.map((s) => String(s.scale_factor)))].sort((a, b) => Number(a) - Number(b)),
    [series],
  );
  const layouts = useMemo(() => [...new Set(series.map((s) => s.layout))].sort(), [series]);

  const filteredSeries = useMemo(
    () =>
      series.filter(
        (s) =>
          (selectedBench === 'all' || s.benchmark === selectedBench) &&
          (selectedSf === 'all' || String(s.scale_factor) === selectedSf) &&
          (selectedLayout === 'all' || s.layout === selectedLayout),
      ),
    [series, selectedBench, selectedSf, selectedLayout],
  );

  // Detect largest single-step version-to-version jumps (>= 5%)
  const versionJumps = useMemo(() => {
    const jumps: Array<{
      benchmark: string;
      sf: string | number;
      layout: string;
      fromV: number | string;
      toV: number | string;
      ratio: number;
      fromRun: string;
      toRun: string;
      fromCfg: string;
      toCfg: string;
    }> = [];
    for (const s of filteredSeries) {
      for (let i = 1; i < s.points.length; i++) {
        const a = s.points[i - 1];
        const b = s.points[i];
        const va = a[metric];
        const vb = b[metric];
        if (va && vb && va > 0) {
          const r = vb / va;
          if (Math.abs(r - 1) >= 0.05) {
            jumps.push({
              benchmark: s.benchmark,
              sf: s.scale_factor,
              layout: s.layout,
              fromV: a.version,
              toV: b.version,
              ratio: r,
              fromRun: a.run_id,
              toRun: b.run_id,
              fromCfg: a.config_id || `trino-${a.version}`,
              toCfg: b.config_id || `trino-${b.version}`,
            });
          }
        }
      }
    }
    jumps.sort((x, y) => Math.abs(Math.log(y.ratio)) - Math.abs(Math.log(x.ratio)));
    return jumps.slice(0, 4);
  }, [filteredSeries, metric]);

  const activeMetric = METRICS.find((m) => m.key === metric) || METRICS[0];
  const color = chart.series[activeMetric.series];
  const fmtVal = (v: number | null | undefined) => (activeMetric.kind === 'time' ? fmtTime(v) : fmtBytes(v));
  const topCommunity = useMemo(() => community.slice(0, 4), [community]);

  const rows = useMemo(() => {
    const xs = filteredSeries.map((s) => statsFor(s, metric)).filter((x): x is SeriesStats => x != null);
    const dir = sort.desc ? -1 : 1;
    const num = (v: number | null | undefined) => (v == null ? Infinity : v);
    xs.sort((a, b) => {
      if (sort.key === 'latest') return dir * (num(a.lastVal) - num(b.lastVal));
      if (sort.key === 'change') return dir * (num(a.change) - num(b.change));
      if (sort.key === 'step') return dir * (num(a.step?.ratio) - num(b.step?.ratio));
      return (
        dir *
        (a.s.benchmark.localeCompare(b.s.benchmark) ||
          Number(a.s.scale_factor) - Number(b.s.scale_factor) ||
          a.s.layout.localeCompare(b.s.layout))
      );
    });
    return xs;
  }, [filteredSeries, metric, sort]);

  const toneColor = (ratio: number | null) => {
    const t = fmtDelta(ratio).tone;
    return t === 'good' ? chart.good : t === 'bad' ? chart.bad : undefined;
  };
  const barRange = useMemo(() => deltaRange(rows.map((r) => r.change)), [rows]);

  const toggleSort = (key: SortKey) =>
    setSort((cur) => (cur.key === key ? { key, desc: !cur.desc } : { key, desc: false }));

  const versions = useMemo(() => [...new Set(series.flatMap((s) => s.points.map((p) => p.version)))], [series]);
  const versionsRange = useMemo(() => versionRange(versions), [versions]);

  const stats: Array<{ label: string; value: number | string | undefined; hint?: string; icon: typeof Layers }> = [
    { label: 'Versions tracked', value: loading || error ? index?.stats.releases : versions.length, hint: versionsRange ? `${engine} ${versionsRange[0]} to ${versionsRange[1]}` : undefined, icon: Layers },
    { label: 'Verified runs', value: index?.stats.verified, hint: index ? `of ${index.stats.runs} published` : undefined, icon: CheckCircle2 },
    {
      label: 'Community runs',
      value: index?.stats.community,
      hint: index ? (index.stats.community_prs ? `${index.stats.community_prs} upstream PRs` : 'PR and branch builds') : undefined,
      icon: GitPullRequest,
    },
    { label: 'Query diffs', value: index?.stats.queries, hint: 'per-query comparisons', icon: Activity },
  ];

  return (
    <div className="space-y-6 sm:space-y-8">
      {/* Hero + KPI strip */}
      <section className="ld-hero overflow-hidden">
        <div aria-hidden className="pointer-events-none absolute inset-0 ld-grid-bg opacity-45" />
        <div className="relative px-5 sm:px-7 pt-5 sm:pt-7 pb-5 flex flex-col lg:flex-row lg:items-end justify-between gap-5">
          <div className="max-w-2xl">
            <div className="mb-2.5 flex items-center gap-2">
              <Badge tone="accent">Official engine version benchmarks</Badge>
              {versionsRange && (
                <span className="text-xs text-muted tabular-nums">
                  {engine} {versionsRange[0]}–{versionsRange[1]}
                </span>
              )}
            </div>
            <h1 className="text-[24px] sm:text-[32px] leading-[1.12] font-semibold tracking-[-0.025em] text-fg">
              {engineId || !loading ? engine : <span className="invisible">{engine}</span>} performance &amp; resource trends
            </h1>
            <p className="text-sm text-muted mt-2 leading-relaxed">
              Reproducible benchmarks on shared Apache Iceberg tables — tracking{' '}
              {isTrino({ engine: engineId })
                ? 'wall time, CPU seconds, peak memory, storage I/O, query plans, and official answer validation'
                : (series.length ? metrics : METRICS.slice(0, 1)).map((m) => m.label.replace(/^[A-Z](?=[a-z])/, (c) => c.toLowerCase())).join(', ')}
              . Working on Trino? Benchmark your own branch or pull request against its base on the shared runners.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2 shrink-0">
            <RequestLink className={buttonClass('primary', 'md')}>
              <GitPullRequest className="w-3.5 h-3.5" aria-hidden /> Benchmark your PR
            </RequestLink>
            <Link to="/compare" className={buttonClass('secondary', 'md')}>
              <Columns2 className="w-3.5 h-3.5" aria-hidden /> Compare runs
            </Link>
            <Link to="/explore" className={buttonClass('secondary', 'md')}>
              <Search className="w-3.5 h-3.5" aria-hidden /> Explore queries
            </Link>
          </div>
        </div>

        <dl className="relative grid grid-cols-2 lg:grid-cols-4 border-t border-line divide-y lg:divide-y-0 divide-x divide-line bg-surface-2/60">
          {stats.map((st) => {
            const Icon = st.icon;
            return (
              <div key={st.label} className="px-4 sm:px-6 py-3 sm:py-3.5 min-w-0">
                <dt className="flex items-center gap-1.5 text-xs text-muted truncate">
                  <Icon className="w-3.5 h-3.5 text-accent-text shrink-0" aria-hidden />
                  <span className="truncate">{st.label}</span>
                </dt>
                <dd className="mt-1 flex items-baseline gap-2 min-w-0">
                  <span className="text-xl sm:text-[24px] font-semibold tracking-tight text-fg tabular-nums">
                    {st.value == null ? <Skeleton className="h-6 w-14 mt-1" /> : Number(st.value).toLocaleString()}
                  </span>
                  {st.hint && <span className="hidden sm:inline text-[11px] text-faint truncate">{st.hint}</span>}
                </dd>
              </div>
            );
          })}
        </dl>
      </section>

      {/* Filter & metric controls */}
      <section className="space-y-4 sm:space-y-5" aria-label="Release trends">
        <div className="ld-card p-3 space-y-2.5">
          <div className="flex flex-col gap-2.5 lg:flex-row lg:items-center lg:justify-between">
            <Select value={selectedBench} onChange={(e) => setSelectedBench(e.target.value)} aria-label="Benchmark" className="sm:hidden w-full">
              <option value="all">All benchmarks</option>
              {benchmarks.map((b) => (
                <option key={b} value={b}>
                  {b}
                </option>
              ))}
            </Select>
            <div className="hidden sm:flex flex-wrap items-center gap-1.5" role="group" aria-label="Benchmark">
              <button type="button" aria-pressed={selectedBench === 'all'} onClick={() => setSelectedBench('all')} className={chipClass(selectedBench === 'all', 'shrink-0')}>
                All benchmarks
              </button>
              {benchmarks.map((b) => (
                <button key={b} type="button" aria-pressed={selectedBench === b} onClick={() => setSelectedBench(b)} className={chipClass(selectedBench === b, 'shrink-0')}>
                  {b}
                </button>
              ))}
            </div>
            <div className="flex flex-wrap items-center gap-2 shrink-0">
              {engineChoice}
              {scaleFactors.length > 1 && (
                <Select value={selectedSf} onChange={(e) => setSelectedSf(e.target.value)} aria-label="Scale factor">
                  <option value="all">All scale factors</option>
                  {scaleFactors.map((sf) => (
                    <option key={sf} value={sf}>
                      SF{sf}
                    </option>
                  ))}
                </Select>
              )}
              {layouts.length > 1 && (
                <Select value={selectedLayout} onChange={(e) => setSelectedLayout(e.target.value)} aria-label="Layout">
                  <option value="all">All layouts</option>
                  {layouts.map((l) => (
                    <option key={l} value={l}>
                      {l}
                    </option>
                  ))}
                </Select>
              )}
              <Checkbox checked={normalized} onChange={(v) => set({ norm: v ? '1' : null })} className="px-1">
                % vs first
              </Checkbox>
            </div>
          </div>

          <div className="pt-2.5 border-t border-line flex flex-wrap items-center justify-between gap-2">
            <SegmentedControl
              ariaLabel="Metric"
              value={metric}
              onChange={setMetric}
              options={metrics.map(({ key, label, icon: Icon }) => ({ value: key, label, icon: <Icon className="w-3.5 h-3.5" /> }))}
            />
            {!loading && !error && (
              <span className="text-xs text-faint tabular-nums px-1">
                Showing {rows.length} {rows.length === 1 ? 'suite' : 'suites'}
              </span>
            )}
          </div>
        </div>

        {/* Leaderboard */}
        <div className="ld-card overflow-hidden">
          <div className="flex items-center justify-between gap-3 px-4 py-3 border-b border-line">
            <div>
              <h2 className="text-sm font-semibold text-fg">Release leaderboard</h2>
              <p className="text-xs text-muted mt-0.5">
                {activeMetric.label} per suite, first to latest release. Lower is better.
              </p>
            </div>
            {!loading && !error && <span className="text-xs text-faint tabular-nums shrink-0">{rows.length} suites</span>}
          </div>
          {loading ? (
            <SkeletonRows rows={5} cols={6} />
          ) : error ? (
            <ErrorState detail={error} />
          ) : rows.length === 0 ? (
            <EmptyState title="No published release sweeps yet">
              {isTrino({ engine: engineId }) ? (
                <>
                  Run the <code className="text-accent-text">sweep</code> workflow with{' '}
                  <code className="text-accent-text">publish: true</code> to populate official version trends here.
                </>
              ) : (
                <>Publish runs of official {engine} releases to see their trends here.</>
              )}
            </EmptyState>
          ) : (
            <>
              {/* Desktop table */}
              <div className="hidden md:block overflow-x-auto">
                <table className="w-full text-[13px]">
                  <thead className={tableHeadClass}>
                    <tr>
                      <SortHeader label="Suite" active={sort.key === 'suite'} desc={sort.desc} onClick={() => toggleSort('suite')} className="pl-4" />
                      <th scope="col" className="px-3 h-9 font-medium text-muted text-left">Trend</th>
                      <SortHeader label="Latest" align="right" active={sort.key === 'latest'} desc={sort.desc} onClick={() => toggleSort('latest')} />
                      <SortHeader label="Change" align="right" active={sort.key === 'change'} desc={sort.desc} onClick={() => toggleSort('change')} title="Latest release vs first release" />
                      <th scope="col" className="hidden xl:table-cell px-3 h-9 font-normal text-faint text-[11px] text-left w-[150px]">
                        <div className="flex justify-between tabular-nums" title="Bar scale, centered on 0%">
                          <span>−{barRange}%</span>
                          <span>0</span>
                          <span>+{barRange}%</span>
                        </div>
                      </th>
                      <th scope="col" className="hidden lg:table-cell px-3 h-9 font-medium text-muted text-right">Best release</th>
                      <SortHeader label="Biggest step" align="right" active={sort.key === 'step'} desc={sort.desc} onClick={() => toggleSort('step')} className="pr-4" />
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-line">
                    {rows.map((r) => (
                      <tr key={seriesKey(r.s)} className="group hover:bg-raised/50 transition-colors">
                        <td className="pl-4 pr-3 py-3">
                          <a href={`#${anchorId(r.s)}`} className="font-medium text-fg whitespace-nowrap group-hover:text-accent-text transition-colors">
                            {r.s.benchmark} <span className="text-muted">SF{r.s.scale_factor}</span>
                          </a>
                          <div className="text-[11px] text-faint mt-0.5 whitespace-nowrap">
                            {r.s.layout} · {r.s.profile || r.s.machine} · {r.s.common_queries} queries
                          </div>
                        </td>
                        <td className="px-3 py-3">
                          <Sparkline
                            values={r.values}
                            color={color}
                            endColor={toneColor(r.change)}
                            width={112}
                            height={28}
                            label={`${activeMetric.label} across ${r.values.length} releases`}
                          />
                        </td>
                        <td className="px-3 py-3 text-right text-fg font-medium tabular-nums whitespace-nowrap">
                          {fmtVal(r.lastVal)}
                          <div className="text-[11px] text-faint font-normal">{engine} {r.last.version}</div>
                        </td>
                        <td className="px-3 py-3 text-right">
                          <Delta ratio={r.change} variant="chip" size="sm" />
                        </td>
                        <td className="hidden xl:table-cell px-3 py-3">
                          <DeltaBar ratio={r.change} range={barRange} />
                        </td>
                        <td className="hidden lg:table-cell px-3 py-3 text-right tabular-nums whitespace-nowrap">
                          {r.best ? (
                            r.best.version === r.last.version ? (
                              <div className="inline-flex flex-col items-end">
                                <Badge tone="good" icon={<CheckCircle2 className="w-3 h-3" />}>Latest is best</Badge>
                                <span className="text-[11px] text-faint mt-0.5">{engine} {r.best.version}</span>
                              </div>
                            ) : (
                              <div className="inline-flex flex-col items-end">
                                <span className="text-fg font-medium">{engine} {r.best.version}</span>
                                <span className="text-[11px] text-faint">
                                  {fmtVal(r.best[metric])}
                                  {r.lastVal && r.best[metric] ? (
                                    <span className="text-bad"> · +{((r.lastVal / r.best[metric]! - 1) * 100).toFixed(1)}%</span>
                                  ) : null}
                                </span>
                              </div>
                            )
                          ) : (
                            <span className="text-faint">–</span>
                          )}
                        </td>
                        <td className="pl-3 pr-4 py-3 text-right whitespace-nowrap">
                          {r.step ? (
                            <Link
                              to={compareHref(r.step.from, r.step.to)}
                              className="inline-flex flex-col items-end rounded hover:opacity-80"
                              title={`Compare ${engine} ${r.step.from.version} and ${r.step.to.version}`}
                            >
                              <Delta ratio={r.step.ratio} size="sm" arrow={false} />
                              <span className="text-[11px] text-faint tabular-nums inline-flex items-center gap-1">
                                {r.step.from.version} <Arrow /> {r.step.to.version}
                              </span>
                            </Link>
                          ) : (
                            <span className="text-faint">–</span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {/* Mobile cards */}
              <ul className="md:hidden divide-y divide-line">
                {rows.map((r) => (
                  <li key={seriesKey(r.s)}>
                    <a href={`#${anchorId(r.s)}`} className="flex items-center gap-3 px-4 py-3 active:bg-raised/60">
                      <div className="min-w-0 flex-1">
                        <div className="text-[13px] font-medium text-fg truncate">
                          {r.s.benchmark} <span className="text-muted">SF{r.s.scale_factor}</span>
                        </div>
                        <div className="text-[11px] text-faint mt-0.5 tabular-nums">
                          {fmtVal(r.lastVal)} · {engine} {r.first.version} to {r.last.version}
                        </div>
                      </div>
                      <Sparkline values={r.values} color={color} endColor={toneColor(r.change)} width={64} height={24} label={`${activeMetric.label} trend`} />
                      <Delta ratio={r.change} variant="chip" size="xs" className="w-[68px] justify-center" />
                    </a>
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>

        {/* Notable release-to-release shifts */}
        {versionJumps.length > 0 && (
          <div className="space-y-2.5">
            <h2 className="text-sm font-semibold text-fg flex items-center gap-1.5">
              <Zap className="w-3.5 h-3.5 text-warn" />
              Notable release-to-release shifts
              <span className="font-normal text-muted">({activeMetric.label.toLowerCase()})</span>
            </h2>
            <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-3 items-stretch">
              {versionJumps.map((j, idx) => (
                <Link
                  key={idx}
                  to={`/compare?a=${encodeURIComponent(j.fromRun)}&ca=${encodeURIComponent(j.fromCfg)}&b=${encodeURIComponent(
                    j.toRun,
                  )}&cb=${encodeURIComponent(j.toCfg)}`}
                  className="ld-card-interactive group px-3.5 py-3 flex flex-col justify-between gap-2.5"
                >
                  <div className="flex items-start justify-between gap-2.5">
                    <div className="text-[13px] font-medium text-fg leading-snug line-clamp-2 group-hover:text-accent-text transition-colors">
                      {j.benchmark} <span className="text-muted">SF{j.sf}</span>
                    </div>
                    <Delta ratio={j.ratio} variant="chip" size="sm" className="shrink-0" />
                  </div>
                  <div className="text-[11px] text-faint tabular-nums inline-flex items-center gap-1 pt-1.5 border-t border-line/70">
                    <span>{engine} {j.fromV}</span> <Arrow /> <span>{j.toV}</span>
                    <span className="ml-auto text-muted group-hover:text-accent-text transition-colors">Compare →</span>
                  </div>
                </Link>
              ))}
            </div>
          </div>
        )}

        {/* Release trend charts */}
        {loading ? (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {Array.from({ length: 2 }).map((_, i) => (
              <div key={i} className="ld-card p-5 space-y-4">
                <Skeleton className="h-4 w-48" />
                <Skeleton className="h-3 w-64" />
                <Skeleton className="h-56 w-full" />
              </div>
            ))}
          </div>
        ) : rows.length === 0 ? null : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {filteredSeries.map((s) => {
              if (!s.points.length) return null;
              const first = s.points[0];
              const last = s.points[s.points.length - 1];
              const firstWithVal = s.points.find((p) => p[metric] != null && p[metric]! > 0);
              const firstVal = firstWithVal?.[metric] ?? null;
              const lastVal = last?.[metric];
              const change = firstVal && lastVal ? lastVal / firstVal : null;
              const gradId = `grad-${seriesKey(s)}`.replace(/[^a-zA-Z0-9_-]/g, '_');
              const maxVal = Math.max(0, ...s.points.map((p) => p[metric] ?? 0));
              const fmtAxisVal = activeMetric.kind === 'time' ? makeAxisTimeFormatter(maxVal) : makeAxisBytesFormatter(maxVal);

              return (
                <article
                  key={seriesKey(s)}
                  id={anchorId(s)}
                  className="ld-card p-4 sm:p-5 scroll-mt-24 hover:border-line-strong transition-colors target:ring-2 target:ring-accent/40 flex flex-col"
                >
                  <div className="flex items-start justify-between gap-3 mb-4">
                    <div className="min-w-0">
                      <h3 className="font-semibold text-[15px] text-fg leading-snug">
                        <Link
                          to={`/benchmarks/${encodeURIComponent(s.benchmark_id)}`}
                          className="hover:text-accent-text transition-colors"
                          title="View benchmark overview, queries & SQL"
                        >
                          {s.benchmark}
                        </Link>{' '}
                        <span className="text-muted font-medium">SF{s.scale_factor}</span>
                      </h3>
                      <div className="flex items-center gap-1.5 flex-wrap mt-1.5 text-xs text-faint">
                        <Badge>{s.layout}</Badge>
                        {s.same_run && (
                          <span className="inline-flex items-center gap-1 text-[11px] font-medium text-good" title="All versions ran on the same machine in one sweep">
                            <CheckCircle2 className="w-3 h-3" aria-hidden /> Same-machine
                          </span>
                        )}
                        <span>· {s.profile || s.machine} · {s.common_queries} queries</span>
                      </div>
                    </div>

                    <div className="text-right shrink-0">
                      <Delta ratio={change} size="xl" />
                      <div className="text-[11px] text-faint tabular-nums mt-0.5 flex items-center justify-end gap-1">
                        {first?.version} <Arrow /> {last?.version}
                      </div>
                    </div>
                  </div>

                  <div className="h-56 sm:h-60 w-full -ml-1">
                    <ResponsiveContainer width="100%" height="100%">
                      <AreaChart
                        data={s.points.map((p) => {
                          const raw = p[metric];
                          const pct = firstVal && raw != null ? (raw / firstVal - 1) * 100 : null;
                          return { ...p, _norm: pct };
                        })}
                        margin={{ top: 8, right: 8, left: 0, bottom: 0 }}
                        onClick={(state) => {
                          const payload = (state as { activePayload?: Array<{ payload?: { run_id?: string } }> })?.activePayload?.[0]
                            ?.payload;
                          if (payload?.run_id) navigate(`/runs/${encodeURIComponent(payload.run_id)}`);
                        }}
                      >
                        <defs>
                          <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
                            <stop offset="0%" stopColor={color} stopOpacity={0.28} />
                            <stop offset="100%" stopColor={color} stopOpacity={0} />
                          </linearGradient>
                        </defs>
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
                          domain={normalized ? ['auto', 'auto'] : undefined}
                          tickFormatter={(v) =>
                            Number(v) === 0 ? '0' : normalized ? `${Number(v) > 0 ? '+' : ''}${Number(v).toFixed(0)}%` : fmtAxisVal(Number(v))
                          }
                          width={54}
                        />
                        {normalized && <ReferenceLine y={0} stroke={chart.ref} strokeDasharray="3 3" />}
                        <Tooltip
                          contentStyle={chart.tooltip}
                          labelStyle={chart.tooltipLabel}
                          itemStyle={chart.tooltipItem}
                          cursor={{ stroke: chart.ref, strokeDasharray: '3 3' }}
                          formatter={(value) => {
                            if (value == null) return ['–', activeMetric.label];
                            return normalized
                              ? [
                                  `${Number(value) > 0 ? '+' : ''}${Number(value).toFixed(1)}%`,
                                  `${activeMetric.label} vs ${firstWithVal?.version ?? first?.version}`,
                                ]
                              : [fmtVal(Number(value)), activeMetric.label];
                          }}
                          labelFormatter={(v) => `${engine} ${v} · click to open run`}
                        />
                        <Area
                          type="monotone"
                          dataKey={normalized ? '_norm' : metric}
                          stroke={color}
                          strokeWidth={2}
                          fill={`url(#${gradId})`}
                          isAnimationActive={false}
                          dot={{ r: 3, fill: chart.tooltipBg, stroke: color, strokeWidth: 1.5, cursor: 'pointer' }}
                          activeDot={{ r: 5, fill: color, stroke: chart.tooltipBg, strokeWidth: 2, cursor: 'pointer' }}
                        />
                      </AreaChart>
                    </ResponsiveContainer>
                  </div>

                  <div className="mt-3 pt-3 border-t border-line flex flex-wrap items-center justify-between gap-2 text-xs">
                    <span className="text-muted tabular-nums">
                      Latest ({last?.version}): <span className="text-fg font-medium">{lastVal != null ? fmtVal(lastVal) : '–'}</span>
                    </span>
                    <div className="flex items-center gap-1">
                      <Link to={compareHref(first, last)} className={buttonClass('ghost', 'sm', 'text-accent-text hover:text-accent-text')}>
                        Compare {first.version} vs {last.version}
                      </Link>
                      <Link to={`/runs/${encodeURIComponent(last.run_id)}`} className={buttonClass('ghost', 'sm')}>
                        Full report <ArrowRight className="w-3.5 h-3.5" />
                      </Link>
                    </div>
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </section>

      {/* Community improvements spotlight */}
      <section className="space-y-4">
        <div className="flex items-end justify-between gap-4">
          <div>
            <h2 className="text-base font-semibold text-fg flex items-center gap-2">
              <GitPullRequest className="w-4 h-4 text-accent-text" />
              Community improvements
            </h2>
            <p className="text-xs text-muted mt-1">
              Ranked by linked upstream PR, passing upstream CI tests, verified results, and performance impact.
            </p>
          </div>
          <Link to="/community" className={buttonClass('ghost', 'sm', 'shrink-0')}>
            View all <ArrowRight className="w-3.5 h-3.5" />
          </Link>
        </div>

        {communityLoading ? (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3" role="status" aria-label="Loading community improvements">
            {Array.from({ length: 2 }).map((_, i) => (
              <div key={i} className="ld-card p-5 space-y-3">
                <Skeleton className="h-4 w-2/3" />
                <Skeleton className="h-3 w-1/2" />
              </div>
            ))}
          </div>
        ) : topCommunity.length === 0 ? (
          <div className="ld-card p-5 flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4">
            <div className="text-sm text-fg-2">
              No community PR benchmarks published yet. Open a benchmark request for any Trino PR or fork branch.
            </div>
            <Link to="/community" className={buttonClass('secondary', 'md', 'shrink-0')}>
              Explore community page
            </Link>
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            {topCommunity.map((c) => {
              const d = fmtDelta(c.geomean);
              return (
                <Link
                  key={c.run_id}
                  to={`/runs/${encodeURIComponent(c.run_id)}`}
                  className="ld-card-interactive p-4 flex flex-col justify-between"
                >
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div className="font-medium text-[13px] text-fg leading-snug line-clamp-2">{c.pr?.pr_title || c.name}</div>
                      <div className="flex flex-wrap items-center gap-1.5 mt-2">
                        {c.pr?.pull_request && <Badge tone="accent">PR {c.pr.pull_request}</Badge>}
                        {c.ci_passed && <Badge tone="good">Tests passed</Badge>}
                        {c.verified && <Badge tone="good">Verified</Badge>}
                      </div>
                    </div>
                    <Delta ratio={c.geomean} size="lg" className="shrink-0" />
                  </div>
                  <DeltaBar ratio={c.geomean} range={60} className="mt-3.5" />
                  <div className="text-xs text-faint mt-2.5 flex items-center justify-between gap-2 tabular-nums">
                    <span className="truncate">
                      {c.benchmark} SF{c.scale_factor}
                      {c.profile ? ` · ${c.profile}` : ''}
                    </span>
                    <span className="shrink-0">
                      <span className="text-good">{c.improvements} faster</span>
                      <span className="mx-1">/</span>
                      <span className={d.tone === 'bad' || c.regressions > 0 ? 'text-bad' : ''}>{c.regressions} slower</span>
                    </span>
                  </div>
                </Link>
              );
            })}
          </div>
        )}
      </section>
    </div>
  );
}
