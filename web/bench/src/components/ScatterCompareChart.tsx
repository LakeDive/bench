import {
  CartesianGrid,
  Cell,
  ReferenceLine,
  ResponsiveContainer,
  Scatter,
  ScatterChart,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { fmtChange, fmtMetricValue, fmtTimes, MetricKey, toneClass } from '../metrics';
import { ChangePoint } from './ChangeChart';

/**
 * Log-log scatter plot of A (x-axis) vs B (y-axis) with a y = x diagonal.
 * Points below the diagonal are faster/smaller in B; points above are slower/larger.
 */
export function ScatterCompareChart({
  points,
  metric,
  labelA,
  labelB,
  onSelect,
  height = 280,
}: {
  points: ChangePoint[];
  metric: MetricKey;
  labelA: string;
  labelB: string;
  onSelect?: (query: string) => void;
  height?: number;
}) {
  const valid = points.filter((p): p is ChangePoint & { a: number; b: number } => p.a != null && p.b != null && p.a > 0 && p.b > 0);
  if (!valid.length) {
    return (
      <div className="flex items-center justify-center text-xs text-slate-500" style={{ height }}>
        No positive values on both sides for this metric.
      </div>
    );
  }

  const allVals = valid.flatMap((p) => [p.a, p.b]);
  const minV = Math.pow(10, Math.floor(Math.log10(Math.min(...allVals))));
  const rawMax = Math.pow(10, Math.ceil(Math.log10(Math.max(...allVals))));
  const maxV = rawMax <= minV ? minV * 10 : rawMax;
  const fmt = (v?: number | null) => fmtMetricValue(metric, v);

  return (
    <div style={{ height }} className="w-full">
      <ResponsiveContainer width="100%" height="100%">
        <ScatterChart margin={{ top: 10, right: 16, left: 8, bottom: 16 }}>
          <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
          <XAxis
            type="number"
            dataKey="a"
            scale="log"
            domain={[minV, maxV]}
            stroke="#64748b"
            fontSize={11}
            tickFormatter={(v) => fmt(Number(v))}
            name={labelA}
            label={{ value: labelA, position: 'insideBottom', offset: -10, fill: '#94a3b8', fontSize: 11 }}
          />
          <YAxis
            type="number"
            dataKey="b"
            scale="log"
            domain={[minV, maxV]}
            stroke="#64748b"
            fontSize={11}
            width={64}
            tickFormatter={(v) => fmt(Number(v))}
            name={labelB}
          />
          <ReferenceLine
            segment={[
              { x: minV, y: minV },
              { x: maxV, y: maxV },
            ]}
            stroke="#475569"
            strokeDasharray="4 4"
          />
          <Tooltip
            cursor={{ strokeDasharray: '3 3', stroke: '#475569' }}
            content={({ active, payload }) => {
              if (!active || !payload?.length) return null;
              const d = payload[0].payload as ChangePoint & { a: number; b: number };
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
                    {fmtChange(d.ratio)} · {fmtTimes(d.ratio, metric)}
                  </div>
                </div>
              );
            }}
          />
          <Scatter
            data={valid}
            isAnimationActive={false}
            onClick={(d) => {
              const q = (d as unknown as { query?: string })?.query;
              if (q && onSelect) onSelect(q);
            }}
            className={onSelect ? 'cursor-pointer' : undefined}
          >
            {valid.map((d) => (
              <Cell
                key={d.query}
                fill={
                  d.ratio == null || Math.abs(d.ratio - 1) < 0.05
                    ? '#94a3b8'
                    : d.ratio < 1
                      ? '#2dd4bf'
                      : '#fb7185'
                }
                fillOpacity={d.ci?.significant === false ? 0.45 : 0.85}
              />
            ))}
          </Scatter>
        </ScatterChart>
      </ResponsiveContainer>
    </div>
  );
}
