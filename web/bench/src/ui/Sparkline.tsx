import { useId } from 'react';

interface SparklineProps {
  values: Array<number | null | undefined>;
  width?: number;
  height?: number;
  /** stroke color, any CSS color (defaults to the accent token) */
  color?: string;
  /** fill under the line */
  area?: boolean;
  className?: string;
  /** color of the end dot, e.g. good/bad by direction (defaults to `color`) */
  endColor?: string;
  /** accessible summary, e.g. "Wall time across 9 releases, down 24%" */
  label?: string;
}

/** Tiny SVG trend line. Lower is better for every metric here, so no inversion is applied. */
export function Sparkline({
  values,
  width = 96,
  height = 28,
  color = 'var(--ld-accent)',
  area = true,
  className = '',
  label,
  endColor,
}: SparklineProps) {
  const id = useId().replace(/:/g, '');
  const pts = values.map((v, i) => ({ i, v })).filter((p): p is { i: number; v: number } => typeof p.v === 'number' && Number.isFinite(p.v));
  if (pts.length < 2) {
    return <div className={className} style={{ width, height }} aria-label={label} role="img" />;
  }
  const min = Math.min(...pts.map((p) => p.v));
  const max = Math.max(...pts.map((p) => p.v));
  const span = max - min || 1;
  const pad = 3;
  const n = values.length - 1 || 1;
  const x = (i: number) => pad + (i / n) * (width - pad * 2);
  const y = (v: number) => pad + (1 - (v - min) / span) * (height - pad * 2);
  const d = pts.map((p, k) => `${k ? 'L' : 'M'}${x(p.i).toFixed(1)},${y(p.v).toFixed(1)}`).join(' ');
  const last = pts[pts.length - 1];
  const fill = `${d} L${x(last.i).toFixed(1)},${height} L${x(pts[0].i).toFixed(1)},${height} Z`;
  return (
    <svg
      width={width}
      height={height}
      viewBox={`0 0 ${width} ${height}`}
      className={`overflow-visible ${className}`}
      role="img"
      aria-label={label}
    >
      {area && (
        <>
          <defs>
            <linearGradient id={`sg-${id}`} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={color} stopOpacity={0.22} />
              <stop offset="100%" stopColor={color} stopOpacity={0} />
            </linearGradient>
          </defs>
          <path d={fill} fill={`url(#sg-${id})`} />
        </>
      )}
      <path d={d} fill="none" stroke={color} strokeWidth={1.5} strokeLinejoin="round" strokeLinecap="round" />
      <circle cx={x(last.i)} cy={y(last.v)} r={2.5} fill={endColor ?? color} />
    </svg>
  );
}
