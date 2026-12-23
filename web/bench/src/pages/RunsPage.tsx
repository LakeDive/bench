import { useMemo } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { CheckCircle2, List } from 'lucide-react';
import { isLoadKind, RunSummary } from '../types';
import { fmtTime, useJson } from '../utils';
import { usePageTitle } from '../export';
import { Badge, buttonClass, Checkbox, PageHeader, SearchInput, Select, SortHeader, tableHeadClass, Toolbar, shortId } from '../ui/controls';
import { Delta, DeltaBar, deltaRange } from '../ui/Delta';
import { EmptyState, ErrorState, SkeletonRows } from '../ui/states';

type SortKey = 'started_at' | 'name' | 'geomean' | 'total';

export function RunsPage() {
  usePageTitle('Runs');
  const { data: runs, loading, error } = useJson<RunSummary[]>('/data/runs.json', []);
  const [params, setParams] = useSearchParams();

  const q = params.get('q') || '';
  const bench = params.get('bench') || 'all';
  const profile = params.get('profile') || 'all';
  const kind = params.get('kind') || 'all';
  const onlyVerified = params.get('verified') !== '0';
  const sortKey: SortKey = (['started_at', 'name', 'geomean', 'total'].includes(params.get('sort') || '')
    ? params.get('sort')
    : 'started_at') as SortKey;
  const sortAsc = params.get('asc') === '1';

  const set = (patch: Record<string, string | null>) => {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(patch)) {
      if (v === null || v === '' || v === 'all') next.delete(k);
      else next.set(k, v);
    }
    setParams(next, { replace: true });
  };

  const benchmarks = useMemo(() => [...new Set(runs.map((r) => r.benchmark))].sort(), [runs]);
  const profiles = useMemo(() => [...new Set(runs.map((r) => r.profile).filter(Boolean) as string[])].sort(), [runs]);

  const filtered = useMemo(() => {
    const term = q.trim().toLowerCase();
    const xs = runs.filter((r) => {
      if (bench !== 'all' && r.benchmark !== bench) return false;
      if (profile !== 'all' && r.profile !== profile) return false;
      if (kind === 'benchmark' && isLoadKind(r.kind)) return false;
      if ((kind === 'load' || kind === 'replay') && r.kind !== kind) return false;
      if (onlyVerified && !r.verified) return false;
      if (term) {
        const hay = [
          r.name,
          r.run_id,
          r.benchmark,
          r.benchmark_id,
          `sf${r.scale_factor}`,
          r.layout,
          r.profile,
          r.kind,
          r.requested_by,
          r.workload_id,
          ...(r.labels || []),
          ...r.configs.map((c) => `${c.id} ${c.version || ''}`),
        ]
          .filter(Boolean)
          .join(' ')
          .toLowerCase();
        if (!hay.includes(term)) return false;
      }
      return true;
    });
    xs.sort((a, b) => {
      let cmp = 0;
      if (sortKey === 'started_at') cmp = (a.started_at || '').localeCompare(b.started_at || '');
      else if (sortKey === 'name') cmp = (a.name || '').localeCompare(b.name || '');
      else if (sortKey === 'geomean') {
        const av = a.geomean ?? (sortAsc ? Infinity : -Infinity);
        const bv = b.geomean ?? (sortAsc ? Infinity : -Infinity);
        cmp = av === bv ? 0 : av - bv;
      } else {
        const av = a.configs[0]?.total_ms ?? (sortAsc ? Infinity : -Infinity);
        const bv = b.configs[0]?.total_ms ?? (sortAsc ? Infinity : -Infinity);
        cmp = av === bv ? 0 : av - bv;
      }
      return sortAsc ? cmp : -cmp;
    });
    return xs;
  }, [runs, q, bench, profile, kind, onlyVerified, sortKey, sortAsc]);

  const toggleSort = (key: SortKey) => {
    if (sortKey === key) set({ asc: sortAsc ? null : '1' });
    else set({ sort: key === 'started_at' ? null : key, asc: key === 'name' || key === 'geomean' ? '1' : null });
  };
  const barRange = deltaRange(filtered.map((r) => r.geomean));
  const fmtStarted = (v: string) => (v || '').replace('T', ' ').slice(0, 16);
  const runHref = (r: RunSummary) => `/runs/${encodeURIComponent(r.run_id)}`;

  return (
    <div className="space-y-6">
      <PageHeader
        icon={<List />}
        title="All published runs"
        description={
          <>
            Every run explicitly marked <code className="text-accent-text text-[13px]">publish: true</code>, including sweeps,
            release checks, and ad-hoc runs.
          </>
        }
      />

      <Toolbar>
        <SearchInput
          value={q}
          onChange={(e) => set({ q: e.target.value || null })}
          placeholder="Search run name, version, id…"
          aria-label="Search runs"
          className="flex-1 min-w-[220px]"
        />
        <Select value={bench} onChange={(e) => set({ bench: e.target.value })} aria-label="Benchmark" className="flex-1 min-w-[140px] sm:flex-none sm:min-w-0">
          <option value="all">All benchmarks</option>
          {benchmarks.map((b) => (
            <option key={b} value={b}>
              {b}
            </option>
          ))}
        </Select>
        <Select value={profile} onChange={(e) => set({ profile: e.target.value })} aria-label="Profile" className="flex-1 min-w-[140px] sm:flex-none sm:min-w-0">
          <option value="all">All profiles</option>
          {profiles.map((p) => (
            <option key={p} value={p}>
              {p}
            </option>
          ))}
        </Select>
        <Select value={kind} onChange={(e) => set({ kind: e.target.value })} aria-label="Kind" className="flex-1 min-w-[140px] sm:flex-none sm:min-w-0">
          <option value="all">All kinds</option>
          <option value="benchmark">Benchmarks</option>
          <option value="load">Load tests</option>
          <option value="replay">Replays</option>
        </Select>
        <Checkbox checked={onlyVerified} onChange={(v) => set({ verified: v ? null : '0' })} className="px-1">
          Verified only
        </Checkbox>
        <span className="text-xs text-faint ml-auto px-1 tabular-nums" aria-live="polite">
          {filtered.length} of {runs.length}
        </span>
      </Toolbar>

      <div className="ld-card overflow-hidden">
        {loading ? (
          <SkeletonRows rows={8} cols={6} />
        ) : error ? (
          <ErrorState detail={error} />
        ) : filtered.length === 0 ? (
          <EmptyState title="No published runs match these filters">Try clearing the search or turning off “Verified only”.</EmptyState>
        ) : (
          <>
            <div className="hidden md:block overflow-x-auto">
              <table className="w-full text-left text-[13px]">
                <thead className={tableHeadClass}>
                  <tr>
                    <SortHeader label="Started" active={sortKey === 'started_at'} desc={!sortAsc} onClick={() => toggleSort('started_at')} className="pl-4 w-[130px]" />
                    <SortHeader label="Run" active={sortKey === 'name'} desc={!sortAsc} onClick={() => toggleSort('name')} />
                    <th scope="col" className="px-3 h-9 font-medium text-muted text-left">Benchmark</th>
                    <SortHeader label="Change" align="right" active={sortKey === 'geomean'} desc={!sortAsc} onClick={() => toggleSort('geomean')} title="Geomean of per-query wall time ratios" />
                    <th scope="col" className="px-3 h-9 w-[130px] font-normal text-faint text-[11px]">
                      <div className="flex justify-between tabular-nums" title="Bar scale, centered on 0%">
                        <span>−{barRange}%</span>
                        <span>0</span>
                        <span>+{barRange}%</span>
                      </div>
                    </th>
                    <SortHeader label="Baseline" align="right" active={sortKey === 'total'} desc={!sortAsc} onClick={() => toggleSort('total')} />
                    <th scope="col" className="pr-4 h-9"><span className="sr-only">Actions</span></th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {filtered.map((r) => (
                    <tr key={r.run_id} className="group hover:bg-raised/50 transition-colors">
                      <td className="pl-4 pr-3 py-3 text-muted whitespace-nowrap align-top">{fmtStarted(r.started_at)}</td>
                      <td className="px-3 py-3 min-w-[280px] max-w-[460px] align-top">
                        <Link to={runHref(r)} className="font-medium text-fg hover:text-accent-text transition-colors line-clamp-2" title={r.name}>
                          {shortId(r.name)}
                        </Link>
                        <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[11px] text-faint">
                          {r.verified ? (
                            <span className="inline-flex items-center gap-1 text-good" title="Verified: all queries ran and answers matched">
                              <CheckCircle2 className="w-3 h-3" />
                            </span>
                          ) : (
                            <Badge tone="bad">{r.failed} failed</Badge>
                          )}
                          <span>{r.kind}</span>
                          {r.requested_by && <span>· {r.requested_by}</span>}
                          {(r.labels || []).map((l) => (
                            <Badge key={l} tone="info">
                              {l}
                            </Badge>
                          ))}
                        </div>
                      </td>
                      <td className="px-3 py-3 align-top">
                        <Link
                          to={r.kind === 'replay' ? runHref(r) : `/benchmarks/${encodeURIComponent(r.benchmark_id)}`}
                          className="text-fg-2 hover:text-accent-text transition-colors whitespace-nowrap"
                          title="View benchmark overview & queries"
                        >
                          {r.kind === 'replay' ? 'Replay' : r.benchmark}{' '}
                          <span className="text-muted">{r.kind === 'replay' ? r.load?.replay?.table : `SF${r.scale_factor}`}</span>
                        </Link>
                        <div className="text-[11px] text-faint mt-0.5 whitespace-nowrap">
                          {r.kind === 'replay' ? `${(r.load?.replay?.from || '').replace('T', ' ').slice(0, 16)} · ${r.load?.replay?.selected ?? '?'} queries` : r.layout}
                          {r.profile ? ` · ${r.profile}` : ''}
                        </div>
                      </td>
                      {isLoadKind(r.kind) ? (
                        <td colSpan={3} className="px-3 py-3 text-right text-fg-2 align-top whitespace-nowrap" title="Peak throughput and p95 wall time over the levels">
                          {loadLine(r)}
                        </td>
                      ) : (
                        <>
                          <td className="px-3 py-3 text-right align-top">
                            <Delta ratio={r.geomean} variant="chip" size="xs" />
                          </td>
                          <td className="px-3 py-3 align-top pt-[19px]">
                            <DeltaBar ratio={r.geomean} range={barRange} />
                          </td>
                          <td className="px-3 py-3 text-right text-fg-2 align-top">{fmtTime(r.configs[0]?.total_ms)}</td>
                        </>
                      )}
                      <td className="pr-4 pl-3 py-3 text-right whitespace-nowrap align-top">
                        <Link
                          to={`/compare?a=${encodeURIComponent(r.run_id)}`}
                          className={buttonClass('ghost', 'sm', 'text-muted group-hover:text-fg group-hover:bg-raised')}
                        >
                          Compare
                        </Link>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <ul className="md:hidden divide-y divide-line">
              {filtered.map((r) => (
                <li key={r.run_id}>
                  <Link to={runHref(r)} className="block px-4 py-3.5 active:bg-raised/60">
                    <div className="flex items-start justify-between gap-3">
                      <div className="min-w-0">
                        <div className="text-[13px] font-medium text-fg line-clamp-2">{shortId(r.name)}</div>
                        <div className="text-[11px] text-faint mt-1">
                          {r.kind === 'replay' ? `Replay ${r.load?.replay?.table || ''}` : `${r.benchmark} SF${r.scale_factor}`} · {r.profile || r.layout}
                        </div>
                      </div>
                      <Delta ratio={r.geomean} variant="chip" size="xs" className="shrink-0" />
                    </div>
                    <div className="mt-2 flex items-center gap-2 text-[11px] text-faint">
                      {r.verified ? (
                        <span className="inline-flex items-center gap-1 text-good" title="Verified: all queries ran and answers matched">
                          <CheckCircle2 className="w-3 h-3" aria-hidden /> Verified
                        </span>
                      ) : (
                        <Badge tone="bad">{r.failed} failed</Badge>
                      )}
                      <span>{fmtStarted(r.started_at)}</span>
                      <span className="ml-auto">{isLoadKind(r.kind) ? loadLine(r) : fmtTime(r.configs[0]?.total_ms)}</span>
                    </div>
                  </Link>
                </li>
              ))}
            </ul>
          </>
        )}
      </div>
    </div>
  );
}

/** A load test or replay in one line: peak queries per second and the p95 wall time of that level. */
function loadLine(r: RunSummary): string {
  const levels = r.load?.levels || [];
  if (!levels.length) return '–';
  const best = levels.reduce((a, b) => ((b.qps || 0) > (a.qps || 0) ? b : a));
  return `${(best.qps || 0).toFixed(2)} QPS at ${best.level} · p95 ${fmtTime(best.p95_ms)}`;
}
