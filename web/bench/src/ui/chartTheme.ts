import { CSSProperties, useMemo } from 'react';
import { useTheme } from './theme';

export interface ChartTheme {
  grid: string;
  axis: string;
  ref: string;
  tooltipBg: string;
  tooltipBorder: string;
  fg: string;
  muted: string;
  good: string;
  bad: string;
  accent: string;
  series: [string, string, string, string];
  tooltip: CSSProperties;
  tooltipLabel: CSSProperties;
  tooltipItem: CSSProperties;
  tick: { fill: string; fontSize: number };
}

function v(style: CSSStyleDeclaration, name: string, fallback: string): string {
  return style.getPropertyValue(name).trim() || fallback;
}

/** Recharts colors resolved from the active theme's CSS variables. */
export function useChartTheme(): ChartTheme {
  const { resolved } = useTheme();
  return useMemo(() => {
    const s = getComputedStyle(document.documentElement);
    const grid = v(s, '--ld-chart-grid', '#1e293b');
    const axis = v(s, '--ld-chart-axis', '#64748b');
    const tooltipBg = v(s, '--ld-chart-tooltip', '#0f172a');
    const tooltipBorder = v(s, '--ld-line-strong', '#334155');
    const fg = v(s, '--ld-fg', '#e2e8f0');
    const muted = v(s, '--ld-muted', '#94a3b8');
    return {
      grid,
      axis,
      ref: v(s, '--ld-chart-ref', '#475569'),
      tooltipBg,
      tooltipBorder,
      fg,
      muted,
      good: v(s, '--ld-good', '#2dd4bf'),
      bad: v(s, '--ld-bad', '#fb7185'),
      accent: v(s, '--ld-accent', '#38bdf8'),
      series: [
        v(s, '--ld-series-1', '#38bdf8'),
        v(s, '--ld-series-2', '#f59e0b'),
        v(s, '--ld-series-3', '#2dd4bf'),
        v(s, '--ld-series-4', '#8ea8ff'),
      ],
      tooltip: {
        backgroundColor: tooltipBg,
        border: `1px solid ${tooltipBorder}`,
        borderRadius: 10,
        fontSize: 12,
        color: fg,
        boxShadow: '0 12px 32px -12px rgb(0 0 0 / 0.45)',
        fontVariantNumeric: 'tabular-nums',
      },
      tooltipLabel: { color: muted, marginBottom: 4 },
      tooltipItem: { color: fg },
      tick: { fill: axis, fontSize: 11 },
    };
    // `resolved` is the dependency: CSS variables change with it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [resolved]);
}
