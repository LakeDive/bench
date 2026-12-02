import { ArrowDownRight, ArrowUpRight } from 'lucide-react';
import { fmtDelta } from '../utils';

export type Tone = 'good' | 'bad' | 'neutral';

export const TONE_TEXT: Record<Tone, string> = {
  good: 'text-good',
  bad: 'text-bad',
  neutral: 'text-fg-2',
};

export const TONE_CHIP: Record<Tone, string> = {
  good: 'bg-good/12 text-good ring-1 ring-inset ring-good/20',
  bad: 'bg-bad/12 text-bad ring-1 ring-inset ring-bad/20',
  neutral: 'bg-raised text-muted ring-1 ring-inset ring-line',
};

interface DeltaProps {
  /** target / baseline ratio. Below 1 is better (faster or smaller). */
  ratio: number | null | undefined;
  /** chip renders a tinted pill, text renders inline colored text */
  variant?: 'text' | 'chip';
  size?: 'xs' | 'sm' | 'md' | 'lg' | 'xl';
  arrow?: boolean;
  /** dim the value when the change is not statistically significant */
  significant?: boolean | null;
  className?: string;
  title?: string;
  /**
   * |change| below this fraction renders neutral. Defaults to fmtDelta's 2% band;
   * run and compare views pass 0.05 to match toneClass / fmtTimes ("about the same").
   */
  neutralBand?: number;
}

function toneFor(ratio: number | null | undefined, band?: number): Tone {
  const d = fmtDelta(ratio);
  if (band == null || ratio == null || Number.isNaN(ratio)) return d.tone;
  if (Math.abs(ratio - 1) < band) return 'neutral';
  return ratio < 1 ? 'good' : 'bad';
}

const SIZE: Record<NonNullable<DeltaProps['size']>, string> = {
  xs: 'text-[11px] gap-0.5',
  sm: 'text-xs gap-0.5',
  md: 'text-sm gap-1',
  lg: 'text-lg gap-1',
  xl: 'text-2xl gap-1.5 tracking-tight',
};
const ICON: Record<NonNullable<DeltaProps['size']>, string> = {
  xs: 'w-3 h-3',
  sm: 'w-3 h-3',
  md: 'w-3.5 h-3.5',
  lg: 'w-4 h-4',
  xl: 'w-5 h-5',
};

/** Percent change with direction arrow and good/bad tone. Shared by every page. */
export function Delta({ ratio, variant = 'text', size = 'sm', arrow = true, significant, className = '', title, neutralBand }: DeltaProps) {
  const d = { ...fmtDelta(ratio), tone: toneFor(ratio, neutralBand) };
  // U+2212 minus has the same advance as digits and "+", so columns of deltas align.
  const shown = d.text.replace(/^-/, '\u2212');
  const Icon = d.tone === 'good' ? ArrowDownRight : ArrowUpRight;
  const dim = significant === false ? 'opacity-60' : '';
  const label =
    ratio == null
      ? 'no data'
      : d.tone === 'good'
        ? `${d.text}, improvement`
        : d.tone === 'bad'
          ? `${d.text}, regression`
          : `${d.text}, about the same`;
  const base = `inline-flex items-center font-semibold tabular-nums whitespace-nowrap ${SIZE[size]} ${dim} ${className}`;
  if (variant === 'chip') {
    return (
      <span className={`${base} ${TONE_CHIP[d.tone]} rounded-md px-1.5 py-0.5`} title={title} aria-label={label}>
        {arrow && ratio != null && d.tone !== 'neutral' && <Icon className={ICON[size]} aria-hidden />}
        {shown}
      </span>
    );
  }
  return (
    <span className={`${base} ${TONE_TEXT[d.tone]}`} title={title} aria-label={label}>
      {arrow && ratio != null && d.tone !== 'neutral' && <Icon className={ICON[size]} aria-hidden />}
      {shown}
    </span>
  );
}

/** Smallest "nice" half-range (10, 20, 25, 50, 100 …%) that fits every ratio. */
export function deltaRange(ratios: Array<number | null | undefined>, min = 10): number {
  const m = Math.max(min, ...ratios.map((r) => (r == null || !Number.isFinite(r) ? 0 : Math.abs((r - 1) * 100))));
  for (const n of [10, 20, 25, 50, 75, 100, 150, 200, 500, 1000]) if (m <= n) return n;
  return Math.ceil(m / 1000) * 1000;
}

/**
 * Diverging bar centered on zero: improvements grow left in green, regressions grow
 * right in red. `range` is the |percent| that fills one half (default 50%).
 */
export function DeltaBar({
  ratio,
  range = 50,
  className = '',
  height = 6,
}: {
  ratio: number | null | undefined;
  range?: number;
  className?: string;
  height?: number;
}) {
  const d = fmtDelta(ratio);
  const pct = ratio == null ? 0 : (ratio - 1) * 100;
  const w = Math.min(50, (Math.abs(pct) / range) * 50);
  const color = d.tone === 'good' ? 'bg-good' : d.tone === 'bad' ? 'bg-bad' : 'bg-faint';
  return (
    <div className={`relative w-full rounded-full bg-raised ${className}`} style={{ height }} aria-hidden>
      <div className="absolute -inset-y-0.5 left-1/2 w-px bg-faint/70" />
      {ratio != null && (
        <div
          className={`absolute inset-y-0 rounded-full ${color} transition-[width] duration-300 ease-out`}
          style={pct < 0 ? { right: '50%', width: `${w}%` } : { left: '50%', width: `${Math.max(w, 1)}%` }}
        />
      )}
    </div>
  );
}

/**
 * Percentile badge: `p` is the share (0-100) of compared items this one beats.
 * Rendered as "P97" with a small fill meter.
 */
export function Percentile({ p, className = '' }: { p: number | null | undefined; className?: string }) {
  if (p == null || !Number.isFinite(p)) return <span className="text-faint">–</span>;
  const v = Math.round(p);
  const text = 'text-muted';
  return (
    <span
      className={`inline-flex items-center gap-1.5 tabular-nums ${className}`}
      title={`Better than ${v}% of the compared queries in this view`}
    >
      <span className={`text-[11px] font-medium w-7 ${text}`}>P{v}</span>
    </span>
  );
}
