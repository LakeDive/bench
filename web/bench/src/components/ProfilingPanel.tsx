import { useMemo, useState } from 'react';
import { ExternalLink, Flame } from 'lucide-react';
import { fmtBytes, fmtTime, useJson } from '../utils';

interface ProfileOperator {
  operatorType?: string;
  operator?: string;
  cpu_ms?: number;
  blocked_ms?: number;
  input_bytes?: number;
}

interface ProfileConfigData {
  dir?: string;
  files?: string[];
  errors?: string[];
  queries?: Record<
    string,
    {
      wall_ms?: number;
      total_cpu_ms?: number;
      operators?: ProfileOperator[];
      counters?: Record<string, number>;
    }
  >;
}

function ProfilingContent({ basePath }: { basePath: string }) {
  const { data: profile, loading, error } = useJson<Record<string, ProfileConfigData> | null>(
    `${basePath}/profile.json`,
    null,
  );
  const configs = useMemo(() => Object.keys(profile || {}), [profile]);
  const [selectedCfg, setSelectedCfg] = useState<string>('');
  const [activeFlame, setActiveFlame] = useState<string | null>(null);

  const cfgId = selectedCfg && profile?.[selectedCfg] ? selectedCfg : configs[0] || '';
  const data = cfgId ? profile?.[cfgId] : undefined;

  const htmlFlames = useMemo(() => {
    if (!data?.files || !data.dir) return [];
    const encodedDir = data.dir
      .replace(/\\/g, '/')
      .split('/')
      .filter(Boolean)
      .map(encodeURIComponent)
      .join('/');
    return data.files
      .filter((f) => f.endsWith('.html'))
      .map((f) => ({
        name: f,
        url: `${basePath}/${encodedDir}/${encodeURIComponent(f)}`,
      }));
  }, [data, basePath]);

  const topOperators = useMemo(() => {
    const agg = new Map<string, { cpu_ms: number; blocked_ms: number; input_bytes: number }>();
    for (const q of Object.values(data?.queries || {})) {
      for (const op of q.operators || []) {
        const name = op.operatorType || op.operator || 'unknown';
        const cur = agg.get(name) || { cpu_ms: 0, blocked_ms: 0, input_bytes: 0 };
        cur.cpu_ms += op.cpu_ms || 0;
        cur.blocked_ms += op.blocked_ms || 0;
        cur.input_bytes += op.input_bytes || 0;
        agg.set(name, cur);
      }
    }
    return [...agg.entries()]
      .map(([name, v]) => ({ name, ...v }))
      .sort((a, b) => b.cpu_ms - a.cpu_ms)
      .slice(0, 15);
  }, [data]);

  const jmxTotals = useMemo(() => {
    const agg = new Map<string, number>();
    for (const q of Object.values(data?.queries || {})) {
      for (const [k, v] of Object.entries(q.counters || {})) {
        if (typeof v === 'number' && Number.isFinite(v)) agg.set(k, (agg.get(k) || 0) + v);
      }
    }
    return [...agg.entries()].filter(([, v]) => v !== 0).sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]));
  }, [data]);

  if (loading) return <div className="p-4 text-xs text-slate-400">Loading profiling data…</div>;
  if (error || !profile || !configs.length) {
    return <div className="p-4 text-xs text-slate-500">Profiling data is unavailable for this run.</div>;
  }

  return (
    <div className="mt-4 space-y-4 text-xs">
      {configs.length > 1 && (
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-slate-400">Configuration</span>
          {configs.map((c) => (
            <button
              key={c}
              type="button"
              onClick={() => {
                setSelectedCfg(c);
                setActiveFlame(null);
              }}
              className={`px-2.5 py-1 rounded-lg font-mono font-semibold ${
                cfgId === c ? 'bg-sky-500 text-slate-950' : 'bg-slate-800 text-slate-300 hover:bg-slate-700'
              }`}
            >
              {c}
            </button>
          ))}
        </div>
      )}

      {/* Flame Graphs */}
      {htmlFlames.length > 0 && (
        <div className="space-y-2.5">
          <div className="font-semibold text-slate-200">Flame Graphs (async-profiler)</div>
          <div className="flex flex-wrap gap-2">
            {htmlFlames.map((f) => (
              <div key={f.name} className="inline-flex items-center rounded-lg border border-slate-800 bg-slate-950 overflow-hidden">
                <button
                  type="button"
                  onClick={() => setActiveFlame(activeFlame === f.url ? null : f.url)}
                  className={`px-3 py-1.5 font-mono transition ${
                    activeFlame === f.url ? 'bg-amber-500/20 text-amber-200' : 'text-slate-300 hover:text-white'
                  }`}
                >
                  {f.name}
                </button>
                <a
                  href={f.url}
                  target="_blank"
                  rel="noreferrer"
                  title="Open flame graph in new tab"
                  className="px-2 py-1.5 border-l border-slate-800 text-slate-400 hover:text-sky-300"
                >
                  <ExternalLink className="w-3.5 h-3.5" />
                </a>
              </div>
            ))}
          </div>
          {activeFlame && (
            <div className="rounded-xl border border-slate-700 overflow-hidden bg-white">
              <iframe
                src={activeFlame}
                title="Flame graph"
                className="w-full h-[540px] border-0"
                sandbox="allow-scripts"
              />
            </div>
          )}
        </div>
      )}

      {data?.errors && data.errors.length > 0 && (
        <div className="rounded-lg border border-rose-500/30 bg-rose-950/30 p-3 space-y-1">
          <div className="font-semibold text-rose-300">Profiling errors</div>
          {data.errors.map((err, i) => (
            <pre key={i} className="whitespace-pre-wrap text-[11px] text-rose-200/90 max-h-32 overflow-auto">
              {err}
            </pre>
          ))}
        </div>
      )}

      {/* Top Operators */}
      {topOperators.length > 0 && (
        <div className="space-y-2">
          <div className="font-semibold text-slate-200">Top Trino Operators by CPU Time</div>
          <div className="overflow-x-auto rounded-lg border border-slate-800 bg-slate-950/60">
            <table className="w-full text-left">
              <thead className="text-slate-500 border-b border-slate-800">
                <tr>
                  <th className="px-3 py-1.5">Operator</th>
                  <th className="px-3 py-1.5 text-right">CPU Time</th>
                  <th className="px-3 py-1.5 text-right">Blocked</th>
                  <th className="px-3 py-1.5 text-right">Input</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {topOperators.map((op) => (
                  <tr key={op.name}>
                    <td className="px-3 py-1.5 font-mono text-slate-200">{op.name}</td>
                    <td className="px-3 py-1.5 text-right font-mono text-sky-300">{fmtTime(op.cpu_ms)}</td>
                    <td className="px-3 py-1.5 text-right font-mono text-slate-400">{fmtTime(op.blocked_ms)}</td>
                    <td className="px-3 py-1.5 text-right font-mono text-slate-300">{fmtBytes(op.input_bytes)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* JMX Deltas */}
      {jmxTotals.length > 0 && (
        <div className="space-y-2">
          <div className="font-semibold text-slate-200">JMX Counter Deltas (GC / Storage / Runtime)</div>
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-2">
            {jmxTotals.slice(0, 12).map(([k, v]) => (
              <div key={k} className="rounded-lg border border-slate-800 bg-slate-950/70 px-3 py-2">
                <div className="text-[10px] text-slate-500 truncate" title={k}>
                  {k}
                </div>
                <div className="font-mono font-bold text-slate-200 mt-0.5">{v.toLocaleString()}</div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

export function ProfilingPanel({ runId, basePath, hasProfile }: { runId: string; basePath?: string; hasProfile?: boolean }) {
  const [open, setOpen] = useState(false);
  if (!hasProfile) return null;
  const resolvedBase = basePath || `/runs/${encodeURIComponent(runId)}`;

  return (
    <details
      open={open}
      onToggle={(e) => setOpen((e.currentTarget as HTMLDetailsElement).open)}
      className="rounded-xl border border-amber-500/25 bg-slate-900/75 p-4"
    >
      <summary className="cursor-pointer select-none flex items-center gap-2 text-sm font-bold text-white">
        <Flame className="w-4 h-4 text-amber-400" />
        Profiling &amp; Flame Graphs
        <span className="text-xs font-normal text-slate-400 ml-1">async-profiler CPU/alloc flame graphs, operators &amp; JMX</span>
      </summary>
      {open && <ProfilingContent basePath={resolvedBase} />}
    </details>
  );
}
