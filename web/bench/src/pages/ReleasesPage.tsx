import { useMemo } from 'react';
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
import {
  CheckCircle2,
  GitPullRequest,
  ArrowRight,
  Cpu,
  Clock,
  HardDrive,
  MemoryStick,
  TrendingDown,
  Zap,
} from 'lucide-react';
import { CommunityRun, ReleaseSeries, SiteIndex } from '../types';
import { fmtBytes, fmtDelta, fmtTime, useJson } from '../utils';
import { usePageTitle } from '../export';
import { SealLogo } from '../components/SealLogo';

type MetricKey = 'total_ms' | 'cpu_ms' | 'input_bytes' | 'peak_memory_bytes';

const METRICS: Array<{ key: MetricKey; label: string; kind: 'time' | 'bytes'; color: string; icon: typeof Clock }> = [
  { key: 'total_ms', label: 'Wall Time', kind: 'time', color: '#38bdf8', icon: Clock },
  { key: 'cpu_ms', label: 'CPU Time', kind: 'time', color: '#f59e0b', icon: Cpu },
  { key: 'input_bytes', label: 'Input Bytes', kind: 'bytes', color: '#2dd4bf', icon: HardDrive },
  { key: 'peak_memory_bytes', label: 'Peak Memory', kind: 'bytes', color: '#a78bfa', icon: MemoryStick },
];

