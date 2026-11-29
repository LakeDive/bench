import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { List, Search } from 'lucide-react';
import { RunSummary } from '../types';
import { fmtDelta, fmtTime, useJson } from '../utils';

export function RunsPage() {
  const { data: runs, loading } = useJson<RunSummary[]>('/data/runs.json', []);
  const [q, setQ] = useState('');
  const [bench, setBench] = useState('all');
  const [profile, setProfile] = useState('all');
  const [onlyVerified, setOnlyVerified] = useState(true);

  const benchmarks = useMemo(() => [...new Set(runs.map((r) => r.benchmark))], [runs]);
  const profiles = useMemo(() => [...new Set(runs.map((r) => r.profile).filter(Boolean) as string[])], [runs]);

  const filtered = useMemo(() => {
    const term = q.trim().toLowerCase();
    return runs.filter((r) => {
      if (bench !== 'all' && r.benchmark !== bench) return false;
      if (profile !== 'all' && r.profile !== profile) return false;
      if (onlyVerified && !r.verified) return false;
      if (term) {
        const hay = [r.name, r.run_id, r.kind, r.requested_by, ...r.configs.map((c) => `${c.id} ${c.version}`)]
          .filter(Boolean)
          .join(' ')
          .toLowerCase();
        if (!hay.includes(term)) return false;
      }
      return true;
    });
  }, [runs, q, bench, profile, onlyVerified]);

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
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search run name, version, id…"
            className="w-full pl-9 pr-3 py-1.5 rounded-lg bg-slate-950 border border-slate-800 text-sm text-slate-100"
          />
        </div>
        <select value={bench} onChange={(e) => setBench(e.target.value)} className="px-3 py-1.5 rounded-lg bg-slate-950 border border-slate-800 text-xs text-slate-200">
          <option value="all">All benchmarks</option>
          {benchmarks.map((b) => <option key={b} value={b}>{b}</option>)}
        </select>
        <select value={profile} onChange={(e) => setProfile(e.target.value)} className="px-3 py-1.5 rounded-lg bg-slate-950 border border-slate-800 text-xs text-slate-200">
          <option value="all">All profiles</option>
          {profiles.map((p) => <option key={p} value={p}>{p}</option>)}
        </select>
        <label className="inline-flex items-center gap-1.5 text-xs text-slate-300 cursor-pointer">
          <input type="checkbox" checked={onlyVerified} onChange={(e) => setOnlyVerified(e.target.checked)} className="accent-teal-400" />
          Verified only
        </label>
        <span className="text-xs text-slate-500 ml-auto">{filtered.length} of {runs.length}</span>
      </div>

      <div className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-900/75">
        <table className="w-full text-left text-xs">
          <thead className="bg-slate-950/70 text-slate-400 border-b border-slate-800">
            <tr>
              <th className="px-3 py-3">Started</th>
              <th className="px-3 py-3">Run</th>
              <th className="px-3 py-3">Status</th>
              <th className="px-3 py-3">Benchmark</th>
              <th className="px-3 py-3">Profile</th>
              <th className="px-3 py-3 text-right">Change</th>
              <th className="px-3 py-3 text-right">Baseline Total</th>
              <th className="px-3 py-3"></th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/70">
            {loading ? (
              <tr><td colSpan={8} className="p-8 text-center text-slate-400">Loading runs…</td></tr>
            ) : filtered.length === 0 ? (
              <tr><td colSpan={8} className="p-8 text-center text-slate-500">No published runs match these filters.</td></tr>
            ) : (
              filtered.map((r) => {
                const d = fmtDelta(r.geomean);
                return (
                  <tr key={r.run_id} className="hover:bg-slate-800/40">
                    <td className="px-3 py-2.5 text-slate-400 whitespace-nowrap">{r.started_at.replace('T', ' ').slice(0, 16)}</td>
                    <td className="px-3 py-2.5">
                      <Link to={`/runs/${encodeURIComponent(r.run_id)}`} className="font-bold text-white hover:text-sky-300">
                        {r.name}
                      </Link>
                      <div className="text-[11px] text-slate-500">{r.kind}{r.requested_by ? ` · ${r.requested_by}` : ''}</div>
                    </td>
                    <td className="px-3 py-2.5">
                      {r.verified ? (
                        <span className="px-2 py-0.5 rounded-full bg-teal-500/15 text-teal-300 font-semibold">✓ Verified</span>
                      ) : (
                        <span className="px-2 py-0.5 rounded-full bg-rose-500/15 text-rose-300 font-semibold">{r.failed} failed</span>
                      )}
                    </td>
                    <td className="px-3 py-2.5 text-slate-200">{r.benchmark} SF{r.scale_factor}<div className="text-[11px] text-slate-500">{r.layout}</div></td>
                    <td className="px-3 py-2.5"><span className="px-2 py-0.5 rounded-full bg-sky-500/15 text-sky-300">{r.profile || '–'}</span></td>
                    <td className={`px-3 py-2.5 text-right font-mono font-bold ${d.tone === 'good' ? 'text-teal-300' : d.tone === 'bad' ? 'text-rose-400' : 'text-slate-400'}`}>
                      {d.text}
                    </td>
                    <td className="px-3 py-2.5 text-right font-mono text-slate-300">{fmtTime(r.configs[0]?.total_ms)}</td>
                    <td className="px-3 py-2.5 text-right whitespace-nowrap">
                      <Link to={`/compare?a=${encodeURIComponent(r.run_id)}`} className="px-2.5 py-1 rounded-md bg-slate-800 text-slate-200 hover:bg-slate-700 font-medium">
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
