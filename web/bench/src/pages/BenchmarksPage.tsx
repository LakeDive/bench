import { useMemo, useState } from 'react';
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
  List,
  SearchX,
  Sparkles,
} from 'lucide-react';
import { RequestLink } from '../components/RequestLink';
import { RunSummary, SiteMeta } from '../types';
import { useJson } from '../utils';
import { queryOrder } from '../metrics';
import { usePageTitle } from '../export';
import { SqlBlock } from '../components/SqlBlock';
import { Badge, Button, PageHeader, SearchInput, Select, buttonClass } from '../ui/controls';
import { Delta } from '../ui/Delta';
import { EmptyState, Skeleton } from '../ui/states';

const BENCH_ORDER = ['tpch', 'tpcds', 'clickbench', 'ssb', 'hierarchy', 'logistics'];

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
      <PageHeader
        icon={<Database />}
        title="Benchmarks and query catalog"
        description={
          <>
            Every analytical benchmark suite in LakeDive Bench: what each suite models, its Iceberg table layouts,
            every query&apos;s plain-English explanation, canonical SQL, and published runs.
          </>
        }
        actions={
          <RequestLink className={buttonClass('primary', 'md')}>
            <Sparkles className="w-3.5 h-3.5" /> Request a benchmark
          </RequestLink>
        }
      />

      {loading ? (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4" role="status" aria-label="Loading benchmarks">
          {Array.from({ length: 4 }).map((_, i) => (
            <div key={i} className="ld-card p-5 space-y-4">
              <Skeleton className="h-5 w-48" />
              <Skeleton className="h-9 w-full" />
              <div className="space-y-2">
                <Skeleton className="h-3 w-full" />
                <Skeleton className="h-3 w-5/6" />
                <Skeleton className="h-3 w-2/3" />
              </div>
            </div>
          ))}
        </div>
      ) : (
        <div className={`grid grid-cols-1 md:grid-cols-2 ${benchIds.length === 5 ? 'lg:grid-cols-6' : ''} gap-4`}>
          {benchIds.map((id, idx) => {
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
            const href = `/benchmarks/${encodeURIComponent(id)}`;
            const facts: Array<{ label: string; value: string | number }> = [
              { label: qEntries.length === 1 ? 'Query' : 'Queries', value: qEntries.length },
              ...(b.tables ? [{ label: b.tables.length === 1 ? 'Table' : 'Tables', value: b.tables.length }] : []),
              { label: b.layouts.length === 1 ? 'Layout' : 'Layouts', value: b.layouts.length },
              { label: bRuns.length === 1 ? 'Run' : 'Runs', value: bRuns.length },
              { label: 'Scale factors', value: b.scale_factors.map((sf) => `SF${sf}`).join(' · ') },
            ];
            const bentoSpan = benchIds.length === 5 ? (idx < 2 ? 'lg:col-span-3' : 'lg:col-span-2') : '';

            return (
              <article
                key={id}
                className={`ld-card-interactive p-5 flex flex-col gap-4 min-w-0 ${bentoSpan}`}
              >
                <div className="space-y-3 min-w-0">
                  <div className="flex items-start justify-between gap-2">
                    <h2 className="text-[16px] font-semibold text-fg leading-snug">
                      <Link to={href} className="hover:text-accent-text transition-colors">
                        {b.title}
                      </Link>
                    </h2>
                    <Badge tone="accent" className="shrink-0 tabular-nums">{qEntries.length} queries</Badge>
                  </div>

                  <dl className="grid grid-cols-4 gap-x-3 gap-y-2 py-2.5 px-3 rounded-lg bg-surface-2 border border-line/70">
                    {facts.map((f) => (
                      <div key={f.label} className={`min-w-0 ${f.label === 'Scale factors' ? 'col-span-4 pt-1 border-t border-line/60 flex items-center justify-between gap-2' : ''}`}>
                        <dt className="text-[11px] text-faint">{f.label}</dt>
                        <dd className="text-[13px] font-semibold text-fg tabular-nums">{f.value}</dd>
                      </div>
                    ))}
                  </dl>

                  <p className="text-[13px] text-fg-2 leading-relaxed">{b.intro || b.short}</p>

                  {b.validation && (
                    <div className="text-xs text-muted flex items-start gap-1.5">
                      <CheckCircle2 className="w-3.5 h-3.5 text-good shrink-0 mt-px" />
                      <span className="min-w-0">{b.validation}</span>
                    </div>
                  )}

                  {topTags.length > 0 && (
                    <ul className="flex flex-wrap gap-1" aria-label="Most common SQL tags">
                      {topTags.map(([t, count]) => (
                        <li key={t}>
                          <Link
                            to={`${href}?tag=${encodeURIComponent(t)}`}
                            title={meta?.tags?.[t] || t}
                            className="inline-flex items-center gap-1 h-5 px-1.5 rounded text-[11px] text-muted bg-raised/70 hover:text-fg hover:bg-raised transition-colors"
                          >
                            {t}
                            <span className="text-faint tabular-nums">{count}</span>
                          </Link>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>

                <div className="mt-auto pt-3 border-t border-line flex flex-wrap items-center justify-between gap-2">
                  <Link
                    to={href}
                    className="inline-flex items-center gap-1 text-[13px] font-medium text-accent-text hover:underline"
                  >
                    Explore all <span className="tabular-nums">{qEntries.length}</span> queries and SQL
                    <ArrowRight className="w-3.5 h-3.5" />
                  </Link>
                  <div className="flex items-center gap-1.5">
                    {bRuns.length > 0 && (
                      <Link to={`/runs?bench=${encodeURIComponent(bRuns[0].benchmark)}`} className={buttonClass('secondary', 'sm')}>
                        View runs
                      </Link>
                    )}
                    <RequestLink to={`/request?bench=${encodeURIComponent(id)}`} className={buttonClass('secondary', 'sm')}>
                      Benchmark it
                    </RequestLink>
                  </div>
                </div>
              </article>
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

  if (loading) {
    return (
      <div className="space-y-6" role="status" aria-label="Loading benchmark reference">
        <div className="space-y-3">
          <Skeleton className="h-3 w-24" />
          <Skeleton className="h-7 w-64" />
          <Skeleton className="h-4 w-full max-w-2xl" />
          <Skeleton className="h-4 w-2/3 max-w-xl" />
        </div>
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 items-start">
          <Skeleton className="h-32 w-full" />
          <Skeleton className="h-32 w-full" />
        </div>
        <Skeleton className="h-64 w-full" />
      </div>
    );
  }
  if (!b) {
    return (
      <div className="ld-card">
        <EmptyState
          icon={<SearchX className="w-5 h-5" />}
          title={`Unknown benchmark "${benchmarkId}"`}
          action={
            <Link to="/benchmarks" className={buttonClass('secondary', 'md')}>
              <ArrowLeft className="w-3.5 h-3.5" /> Back to all benchmarks
            </Link>
          }
        >
          Check the URL or pick a suite from the catalog.
        </EmptyState>
      </div>
    );
  }

  const totalQueries = Object.keys(b.queries || {}).length;
  const layoutEntries = Object.entries(b.layout_details || {});

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="space-y-3">
        <Link to="/benchmarks" className="inline-flex items-center gap-1 text-xs text-muted hover:text-fg transition-colors">
          <ArrowLeft className="w-3.5 h-3.5" /> All benchmarks
        </Link>
        <PageHeader
          title={b.title}
          description={b.intro || b.short}
          actions={
            <>
              <Link to={`/explore?bench=${encodeURIComponent(benchmarkId)}`} className={buttonClass('secondary', 'md')}>
                Explore results
              </Link>
              <RequestLink to={`/request?bench=${encodeURIComponent(benchmarkId)}`} className={buttonClass('primary', 'md')}>
                <Sparkles className="w-3.5 h-3.5" /> Run this benchmark
              </RequestLink>
            </>
          }
        >
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2 mt-3 text-xs">
            <Badge tone="accent">
              <span className="tabular-nums">{totalQueries}</span> queries
            </Badge>
            <Badge>
              SF <span className="tabular-nums">{b.scale_factors.join(', ')}</span>
            </Badge>
            {b.validation && (
              <span className="inline-flex items-center gap-1 text-muted">
                <CheckCircle2 className="w-3.5 h-3.5 text-good shrink-0" /> {b.validation}
              </span>
            )}
            {b.spec && (
              <a
                href={b.spec}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 text-accent-text hover:underline font-medium"
              >
                Specification <ExternalLink className="w-3 h-3" />
              </a>
            )}
          </div>
        </PageHeader>
      </div>

      {/* Tables and layouts */}
      {((b.tables && b.tables.length > 0) || layoutEntries.length > 0) && (
        <div className="grid grid-cols-1 gap-4">
          {b.tables && b.tables.length > 0 && (
            <section className="ld-card p-4 space-y-3 min-w-0" aria-labelledby="bench-tables">
              <h2 id="bench-tables" className="text-sm font-semibold text-fg flex items-center gap-2">
                <Database className="w-3.5 h-3.5 text-muted" /> Tables
                <span className="text-faint font-normal tabular-nums">{b.tables.length}</span>
              </h2>
              <ul className="flex flex-wrap gap-1.5">
                {b.tables.map((t) => (
                  <li key={t} className="max-w-full">
                    <code className="inline-block max-w-full break-all px-1.5 py-0.5 rounded-md bg-surface-2 ring-1 ring-inset ring-line font-mono text-[12px] text-fg-2">
                      {t}
                    </code>
                  </li>
                ))}
              </ul>
            </section>
          )}

          {layoutEntries.length > 0 && (
            <section className="ld-card p-4 space-y-3 min-w-0" aria-labelledby="bench-layouts">
              <h2 id="bench-layouts" className="text-sm font-semibold text-fg flex items-center gap-2">
                <Layers className="w-3.5 h-3.5 text-muted" /> Iceberg table layouts
                <span className="text-faint font-normal tabular-nums">{layoutEntries.length}</span>
              </h2>
              <ul className="rounded-lg border border-line divide-y divide-line overflow-hidden">
                {layoutEntries.map(([lname, ld]) => (
                  <li key={lname} className="px-3 py-2.5 bg-surface-2 text-xs min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-[12px] font-medium text-fg break-all">{lname}</span>
                      {ld.validated ? <Badge tone="good">Published setup</Badge> : <Badge tone="accent">ldbench layout</Badge>}
                    </div>
                    {ld.description && <p className="text-muted mt-1 leading-relaxed">{ld.description}</p>}
                  </li>
                ))}
              </ul>
            </section>
          )}
        </div>
      )}

      {/* Published runs for this benchmark */}
      {bRuns.length > 0 && (
        <section className="ld-card overflow-hidden" aria-labelledby="bench-runs">
          <div className="flex items-center justify-between gap-3 px-4 py-2.5 border-b border-line">
            <h2 id="bench-runs" className="text-sm font-semibold text-fg flex items-center gap-2">
              <List className="w-3.5 h-3.5 text-muted" /> Published runs
              <span className="text-faint font-normal tabular-nums">{bRuns.length}</span>
            </h2>
            <Link to={`/runs?bench=${encodeURIComponent(bRuns[0].benchmark)}`} className={buttonClass('ghost', 'sm', '-mr-1.5')}>
              View in runs <ArrowRight className="w-3.5 h-3.5" />
            </Link>
          </div>
          <ul className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-1 p-1.5">
            {bRuns.slice(0, 6).map((r) => (
              <li key={r.run_id} className="min-w-0">
                <Link
                  to={`/runs/${encodeURIComponent(r.run_id)}`}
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
                    {r.profile && (
                      <>
                        <span aria-hidden>·</span>
                        <span className="truncate">{r.profile}</span>
                      </>
                    )}
                    <span className="ml-auto shrink-0 tabular-nums">{(r.started_at || '').slice(0, 10)}</span>
                  </div>
                </Link>
              </li>
            ))}
          </ul>
        </section>
      )}

      {/* Query catalog */}
      <section className="space-y-3" aria-labelledby="bench-queries">
        <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
          <h2 id="bench-queries" className="text-base font-semibold text-fg">
            Queries <span className="text-faint font-normal tabular-nums">{queryList.length}</span>
          </h2>
          <div className="flex flex-wrap items-center gap-2 min-w-0">
            <SearchInput
              value={qSearch}
              onChange={(e) => set({ q: e.target.value || null })}
              placeholder="Search query ID, description, or tag…"
              aria-label="Search queries"
              className="w-full sm:w-72"
            />
            {b.subsets.length > 0 && (
              <Select aria-label="Query subset" value={selectedSubset} onChange={(e) => set({ subset: e.target.value })} className="max-w-full">
                <option value="all">All queries</option>
                {b.subsets.map((s) => (
                  <option key={s} value={s}>
                    Subset: {s} ({b.subset_details?.[s]?.queries.length ?? 0})
                  </option>
                ))}
              </Select>
            )}
            {allTags.length > 0 && (
              <Select aria-label="SQL tag" value={selectedTag} onChange={(e) => set({ tag: e.target.value })} className="max-w-full">
                <option value="all">All SQL tags</option>
                {allTags.map(([t, cnt]) => (
                  <option key={t} value={t}>
                    {t} ({cnt})
                  </option>
                ))}
              </Select>
            )}
          </div>
        </div>

        <div className="ld-card overflow-hidden">
          {/* Column header, shown from md up */}
          <div
            className="hidden md:grid grid-cols-[7rem_minmax(0,1fr)_minmax(0,15rem)_9.5rem] gap-4 px-4 h-9 items-center bg-surface-2 border-b border-line text-xs font-medium text-muted"
            aria-hidden
          >
            <span>Query</span>
            <span>What it examines</span>
            <span>SQL tags</span>
            <span />
          </div>

          {queryList.length === 0 ? (
            <EmptyState icon={<SearchX className="w-5 h-5" />} title="No queries match your filter">
              Clear the search or pick a different subset or tag.
            </EmptyState>
          ) : (
            <ul className="divide-y divide-line">
              {queryList.map(([qid, q]) => {
                const isOpen = openSql === qid;
                const qHref = `/queries/${encodeURIComponent(benchmarkId)}/${encodeURIComponent(qid)}`;
                return (
                  <li key={qid} className={isOpen ? 'bg-raised/30' : ''}>
                    <div className="grid grid-cols-[minmax(0,1fr)_auto] md:grid-cols-[7rem_minmax(0,1fr)_minmax(0,15rem)_9.5rem] gap-x-4 gap-y-2 px-4 py-3 hover:bg-raised/40 transition-colors">
                      <div className="font-mono text-[13px] font-medium text-fg md:pt-0.5 min-w-0 break-all">
                        <Link to={qHref} className="hover:text-accent-text transition-colors">
                          {qid}
                        </Link>
                      </div>
                      <p className="col-span-2 md:col-span-1 row-start-2 md:row-start-auto text-[13px] text-fg-2 leading-relaxed min-w-0">
                        {q.about || <span className="text-faint">No description recorded.</span>}
                      </p>
                      <div className="col-span-2 md:col-span-1 row-start-3 md:row-start-auto flex flex-wrap content-start gap-1 min-w-0">
                        {(q.tags || []).map((t) => {
                          const on = selectedTag === t;
                          return (
                            <button
                              key={t}
                              type="button"
                              aria-pressed={on}
                              onClick={() => set({ tag: on ? 'all' : t })}
                              title={meta?.tags?.[t] || t}
                              className={`inline-flex items-center h-5 px-1.5 rounded text-[11px] transition-colors ${
                                on ? 'bg-fg text-canvas' : 'bg-raised/70 text-muted hover:text-fg hover:bg-raised'
                              }`}
                            >
                              {t}
                            </button>
                          );
                        })}
                      </div>
                      <div className="col-start-2 row-start-1 md:col-start-auto md:row-start-auto flex items-start justify-end gap-0.5 -mr-1.5 -mt-0.5">
                        <Button
                          variant="ghost"
                          size="sm"
                          aria-expanded={isOpen}
                          aria-label={`${isOpen ? 'Hide' : 'Show'} SQL for ${qid}`}
                          onClick={() => setOpenSql(isOpen ? null : qid)}
                          className={isOpen ? 'text-fg bg-raised' : ''}
                        >
                          {isOpen ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
                          <Code2 className="w-3.5 h-3.5" />
                          SQL
                        </Button>
                        <Link to={qHref} className={buttonClass('ghost', 'sm')}>
                          <History className="w-3.5 h-3.5" />
                          Details
                        </Link>
                      </div>
                    </div>
                    {isOpen && (
                      <div className="px-4 pb-4 pt-1 animate-fade-in">
                        {!sqlMap && !sqlError ? (
                          <Skeleton className="h-32 w-full" />
                        ) : sqlMap?.[qid] ? (
                          <SqlBlock sql={sqlMap[qid]} />
                        ) : (
                          <p className="text-[13px] text-muted py-2">Canonical SQL not available for {qid}.</p>
                        )}
                      </div>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      </section>

      {b.disclaimer && <p className="text-xs text-faint leading-relaxed">{b.disclaimer}</p>}
    </div>
  );
}
