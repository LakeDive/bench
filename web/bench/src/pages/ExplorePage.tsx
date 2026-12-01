import { useMemo } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { ChevronLeft, ChevronRight, History, Search } from 'lucide-react';
import { QueryRow, SiteIndex, SiteMeta } from '../types';
import { fmtDelta, fmtTime, useJson } from '../utils';
import { queryOrder } from '../metrics';
import { usePageTitle } from '../export';

type SortKey = 'query' | 'benchmark' | 'base_ms' | 'ms' | 'ratio' | 'cpu_ratio';
type Direction = 'all' | 'faster' | 'slower';
const PAGE_SIZE = 50;

export function ExplorePage() {
  usePageTitle('Explore Queries');
  const [params, setParams] = useSearchParams();
  const bench = params.get('bench') || 'all';

  const { data: index, loading: indexLoading } = useJson<SiteIndex | null>('/data/index.json', null);
  const { data: meta } = useJson<SiteMeta | null>('/data/meta.json', null);
  const useShard = bench !== 'all' && Boolean(index?.query_shards?.includes(bench));
  const shardUrl = useShard ? `/data/queries/${encodeURIComponent(bench)}.json` : null;
  const { data: shardRows, loading: shardLoading, error: shardError } = useJson<QueryRow[]>(shardUrl, []);
  const needAll = bench === 'all' || (!indexLoading && (!useShard || Boolean(shardError)));
  const { data: allRows, loading: allLoading, error: allError } = useJson<QueryRow[]>(
    needAll ? '/data/queries.json' : null,
    [],
  );
  const rows = useShard && !shardError ? shardRows : allRows;
  const loading = (bench !== 'all' && indexLoading) || (useShard && !shardError ? shardLoading : allLoading);
  const loadError = !useShard || shardError ? allError : null;

  const q = params.get('q') || '';
  const tag = params.get('tag') || 'all';
  const dir: Direction = (['all', 'faster', 'slower'].includes(params.get('dir') || '') ? params.get('dir') : 'all') as Direction;
  const onlySig = params.get('sig') !== '0';
  const onlyPlan = params.get('plan') === '1';
  const sortKey: SortKey = (
    ['query', 'benchmark', 'base_ms', 'ms', 'ratio', 'cpu_ratio'].includes(params.get('sort') || '')
      ? params.get('sort')
      : 'ratio'
  ) as SortKey;
  const sortDesc = params.get('desc') === '1';
  const page = Math.max(1, Number(params.get('page') || 1) || 1);

  const set = (patch: Record<string, string | null>) => {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(patch)) {
      if (v === null || v === '') next.delete(k);
      else next.set(k, v);
    }
    setParams(next, { replace: true });
  };

  const benchmarks = useMemo(() => {
    const s = new Set<string>(index?.query_shards || []);
    for (const r of rows) s.add(r.benchmark);
    return [...s].sort();
  }, [rows, index]);
  const allTags = useMemo(() => {
    const s = new Set<string>();
    for (const r of rows) for (const t of r.tags || []) s.add(t);
    if (s.size === 0 && meta?.tags) for (const t of Object.keys(meta.tags)) s.add(t);
    return [...s].sort();
  }, [rows, meta]);

  const filtered = useMemo(() => {
    const term = q.trim().toLowerCase();
    const xs = rows.filter((r) => {
      if (bench !== 'all' && r.benchmark !== bench) return false;
      if (tag !== 'all') {
        const rtags = r.tags || meta?.benchmarks?.[r.benchmark]?.queries?.[r.query]?.tags || [];
        if (!rtags.includes(tag)) return false;
      }
      if (onlySig && !r.significant) return false;
      if (onlyPlan && !r.plan_changed) return false;
      if (dir === 'faster' && (r.ratio == null || r.ratio >= 1)) return false;
      if (dir === 'slower' && (r.ratio == null || r.ratio <= 1)) return false;
      if (term && !`${r.query} ${r.target} ${r.baseline} ${r.run_id}`.toLowerCase().includes(term)) return false;
      return true;
    });
    xs.sort((a, b) => {
      let cmp = 0;
      if (sortKey === 'query') cmp = queryOrder(a.query, b.query);
      else if (sortKey === 'benchmark') cmp = a.benchmark.localeCompare(b.benchmark) || queryOrder(a.query, b.query);
      else {
        const av = a[sortKey] ?? (sortDesc ? -Infinity : Infinity);
        const bv = b[sortKey] ?? (sortDesc ? -Infinity : Infinity);
        cmp = av === bv ? 0 : av - bv;
      }
      return sortDesc ? -cmp : cmp;
    });
    return xs;
  }, [rows, q, bench, tag, meta, dir, onlySig, onlyPlan, sortKey, sortDesc]);

  const totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  const safePage = Math.min(page, totalPages);
  const pageRows = useMemo(
    () => filtered.slice((safePage - 1) * PAGE_SIZE, safePage * PAGE_SIZE),
    [filtered, safePage],
  );

  const toggleSort = (key: SortKey) => {
    if (sortKey === key) set({ desc: sortDesc ? null : '1', page: null });
    else set({ sort: key, desc: key === 'base_ms' || key === 'ms' ? '1' : null, page: null });
  };
  const sortMark = (key: SortKey) => (sortKey === key ? (sortDesc ? ' ↓' : ' ↑') : '');

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-2xl font-extrabold text-white flex items-center gap-2.5">
          <Search className="w-6 h-6 text-sky-400" />
          Explore Queries
        </h1>
        <p className="text-sm text-slate-400 mt-1">
          Find the largest speedups, regressions, and plan changes across all published runs.
        </p>
      </div>

      <div className="rounded-xl border border-slate-800 bg-slate-900/75 p-4 flex flex-wrap items-center gap-3">
        <input
          type="search"
          value={q}
          onChange={(e) => set({ q: e.target.value || null, page: null })}
          placeholder="Search query, target, run…"
          className="flex-1 min-w-[200px] px-3 py-1.5 rounded-lg bg-slate-950 border border-slate-800 text-sm text-slate-100"
        />
        <select
          value={bench}
          onChange={(e) => set({ bench: e.target.value === 'all' ? null : e.target.value, page: null })}
          className="px-3 py-1.5 rounded-lg bg-slate-950 border border-slate-800 text-xs text-slate-200"
        >
          <option value="all">All benchmarks</option>
          {benchmarks.map((b) => (
            <option key={b} value={b}>
              {b}
            </option>
          ))}
        </select>

        {allTags.length > 0 && (
          <select
            value={tag}
            onChange={(e) => set({ tag: e.target.value === 'all' ? null : e.target.value, page: null })}
            className="px-3 py-1.5 rounded-lg bg-slate-950 border border-slate-800 text-xs text-slate-200"
          >
            <option value="all">All SQL tags</option>
            {allTags.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>
        )}

        <div className="inline-flex rounded-lg bg-slate-950 border border-slate-800 p-0.5 text-xs">
          {(
            [
              ['all', 'All'],
              ['faster', 'Speedups'],
              ['slower', 'Regressions'],
            ] as const
          ).map(([k, label]) => (
            <button
              key={k}
              onClick={() =>
                set({
                  dir: k === 'all' ? null : k,
                  sort: 'ratio',
                  desc: k === 'slower' ? '1' : null,
                  page: null,
                })
              }
              className={`px-2.5 py-1 rounded-md font-semibold transition ${
                dir === k
                  ? k === 'faster'
                    ? 'bg-teal-500/20 text-teal-300'
                    : k === 'slower'
                      ? 'bg-rose-500/20 text-rose-300'
                      : 'bg-sky-500/20 text-sky-200'
                  : 'text-slate-400 hover:text-slate-200'
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        <label className="inline-flex items-center gap-1.5 text-xs text-slate-300 cursor-pointer">
          <input
            type="checkbox"
            checked={onlySig}
            onChange={(e) => set({ sig: e.target.checked ? null : '0', page: null })}
            className="accent-sky-400"
          />
          Significant only
        </label>
        <label className="inline-flex items-center gap-1.5 text-xs text-slate-300 cursor-pointer">
          <input
            type="checkbox"
            checked={onlyPlan}
            onChange={(e) => set({ plan: e.target.checked ? '1' : null, page: null })}
            className="accent-amber-400"
          />
          Plan changed
        </label>
        <span className="text-xs text-slate-500 ml-auto">
          {filtered.length.toLocaleString()} match{filtered.length === 1 ? '' : 'es'}
        </span>
      </div>

      <div className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-900/75">
        <table className="w-full text-left text-xs">
          <thead className="bg-slate-950/70 text-slate-400 border-b border-slate-800 select-none">
            <tr>
              <th className="px-3 py-2.5 cursor-pointer hover:text-white" onClick={() => toggleSort('query')}>
                Query{sortMark('query')}
              </th>
              <th className="px-3 py-2.5 cursor-pointer hover:text-white" onClick={() => toggleSort('benchmark')}>
                Benchmark{sortMark('benchmark')}
              </th>
              <th className="px-3 py-2.5">Target vs Baseline</th>
              <th className="px-3 py-2.5 text-right cursor-pointer hover:text-white" onClick={() => toggleSort('base_ms')}>
                Base{sortMark('base_ms')}
              </th>
              <th className="px-3 py-2.5 text-right cursor-pointer hover:text-white" onClick={() => toggleSort('ms')}>
                Target{sortMark('ms')}
              </th>
              <th className="px-3 py-2.5 text-right cursor-pointer hover:text-white" onClick={() => toggleSort('ratio')}>
                Wall Δ{sortMark('ratio')}
              </th>
              <th className="px-3 py-2.5 text-right cursor-pointer hover:text-white" onClick={() => toggleSort('cpu_ratio')}>
                CPU Δ{sortMark('cpu_ratio')}
              </th>
              <th className="px-3 py-2.5">Plan</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/70">
            {loading ? (
              Array.from({ length: 8 }).map((_, i) => (
                <tr key={i} className="animate-pulse">
                  <td colSpan={8} className="px-3 py-3">
                    <div className="h-4 rounded bg-slate-800/80 w-full" />
                  </td>
                </tr>
              ))
            ) : loadError ? (
              <tr>
                <td colSpan={8} className="p-8 text-center text-rose-400">
                  Could not load queries: {loadError}
                </td>
              </tr>
            ) : pageRows.length === 0 ? (
              <tr>
                <td colSpan={8} className="p-8 text-center text-slate-500">
                  No matching query comparisons.
                </td>
              </tr>
            ) : (
              pageRows.map((r, i) => {
                const wd = fmtDelta(r.ratio);
                const cd = fmtDelta(r.cpu_ratio);
                return (
                  <tr key={`${r.run_id}-${r.query}-${i}`} className="hover:bg-slate-800/40">
                    <td className="px-3 py-2 font-mono font-bold text-white whitespace-nowrap">
                      <Link
                        to={`/runs/${encodeURIComponent(r.run_id)}?q=${encodeURIComponent(r.query)}`}
                        className="hover:text-sky-300"
                        title={meta?.benchmarks?.[r.benchmark]?.queries?.[r.query]?.about || undefined}
                      >
                        {r.query}
                      </Link>
                      <Link
                        to={`/queries/${encodeURIComponent(r.benchmark)}/${encodeURIComponent(r.query)}`}
                        title="Query description, SQL & release history"
                        className="ml-1.5 inline-flex text-slate-500 hover:text-sky-400 align-middle"
                      >
                        <History className="w-3 h-3" />
                      </Link>
                    </td>
                    <td className="px-3 py-2 text-slate-300">
                      <Link
                        to={`/benchmarks/${encodeURIComponent(r.benchmark)}`}
                        className="hover:text-sky-300 transition"
                        title={meta?.benchmarks?.[r.benchmark]?.short || 'View benchmark overview'}
                      >
                        {r.benchmark}
                      </Link>{' '}
                      SF{r.sf}
                    </td>
                    <td className="px-3 py-2 text-slate-300">
                      {r.target} <span className="text-slate-500">vs {r.baseline}</span>
                    </td>
                    <td className="px-3 py-2 text-right font-mono text-slate-400">{fmtTime(r.base_ms)}</td>
                    <td className="px-3 py-2 text-right font-mono text-slate-200">{fmtTime(r.ms)}</td>
                    <td
                      className={`px-3 py-2 text-right font-mono font-bold ${
                        wd.tone === 'good' ? 'text-teal-300' : wd.tone === 'bad' ? 'text-rose-400' : 'text-slate-400'
                      }`}
                    >
                      {wd.text}
                    </td>
                    <td
                      className={`px-3 py-2 text-right font-mono ${
                        cd.tone === 'good' ? 'text-teal-300' : cd.tone === 'bad' ? 'text-rose-400' : 'text-slate-400'
                      }`}
                    >
                      {cd.text}
                    </td>
                    <td className="px-3 py-2">
                      {r.plan_changed ? (
                        <span className="px-2 py-0.5 rounded-full bg-amber-500/15 text-amber-300">changed</span>
                      ) : (
                        <span className="text-slate-500">same</span>
                      )}
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>

      {totalPages > 1 && (
        <div className="flex items-center justify-between text-xs text-slate-400">
          <span>
            Page {safePage} of {totalPages} ({(safePage - 1) * PAGE_SIZE + 1}–{Math.min(safePage * PAGE_SIZE, filtered.length)} of{' '}
            {filtered.length})
          </span>
          <div className="flex items-center gap-2">
            <button
              disabled={safePage <= 1}
              onClick={() => set({ page: safePage - 1 <= 1 ? null : String(safePage - 1) })}
              className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-slate-900 border border-slate-800 text-slate-200 disabled:opacity-40 hover:border-sky-500/40"
            >
              <ChevronLeft className="w-3.5 h-3.5" /> Prev
            </button>
            <button
              disabled={safePage >= totalPages}
              onClick={() => set({ page: String(safePage + 1) })}
              className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-slate-900 border border-slate-800 text-slate-200 disabled:opacity-40 hover:border-sky-500/40"
            >
              Next <ChevronRight className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