export function ReleasesPage() {
  usePageTitle('Releases');
  const navigate = useNavigate();
  const { data: index } = useJson<SiteIndex | null>('/data/index.json', null);
  const { data: series, loading } = useJson<ReleaseSeries[]>('/data/releases.json', []);
  const { data: community } = useJson<CommunityRun[]>('/data/community.json', []);
  const [params, setParams] = useSearchParams();

  const selectedBench = params.get('bench') || 'all';
  const selectedSf = params.get('sf') || 'all';
  const selectedLayout = params.get('layout') || 'all';
  const normalized = params.get('norm') === '1';
  const metricParam = params.get('m') as MetricKey | null;
  const metric: MetricKey = METRICS.some((m) => m.key === metricParam) ? metricParam! : 'total_ms';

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
      fromV: number;
      toV: number;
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
  const topCommunity = useMemo(() => community.slice(0, 4), [community]);

  return (
    <div className="space-y-10">
      {/* Hero */}
      <section className="relative overflow-hidden rounded-2xl border border-sky-400/20 bg-gradient-to-br from-slate-900 via-sky-950/50 to-slate-900 p-6 sm:p-8 shadow-2xl shadow-sky-950/40">
        <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-6">
          <div className="flex items-start gap-4 max-w-2xl">
            <SealLogo size={56} />
            <div>
              <div className="inline-flex items-center gap-1.5 text-xs font-semibold text-sky-300 bg-sky-500/10 border border-sky-400/20 px-2.5 py-0.5 rounded-full mb-2">
                Official Engine Version Benchmarks
              </div>
              <h1 className="text-2xl sm:text-3xl font-extrabold tracking-tight text-white">
                Trino Performance &amp; Resource Trends
              </h1>
              <p className="text-sm sm:text-base text-slate-300 mt-1.5 leading-relaxed">
                Reproducible benchmarks across official releases on shared Apache Iceberg tables — measuring wall time,
                CPU seconds, peak memory, storage I/O, query plans, and official answer validation.
              </p>
            </div>
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-2 gap-3 shrink-0">
            <div className="rounded-xl bg-slate-950/70 border border-slate-800 px-4 py-3">
              <div className="text-2xl font-extrabold text-white">{index?.stats.releases ?? '–'}</div>
              <div className="text-[11px] uppercase tracking-wider text-slate-400 font-semibold">Versions tracked</div>
            </div>
            <div className="rounded-xl bg-slate-950/70 border border-slate-800 px-4 py-3">
              <div className="text-2xl font-extrabold text-teal-300">{index?.stats.verified ?? '–'}</div>
              <div className="text-[11px] uppercase tracking-wider text-slate-400 font-semibold">Verified runs</div>
            </div>
            <div className="rounded-xl bg-slate-950/70 border border-slate-800 px-4 py-3">
              <div className="text-2xl font-extrabold text-sky-300">{index?.stats.community_prs ?? 0}</div>
              <div className="text-[11px] uppercase tracking-wider text-slate-400 font-semibold">Community PRs</div>
            </div>
            <div className="rounded-xl bg-slate-950/70 border border-slate-800 px-4 py-3">
              <div className="text-2xl font-extrabold text-white">{index?.stats.queries ?? '–'}</div>
              <div className="text-[11px] uppercase tracking-wider text-slate-400 font-semibold">Query diffs</div>
            </div>
          </div>
        </div>
      </section>

      {/* Filter & Metric Controls */}
      <section className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <button
              onClick={() => setSelectedBench('all')}
              className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition ${
                selectedBench === 'all'
                  ? 'bg-sky-500 text-slate-950'
                  : 'bg-slate-900 text-slate-300 border border-slate-800 hover:border-sky-500/40'
              }`}
            >
              All Benchmarks
            </button>
            {benchmarks.map((b) => (
              <button
                key={b}
                onClick={() => setSelectedBench(b)}
                className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition ${
                  selectedBench === b
                    ? 'bg-sky-500 text-slate-950'
                    : 'bg-slate-900 text-slate-300 border border-slate-800 hover:border-sky-500/40'
                }`}
              >
                {b}
              </button>
            ))}

            {scaleFactors.length > 1 && (
              <select
                value={selectedSf}
                onChange={(e) => setSelectedSf(e.target.value)}
                className="ml-1 px-2.5 py-1.5 rounded-lg text-xs font-semibold bg-slate-900 text-slate-200 border border-slate-800"
              >
                <option value="all">All Scale Factors</option>
                {scaleFactors.map((sf) => (
                  <option key={sf} value={sf}>
                    SF{sf}
                  </option>
                ))}
              </select>
            )}

            {layouts.length > 1 && (
              <select
                value={selectedLayout}
                onChange={(e) => setSelectedLayout(e.target.value)}
                className="px-2.5 py-1.5 rounded-lg text-xs font-semibold bg-slate-900 text-slate-200 border border-slate-800"
              >
                <option value="all">All Layouts</option>
                {layouts.map((l) => (
                  <option key={l} value={l}>
                    {l}
                  </option>
                ))}
              </select>
            )}

            <label className="inline-flex items-center gap-1.5 text-xs text-slate-300 cursor-pointer ml-1">
              <input
                type="checkbox"
                checked={normalized}
                onChange={(e) => set({ norm: e.target.checked ? '1' : null })}
                className="accent-sky-400"
              />
              % vs first
            </label>
          </div>

          <div className="flex flex-wrap items-center gap-1.5 bg-slate-900/90 border border-slate-800 p-1 rounded-xl">
            {METRICS.map(({ key, label, icon: Icon }) => (
              <button
                key={key}
                onClick={() => setMetric(key)}
                className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-xs font-semibold transition ${
                  metric === key
                    ? 'bg-sky-500/20 text-sky-200 border border-sky-400/30'
                    : 'text-slate-400 hover:text-slate-200'
                }`}
              >
                <Icon className="w-3.5 h-3.5" />
                {label}
              </button>
            ))}
          </div>
        </div>

        {/* Notable Release-to-Release Jumps */}
        {versionJumps.length > 0 && (
          <div className="rounded-xl border border-slate-800 bg-slate-900/60 p-3.5 space-y-2">
            <div className="text-xs font-bold text-slate-200 flex items-center gap-1.5">
              <Zap className="w-3.5 h-3.5 text-amber-400" />
              Notable Release-to-Release Shifts ({activeMetric.label})
            </div>
            <div className="flex flex-wrap gap-2">
              {versionJumps.map((j, idx) => {
                const jd = fmtDelta(j.ratio);
                return (
                  <Link
                    key={idx}
                    to={`/compare?a=${encodeURIComponent(j.fromRun)}&ca=${encodeURIComponent(j.fromCfg)}&b=${encodeURIComponent(
                      j.toRun,
                    )}&cb=${encodeURIComponent(j.toCfg)}`}
                    className="inline-flex items-center gap-2 px-3 py-1.5 rounded-lg bg-slate-950/80 border border-slate-800 hover:border-sky-500/40 text-xs transition"
                  >
                    <span className="text-slate-300 font-medium">
                      {j.benchmark} SF{j.sf}
                    </span>
                    <span className="font-mono text-slate-400">
                      {j.fromV} → {j.toV}
                    </span>
                    <span
                      className={`font-mono font-bold ${
                        jd.tone === 'good' ? 'text-teal-300' : jd.tone === 'bad' ? 'text-rose-400' : 'text-slate-300'
                      }`}
                    >
                      {jd.text}
                    </span>
                  </Link>
                );
              })}
            </div>
          </div>
        )}

        {/* Release Trend Charts */}
        {loading ? (
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
            {Array.from({ length: 2 }).map((_, i) => (
              <div key={i} className="rounded-2xl border border-slate-800 bg-slate-900/60 p-5 animate-pulse space-y-4">
                <div className="h-5 w-48 rounded bg-slate-800" />
                <div className="h-60 w-full rounded-xl bg-slate-800/60" />
              </div>
            ))}
          </div>
        ) : filteredSeries.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-slate-800 bg-slate-900/40 p-12 text-center space-y-3">
            <div className="text-lg font-bold text-white">No published release sweeps yet</div>
            <p className="text-sm text-slate-400 max-w-md mx-auto">
              Run the <code className="text-sky-300">sweep</code> workflow with{' '}
              <code className="text-sky-300">publish: true</code> to populate official version trend charts here.
            </p>
          </div>
        ) : (
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
            {filteredSeries.map((s) => {
              if (!s.points.length) return null;
              const first = s.points[0];
              const last = s.points[s.points.length - 1];
              const firstWithVal = s.points.find((p) => p[metric] != null && p[metric]! > 0);
              const firstVal = firstWithVal?.[metric] ?? null;
              const lastVal = last?.[metric];
              const d = fmtDelta(firstVal && lastVal ? lastVal / firstVal : null);
              const fmtVal = (v: number) => (activeMetric.kind === 'time' ? fmtTime(v) : fmtBytes(v));
              const gradId = `grad-${s.fingerprint}-${s.benchmark_id}-${s.scale_factor}-${s.layout}`.replace(/[^a-zA-Z0-9_-]/g, '_');
              const firstCfg = first.config_id || `trino-${first.version}`;
              const lastCfg = last.config_id || `trino-${last.version}`;

              return (
                <div
                  key={`${s.fingerprint}-${s.benchmark_id}-${s.scale_factor}-${s.layout}`}
                  className="rounded-2xl border border-slate-800/90 bg-slate-900/70 p-5 shadow-lg hover:border-sky-500/30 transition"
                >
                  <div className="flex items-start justify-between gap-3 mb-4">
                    <div>
                      <div className="flex items-center gap-2 flex-wrap">
                        <h3 className="font-bold text-base text-white">
                          <Link
                            to={`/benchmarks/${encodeURIComponent(s.benchmark_id)}`}
                            className="hover:text-sky-300 transition"
                            title="View benchmark overview, queries & SQL"
                          >
                            {s.benchmark}
                          </Link>{' '}
                          <span className="text-sky-400">SF{s.scale_factor}</span>
                        </h3>
                        <span className="text-[11px] font-medium px-2 py-0.5 rounded-full bg-slate-800 text-slate-300">
                          {s.layout}
                        </span>
                        {s.same_run && (
                          <span className="inline-flex items-center gap-1 text-[11px] font-semibold px-2 py-0.5 rounded-full bg-teal-500/15 text-teal-300 border border-teal-400/20">
                            <CheckCircle2 className="w-3 h-3" /> Same-machine sweep
                          </span>
                        )}
                      </div>
                      <div className="text-xs text-slate-400 mt-1">
                        {s.profile || s.machine} · {s.common_queries} common queries · Trino {first?.version} →{' '}
                        {last?.version}
                      </div>
                    </div>

                    <div className="text-right shrink-0">
                      <div
                        className={`inline-flex items-center gap-1 text-lg font-extrabold ${
                          d.tone === 'good'
                            ? 'text-teal-300'
                            : d.tone === 'bad'
                              ? 'text-rose-400'
                              : 'text-slate-300'
                        }`}
                      >
                        {d.tone === 'good' && <TrendingDown className="w-4 h-4" />}
                        {d.text}
                      </div>
                      <div className="text-[11px] text-slate-500">
                        {first?.version} → {last?.version}
                      </div>
                    </div>
                  </div>

                  <div className="h-60 w-full">
                    <ResponsiveContainer width="100%" height="100%">
                      <AreaChart
                        data={s.points.map((p) => {
                          const raw = p[metric];
                          const pct = firstVal && raw != null ? (raw / firstVal - 1) * 100 : null;
                          return { ...p, _norm: pct };
                        })}
                        margin={{ top: 6, right: 12, left: 4, bottom: 0 }}
                        onClick={(state) => {
                          const payload = (state as { activePayload?: Array<{ payload?: { run_id?: string } }> })?.activePayload?.[0]
                            ?.payload;
                          if (payload?.run_id) navigate(`/runs/${encodeURIComponent(payload.run_id)}`);
                        }}
                      >
                        <defs>
                          <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
                            <stop offset="5%" stopColor={activeMetric.color} stopOpacity={0.35} />
                            <stop offset="95%" stopColor={activeMetric.color} stopOpacity={0.02} />
                          </linearGradient>
                        </defs>
                        <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                        <XAxis dataKey="version" stroke="#64748b" fontSize={12} />
                        <YAxis
                          stroke="#64748b"
                          fontSize={11}
                          domain={normalized ? ['auto', 'auto'] : undefined}
                          tickFormatter={(v) =>
                            normalized ? `${Number(v) > 0 ? '+' : ''}${Number(v).toFixed(0)}%` : fmtVal(Number(v))
                          }
                          width={64}
                        />
                        {normalized && <ReferenceLine y={0} stroke="#475569" />}
                        <Tooltip
                          contentStyle={{
                            backgroundColor: '#0f172a',
                            border: '1px solid #334155',
                            borderRadius: '10px',
                            fontSize: '12px',
                          }}
                          formatter={(value) => {
                            if (value == null) return ['–', activeMetric.label];
                            return normalized
                              ? [
                                  `${Number(value) > 0 ? '+' : ''}${Number(value).toFixed(1)}%`,
                                  `${activeMetric.label} vs ${firstWithVal?.version ?? first?.version}`,
                                ]
                              : [fmtVal(Number(value)), activeMetric.label];
                          }}
                          labelFormatter={(v) => `Trino ${v} (click to open run)`}
                        />
                        <Area
                          type="monotone"
                          dataKey={normalized ? '_norm' : metric}
                          stroke={activeMetric.color}
                          strokeWidth={2.5}
                          fill={`url(#${gradId})`}
                          isAnimationActive={false}
                          dot={{ r: 4, fill: activeMetric.color, strokeWidth: 0, cursor: 'pointer' }}
                          activeDot={{ r: 6, cursor: 'pointer' }}
                        />
                      </AreaChart>
                    </ResponsiveContainer>
                  </div>

                  <div className="mt-3 pt-3 border-t border-slate-800/80 flex items-center justify-between text-xs">
                    <span className="text-slate-400">
                      Latest ({last?.version}):{' '}
                      <span className="text-slate-200 font-semibold">
                        {lastVal != null ? fmtVal(lastVal) : '–'}
                      </span>
                    </span>
                    <div className="flex items-center gap-3">
                      <Link
                        to={`/compare?a=${encodeURIComponent(first.run_id)}&ca=${encodeURIComponent(firstCfg)}&b=${encodeURIComponent(last.run_id)}&cb=${encodeURIComponent(lastCfg)}`}
                        className="text-sky-400 hover:text-sky-300 font-medium"
                      >
                        Compare {first.version} vs {last.version}
                      </Link>
                      <Link
                        to={`/runs/${encodeURIComponent(last.run_id)}`}
                        className="text-slate-300 hover:text-white font-medium"
                      >
                        Full report →
                      </Link>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </section>

      {/* Community Improvements Spotlight */}
      <section className="space-y-4">
        <div className="flex items-center justify-between gap-4">
          <div>
            <h2 className="text-lg font-bold text-white flex items-center gap-2">
              <GitPullRequest className="w-5 h-5 text-sky-400" />
              Community Improvements (PRs &amp; Branches)
            </h2>
            <p className="text-xs text-slate-400 mt-0.5">
              Ranked by linked upstream PR, passing upstream CI tests, verified results, and performance impact.
            </p>
          </div>
          <Link
            to="/community"
            className="inline-flex items-center gap-1 text-xs font-semibold text-sky-400 hover:text-sky-300"
          >
            View all community PRs <ArrowRight className="w-3.5 h-3.5" />
          </Link>
        </div>

        {topCommunity.length === 0 ? (
          <div className="rounded-xl border border-slate-800 bg-slate-900/40 p-6 flex flex-col sm:flex-row items-start sm:items-center justify-between gap-4">
            <div className="text-sm text-slate-300">
              No community PR benchmarks published yet. Open a benchmark request for any Trino PR or fork branch!
            </div>
            <Link
              to="/community"
              className="px-3.5 py-2 rounded-lg text-xs font-semibold bg-slate-800 text-sky-300 hover:bg-slate-700 transition shrink-0"
            >
              Explore Community Page
            </Link>
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {topCommunity.map((c) => {
              const d = fmtDelta(c.geomean);
              return (
                <Link
                  key={c.run_id}
                  to={`/runs/${encodeURIComponent(c.run_id)}`}
                  className="rounded-xl border border-slate-800 bg-slate-900/70 p-4 hover:border-sky-500/40 transition block"
                >
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div className="font-bold text-sm text-white truncate">{c.pr?.pr_title || c.name}</div>
                      <div className="flex flex-wrap items-center gap-1.5 mt-1.5">
                        {c.pr?.pull_request && (
                          <span className="text-[11px] font-semibold px-2 py-0.5 rounded-full bg-sky-500/15 text-sky-300 border border-sky-400/20">
                            PR {c.pr.pull_request}
                          </span>
                        )}
                        {c.ci_passed && (
                          <span className="text-[11px] font-semibold px-2 py-0.5 rounded-full bg-emerald-500/15 text-emerald-300">
                            ✓ Tests Passed
                          </span>
                        )}
                        {c.verified && (
                          <span className="text-[11px] font-semibold px-2 py-0.5 rounded-full bg-teal-500/15 text-teal-300">
                            ✓ Verified
                          </span>
                        )}
                      </div>
                    </div>
                    <div
                      className={`text-lg font-extrabold shrink-0 ${
                        d.tone === 'good' ? 'text-teal-300' : d.tone === 'bad' ? 'text-rose-400' : 'text-slate-300'
                      }`}
                    >
                      {d.text}
                    </div>
                  </div>
                  <div className="text-xs text-slate-400 mt-3 flex items-center justify-between">
                    <span>
                      {c.benchmark} SF{c.scale_factor}
                      {c.profile ? ` · ${c.profile}` : ''}
                    </span>
                    <span>
                      <span className="text-teal-300">{c.improvements} faster</span> /{' '}
                      <span className="text-rose-400">{c.regressions} slower</span>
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
