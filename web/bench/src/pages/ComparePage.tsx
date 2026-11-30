import { useEffect, useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import {
  ResponsiveContainer,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  Tooltip,
  CartesianGrid,
  Legend,
} from 'recharts';
import { CheckCircle2, AlertTriangle, Columns2 } from 'lucide-react';
import { RawQueryEntry, RawResult, RunSummary } from '../types';
import { fmtBytes, fmtDelta, fmtTime, ratio, useJson } from '../utils';

type CmpMetric = 'wall_ms' | 'total_cpu_ms' | 'physical_input_bytes' | 'peak_memory_bytes';

export function ComparePage() {
  const { data: runs } = useJson<RunSummary[]>('/data/runs.json', []);
  const [params, setParams] = useSearchParams();

  const [runA, setRunA] = useState<string>('');
  const [cfgA, setCfgA] = useState<string>('');
  const [runB, setRunB] = useState<string>('');
  const [cfgB, setCfgB] = useState<string>('');
  const [metric, setMetric] = useState<CmpMetric>('wall_ms');
  const [qFilter, setQFilter] = useState('');
  const [onlyChanged, setOnlyChanged] = useState(false);

  useEffect(() => {
    if (!runs.length) return;
    const pa = params.get('a');
    const pb = params.get('b');
    const initA = pa && runs.some((r) => r.run_id === pa) ? pa : runs[0].run_id;
    const initB =
      pb && runs.some((r) => r.run_id === pb)
        ? pb
        : (runs.find((r) => r.run_id === initA)?.configs.length || 0) > 1
          ? initA
          : runs.length > 1 && runs[0].run_id === initA
            ? runs[1].run_id
            : initA;
    setRunA((prev) => prev || initA);
    setRunB((prev) => prev || initB);
  }, [runs, params]);

  const sumA = useMemo(() => runs.find((r) => r.run_id === runA), [runs, runA]);
  const sumB = useMemo(() => runs.find((r) => r.run_id === runB), [runs, runB]);

  useEffect(() => {
    if (!sumA) return;
    const pca = params.get('ca');
    if (pca && sumA.configs.some((c) => c.id === pca)) setCfgA(pca);
    else if (!sumA.configs.some((c) => c.id === cfgA)) setCfgA(sumA.configs[0]?.id || '');
  }, [sumA]);

  useEffect(() => {
    if (!sumB) return;
    const pcb = params.get('cb');
    if (pcb && sumB.configs.some((c) => c.id === pcb)) setCfgB(pcb);
    else if (!sumB.configs.some((c) => c.id === cfgB)) {
      const idx = runA === runB && sumB.configs.length > 1 ? sumB.configs.length - 1 : 0;
      setCfgB(sumB.configs[idx]?.id || '');
    }
  }, [sumB, runA, runB]);

  useEffect(() => {
    if (runA && cfgA && runB && cfgB) {
      setParams({ a: runA, ca: cfgA, b: runB, cb: cfgB }, { replace: true });
    }
  }, [runA, cfgA, runB, cfgB, setParams]);

  const { data: resA } = useJson<RawResult | null>(runA ? `/runs/${encodeURIComponent(runA)}/result.json` : null, null);
  const { data: resB } = useJson<RawResult | null>(runB ? `/runs/${encodeURIComponent(runB)}/result.json` : null, null);

  const rows = useMemo(() => {
    if (!resA || !resB || !cfgA || !cfgB) return [];
    const mapByQ = (res: RawResult, cid: string) => {
      const m = new Map<string, RawQueryEntry>();
      for (const q of res.queries || []) if (q.config_id === cid) m.set(q.query, q);
      return m;
    };
    const mA = mapByQ(resA, cfgA);
    const mB = mapByQ(resB, cfgB);
    const allQ = [...new Set([...mA.keys(), ...mB.keys()])].sort((a, b) =>
      a.localeCompare(b, undefined, { numeric: true }),
    );
    const med = (q: RawQueryEntry | undefined, k: string) => q?.summary?.[k]?.median ?? null;
    return allQ.map((q) => {
      const qa = mA.get(q);
      const qb = mB.get(q);
      const aw = med(qa, 'wall_ms');
      const bw = med(qb, 'wall_ms');
      const ac = med(qa, 'total_cpu_ms');
      const bc = med(qb, 'total_cpu_ms');
      const ai = med(qa, 'physical_input_bytes');
      const bi = med(qb, 'physical_input_bytes');
      const am =
        med(qa, 'peak_total_memory_reservation_bytes') ??
        med(qa, 'peak_user_memory_reservation_bytes') ??
        med(qa, 'peak_memory_bytes');
      const bm =
        med(qb, 'peak_total_memory_reservation_bytes') ??
        med(qb, 'peak_user_memory_reservation_bytes') ??
        med(qb, 'peak_memory_bytes');
      return {
        query: q,
        a_wall: aw,
        b_wall: bw,
        wall_ratio: ratio(aw, bw),
        a_cpu: ac,
        b_cpu: bc,
        cpu_ratio: ratio(ac, bc),
        a_in: ai,
        b_in: bi,
        in_ratio: ratio(ai, bi),
        a_mem: am,
        b_mem: bm,
        plan_changed: Boolean(qa?.plan_hash && qb?.plan_hash && qa.plan_hash !== qb.plan_hash),
        status: qa?.status === 'ok' && qb?.status === 'ok' ? 'ok' : `${qa?.status || '–'} / ${qb?.status || '–'}`,
      };
    });
  }, [resA, resB, cfgA, cfgB]);

  const totals = useMemo(() => {
    const both = rows.filter((r) => r.a_wall && r.b_wall);
    const sum = (fn: (r: (typeof rows)[number]) => number | null) =>
      both.reduce((acc, r) => acc + (fn(r) || 0), 0);
    const geomean = both.length
      ? Math.exp(both.reduce((acc, r) => acc + Math.log((r.b_wall || 1) / (r.a_wall || 1)), 0) / both.length)
      : null;
    return {
      count: both.length,
      geomean,
      aWall: sum((r) => r.a_wall),
      bWall: sum((r) => r.b_wall),
      aCpu: sum((r) => r.a_cpu),
      bCpu: sum((r) => r.b_cpu),
      aIn: sum((r) => r.a_in),
      bIn: sum((r) => r.b_in),
    };
  }, [rows]);

  const filtered = useMemo(
    () =>
      rows.filter(
        (r) =>
          (!qFilter || r.query.toLowerCase().includes(qFilter.toLowerCase())) &&
          (!onlyChanged || (r.wall_ratio != null && Math.abs(r.wall_ratio - 1) >= 0.05)),
      ),
    [rows, qFilter, onlyChanged],
  );

  const metricInfo = {
    wall_ms: { ka: 'a_wall' as const, kb: 'b_wall' as const, fmt: fmtTime },
    total_cpu_ms: { ka: 'a_cpu' as const, kb: 'b_cpu' as const, fmt: fmtTime },
    physical_input_bytes: { ka: 'a_in' as const, kb: 'b_in' as const, fmt: fmtBytes },
    peak_memory_bytes: { ka: 'a_mem' as const, kb: 'b_mem' as const, fmt: fmtBytes },
  }[metric];

  const sameMachine = resA && resB && resA.machine.fingerprint === resB.machine.fingerprint;
  const sameBench =
    resA &&
    resB &&
    resA.benchmark.name === resB.benchmark.name &&
    String(resA.benchmark.scale_factor) === String(resB.benchmark.scale_factor);

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-extrabold text-white flex items-center gap-2.5">
          <Columns2 className="w-6 h-6 text-sky-400" />
          Side-by-Side Comparison
        </h1>
        <p className="text-sm text-slate-400 mt-1">
          Compare any two published runs or engine versions side-by-side across wall time, CPU, memory, I/O, and plans.
        </p>
      </div>

      {/* Selectors */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className="min-w-0 rounded-xl border border-slate-800 bg-slate-900/75 p-4 space-y-3">
          <div className="text-xs font-bold uppercase tracking-wider text-slate-400">Baseline (Side A)</div>
          <div className="space-y-2">
            <label className="block space-y-1">
              <span className="text-[11px] text-slate-500">Benchmark Run</span>
              <select
                value={runA}
                onChange={(e) => setRunA(e.target.value)}
                className="w-full min-w-0 truncate px-3 py-2 rounded-lg bg-slate-950 border border-slate-800 text-xs text-slate-100"
              >
                {runs.map((r) => (
                  <option key={r.run_id} value={r.run_id}>
                    {r.verified ? '✓ ' : '⚠ '}
                    {r.name} · {r.benchmark} SF{r.scale_factor} ({r.profile})
                  </option>
                ))}
              </select>
            </label>
            <label className="block space-y-1">
              <span className="text-[11px] text-slate-500">Configuration</span>
              <select
                value={cfgA}
                onChange={(e) => setCfgA(e.target.value)}
                className="w-full min-w-0 truncate px-3 py-2 rounded-lg bg-slate-950 border border-slate-800 text-xs text-sky-300 font-semibold"
              >
                {(sumA?.configs || []).map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.id}
                  </option>
                ))}
              </select>
            </label>
          </div>
        </div>

        <div className="min-w-0 rounded-xl border border-slate-800 bg-slate-900/75 p-4 space-y-3">
          <div className="text-xs font-bold uppercase tracking-wider text-sky-400">Target (Side B)</div>
          <div className="space-y-2">
            <label className="block space-y-1">
              <span className="text-[11px] text-slate-500">Benchmark Run</span>
              <select
                value={runB}
                onChange={(e) => setRunB(e.target.value)}
                className="w-full min-w-0 truncate px-3 py-2 rounded-lg bg-slate-950 border border-slate-800 text-xs text-slate-100"
              >
                {runs.map((r) => (
                  <option key={r.run_id} value={r.run_id}>
                    {r.verified ? '✓ ' : '⚠ '}
                    {r.name} · {r.benchmark} SF{r.scale_factor} ({r.profile})
                  </option>
                ))}
              </select>
            </label>
            <label className="block space-y-1">
              <span className="text-[11px] text-slate-500">Configuration</span>
              <select
                value={cfgB}
                onChange={(e) => setCfgB(e.target.value)}
                className="w-full min-w-0 truncate px-3 py-2 rounded-lg bg-slate-950 border border-slate-800 text-xs text-teal-300 font-semibold"
              >
                {(sumB?.configs || []).map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.id}
                  </option>
                ))}
              </select>
            </label>
          </div>
        </div>
      </div>

      {/* Compatibility Banner */}
      {resA && resB && (
        <div
          className={`rounded-xl px-4 py-3 text-xs flex items-center gap-2.5 border ${
            sameMachine && sameBench
              ? 'bg-teal-500/10 border-teal-400/25 text-teal-200'
              : 'bg-amber-500/10 border-amber-400/25 text-amber-200'
          }`}
        >
          {sameMachine && sameBench ? (
            <>
              <CheckCircle2 className="w-4 h-4 shrink-0" />
              <span>
                <b>Directly comparable:</b> same machine class ({resA.machine.display}) and benchmark (
                {resA.benchmark.title} SF{resA.benchmark.scale_factor}).
              </span>
            </>
          ) : (
            <>
              <AlertTriangle className="w-4 h-4 shrink-0" />
              <span>
                <b>Different {!sameBench ? 'benchmark/SF' : 'machine class'}:</b> treat wall-time differences carefully
                and rely on deterministic metrics (CPU, input bytes, query plans).
              </span>
            </>
          )}
        </div>
      )}

      {/* KPI Cards */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        {[
          { label: 'Geomean Wall Speedup', d: fmtDelta(totals.geomean), sub: `${totals.count} common queries` },
          {
            label: 'Total Wall Time',
            d: fmtDelta(ratio(totals.aWall, totals.bWall)),
            sub: `A: ${fmtTime(totals.aWall)} · B: ${fmtTime(totals.bWall)}`,
          },
          {
            label: 'Total CPU Time',
            d: fmtDelta(ratio(totals.aCpu, totals.bCpu)),
            sub: `A: ${fmtTime(totals.aCpu)} · B: ${fmtTime(totals.bCpu)}`,
          },
          {
            label: 'Physical Input Bytes',
            d: fmtDelta(ratio(totals.aIn, totals.bIn)),
            sub: `A: ${fmtBytes(totals.aIn)} · B: ${fmtBytes(totals.bIn)}`,
          },
        ].map((k) => (
          <div key={k.label} className="rounded-xl border border-slate-800 bg-slate-900/75 p-4">
            <div
              className={`text-2xl font-extrabold ${
                k.d.tone === 'good' ? 'text-teal-300' : k.d.tone === 'bad' ? 'text-rose-400' : 'text-slate-200'
              }`}
            >
              {k.d.text}
            </div>
            <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-400 mt-1">{k.label}</div>
            <div className="text-[11px] text-slate-500 mt-1">{k.sub}</div>
          </div>
        ))}
      </div>

      {/* Chart */}
      <div className="rounded-2xl border border-slate-800 bg-slate-900/75 p-5">
        <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
          <h3 className="font-bold text-sm text-white">Per-Query Side-by-Side (first 40 queries)</h3>
          <div className="flex flex-wrap gap-1.5">
            {(
              [
                ['wall_ms', 'Wall Time'],
                ['total_cpu_ms', 'CPU Time'],
                ['physical_input_bytes', 'Input Bytes'],
                ['peak_memory_bytes', 'Peak Memory'],
              ] as const
            ).map(([k, lbl]) => (
              <button
                key={k}
                onClick={() => setMetric(k)}
                className={`px-2.5 py-1 rounded-lg text-xs font-semibold ${
                  metric === k ? 'bg-sky-500 text-slate-950' : 'bg-slate-800 text-slate-300 hover:bg-slate-700'
                }`}
              >
                {lbl}
              </button>
            ))}
          </div>
        </div>
        <div className="h-72 w-full">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={filtered.slice(0, 40)} margin={{ top: 6, right: 10, left: 6, bottom: 0 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
              <XAxis dataKey="query" stroke="#64748b" fontSize={11} />
              <YAxis stroke="#64748b" fontSize={11} tickFormatter={(v) => metricInfo.fmt(Number(v))} width={64} />
              <Tooltip
                contentStyle={{ backgroundColor: '#0f172a', border: '1px solid #334155', borderRadius: '10px', fontSize: '12px' }}
                formatter={(v) => metricInfo.fmt(Number(v))}
              />
              <Legend />
              <Bar dataKey={metricInfo.ka} name={`A: ${cfgA}`} fill="#64748b" radius={[4, 4, 0, 0]} />
              <Bar dataKey={metricInfo.kb} name={`B: ${cfgB}`} fill="#38bdf8" radius={[4, 4, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </div>
      </div>

      {/* Table */}
      <div className="space-y-3">
        <div className="flex flex-wrap items-center gap-3">
          <input
            type="search"
            value={qFilter}
            onChange={(e) => setQFilter(e.target.value)}
            placeholder="Filter query id…"
            className="px-3 py-1.5 rounded-lg bg-slate-900 border border-slate-800 text-xs text-slate-100"
          />
          <label className="inline-flex items-center gap-1.5 text-xs text-slate-300 cursor-pointer">
            <input
              type="checkbox"
              checked={onlyChanged}
              onChange={(e) => setOnlyChanged(e.target.checked)}
              className="accent-sky-400"
            />
            Only changed (≥5%)
          </label>
          <span className="text-xs text-slate-500 ml-auto">
            {filtered.length} of {rows.length} queries
          </span>
        </div>

        <div className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-900/75">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-950/70 text-slate-400 border-b border-slate-800">
              <tr>
                <th className="px-3 py-2.5">Query</th>
                <th className="px-3 py-2.5 text-right">A Wall</th>
                <th className="px-3 py-2.5 text-right">B Wall</th>
                <th className="px-3 py-2.5 text-right">Wall Δ</th>
                <th className="px-3 py-2.5 text-right">CPU Δ</th>
                <th className="px-3 py-2.5 text-right">Input Δ</th>
                <th className="px-3 py-2.5">Plan</th>
                <th className="px-3 py-2.5">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {filtered.map((r) => {
                const wd = fmtDelta(r.wall_ratio);
                const cd = fmtDelta(r.cpu_ratio);
                const id = fmtDelta(r.in_ratio);
                return (
                  <tr key={r.query} className="hover:bg-slate-800/40">
                    <td className="px-3 py-2 font-mono font-semibold text-white">{r.query}</td>
                    <td className="px-3 py-2 text-right font-mono text-slate-300">{fmtTime(r.a_wall)}</td>
                    <td className="px-3 py-2 text-right font-mono text-slate-200">{fmtTime(r.b_wall)}</td>
                    <td className={`px-3 py-2 text-right font-mono font-bold ${wd.tone === 'good' ? 'text-teal-300' : wd.tone === 'bad' ? 'text-rose-400' : 'text-slate-400'}`}>
                      {wd.text}
                    </td>
                    <td className={`px-3 py-2 text-right font-mono ${cd.tone === 'good' ? 'text-teal-300' : cd.tone === 'bad' ? 'text-rose-400' : 'text-slate-400'}`}>
                      {cd.text}
                    </td>
                    <td className={`px-3 py-2 text-right font-mono ${id.tone === 'good' ? 'text-teal-300' : id.tone === 'bad' ? 'text-rose-400' : 'text-slate-400'}`}>
                      {id.text}
                    </td>
                    <td className="px-3 py-2">
                      {r.plan_changed ? (
                        <span className="px-2 py-0.5 rounded-full bg-amber-500/15 text-amber-300 font-semibold">changed</span>
                      ) : (
                        <span className="text-slate-500">same</span>
                      )}
                    </td>
                    <td className="px-3 py-2">
                      {r.status === 'ok' ? (
                        <span className="px-2 py-0.5 rounded-full bg-teal-500/15 text-teal-300 font-semibold">ok</span>
                      ) : (
                        <span className="px-2 py-0.5 rounded-full bg-rose-500/15 text-rose-300">{r.status}</span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
