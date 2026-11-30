import { useMemo, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { ResponsiveContainer, BarChart, Bar, XAxis, YAxis, Tooltip, CartesianGrid } from 'recharts';
import { ArrowLeft, ExternalLink, FileJson } from 'lucide-react';
import { RawQueryEntry, RawResult } from '../types';
import { fmtBytes, fmtDelta, fmtTime, ratio, useJson } from '../utils';

const fmtValidation = (
  v: RawQueryEntry['validation'],
  fallback?: string,
): string => {
  if (!v) return fallback || '–';
  if (typeof v === 'string') return v;
  return v.status || fallback || '–';
};

const peakMem = (q: RawQueryEntry | undefined): number | null =>
  q?.summary?.peak_total_memory_reservation_bytes?.median ??
  q?.summary?.peak_user_memory_reservation_bytes?.median ??
  q?.summary?.peak_memory_bytes?.median ??
  null;

export function RunDetailPage() {
  const { runId } = useParams();
  const { data: res, loading, error } = useJson<RawResult | null>(
    runId ? `/runs/${encodeURIComponent(runId)}/result.json` : null,
    null,
  );
  const [targetId, setTargetId] = useState<string>('');
  const [selectedQuery, setSelectedQuery] = useState<string | null>(null);

  const configs = res?.configurations || [];
  const baseId = configs[0]?.id || '';
  const activeTarget = targetId || configs[configs.length - 1]?.id || baseId;

  const rows = useMemo(() => {
    if (!res || !baseId) return [];
    const byCfg = new Map<string, Map<string, RawQueryEntry>>();
    for (const q of res.queries || []) {
      if (!byCfg.has(q.config_id)) byCfg.set(q.config_id, new Map());
      byCfg.get(q.config_id)!.set(q.query, q);
    }
    const baseMap = byCfg.get(baseId) || new Map();
    const tgtMap = byCfg.get(activeTarget) || new Map();
    const qs = [...new Set([...baseMap.keys(), ...tgtMap.keys()])].sort((a, b) =>
      a.localeCompare(b, undefined, { numeric: true }),
    );
    return qs.map((q) => {
      const b = baseMap.get(q);
      const t = tgtMap.get(q);
      const bw = b?.summary?.wall_ms?.median ?? null;
      const tw = t?.summary?.wall_ms?.median ?? null;
      const bc = b?.summary?.total_cpu_ms?.median ?? null;
      const tc = t?.summary?.total_cpu_ms?.median ?? null;
      const bi = b?.summary?.physical_input_bytes?.median ?? null;
      const ti = t?.summary?.physical_input_bytes?.median ?? null;
      return {
        query: q,
        base: b,
        target: t,
        bw,
        tw,
        wall_ratio: ratio(bw, tw),
        cpu_ratio: ratio(bc, tc),
        in_ratio: ratio(bi, ti),
        plan_changed: Boolean(b?.plan_hash && t?.plan_hash && b.plan_hash !== t.plan_hash),
      };
    });
  }, [res, baseId, activeTarget]);

  if (loading) return <div className="p-12 text-center text-slate-400">Loading run JSON…</div>;
  if (error || !res) return <div className="p-12 text-center text-rose-400">Failed to load run: {error || 'Not found'}</div>;

  const detailRow = selectedQuery ? rows.find((r) => r.query === selectedQuery) : null;
  const manifestTargets = res.run_config?.manifest?.targets || [];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <Link to="/runs" className="inline-flex items-center gap-1 text-xs text-slate-400 hover:text-sky-300 mb-2">
            <ArrowLeft className="w-3.5 h-3.5" /> Back to runs
          </Link>
          <h1 className="text-2xl font-extrabold text-white">{res.name}</h1>
          {res.run_config?.description && (
            <p className="text-sm text-slate-300 mt-1.5 max-w-3xl">{res.run_config.description}</p>
          )}
          <div className="text-xs text-slate-400 mt-1">
            {res.benchmark.title} SF{res.benchmark.scale_factor} · {res.benchmark.layout} · {res.machine.display} ·{' '}
            {(res.started_at || '').replace('T', ' ').slice(0, 19)}
          </div>
        </div>

        <div className="flex items-center gap-2">
          <a
            href={`/runs/${encodeURIComponent(res.run_id)}/result.json`}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-slate-900 border border-slate-800 text-slate-200 hover:border-sky-500/40"
          >
            <FileJson className="w-3.5 h-3.5 text-sky-400" /> Raw JSON
          </a>
          <Link
            to={`/compare?a=${encodeURIComponent(res.run_id)}&ca=${encodeURIComponent(baseId)}&b=${encodeURIComponent(res.run_id)}&cb=${encodeURIComponent(activeTarget)}`}
            className="px-3 py-1.5 rounded-lg text-xs font-semibold bg-sky-500 text-slate-950 hover:bg-sky-400"
          >
            Open in Side-by-Side
          </Link>
        </div>
      </div>

      {/* Manifest PR / Commit info if present */}
      {manifestTargets.some((t) => t.pull_request || (t.commits && t.commits.length)) && (
        <div className="rounded-xl border border-slate-800 bg-slate-900/75 p-4 space-y-2">
          <div className="text-xs font-bold uppercase tracking-wider text-sky-400">Feature Manifest</div>
          {manifestTargets.slice(1).map((t, idx) => (
            <div key={idx} className="text-xs text-slate-300 space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-bold text-white">{t.name || t.spec}</span>
                {t.pull_request && t.pr_url && (
                  <a href={t.pr_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-sky-300 hover:underline">
                    {t.pull_request} <ExternalLink className="w-3 h-3" />
                  </a>
                )}
                {t.ci_status === 'passed' && (
                  <span className="px-2 py-0.5 rounded-full bg-emerald-500/15 text-emerald-300 font-semibold">✓ Upstream Tests Passed</span>
                )}
              </div>
              {t.pr_title && <div className="text-slate-400">{t.pr_title}</div>}
            </div>
          ))}
        </div>
      )}

      {/* Config Selector */}
      {configs.length > 2 && (
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs text-slate-400">Compare against baseline ({baseId}):</span>
          {configs.slice(1).map((c) => (
            <button
              key={c.id}
              onClick={() => setTargetId(c.id)}
              className={`px-3 py-1 rounded-lg text-xs font-semibold ${
                activeTarget === c.id ? 'bg-sky-500 text-slate-950' : 'bg-slate-900 text-slate-300 border border-slate-800'
              }`}
            >
              {c.id}
            </button>
          ))}
        </div>
      )}

      {/* Chart */}
      <div className="rounded-2xl border border-slate-800 bg-slate-900/75 p-5">
        <h3 className="text-sm font-bold text-white mb-3">
          Wall Time: {activeTarget} vs {baseId}
        </h3>
        <div className="h-64 w-full">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={rows.slice(0, 40)}>
              <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
              <XAxis dataKey="query" stroke="#64748b" fontSize={11} />
              <YAxis stroke="#64748b" fontSize={11} tickFormatter={(v) => fmtTime(Number(v))} width={64} />
              <Tooltip
                contentStyle={{ backgroundColor: '#0f172a', border: '1px solid #334155', borderRadius: '10px', fontSize: '12px' }}
                formatter={(v) => fmtTime(Number(v))}
              />
              <Bar dataKey="bw" name={baseId} fill="#64748b" radius={[4, 4, 0, 0]} />
              <Bar dataKey="tw" name={activeTarget} fill="#38bdf8" radius={[4, 4, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </div>
      </div>

      {/* Query Table */}
      <div className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-900/75">
        <table className="w-full text-left text-xs">
          <thead className="bg-slate-950/70 text-slate-400 border-b border-slate-800">
            <tr>
              <th className="px-3 py-2.5">Query</th>
              <th className="px-3 py-2.5 text-right">{baseId}</th>
              <th className="px-3 py-2.5 text-right">{activeTarget}</th>
              <th className="px-3 py-2.5 text-right">Wall Δ</th>
              <th className="px-3 py-2.5 text-right">CPU Δ</th>
              <th className="px-3 py-2.5 text-right">Input Δ</th>
              <th className="px-3 py-2.5">Plan</th>
              <th className="px-3 py-2.5">Validation</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/70">
            {rows.map((r) => {
              const wd = fmtDelta(r.wall_ratio);
              const cd = fmtDelta(r.cpu_ratio);
              const id = fmtDelta(r.in_ratio);
              return (
                <tr
                  key={r.query}
                  onClick={() => setSelectedQuery(r.query)}
                  className="hover:bg-slate-800/40 cursor-pointer"
                >
                  <td className="px-3 py-2 font-mono font-bold text-sky-300">{r.query}</td>
                  <td className="px-3 py-2 text-right font-mono text-slate-300">{fmtTime(r.bw)}</td>
                  <td className="px-3 py-2 text-right font-mono text-slate-100">{fmtTime(r.tw)}</td>
                  <td className={`px-3 py-2 text-right font-mono font-bold ${wd.tone === 'good' ? 'text-teal-300' : wd.tone === 'bad' ? 'text-rose-400' : 'text-slate-400'}`}>{wd.text}</td>
                  <td className={`px-3 py-2 text-right font-mono ${cd.tone === 'good' ? 'text-teal-300' : cd.tone === 'bad' ? 'text-rose-400' : 'text-slate-400'}`}>{cd.text}</td>
                  <td className={`px-3 py-2 text-right font-mono ${id.tone === 'good' ? 'text-teal-300' : id.tone === 'bad' ? 'text-rose-400' : 'text-slate-400'}`}>{id.text}</td>
                  <td className="px-3 py-2">{r.plan_changed ? <span className="px-2 py-0.5 rounded-full bg-amber-500/15 text-amber-300">changed</span> : <span className="text-slate-500">same</span>}</td>
                  <td className="px-3 py-2 text-slate-300">{fmtValidation(r.target?.validation, r.target?.status)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {/* Selected Query Drawer / Panel */}
      {detailRow && (
        <div className="rounded-2xl border border-sky-500/30 bg-slate-900 p-5 space-y-4">
          <div className="flex items-center justify-between">
            <h3 className="font-bold text-white font-mono">Query Details: {detailRow.query}</h3>
            <button onClick={() => setSelectedQuery(null)} className="text-xs px-2.5 py-1 rounded bg-slate-800 text-slate-300 hover:bg-slate-700">
              Close
            </button>
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
            <div className="bg-slate-950 rounded-lg p-3 border border-slate-800">
              <div className="text-slate-400">Baseline Input</div>
              <div className="font-mono font-bold text-white mt-0.5">{fmtBytes(detailRow.base?.summary?.physical_input_bytes?.median)}</div>
            </div>
            <div className="bg-slate-950 rounded-lg p-3 border border-slate-800">
              <div className="text-slate-400">Target Input</div>
              <div className="font-mono font-bold text-white mt-0.5">{fmtBytes(detailRow.target?.summary?.physical_input_bytes?.median)}</div>
            </div>
            <div className="bg-slate-950 rounded-lg p-3 border border-slate-800">
              <div className="text-slate-400">Baseline Peak Mem</div>
              <div className="font-mono font-bold text-white mt-0.5">{fmtBytes(peakMem(detailRow.base))}</div>
            </div>
            <div className="bg-slate-950 rounded-lg p-3 border border-slate-800">
              <div className="text-slate-400">Target Peak Mem</div>
              <div className="font-mono font-bold text-white mt-0.5">{fmtBytes(peakMem(detailRow.target))}</div>
            </div>
          </div>
          {detailRow.target?.sql && (
            <div>
              <div className="text-xs font-semibold text-slate-400 mb-1">SQL</div>
              <pre className="p-3 rounded-lg bg-slate-950 border border-slate-800 text-xs text-slate-200 overflow-x-auto max-h-64">
                {detailRow.target.sql}
              </pre>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
