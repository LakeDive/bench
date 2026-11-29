import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { Search } from 'lucide-react';
import { QueryRow } from '../types';
import { fmtDelta, fmtTime, useJson } from '../utils';

export function ExplorePage() {
  const { data: rows, loading } = useJson<QueryRow[]>('/data/queries.json', []);
  const [q, setQ] = useState('');
  const [bench, setBench] = useState('all');
  const [onlySig, setOnlySig] = useState(true);
  const [onlyPlan, setOnlyPlan] = useState(false);

  const benchmarks = useMemo(() => [...new Set(rows.map((r) => r.benchmark))], [rows]);

  const filtered = useMemo(() => {
    const term = q.trim().toLowerCase();
    return rows
      .filter((r) => {
        if (bench !== 'all' && r.benchmark !== bench) return false;
        if (onlySig && !r.significant) return false;
        if (onlyPlan && !r.plan_changed) return false;
        if (term && !`${r.query} ${r.target} ${r.baseline} ${r.run_id}`.toLowerCase().includes(term)) return false;
        return true;
      })
      .sort((a, b) => (a.ratio ?? 99) - (b.ratio ?? 99))
      .slice(0, 200);
  }, [rows, q, bench, onlySig, onlyPlan]);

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
          onChange={(e) => setQ(e.target.value)}
          placeholder="Search query, target, run…"
          className="flex-1 min-w-[200px] px-3 py-1.5 rounded-lg bg-slate-950 border border-slate-800 text-sm text-slate-100"
        />
        <select value={bench} onChange={(e) => setBench(e.target.value)} className="px-3 py-1.5 rounded-lg bg-slate-950 border border-slate-800 text-xs text-slate-200">
          <option value="all">All benchmarks</option>
          {benchmarks.map((b) => <option key={b} value={b}>{b}</option>)}
        </select>
        <label className="inline-flex items-center gap-1.5 text-xs text-slate-300 cursor-pointer">
          <input type="checkbox" checked={onlySig} onChange={(e) => setOnlySig(e.target.checked)} className="accent-sky-400" />
          Significant only
        </label>
        <label className="inline-flex items-center gap-1.5 text-xs text-slate-300 cursor-pointer">
          <input type="checkbox" checked={onlyPlan} onChange={(e) => setOnlyPlan(e.target.checked)} className="accent-amber-400" />
          Plan changed
        </label>
        <span className="text-xs text-slate-500 ml-auto">Showing {filtered.length}</span>
      </div>

      <div className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-900/75">
        <table className="w-full text-left text-xs">
          <thead className="bg-slate-950/70 text-slate-400 border-b border-slate-800">
            <tr>
              <th className="px-3 py-2.5">Query</th>
              <th className="px-3 py-2.5">Benchmark</th>
              <th className="px-3 py-2.5">Target vs Baseline</th>
              <th className="px-3 py-2.5 text-right">Base</th>
              <th className="px-3 py-2.5 text-right">Target</th>
              <th className="px-3 py-2.5 text-right">Wall Δ</th>
              <th className="px-3 py-2.5 text-right">CPU Δ</th>
              <th className="px-3 py-2.5">Plan</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/70">
            {loading ? (
              <tr><td colSpan={8} className="p-8 text-center text-slate-400">Loading queries…</td></tr>
            ) : filtered.length === 0 ? (
              <tr><td colSpan={8} className="p-8 text-center text-slate-500">No matching query comparisons.</td></tr>
            ) : (
              filtered.map((r, i) => {
                const wd = fmtDelta(r.ratio);
                const cd = fmtDelta(r.cpu_ratio);
                return (
                  <tr key={`${r.run_id}-${r.query}-${i}`} className="hover:bg-slate-800/40">
                    <td className="px-3 py-2 font-mono font-bold text-white">
                      <Link to={`/runs/${encodeURIComponent(r.run_id)}`} className="hover:text-sky-300">
                        {r.query}
                      </Link>
                    </td>
                    <td className="px-3 py-2 text-slate-300">{r.benchmark} SF{r.sf}</td>
                    <td className="px-3 py-2 text-slate-300">{r.target} <span className="text-slate-500">vs {r.baseline}</span></td>
                    <td className="px-3 py-2 text-right font-mono text-slate-400">{fmtTime(r.base_ms)}</td>
                    <td className="px-3 py-2 text-right font-mono text-slate-200">{fmtTime(r.ms)}</td>
                    <td className={`px-3 py-2 text-right font-mono font-bold ${wd.tone === 'good' ? 'text-teal-300' : wd.tone === 'bad' ? 'text-rose-400' : 'text-slate-400'}`}>{wd.text}</td>
                    <td className={`px-3 py-2 text-right font-mono ${cd.tone === 'good' ? 'text-teal-300' : cd.tone === 'bad' ? 'text-rose-400' : 'text-slate-400'}`}>{cd.text}</td>
                    <td className="px-3 py-2">{r.plan_changed ? <span className="px-2 py-0.5 rounded-full bg-amber-500/15 text-amber-300">changed</span> : <span className="text-slate-500">same</span>}</td>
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
