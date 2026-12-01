import { Fragment, useMemo, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import {
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Code2,
  Database,
  ExternalLink,
  History,
  Layers,
  Search,
  Sparkles,
  Tag,
} from 'lucide-react';
import { RunSummary, SiteMeta } from '../types';
import { fmtDelta, useJson } from '../utils';
import { queryOrder } from '../metrics';
import { usePageTitle } from '../export';
import { SqlBlock } from '../components/SqlBlock';

const BENCH_ORDER = ['tpch', 'tpcds', 'clickbench', 'hierarchy', 'logistics'];

export function BenchmarksPage() {
  const { benchmark } = useParams();
  if (benchmark) return <BenchmarkDetailView benchmarkId={benchmark} />;
  return <BenchmarkCatalogView />;
}

function BenchmarkCatalogView() {
  usePageTitle('Benchmarks');
  const { data: meta, loading } = useJson<SiteMeta | null>('/data/meta.json', null);
  const { data: runs } = useJson<RunSummary[]>('/data/runs.json', []);

  const benchIds = useMemo(() => {
    const keys = Object.keys(meta?.benchmarks || {});
    return [...new Set([...BENCH_ORDER.filter((k) => keys.includes(k)), ...keys.sort()])];
  }, [meta]);

  const runsByBench = useMemo(() => {
    const map = new Map<string, RunSummary[]>();
    for (const r of runs) {
      if (!map.has(r.benchmark_id)) map.set(r.benchmark_id, []);
      map.get(r.benchmark_id)!.push(r);
    }
    return map;
  }, [runs]);

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-extrabold text-white flex items-center gap-2.5">
            <Database className="w-6 h-6 text-sky-400" />
            Benchmarks &amp; Query Catalog
          </h1>
          <p className="text-sm text-slate-400 mt-1 max-w-2xl">
            Every analytical benchmark suite in LakeDive Bench — what each suite models, its Iceberg table layouts,
            every query&apos;s plain-English explanation, canonical SQL, and published runs.
          </p>
        </div>
        <Link
          to="/request"
          className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg text-xs font-bold bg-sky-500 text-slate-950 hover:bg-sky-400 transition shrink-0"
        >
          <Sparkles className="w-3.5 h-3.5" /> Request a Benchmark
        </Link>
      </div>

      {loading ? (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
          {Array.from({ length: 4 }).map((_, i) => (
            <div key={i} className="rounded-2xl border border-slate-800 bg-slate-900/60 p-5 animate-pulse space-y-3">
              <div className="h-5 w-48 rounded bg-slate-800" />
              <div className="h-12 w-full rounded bg-slate-800/70" />
              <div className="h-4 w-2/3 rounded bg-slate-800/60" />
            </div>
          ))}
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
          {benchIds.map((id) => {
            const b = meta!.benchmarks[id];
            const qEntries = Object.entries(b.queries || {});
            const bRuns = runsByBench.get(id) || [];
            const tagCounts = new Map<string, number>();
            for (const [, q] of qEntries) {
              for (const t of q.tags || []) tagCounts.set(t, (tagCounts.get(t) || 0) + 1);
            }
            const topTags = [...tagCounts.entries()]
              .sort((a, b) => b[1] - a[1])
              .slice(0, 6);

            return (
              <div
                key={id}
                className="rounded-2xl border border-slate-800 bg-slate-900/75 p-5 flex flex-col justify-between gap-4 hover:border-sky-500/35 transition"
              >
                <div className="space-y-3">
                  <div className="flex items-start justify-between gap-3">
                    <div>
                      <Link
                        to={`/benchmarks/${encodeURIComponent(id)}`}
                        className="text-lg font-extrabold text-white hover:text-sky-300 transition"
                      >
                        {b.title}
                      </Link>
                      <div className="flex flex-wrap items-center gap-1.5 mt-1 text-[11px]">
                        <span className="px-2 py-0.5 rounded-full bg-sky-500/15 text-sky-300 font-semibold">
                          {qEntries.length} queries
                        </span>
                        {b.tables && (
                          <span className="px-2 py-0.5 rounded-full bg-slate-800 text-slate-300">
                            {b.tables.length} {b.tables.length === 1 ? 'table' : 'tables'}
                          </span>
                        )}
                        <span className="px-2 py-0.5 rounded-full bg-slate-800 text-slate-300">
                          SF {b.scale_factors.join(', ')}
                        </span>
                        <span className="px-2 py-0.5 rounded-full bg-slate-800 text-slate-400">
                          {b.layouts.length} {b.layouts.length === 1 ? 'layout' : 'layouts'}
                        </span>
                      </div>
                    </div>
                    <span className="text-xs font-mono px-2 py-1 rounded-lg bg-slate-950 border border-slate-800 text-slate-300 shrink-0">
                      {bRuns.length} {bRuns.length === 1 ? 'run' : 'runs'}
                    </span>
                  </div>

                  <p className="text-xs sm:text-sm text-slate-300 leading-relaxed">{b.intro || b.short}</p>

                  {b.validation && (
                    <div className="text-[11px] text-slate-400 flex items-center gap-1.5">
                      <CheckCircle2 className="w-3.5 h-3.5 text-teal-400 shrink-0" />
                      <span>{b.validation}</span>
                    </div>
                  )}

                  {topTags.length > 0 && (
                    <div className="flex flex-wrap gap-1.5 pt-1">
                      {topTags.map(([t, count]) => (
                        <Link
                          key={t}
                          to={`/benchmarks/${encodeURIComponent(id)}?tag=${encodeURIComponent(t)}`}
                          title={meta?.tags?.[t] || t}
                          className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-slate-950 border border-slate-800 text-[11px] text-slate-300 hover:border-sky-500/40 hover:text-sky-300"
                        >
                          <Tag className="w-2.5 h-2.5 text-sky-400" />
                          {t}
                          <span className="text-slate-500">({count})</span>
                        </Link>
                      ))}
                    </div>
                  )}
                </div>

                <div className="pt-3 border-t border-slate-800/80 flex flex-wrap items-center justify-between gap-2 text-xs">
                  <Link
                    to={`/benchmarks/${encodeURIComponent(id)}`}
                    className="inline-flex items-center gap-1 font-bold text-sky-400 hover:text-sky-300"
                  >
                    Explore all {qEntries.length} queries &amp; SQL <ArrowRight className="w-3.5 h-3.5" />
                  </Link>
                  <div className="flex items-center gap-3">
                    {bRuns.length > 0 && (
                      <Link
                        to={`/runs?bench=${encodeURIComponent(bRuns[0].benchmark)}`}
                        className="text-slate-300 hover:text-white"
                      >
                        View runs
                      </Link>
                    )}
                    <Link to={`/request?bench=${encodeURIComponent(id)}`} className="text-slate-400 hover:text-sky-300">
                      Benchmark it
                    </Link>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

function BenchmarkDetailView({ benchmarkId }: { benchmarkId: string }) {
  const { data: meta, loading } = useJson<SiteMeta | null>('/data/meta.json', null);
  const { data: runs } = useJson<RunSummary[]>('/data/runs.json', []);
  const [params, setParams] = useSearchParams();
  const [openSql, setOpenSql] = useState<string | null>(null);

  const b = meta?.benchmarks?.[benchmarkId];
  usePageTitle(b ? `${b.title} · Benchmark` : `${benchmarkId} · Benchmark`);

  // Lazy-fetch canonical SQL for this benchmark only once a user clicks "View SQL"
  const { data: sqlMap, error: sqlError } = useJson<Record<string, string> | null>(
    openSql ? `/data/benchmarks/${encodeURIComponent(benchmarkId)}/sql.json` : null,
    null,
  );

  const qSearch = params.get('q') || '';
  const selectedTag = params.get('tag') || 'all';
  const selectedSubset = params.get('subset') || 'all';

  const set = (patch: Record<string, string | null>) => {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(patch)) {
      if (v === null || v === '' || v === 'all') next.delete(k);
      else next.set(k, v);
    }
    setParams(next, { replace: true });
  };

  const bRuns = useMemo(() => runs.filter((r) => r.benchmark_id === benchmarkId), [runs, benchmarkId]);

  const queryList = useMemo(() => {
    if (!b) return [];
    const subsetSet =
      selectedSubset !== 'all' && b.subset_details?.[selectedSubset]
        ? new Set(b.subset_details[selectedSubset].queries)
        : null;
    const term = qSearch.trim().toLowerCase();
    return Object.entries(b.queries || {})
      .sort(([a], [c]) => queryOrder(a, c))
      .filter(([qid, q]) => {
        if (subsetSet && !subsetSet.has(qid)) return false;
        if (selectedTag !== 'all' && !(q.tags || []).includes(selectedTag)) return false;
        if (term) {
          const hay = `${qid} ${q.about || ''} ${(q.tags || []).join(' ')}`.toLowerCase();
          if (!hay.includes(term)) return false;
        }
        return true;
      });
  }, [b, qSearch, selectedTag, selectedSubset]);

  const allTags = useMemo(() => {
    if (!b) return [];
    const counts = new Map<string, number>();
    for (const q of Object.values(b.queries || {})) {
      for (const t of q.tags || []) counts.set(t, (counts.get(t) || 0) + 1);
    }
    return [...counts.entries()].sort((a, c) => c[1] - a[1]);
  }, [b]);

  if (loading) return <div className="p-12 text-center text-slate-400">Loading benchmark reference…</div>;
  if (!b) {
    return (
      <div className="p-12 text-center space-y-3">
        <div className="text-rose-400">Unknown benchmark &quot;{benchmarkId}&quot;</div>
        <Link to="/benchmarks" className="text-sm text-sky-300 hover:underline">
          Back to all benchmarks
        </Link>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="space-y-2 max-w-3xl">
          <Link to="/benchmarks" className="inline-flex items-center gap-1 text-xs text-slate-400 hover:text-sky-300">
            <ArrowLeft className="w-3.5 h-3.5" /> All benchmarks
          </Link>
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="text-2xl font-extrabold text-white">{b.title}</h1>
            <span className="px-2 py-0.5 rounded-full bg-sky-500/15 text-sky-300 text-xs font-semibold">
              {Object.keys(b.queries || {}).length} queries
            </span>
            <span className="px-2 py-0.5 rounded-full bg-slate-800 text-slate-300 text-xs">
              SF {b.scale_factors.join(', ')}
            </span>
          </div>
          <p className="text-sm text-slate-300 leading-relaxed">{b.intro || b.short}</p>
          <div className="flex flex-wrap items-center gap-3 text-xs text-slate-400 pt-1">
            {b.validation && (
              <span className="inline-flex items-center gap-1 text-teal-300">
                <CheckCircle2 className="w-3.5 h-3.5" /> {b.validation}
              </span>
            )}
            {b.spec && (
              <a
                href={b.spec}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 text-sky-400 hover:underline"
              >
                Specification <ExternalLink className="w-3 h-3" />
              </a>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2 shrink-0">
          <Link
            to={`/explore?bench=${encodeURIComponent(benchmarkId)}`}
            className="px-3 py-1.5 rounded-lg text-xs font-semibold bg-slate-900 border border-slate-800 text-slate-200 hover:border-sky-500/40"
          >
            Explore results
          </Link>
          <Link
            to={`/request?bench=${encodeURIComponent(benchmarkId)}`}
            className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg text-xs font-bold bg-sky-500 text-slate-950 hover:bg-sky-400"
          >
            <Sparkles className="w-3.5 h-3.5" /> Run this benchmark
          </Link>
        </div>
      </div>

      {/* Tables, Layouts & Subsets */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        {b.tables && b.tables.length > 0 && (
          <div className="rounded-xl border border-slate-800 bg-slate-900/75 p-4 space-y-2.5">
            <div className="text-xs font-bold uppercase tracking-wider text-sky-400 flex items-center gap-1.5">
              <Database className="w-3.5 h-3.5" /> Tables ({b.tables.length})
            </div>
            <div className="flex flex-wrap gap-1.5">
              {b.tables.map((t) => (
                <code
                  key={t}
                  className="px-2 py-0.5 rounded bg-slate-950 border border-slate-800 text-[11px] text-slate-300"
                >
                  {t}
                </code>
              ))}
            </div>
          </div>
        )}

        {b.layout_details && Object.keys(b.layout_details).length > 0 && (
          <div className="rounded-xl border border-slate-800 bg-slate-900/75 p-4 space-y-2.5">
            <div className="text-xs font-bold uppercase tracking-wider text-sky-400 flex items-center gap-1.5">
              <Layers className="w-3.5 h-3.5" /> Iceberg Table Layouts ({Object.keys(b.layout_details).length})
            </div>
            <div className="space-y-2">
              {Object.entries(b.layout_details).map(([lname, ld]) => (
                <div key={lname} className="rounded-lg bg-slate-950/70 border border-slate-800/80 p-2.5 text-xs">
                  <div className="flex items-center gap-2">
                    <span className="font-mono font-bold text-white">{lname}</span>
                    {ld.validated ? (
                      <span className="text-[10px] px-1.5 py-0.5 rounded-full bg-teal-500/15 text-teal-300">
                        published setup
                      </span>
                    ) : (
                      <span className="text-[10px] px-1.5 py-0.5 rounded-full bg-amber-500/15 text-amber-300">
                        ldbench layout
                      </span>
                    )}
                  </div>
                  {ld.description && <div className="text-slate-400 mt-1 leading-relaxed">{ld.description}</div>}
                </div>
              ))}
            </div>
          </div>
        )}
      </div>

      {/* Published Runs for this benchmark */}
      {bRuns.length > 0 && (
        <div className="rounded-xl border border-slate-800 bg-slate-900/75 p-4 space-y-3">
          <div className="flex items-center justify-between gap-2">
            <div className="text-xs font-bold uppercase tracking-wider text-sky-400">
              Published Runs ({bRuns.length})
            </div>
            <Link
              to={`/runs?bench=${encodeURIComponent(bRuns[0].benchmark)}`}
              className="text-xs text-sky-400 hover:underline"
            >
              View in Runs →
            </Link>
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2.5">
            {bRuns.slice(0, 6).map((r) => {
              const d = fmtDelta(r.geomean);
              return (
                <Link
                  key={r.run_id}
                  to={`/runs/${encodeURIComponent(r.run_id)}`}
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
                    {r.profile && (
                      <>
                        <span>·</span>
                        <span>{r.profile}</span>
                      </>
                    )}
                    <span className="ml-auto">{(r.started_at || '').slice(0, 10)}</span>
                  </div>
                </Link>
              );
            })}
          </div>
        </div>
      )}

      {/* Query Catalog */}
      <div className="space-y-3">
        <div className="flex flex-wrap items-center gap-3">
          <h2 className="text-base font-bold text-white">Queries ({queryList.length})</h2>
          <div className="relative flex-1 min-w-[200px] max-w-sm">
            <Search className="w-3.5 h-3.5 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              type="search"
              value={qSearch}
              onChange={(e) => set({ q: e.target.value || null })}
              placeholder="Search query ID, description, or tag…"
              className="w-full pl-8 pr-3 py-1.5 rounded-lg bg-slate-950 border border-slate-800 text-xs text-slate-100"
            />
          </div>
          {b.subsets.length > 0 && (
            <select
              value={selectedSubset}
              onChange={(e) => set({ subset: e.target.value })}
              className="px-2.5 py-1.5 rounded-lg bg-slate-950 border border-slate-800 text-xs text-slate-200"
            >
              <option value="all">All queries</option>
              {b.subsets.map((s) => (
                <option key={s} value={s}>
                  Subset: {s} ({b.subset_details?.[s]?.queries.length ?? 0})
                </option>
              ))}
            </select>
          )}
          {allTags.length > 0 && (
            <select
              value={selectedTag}
              onChange={(e) => set({ tag: e.target.value })}
              className="px-2.5 py-1.5 rounded-lg bg-slate-950 border border-slate-800 text-xs text-slate-200"
            >
              <option value="all">All SQL tags</option>
              {allTags.map(([t, cnt]) => (
                <option key={t} value={t}>
                  {t} ({cnt})
                </option>
              ))}
            </select>
          )}
        </div>

        <div className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-900/75">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-950/70 text-slate-400 border-b border-slate-800">
              <tr>
                <th className="px-3 py-2.5 w-28">Query</th>
                <th className="px-3 py-2.5">What it examines</th>
                <th className="px-3 py-2.5">SQL Tags</th>
                <th className="px-3 py-2.5 text-right w-40">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {queryList.length === 0 ? (
                <tr>
                  <td colSpan={4} className="p-8 text-center text-slate-500">
                    No queries match your filter.
                  </td>
                </tr>
              ) : (
                queryList.map(([qid, q]) => {
                  const isOpen = openSql === qid;
                  return (
                    <Fragment key={qid}>
                      <tr className={isOpen ? 'bg-slate-800/40' : 'hover:bg-slate-800/25'}>
                        <td className="px-3 py-2.5 font-mono font-bold text-white whitespace-nowrap align-top">
                          <Link
                            to={`/queries/${encodeURIComponent(benchmarkId)}/${encodeURIComponent(qid)}`}
                            className="hover:text-sky-300"
                          >
                            {qid}
                          </Link>
                        </td>
                        <td className="px-3 py-2.5 text-slate-300 leading-relaxed align-top">
                          {q.about || <span className="text-slate-500">No description recorded.</span>}
                        </td>
                        <td className="px-3 py-2.5 align-top">
                          <div className="flex flex-wrap gap-1">
                            {(q.tags || []).map((t) => (
                              <button
                                key={t}
                                type="button"
                                onClick={() => set({ tag: selectedTag === t ? 'all' : t })}
                                title={meta?.tags?.[t] || t}
                                className={`px-1.5 py-0.5 rounded text-[10px] transition ${
                                  selectedTag === t
                                    ? 'bg-sky-500/25 text-sky-200 border border-sky-400/40'
                                    : 'bg-slate-800 text-slate-300 hover:text-sky-300'
                                }`}
                              >
                                {t}
                              </button>
                            ))}
                          </div>
                        </td>
                        <td className="px-3 py-2.5 text-right whitespace-nowrap align-top space-x-2">
                          <button
                            type="button"
                            onClick={() => setOpenSql(isOpen ? null : qid)}
                            className="inline-flex items-center gap-1 px-2 py-1 rounded-md bg-slate-800 text-slate-200 hover:bg-slate-700 font-medium"
                          >
                            {isOpen ? <ChevronDown className="w-3 h-3" /> : <ChevronRight className="w-3 h-3" />}
                            <Code2 className="w-3 h-3 text-sky-400" />
                            SQL
                          </button>
                          <Link
                            to={`/queries/${encodeURIComponent(benchmarkId)}/${encodeURIComponent(qid)}`}
                            className="inline-flex items-center gap-1 px-2 py-1 rounded-md bg-sky-500/15 text-sky-300 hover:bg-sky-500/25 font-medium"
                          >
                            <History className="w-3 h-3" />
                            Details
                          </Link>
                        </td>
                      </tr>
                      {isOpen && (
                        <tr className="bg-slate-950/60">
                          <td colSpan={4} className="px-4 py-3">
                            {!sqlMap && !sqlError ? (
                              <div className="text-slate-400 py-2">Loading canonical SQL…</div>
                            ) : sqlMap?.[qid] ? (
                              <SqlBlock sql={sqlMap[qid]} />
                            ) : (
                              <div className="text-slate-500 py-2">Canonical SQL not available for {qid}.</div>
                            )}
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </div>

      {b.disclaimer && <p className="text-xs text-slate-500 italic">{b.disclaimer}</p>}
    </div>
  );
}
