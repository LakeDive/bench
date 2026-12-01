import { useMemo } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { List, Search } from 'lucide-react';
import { RunSummary } from '../types';
import { fmtDelta, fmtTime, useJson } from '../utils';
import { usePageTitle } from '../export';

type SortKey = 'started_at' | 'name' | 'geomean' | 'total';

export function RunsPage() {
  usePageTitle('Runs');
  const { data: runs, loading } = useJson<RunSummary[]>('/data/runs.json', []);
  const [params, setParams] = useSearchParams();

  const q = params.get('q') || '';
  const bench = params.get('bench') || 'all';
  const profile = params.get('profile') || 'all';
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
  }, [runs, q, bench, profile, onlyVerified, sortKey, sortAsc]);

  const toggleSort = (key: SortKey) => {
    if (sortKey === key) set({ asc: sortAsc ? null : '1' });
    else set({ sort: key === 'started_at' ? null : key, asc: key === 'name' || key === 'geomean' ? '1' : null });
  };
  const sortMark = (key: SortKey) => (sortKey === key ? (sortAsc ? ' ↑' : ' ↓') : '');

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-2xl font-extrabold text-white flex items-center gap-2.5">
          <List className="w-6 h-6 text-sky-400" />
          All Published Runs
        </h1>
        <p className="text-sm text-slate-400 mt-1">
          Every run explicitly marked <code className="text-sky-300">publish: true</code> — including sweeps, release checks,
          and ad-hoc runs.
        </p>
      </div>

      <div className="rounded-xl border border-slate-800 bg-slate-900/75 p-4 flex flex-wrap items-center gap-3">
        <div className="relative flex-1 min-w-[220px]">
          <Search className="w-4 h-4 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            type="search"
            value={q}
            onChange={(e) => set({ q: e.target.value || null })}
            placeholder="Search run name, version, id…"
            className="w-full pl-9 pr-3 py-1.5 rounded-lg bg-slate-950 border border-slate-800 text-sm text-slate-100"
          />
        </div>
        <select
          value={bench}
          onChange={(e) => set({ bench: e.target.value })}
          className="px-3 py-1.5 rounded-lg bg-slate-950 border border-slate-800 text-xs text-slate-200"
        >
          <option value="all">All benchmarks</option>
          {benchmarks.map((b) => (
            <option key={b} value={b}>
              {b}
            </option>
          ))}
        </select>
        <select
          value={profile}
          onChange={(e) => set({ profile: e.target.value })}
          className="px-3 py-1.5 rounded-lg bg-slate-950 border border-slate-800 text-xs text-slate-200"
        >
          <option value="all">All profiles</option>
          {profiles.map((p) => (
            <option key={p} value={p}>
              {p}
            </option>
          ))}
        </select>
        <label className="inline-flex items-center gap-1.5 text-xs text-slate-300 cursor-pointer">
          <input
            type="checkbox"
            checked={onlyVerified}
            onChange={(e) => set({ verified: e.target.checked ? null : '0' })}
            className="accent-teal-400"
          />
          Verified only
        </label>
        <span className="text-xs text-slate-500 ml-auto">
          {filtered.length} of {runs.length}
        </span>
      </div>

      <div className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-900/75">
        <table className="w-full text-left text-xs">
          <thead className="bg-slate-950/70 text-slate-400 border-b border-slate-800 select-none">
            <tr>
              <th className="px-3 py-3 cursor-pointer hover:text-white" onClick={() => toggleSort('started_at')}>
                Started{sortMark('started_at')}
              </th>
              <th className="px-3 py-3 cursor-pointer hover:text-white" onClick={() => toggleSort('name')}>
                Run{sortMark('name')}
              </th>
              <th className="px-3 py-3">Status</th>
              <th className="px-3 py-3">Benchmark</th>
              <th className="px-3 py-3">Profile</th>
              <th className="px-3 py-3 text-right cursor-pointer hover:text-white" onClick={() => toggleSort('geomean')}>
                Change{sortMark('geomean')}
              </th>
              <th className="px-3 py-3 text-right cursor-pointer hover:text-white" onClick={() => toggleSort('total')}>
                Baseline Total{sortMark('total')}
              </th>
              <th className="px-3 py-3"></th>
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
            ) : filtered.length === 0 ? (
              <tr>
                <td colSpan={8} className="p-8 text-center text-slate-500">
                  No published runs match these filters.
                </td>
              </tr>
            ) : (
              filtered.map((r) => {
                const d = fmtDelta(r.geomean);
                return (
                  <tr key={r.run_id} className="hover:bg-slate-800/40">
                    <td className="px-3 py-2.5 text-slate-400 whitespace-nowrap">{(r.started_at || '').replace('T', ' ').slice(0, 16)}</td>
                    <td className="px-3 py-2.5">
                      <Link to={`/runs/${encodeURIComponent(r.run_id)}`} className="font-bold text-white hover:text-sky-300">
                        {r.name}
                      </Link>
                      <div className="text-[11px] text-slate-500">
                        {r.kind}
                        {r.requested_by ? ` · ${r.requested_by}` : ''}
                      </div>
                    </td>
                    <td className="px-3 py-2.5">
                      {r.verified ? (
                        <span className="px-2 py-0.5 rounded-full bg-teal-500/15 text-teal-300 font-semibold">✓ Verified</span>
                      ) : (
                        <span className="px-2 py-0.5 rounded-full bg-rose-500/15 text-rose-300 font-semibold">
                          {r.failed} failed
                        </span>
                      )}
                    </td>
                    <td className="px-3 py-2.5 text-slate-200">
                      <Link
                        to={`/benchmarks/${encodeURIComponent(r.benchmark_id)}`}
                        className="hover:text-sky-300 transition font-medium"
                        title="View benchmark overview & queries"
                      >
                        {r.benchmark}
                      </Link>{' '}
                      SF{r.scale_factor}
                      <div className="text-[11px] text-slate-500">{r.layout}</div>
                    </td>
                    <td className="px-3 py-2.5">
                      <span className="px-2 py-0.5 rounded-full bg-sky-500/15 text-sky-300">{r.profile || '–'}</span>
                    </td>
                    <td
                      className={`px-3 py-2.5 text-right font-mono font-bold ${
                        d.tone === 'good' ? 'text-teal-300' : d.tone === 'bad' ? 'text-rose-400' : 'text-slate-400'
                      }`}
                    >
                      {d.text}
                    </td>
                    <td className="px-3 py-2.5 text-right font-mono text-slate-300">{fmtTime(r.configs[0]?.total_ms)}</td>
                    <td className="px-3 py-2.5 text-right whitespace-nowrap">
                      <Link
                        to={`/compare?a=${encodeURIComponent(r.run_id)}`}
                        className="px-2.5 py-1 rounded-md bg-slate-800 text-slate-200 hover:bg-slate-700 font-medium"
                      >
                        Compare
                      </Link>
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
