import { Bar, BarChart, CartesianGrid, Cell, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { fmtChange, fmtCiRange, fmtMetricValue, fmtTimes, MetricKey, RatioCi, toneClass } from '../metrics';
import { useChartTheme } from '../ui/chartTheme';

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
  const chart = useChartTheme();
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
      <div className="flex items-center justify-center px-4 text-center text-xs text-muted" style={{ height }}>
        No queries with values on both sides for this metric.
      </div>
    );
  }

  return (
    <div style={{ height }} className="w-full">
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} margin={{ top: 8, right: 8, left: 4, bottom: 0 }} barCategoryGap={data.length > 60 ? 1 : 3}>
          <CartesianGrid stroke={chart.grid} vertical={false} />
          <XAxis
            dataKey="query"
            stroke={chart.grid}
            tick={{ ...chart.tick, fontSize: 10 }}
            tickLine={false}
            axisLine={{ stroke: chart.grid }}
            interval="preserveStartEnd"
            minTickGap={6}
          />
          <YAxis
            stroke={chart.grid}
            tick={chart.tick}
            tickLine={false}
            axisLine={false}
            width={56}
            domain={[-lim, lim]}
            ticks={ticks}
            tickFormatter={(v) => fmtChange(Math.pow(2, Number(v)))}
          />
          <ReferenceLine y={0} stroke={chart.ref} />
          <Tooltip
            cursor={{ fill: chart.grid }}
            content={({ active, payload }) => {
              if (!active || !payload?.length) return null;
              const d = payload[0].payload as (typeof data)[number];
              const ciStr = fmtCiRange(d.ci);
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
                    {d.ratio == null ? 'no comparison' : `${fmtChange(d.ratio)} · ${fmtTimes(d.ratio, metric)}`}
                  </div>
                  {ciStr && (
                    <div className="text-[11px] mt-0.5 tabular-nums" style={{ color: chart.muted }}>
                      95% CI {ciStr}{' '}
                      <span className={d.ci?.significant ? 'text-accent-text' : 'text-faint'}>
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
                  ? chart.ref
                  : Math.abs(d.ratio - 1) < 0.05
                    ? chart.axis
                    : d.ratio < 1
                      ? chart.good
                      : chart.bad;
              return <Cell key={d.query} fill={fill} fillOpacity={sig === false ? 0.42 : 0.9} radius={2} />;
            })}
          </Bar>
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}
