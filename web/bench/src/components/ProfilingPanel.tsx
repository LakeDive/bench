import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { ExternalLink, Flame } from 'lucide-react';
import { fmtBytes, fmtTime, useJson } from '../utils';
import { chipClass, Select, shortId, tableHeadClass } from '../ui/controls';
import { ProfileEntry, profilePage } from '../queryProfile';
import { EmptyState, Skeleton } from '../ui/states';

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
  not_supported?: string;
  query_profiles?: { queries?: Record<string, ProfileEntry> };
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

  const profiled = Object.entries(data?.query_profiles?.queries || {})
    .filter(([, p]) => p.file)
    .map(([q]) => q)
    .sort((a, b) => a.localeCompare(b, undefined, { numeric: true }));

  if (loading) {
    return (
      <div className="mt-4 space-y-3" role="status" aria-label="Loading profiling data">
        <Skeleton className="h-7 w-64 max-w-full" />
        <Skeleton className="h-32 w-full" />
      </div>
    );
  }
  if (error || !profile || !configs.length) {
    return (
      <EmptyState title="Profiling data is unavailable for this run" icon={<Flame className="w-5 h-5" />} className="!py-8" />
    );
  }

  return (
    <div className="mt-4 space-y-5 text-xs">
      {configs.length > 1 && (
        <div className="flex flex-wrap items-center gap-2 min-w-0">
          <span className="text-muted font-medium">Configuration</span>
          <Select
            value={cfgId}
            onChange={(e) => {
              setSelectedCfg(e.target.value);
              setActiveFlame(null);
            }}
            aria-label="Profiling configuration"
            className="min-w-0 max-w-full sm:max-w-[22rem]"
          >
            {configs.map((c) => (
              <option key={c} value={c} title={c}>
                {shortId(c)}
              </option>
            ))}
          </Select>
        </div>
      )}

      {profiled.length > 0 && (
        <div className="space-y-2.5">
          <h4 className="text-[13px] font-semibold text-fg">
            Query profiles <span className="font-normal text-muted">phases, stages, operators, storage and cache of one execution</span>
          </h4>
          <div className="flex flex-wrap gap-1.5">
            {profiled.map((q) => (
              <Link key={q} to={profilePage(basePath, q, cfgId)} className={chipClass(false, 'font-mono')}>
                {q}
              </Link>
            ))}
          </div>
        </div>
      )}

      {/* Flame graphs */}
      {htmlFlames.length > 0 && (
        <div className="space-y-2.5">
          <h4 className="text-[13px] font-semibold text-fg">
            Flame graphs <span className="font-normal text-muted">async-profiler</span>
          </h4>
          <div className="flex flex-wrap gap-2">
            {htmlFlames.map((f) => (
              <div
                key={f.name}
                className={`inline-flex max-w-full min-w-0 items-center rounded-lg border overflow-hidden transition-colors ${
                  activeFlame === f.url ? 'border-warn/40 bg-warn/10' : 'border-line bg-surface hover:border-line-strong'
                }`}
              >
                <button
                  type="button"
                  aria-pressed={activeFlame === f.url}
                  onClick={() => setActiveFlame(activeFlame === f.url ? null : f.url)}
                  className={`h-7 px-2.5 min-w-0 truncate font-mono text-[11px] transition-colors ${
                    activeFlame === f.url ? 'text-warn' : 'text-fg-2 hover:text-fg'
                  }`}
                  title={f.name}
                >
                  {f.name}
                </button>
                <a
                  href={f.url}
                  target="_blank"
                  rel="noreferrer"
                  title="Open flame graph in new tab"
                  aria-label={`Open ${f.name} in new tab`}
                  className="grid place-items-center h-7 w-7 shrink-0 border-l border-line text-muted hover:text-accent-text transition-colors"
                >
                  <ExternalLink className="w-3.5 h-3.5" aria-hidden />
                </a>
              </div>
            ))}
          </div>
          {activeFlame && (
            <div className="rounded-lg border border-line-strong overflow-hidden bg-surface">
              <iframe
                src={activeFlame}
                title="Flame graph"
                className="w-full h-[420px] sm:h-[540px] border-0"
                sandbox="allow-scripts"
              />
            </div>
          )}
        </div>
      )}

      {data?.not_supported && <p className="text-muted">{data.not_supported}.</p>}

      {data?.errors && data.errors.length > 0 && (
        <div role="alert" className="rounded-lg border border-bad/25 bg-bad/10 p-3 space-y-1.5">
          <div className="font-semibold text-bad">Profiling errors</div>
          {data.errors.map((err, i) => (
            <pre key={i} className="whitespace-pre-wrap break-all font-mono text-[11px] text-bad max-h-32 overflow-auto">
              {err}
            </pre>
          ))}
        </div>
      )}

      {/* Top operators */}
      {topOperators.length > 0 && (
        <div className="space-y-2">
          <h4 className="text-[13px] font-semibold text-fg">Top operators by CPU time</h4>
          <div className="overflow-x-auto rounded-lg border border-line">
            <table className="w-full text-left text-xs">
              <thead className={tableHeadClass}>
                <tr>
                  <th scope="col" className="px-3 h-8 font-medium text-muted text-left">Operator</th>
                  <th scope="col" className="px-3 h-8 font-medium text-muted text-right">CPU time</th>
                  <th scope="col" className="px-3 h-8 font-medium text-muted text-right">Blocked</th>
                  <th scope="col" className="px-3 h-8 font-medium text-muted text-right">Input</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {topOperators.map((op) => (
                  <tr key={op.name} className="hover:bg-raised/50 transition-colors">
                    <td className="px-3 py-2 font-mono text-[11px] text-fg whitespace-nowrap">{op.name}</td>
                    <td className="px-3 py-2 text-right font-medium text-fg whitespace-nowrap">{fmtTime(op.cpu_ms)}</td>
                    <td className="px-3 py-2 text-right text-muted whitespace-nowrap">{fmtTime(op.blocked_ms)}</td>
                    <td className="px-3 py-2 text-right text-fg-2 whitespace-nowrap">{fmtBytes(op.input_bytes)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* JMX deltas */}
      {jmxTotals.length > 0 && (
        <div className="space-y-2">
          <h4 className="text-[13px] font-semibold text-fg">
            JMX counter deltas <span className="font-normal text-muted">GC, storage, runtime</span>
          </h4>
          <dl className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-2">
            {jmxTotals.slice(0, 12).map(([k, v]) => (
              <div key={k} className="min-w-0 rounded-lg border border-line bg-surface-2 px-3 py-2">
                <dt className="text-[11px] text-muted truncate" title={k}>
                  {k}
                </dt>
                <dd className="font-semibold text-fg mt-0.5 tabular-nums">{v.toLocaleString()}</dd>
              </div>
            ))}
          </dl>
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
      className="ld-card p-4"
    >
      <summary className="cursor-pointer select-none flex flex-wrap items-center gap-x-2 gap-y-1 text-sm font-semibold text-fg">
        <Flame className="w-4 h-4 text-warn shrink-0" aria-hidden />
        Profiling and flame graphs
        <span className="text-xs font-normal text-muted">async-profiler CPU and alloc flame graphs, operators, JMX</span>
      </summary>
      {open && <ProfilingContent basePath={resolvedBase} />}
    </details>
  );
}
