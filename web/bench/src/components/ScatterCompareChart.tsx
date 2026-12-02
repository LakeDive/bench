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
import { useChartTheme } from '../ui/chartTheme';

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
  const chart = useChartTheme();
  const valid = points.filter((p): p is ChangePoint & { a: number; b: number } => p.a != null && p.b != null && p.a > 0 && p.b > 0);
  if (!valid.length) {
    return (
      <div className="flex items-center justify-center px-4 text-center text-xs text-muted" style={{ height }}>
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
          <CartesianGrid stroke={chart.grid} vertical={false} />
          <XAxis
            type="number"
            dataKey="a"
            scale="log"
            domain={[minV, maxV]}
            stroke={chart.grid}
            tick={chart.tick}
            tickLine={false}
            axisLine={{ stroke: chart.grid }}
            tickFormatter={(v) => fmt(Number(v))}
            name={labelA}
            label={{ value: labelA, position: 'insideBottom', offset: -10, fill: chart.muted, fontSize: 11 }}
          />
          <YAxis
            type="number"
            dataKey="b"
            scale="log"
            domain={[minV, maxV]}
            stroke={chart.grid}
            tick={chart.tick}
            tickLine={false}
            axisLine={{ stroke: chart.grid }}
            width={64}
            tickFormatter={(v) => fmt(Number(v))}
            name={labelB}
          />
          <ReferenceLine
            segment={[
              { x: minV, y: minV },
              { x: maxV, y: maxV },
            ]}
            stroke={chart.ref}
            strokeDasharray="4 4"
          />
          <Tooltip
            cursor={{ strokeDasharray: '3 3', stroke: chart.ref }}
            content={({ active, payload }) => {
              if (!active || !payload?.length) return null;
              const d = payload[0].payload as ChangePoint & { a: number; b: number };
              return (
                <div style={{ ...chart.tooltip, padding: '8px 12px', maxWidth: 280 }}>
                  <div className="font-mono font-semibold mb-1" style={chart.tooltipItem}>
                    {d.query}
                  </div>
                  <div style={{ ...chart.tooltipLabel, marginBottom: 0 }}>
                    {labelA}: <span className="tabular-nums" style={chart.tooltipItem}>{fmt(d.a)}</span>
                  </div>
                  <div style={{ ...chart.tooltipLabel, marginBottom: 0 }}>
                    {labelB}: <span className="tabular-nums" style={chart.tooltipItem}>{fmt(d.b)}</span>
                  </div>
                  <div className={`mt-1 font-semibold tabular-nums ${toneClass(d.ratio, d.ci?.significant)}`}>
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
                    ? chart.axis
                    : d.ratio < 1
                      ? chart.good
                      : chart.bad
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
