import { useMemo } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { ChevronLeft, ChevronRight, History, Search } from 'lucide-react';
import { QueryRow, SiteIndex, SiteMeta } from '../types';
import { fmtTime, useJson } from '../utils';
import { queryOrder } from '../metrics';
import { usePageTitle } from '../export';
import { Badge, buttonClass, Checkbox, PageHeader, SearchInput, SegmentedControl, Select, SortHeader, tableHeadClass, Toolbar, shortId } from '../ui/controls';
import { Delta, Percentile } from '../ui/Delta';
import { EmptyState, ErrorState, SkeletonRows } from '../ui/states';
import { Arrow } from '../ui/Arrow';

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

  /**
   * Percentile of each row's wall-time ratio within the current filter: the share of
   * compared queries this one is faster than (P99 = among the biggest speedups).
   */
  const percentileOf = useMemo(() => {
    const sorted = filtered.map((r) => r.ratio).filter((x): x is number => x != null && Number.isFinite(x)).sort((a, b) => a - b);
    const n = sorted.length;
    return (ratio: number | null | undefined): number | null => {
      if (ratio == null || n < 2) return null;
      // count of rows with a strictly larger (slower) ratio
      let lo = 0;
      let hi = n;
      while (lo < hi) {
        const mid = (lo + hi) >> 1;
        if (sorted[mid] <= ratio) lo = mid + 1;
        else hi = mid;
      }
      return ((n - lo) / (n - 1)) * 100;
    };
  }, [filtered]);

  const toggleSort = (key: SortKey) => {
    if (sortKey === key) set({ desc: sortDesc ? null : '1', page: null });
    else set({ sort: key, desc: key === 'base_ms' || key === 'ms' ? '1' : null, page: null });
  };
  const benchName = (id: string) => meta?.benchmarks?.[id]?.title || id;
  const runHref = (r: QueryRow) => `/runs/${encodeURIComponent(r.run_id)}?q=${encodeURIComponent(r.query)}`;
  const historyHref = (r: QueryRow) => `/queries/${encodeURIComponent(r.benchmark)}/${encodeURIComponent(r.query)}`;
  const sh = (key: SortKey, label: string, align: 'left' | 'right' = 'left', className = '') => (
    <SortHeader label={label} align={align} active={sortKey === key} desc={sortDesc} onClick={() => toggleSort(key)} className={className} />
  );

  return (
    <div className="space-y-6">
      <PageHeader
        icon={<Search />}
        title="Explore queries"
        description="Find the largest speedups, regressions, and plan changes across all published runs."
      />

      <Toolbar>
        <SearchInput
          value={q}
          onChange={(e) => set({ q: e.target.value || null, page: null })}
          placeholder="Search query, target, run…"
          aria-label="Search queries"
          className="flex-1 min-w-[200px]"
        />
        <Select value={bench} onChange={(e) => set({ bench: e.target.value === 'all' ? null : e.target.value, page: null })} aria-label="Benchmark">
          <option value="all">All benchmarks</option>
          {benchmarks.map((b) => (
            <option key={b} value={b}>
              {b}
            </option>
          ))}
        </Select>
        {allTags.length > 0 && (
          <Select value={tag} onChange={(e) => set({ tag: e.target.value === 'all' ? null : e.target.value, page: null })} aria-label="SQL tag">
            <option value="all">All SQL tags</option>
            {allTags.map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </Select>
        )}
        <SegmentedControl
          ariaLabel="Direction"
          value={dir}
          onChange={(k) =>
            set({
              dir: k === 'all' ? null : k,
              sort: 'ratio',
              desc: k === 'slower' ? '1' : null,
              page: null,
            })
          }
          options={[
            { value: 'all', label: 'All' },
            { value: 'faster', label: <span className={dir === 'faster' ? 'text-good' : ''}>Speedups</span> },
            { value: 'slower', label: <span className={dir === 'slower' ? 'text-bad' : ''}>Regressions</span> },
          ]}
        />
        <div className="flex items-center gap-4 px-1">
          <Checkbox checked={onlySig} onChange={(v) => set({ sig: v ? null : '0', page: null })}>Significant only</Checkbox>
          <Checkbox checked={onlyPlan} onChange={(v) => set({ plan: v ? '1' : null, page: null })}>Plan changed</Checkbox>
        </div>
        <span className="text-xs text-faint ml-auto px-1 tabular-nums" aria-live="polite">
          {filtered.length.toLocaleString()} match{filtered.length === 1 ? '' : 'es'}
        </span>
      </Toolbar>

      <div className="ld-card overflow-hidden">
        {loading ? (
          <SkeletonRows rows={10} cols={7} />
        ) : loadError ? (
          <ErrorState title="Could not load queries" detail={loadError} />
        ) : pageRows.length === 0 ? (
          <EmptyState title="No matching query comparisons">Loosen the filters, for example turn off “Significant only”.</EmptyState>
        ) : (
          <>
            <div className="hidden md:block overflow-x-auto">
              <table className="w-full text-left text-[13px]">
                <thead className={tableHeadClass}>
                  <tr>
                    {sh('query', 'Query', 'left', 'pl-4')}
                    {sh('benchmark', 'Benchmark')}
                    <th scope="col" className="px-3 h-9 font-medium text-muted text-left">Target vs baseline</th>
                    {sh('base_ms', 'Base', 'right')}
                    {sh('ms', 'Target', 'right')}
                    {sh('ratio', 'Wall Δ', 'right')}
                    {sh('cpu_ratio', 'CPU Δ', 'right')}
                    <th scope="col" className="px-3 h-9 font-medium text-muted text-left" title="Share of queries in this view that this one is faster than">
                      Percentile
                    </th>
                    <th scope="col" className="pr-4 pl-3 h-9 font-medium text-muted text-left">Plan</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {pageRows.map((r, i) => (
                    <tr key={`${r.run_id}-${r.query}-${i}`} className="hover:bg-raised/50 transition-colors">
                      <td className="pl-4 pr-3 py-2.5 whitespace-nowrap">
                        <Link
                          to={runHref(r)}
                          className="font-mono font-medium text-fg hover:text-accent-text"
                          title={meta?.benchmarks?.[r.benchmark]?.queries?.[r.query]?.about || undefined}
                        >
                          {r.query}
                        </Link>
                        <Link
                          to={historyHref(r)}
                          title="Query description, SQL & release history"
                          aria-label={`${r.query} release history`}
                          className="ml-1.5 inline-flex text-faint hover:text-accent-text align-middle"
                        >
                          <History className="w-3 h-3" />
                        </Link>
                      </td>
                      <td className="px-3 py-2.5 text-fg-2 whitespace-nowrap">
                        <Link
                          to={`/benchmarks/${encodeURIComponent(r.benchmark)}`}
                          className="hover:text-accent-text transition-colors"
                          title={meta?.benchmarks?.[r.benchmark]?.short || 'View benchmark overview'}
                        >
                          {benchName(r.benchmark)}
                        </Link>{' '}
                        <span className="text-muted">SF{r.sf}</span>
                      </td>
                      <td className="px-3 py-2.5 max-w-[340px]">
                        <div className="truncate font-mono text-[12px] text-fg-2" title={r.target}>{shortId(r.target)}</div>
                        <div className="truncate font-mono text-[11px] text-faint" title={r.baseline}>vs {shortId(r.baseline)}</div>
                      </td>
                      <td className="px-3 py-2.5 text-right text-muted">{fmtTime(r.base_ms)}</td>
                      <td className="px-3 py-2.5 text-right text-fg">{fmtTime(r.ms)}</td>
                      <td className="px-3 py-2.5 text-right">
                        <Delta ratio={r.ratio} size="sm" significant={r.significant} />
                      </td>
                      <td className="px-3 py-2.5 text-right">
                        <Delta ratio={r.cpu_ratio} size="sm" arrow={false} className="font-medium" />
                      </td>
                      <td className="px-3 py-2.5">
                        <Percentile p={percentileOf(r.ratio)} />
                      </td>
                      <td className="pr-4 pl-3 py-2.5">
                        {r.plan_changed ? (
                          <span className="inline-flex items-center gap-1.5 text-xs text-fg-2" title="Query plan changed between baseline and target">
                            <span className="w-1.5 h-1.5 rounded-full bg-warn" aria-hidden />
                            Changed
                          </span>
                        ) : (
                          <span
                            className="text-faint text-xs"
                            aria-label={r.plan_changed === null ? 'Plan not captured' : 'Plan unchanged'}
                          >–</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <ul className="md:hidden divide-y divide-line">
              {pageRows.map((r, i) => (
                <li key={`${r.run_id}-${r.query}-${i}`} className="px-4 py-3">
                  <div className="flex items-center justify-between gap-3">
                    <Link to={runHref(r)} className="min-w-0 flex items-baseline gap-2">
                      <span className="font-mono text-[13px] font-medium text-fg">{r.query}</span>
                      <span className="text-xs text-muted truncate">
                        {benchName(r.benchmark)} SF{r.sf}
                      </span>
                    </Link>
                    <Link to={historyHref(r)} aria-label={`${r.query} release history`} className="text-faint hover:text-accent-text shrink-0 -ml-1">
                      <History className="w-3.5 h-3.5" />
                    </Link>
                    <span className="flex-1" />
                    <Delta ratio={r.ratio} variant="chip" size="xs" significant={r.significant} className="shrink-0" />
                  </div>
                  <div className="mt-1 truncate font-mono text-[11px] text-faint" title={`${r.target} vs ${r.baseline}`}>
                    {shortId(r.target)} vs {shortId(r.baseline)}
                  </div>
                  <div className="mt-2 grid grid-cols-[1fr_auto] items-center gap-x-3 gap-y-1.5 text-[11px] text-faint">
                    <span className="inline-flex items-center gap-1 whitespace-nowrap tabular-nums text-xs">
                      {fmtTime(r.base_ms)} <Arrow /> <span className="text-fg font-medium">{fmtTime(r.ms)}</span>
                    </span>
                    <span className="whitespace-nowrap text-right">
                      CPU <Delta ratio={r.cpu_ratio} size="xs" arrow={false} />
                    </span>
                    <span className="flex items-center gap-2">
                      <Percentile p={percentileOf(r.ratio)} />
                      {r.plan_changed && (
                        <span className="inline-flex items-center gap-1 text-fg-2">
                          <span className="w-1.5 h-1.5 rounded-full bg-warn" aria-hidden /> Plan changed
                        </span>
                      )}
                    </span>
                  </div>
                </li>
              ))}
            </ul>
          </>
        )}
      </div>

      {totalPages > 1 && (
        <nav className="flex flex-wrap items-center justify-between gap-3 text-xs text-muted" aria-label="Pagination">
          <span className="tabular-nums">
            Page {safePage} of {totalPages} ({(safePage - 1) * PAGE_SIZE + 1}–{Math.min(safePage * PAGE_SIZE, filtered.length)} of{' '}
            {filtered.length.toLocaleString()})
          </span>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              disabled={safePage <= 1}
              onClick={() => set({ page: safePage - 1 <= 1 ? null : String(safePage - 1) })}
              className={buttonClass('secondary', 'sm')}
            >
              <ChevronLeft className="w-3.5 h-3.5" /> Prev
            </button>
            <button
              type="button"
              disabled={safePage >= totalPages}
              onClick={() => set({ page: String(safePage + 1) })}
              className={buttonClass('secondary', 'sm')}
            >
              Next <ChevronRight className="w-3.5 h-3.5" />
            </button>
          </div>
        </nav>
      )}
    </div>
  );
}
