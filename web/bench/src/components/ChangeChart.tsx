import { Bar, BarChart, CartesianGrid, Cell, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { fmtChange, fmtCiRange, fmtMetricValue, fmtTimes, MetricKey, RatioCi, toneClass } from '../metrics';

export interface ChangePoint {
  query: string;
  ratio: number | null;
  ci?: RatioCi | null;
  a: number | null;
  b: number | null;
}

/**
 * Per-query change of B against A on a log2 scale, so "2x faster" and "2x slower" get bars of
 * the same length and one large regression does not flatten every other bar.
 */
export function ChangeChart({
  points,
  metric,
  labelA,
  labelB,
  onSelect,
  height = 260,
}: {
  points: ChangePoint[];
  metric: MetricKey;
  labelA: string;
  labelB: string;
  onSelect?: (query: string) => void;
  height?: number;
}) {
  const data = points.map((p) => ({
    ...p,
    v: p.ratio != null && Number.isFinite(p.ratio) && p.ratio > 0 ? Math.max(-3, Math.min(3, Math.log2(p.ratio))) : 0,
  }));
  const maxAbs = Math.max(...data.map((d) => Math.abs(d.v)), 0);
  const lim = [Math.log2(1.5), 1, 2, 3].find((l) => l >= maxAbs - 1e-9) ?? 3;
  const ticks = [0.125, 0.25, 0.5, 2 / 3, 1, 1.5, 2, 4, 8].map(Math.log2).filter((t) => Math.abs(t) <= lim + 1e-9);
  const fmt = (v?: number | null) => fmtMetricValue(metric, v);

  if (!points.some((p) => p.ratio != null)) {
    return (
      <div className="flex items-center justify-center text-xs text-slate-500" style={{ height }}>
        No queries with values on both sides for this metric.
      </div>
    );
  }

  return (
    <div style={{ height }} className="w-full">
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} margin={{ top: 8, right: 8, left: 4, bottom: 0 }} barCategoryGap={data.length > 60 ? 1 : 3}>
          <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" vertical={false} />
          <XAxis dataKey="query" stroke="#64748b" fontSize={10} interval="preserveStartEnd" tickLine={false} />
          <YAxis
            stroke="#64748b"
            fontSize={11}
            width={56}
            domain={[-lim, lim]}
            ticks={ticks}
            tickFormatter={(v) => fmtChange(Math.pow(2, Number(v)))}
          />
          <ReferenceLine y={0} stroke="#475569" />
          <Tooltip
            cursor={{ fill: 'rgba(148,163,184,0.08)' }}
            content={({ active, payload }) => {
              if (!active || !payload?.length) return null;
              const d = payload[0].payload as (typeof data)[number];
              const ciStr = fmtCiRange(d.ci);
              return (
                <div className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs shadow-xl">
                  <div className="font-mono font-bold text-white mb-1">{d.query}</div>
                  <div className="text-slate-400">
                    {labelA}: <span className="font-mono text-slate-200">{fmt(d.a)}</span>
                  </div>
                  <div className="text-slate-400">
                    {labelB}: <span className="font-mono text-slate-200">{fmt(d.b)}</span>
                  </div>
                  <div className={`mt-1 font-semibold ${toneClass(d.ratio, d.ci?.significant)}`}>
                    {d.ratio == null ? 'no comparison' : `${fmtChange(d.ratio)} · ${fmtTimes(d.ratio, metric)}`}
                  </div>
                  {ciStr && (
                    <div className="text-[11px] text-slate-400 mt-0.5">
                      95% CI {ciStr}{' '}
                      <span className={d.ci?.significant ? 'text-sky-300' : 'text-slate-500'}>
                        ({d.ci?.significant ? 'significant' : 'not significant'})
                      </span>
                    </div>
                  )}
                </div>
              );
            }}
          />
          <Bar
            dataKey="v"
            isAnimationActive={false}
            onClick={(d) => {
              const q = (d as unknown as { query?: string })?.query;
              if (q && onSelect) onSelect(q);
            }}
            className={onSelect ? 'cursor-pointer' : undefined}
          >
            {data.map((d) => {
              const sig = d.ci?.significant;
              const fill =
                d.ratio == null
                  ? '#334155'
                  : Math.abs(d.ratio - 1) < 0.05
                    ? '#64748b'
                    : d.ratio < 1
                      ? '#2dd4bf'
                      : '#fb7185';
              return <Cell key={d.query} fill={fill} fillOpacity={sig === false ? 0.42 : 1} />;
            })}
          </Bar>
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}
