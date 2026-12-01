import { useMemo, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { ChevronRight, Code2, Database, GitCompare, History, List, Tag } from 'lucide-react';
import { QueryHistorySeries, RunSummary, SiteMeta } from '../types';
import { fmtBytes, fmtDelta, fmtTime, useJson } from '../utils';
import { usePageTitle } from '../export';
import { SqlBlock } from '../components/SqlBlock';

type HistMetric = 'wall_ms' | 'cpu_ms' | 'input_bytes' | 'peak_memory_bytes';

const METRICS: Array<{ key: HistMetric; label: string; kind: 'time' | 'bytes'; color: string }> = [
  { key: 'wall_ms', label: 'Wall Time', kind: 'time', color: '#38bdf8' },
  { key: 'cpu_ms', label: 'CPU Time', kind: 'time', color: '#f59e0b' },
  { key: 'input_bytes', label: 'Input Bytes', kind: 'bytes', color: '#2dd4bf' },
  { key: 'peak_memory_bytes', label: 'Peak Memory', kind: 'bytes', color: '#a78bfa' },
];

export function QueryTimelinePage() {
  const { benchmark, query } = useParams();
  usePageTitle(benchmark && query ? `${benchmark} ${query}` : 'Query Details');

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
  const [metric, setMetric] = useState<HistMetric>('wall_ms');

  const benchMeta = benchmark ? meta?.benchmarks?.[benchmark] : undefined;
  const qMeta = query ? benchMeta?.queries?.[query] : undefined;
  const seriesList = useMemo(() => (query && historyMap ? historyMap[query] || [] : []), [historyMap, query]);
  const benchRuns = useMemo(() => runs.filter((r) => r.benchmark_id === benchmark), [runs, benchmark]);
  const activeMetric = METRICS.find((m) => m.key === metric) || METRICS[0];
  const fmtVal = (v?: number | null) => (activeMetric.kind === 'time' ? fmtTime(v) : fmtBytes(v));
  const canonicalSql = query ? sqlMap?.[query] : undefined;

  return (
    <div className="space-y-6">
      {/* Breadcrumb & Title */}
      <div className="space-y-2">
        <div className="flex flex-wrap items-center gap-1.5 text-xs text-slate-400">
          <Link to="/benchmarks" className="hover:text-sky-300">
            Benchmarks
          </Link>
          <ChevronRight className="w-3 h-3 text-slate-600" />
          <Link to={`/benchmarks/${encodeURIComponent(benchmark || '')}`} className="hover:text-sky-300">
            {benchMeta?.title || benchmark}
          </Link>
          <ChevronRight className="w-3 h-3 text-slate-600" />
          <span className="font-mono text-slate-200">{query}</span>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-3">
            <h1 className="text-2xl font-extrabold text-white flex items-center gap-2.5">
              <History className="w-6 h-6 text-sky-400" />
              <span className="font-mono">{query}</span>
            </h1>
            <Link
              to={`/benchmarks/${encodeURIComponent(benchmark || '')}`}
              className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full bg-sky-500/15 text-sky-200 hover:bg-sky-500/25 text-xs font-semibold transition"
            >
              <Database className="w-3 h-3" />
              {benchMeta?.title || benchmark}
            </Link>
          </div>

          <button
            type="button"
            onClick={() => setShowSql((v) => !v)}
            className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold border transition ${
              showSql
                ? 'bg-sky-500/20 border-sky-400/40 text-sky-200'
                : 'bg-slate-900 border-slate-800 text-slate-200 hover:border-sky-500/40'
            }`}
          >
            <Code2 className="w-3.5 h-3.5 text-sky-400" />
            {showSql ? 'Hide Canonical SQL' : 'View Canonical SQL'}
          </button>
        </div>
      </div>

      {/* What this query examines */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/75 p-4 space-y-3">
        <div className="text-xs font-bold uppercase tracking-wider text-sky-400">What this query examines</div>
        <p className="text-sm text-slate-200 leading-relaxed">
          {qMeta?.about || 'No plain-English description recorded for this query.'}
        </p>
        {qMeta?.tags && qMeta.tags.length > 0 && (
          <div className="flex flex-wrap gap-2 pt-1">
            {qMeta.tags.map((t) => (
              <Link
                key={t}
                to={`/benchmarks/${encodeURIComponent(benchmark || '')}?tag=${encodeURIComponent(t)}`}
                className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-slate-950 border border-slate-800 hover:border-sky-500/40 text-xs transition"
              >
                <Tag className="w-3 h-3 text-sky-400 shrink-0" />
                <span className="font-semibold text-slate-200">{t}</span>
                {meta?.tags?.[t] && <span className="text-slate-500 hidden sm:inline">· {meta.tags[t]}</span>}
              </Link>
            ))}
          </div>
        )}
        {benchMeta?.short && (
          <div className="pt-2 border-t border-slate-800/80 text-xs text-slate-400 flex flex-wrap items-center justify-between gap-2">
            <span>
              Part of{' '}
              <Link to={`/benchmarks/${encodeURIComponent(benchmark || '')}`} className="text-sky-400 hover:underline font-medium">
                {benchMeta.title}
              </Link>
              : {benchMeta.short}
            </span>
          </div>
        )}
      </div>

      {/* Canonical SQL */}
      {showSql && (
        <div className="rounded-xl border border-slate-800 bg-slate-900/75 p-4 space-y-2">
          <div className="text-xs font-bold uppercase tracking-wider text-sky-400">Canonical SQL</div>
          {!sqlMap && !sqlError ? (
            <div className="text-xs text-slate-400 py-2">Loading SQL…</div>
          ) : canonicalSql ? (
            <SqlBlock sql={canonicalSql} maxHeight="max-h-[480px]" />
          ) : (
            <div className="text-xs text-slate-500 py-2">Canonical SQL not available for this query.</div>
          )}
        </div>
      )}

      {/* Release History Section */}
      <div className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-base font-bold text-white">Performance Across Official Releases</h2>
          <div className="flex flex-wrap items-center gap-1.5 bg-slate-900/90 border border-slate-800 p-1 rounded-xl">
            {METRICS.map((m) => (
              <button
                key={m.key}
                onClick={() => setMetric(m.key)}
                className={`px-3 py-1 rounded-lg text-xs font-semibold transition ${
                  metric === m.key
                    ? 'bg-sky-500/20 text-sky-200 border border-sky-400/30'
                    : 'text-slate-400 hover:text-slate-200'
                }`}
              >
                {m.label}
              </button>
            ))}
          </div>
        </div>

        {loading ? (
          <div className="p-12 text-center text-slate-400">Loading release history…</div>
        ) : error || seriesList.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-slate-800 bg-slate-900/40 p-10 text-center space-y-2">
            <div className="text-base font-bold text-white">No release history yet for {benchmark} {query}</div>
            <p className="text-xs text-slate-400">
              Publish official release runs for <code className="text-sky-300">{benchmark}</code> to track this query across Trino versions.
            </p>
          </div>
        ) : (
          <div className="space-y-5">
            {seriesList.map((s) => {
              const first = s.points[0];
              const last = s.points[s.points.length - 1];
              const firstVal = first?.[metric];
              const lastVal = last?.[metric];
              const d = fmtDelta(firstVal && lastVal ? lastVal / firstVal : null);
              const enriched = s.points.map((p, i) => ({
                ...p,
                planChanged: i > 0 && Boolean(p.plan_hash && s.points[i - 1].plan_hash && p.plan_hash !== s.points[i - 1].plan_hash),
              }));

              return (
                <div
                  key={`${s.fingerprint}-${s.sf}-${s.layout}`}
                  className="rounded-2xl border border-slate-800 bg-slate-900/75 p-5 space-y-4"
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <div className="flex items-center gap-2 flex-wrap">
                        <span className="font-bold text-white">SF{s.sf}</span>
                        <span className="px-2 py-0.5 rounded-full bg-slate-800 text-slate-300 text-[11px]">{s.layout}</span>
                        <span className="text-xs text-slate-400">{s.profile || s.machine}</span>
                      </div>
                      <div className="text-[11px] text-slate-500 mt-0.5">
                        {s.points.length} releases · Trino {first.version} → {last.version} · amber dots indicate a query plan change
                      </div>
                    </div>
                    <div className="text-right">
                      <div
                        className={`text-lg font-extrabold font-mono ${
                          d.tone === 'good' ? 'text-teal-300' : d.tone === 'bad' ? 'text-rose-400' : 'text-slate-300'
                        }`}
                      >
                        {d.text}
                      </div>
                      <div className="text-[11px] text-slate-500">
                        {fmtVal(firstVal)} → {fmtVal(lastVal)}
                      </div>
                    </div>
                  </div>

                  <div className="h-60 w-full">
                    <ResponsiveContainer width="100%" height="100%">
                      <LineChart data={enriched} margin={{ top: 8, right: 12, left: 4, bottom: 0 }}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                        <XAxis dataKey="version" stroke="#64748b" fontSize={12} />
                        <YAxis stroke="#64748b" fontSize={11} width={64} tickFormatter={(v) => fmtVal(Number(v))} />
                        <Tooltip
                          contentStyle={{ backgroundColor: '#0f172a', border: '1px solid #334155', borderRadius: 10, fontSize: 12 }}
                          formatter={(v) => [v == null ? '–' : fmtVal(Number(v)), activeMetric.label]}
                          labelFormatter={(v) => `Trino ${v}`}
                        />
                        <Line
                          type="monotone"
                          dataKey={metric}
                          stroke={activeMetric.color}
                          strokeWidth={2.5}
                          isAnimationActive={false}
                          dot={(props: { cx?: number; cy?: number; payload?: (typeof enriched)[number] }) => {
                            if (props.cx == null || props.cy == null) return <g key={`empty-${props.payload?.version}`} />;
                            const ch = props.payload?.planChanged;
                            return (
                              <circle
                                key={`dot-${props.payload?.version}`}
                                cx={props.cx}
                                cy={props.cy}
                                r={ch ? 5.5 : 3.5}
                                fill={ch ? '#f59e0b' : activeMetric.color}
                                stroke={ch ? '#0f172a' : 'none'}
                                strokeWidth={ch ? 1.5 : 0}
                              />
                            );
                          }}
                        />
                      </LineChart>
                    </ResponsiveContainer>
                  </div>

                  <div className="overflow-x-auto rounded-lg border border-slate-800/80">
                    <table className="w-full text-left text-xs">
                      <thead className="bg-slate-950/70 text-slate-400 border-b border-slate-800">
                        <tr>
                          <th className="px-3 py-2">Trino</th>
                          <th className="px-3 py-2 text-right">Wall</th>
                          <th className="px-3 py-2 text-right">CPU</th>
                          <th className="px-3 py-2 text-right">Input</th>
                          <th className="px-3 py-2">Plan</th>
                          <th className="px-3 py-2 text-right">Actions</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-800/60">
                        {enriched.map((p, i) => {
                          const prev = i > 0 ? enriched[i - 1] : null;
                          return (
                            <tr key={p.version} className="hover:bg-slate-800/30">
                              <td className="px-3 py-1.5 font-mono font-bold text-white">{p.version}</td>
                              <td className="px-3 py-1.5 text-right font-mono text-slate-200">{fmtTime(p.wall_ms)}</td>
                              <td className="px-3 py-1.5 text-right font-mono text-slate-300">{fmtTime(p.cpu_ms)}</td>
                              <td className="px-3 py-1.5 text-right font-mono text-slate-300">{fmtBytes(p.input_bytes)}</td>
                              <td className="px-3 py-1.5">
                                {p.planChanged ? (
                                  <span className="px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-300 text-[11px]">changed</span>
                                ) : (
                                  <span className="font-mono text-[11px] text-slate-500">
                                    {p.plan_hash ? p.plan_hash.slice(0, 8) : '–'}
                                  </span>
                                )}
                              </td>
                              <td className="px-3 py-1.5 text-right whitespace-nowrap space-x-2">
                                {prev && (
                                  <Link
                                    to={`/compare?a=${encodeURIComponent(prev.run_id)}&ca=${encodeURIComponent(
                                      prev.config_id || `trino-${prev.version}`,
                                    )}&b=${encodeURIComponent(p.run_id)}&cb=${encodeURIComponent(
                                      p.config_id || `trino-${p.version}`,
                                    )}&q=${encodeURIComponent(query || '')}`}
                                    className="inline-flex items-center gap-1 text-sky-400 hover:text-sky-300"
                                  >
                                    <GitCompare className="w-3 h-3" /> vs {prev.version}
                                  </Link>
                                )}
                                <Link
                                  to={`/runs/${encodeURIComponent(p.run_id)}?q=${encodeURIComponent(query || '')}`}
                                  className="text-slate-300 hover:text-white"
                                >
                                  Run →
                                </Link>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* All Published Runs for this benchmark */}
      {benchRuns.length > 0 && (
        <div className="rounded-xl border border-slate-800 bg-slate-900/75 p-4 space-y-3">
          <div className="text-xs font-bold uppercase tracking-wider text-sky-400 flex items-center gap-1.5">
            <List className="w-3.5 h-3.5" /> Published Runs Including {benchMeta?.title || benchmark} ({benchRuns.length})
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2.5">
            {benchRuns.slice(0, 9).map((r) => {
              const d = fmtDelta(r.geomean);
              return (
                <Link
                  key={r.run_id}
                  to={`/runs/${encodeURIComponent(r.run_id)}?q=${encodeURIComponent(query || '')}`}
                  className="rounded-lg border border-slate-800 bg-slate-950/70 p-3 hover:border-sky-500/40 transition block"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-bold text-white truncate">{r.name}</span>
                    <span
                      className={`text-xs font-mono font-bold shrink-0 ${
                        d.tone === 'good' ? 'text-teal-300' : d.tone === 'bad' ? 'text-rose-400' : 'text-slate-400'
                      }`}
                    >
                      {d.text}
                    </span>
                  </div>
                  <div className="text-[11px] text-slate-500 mt-1 flex items-center gap-2">
                    <span>SF{r.scale_factor}</span>
                    <span>·</span>
                    <span>{r.layout}</span>
                    <span className="ml-auto">{(r.started_at || '').slice(0, 10)}</span>
                  </div>
                </Link>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
