import { ReactNode, useState } from 'react';
import { fmtBytes, fmtTime } from '../../utils';
import { tableHeadClass } from '../../ui/controls';

type Num = number | null | undefined;

/** Zero is a measurement, so it reads as one; only null becomes a dash (with a title that says why). */
export const ms = (v: Num) => (v === 0 ? '0 ms' : v != null && v < 0 ? `−${fmtTime(-v)}` : fmtTime(v));
export const bytes = (v: Num) => fmtBytes(v);
export const count = (v: Num) => (v == null ? '–' : v.toLocaleString('en-US'));
export const pct = (share: number) => `${(share * 100).toFixed(share !== 0 && Math.abs(share) < 0.1 ? 1 : 0)}%`;

export function Value({ v, fmt }: { v: Num; fmt: (v: Num) => string }) {
  return v == null ? (
    <span className="text-faint" title="Not reported">
      –
    </span>
  ) : (
    <>{fmt(v)}</>
  );
}

export function Section({ title, note, actions, children }: { title: string; note?: ReactNode; actions?: ReactNode; children: ReactNode }) {
  return (
    <section className="ld-card p-4 space-y-3 min-w-0" aria-label={title}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h2 className="text-sm font-semibold text-fg">{title}</h2>
          {note && <p className="mt-1 text-xs text-muted leading-relaxed max-w-3xl">{note}</p>}
        </div>
        {actions}
      </div>
      {children}
    </section>
  );
}

export interface Column<T> {
  label: string;
  title?: string;
  left?: boolean;
  /** Null when the row has no value: a column without any value is left out. */
  value?: (row: T) => unknown;
  cell: (row: T) => ReactNode;
}

const FIRST_ROWS = 25;

/** Table of one kind of thing. Columns nobody has a value for are left out: "Not in this profile" names them. */
export function DataTable<T>({
  rows,
  columns,
  rowKey,
  detail,
  what,
}: {
  rows: T[];
  columns: Column<T>[];
  rowKey: (row: T, i: number) => string;
  /** Shown below a row that was clicked; null: nothing more to show. */
  detail?: (row: T) => ReactNode;
  what: string;
}) {
  const [all, setAll] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const shown = columns.filter((c) => !c.value || rows.some((r) => c.value!(r) != null));
  const visible = all || rows.length <= FIRST_ROWS + 5 ? rows : rows.slice(0, FIRST_ROWS);
  return (
    <div className="rounded-lg border border-line overflow-hidden">
      <div className="overflow-x-auto">
        <table className="w-full text-left text-xs">
          <thead className={tableHeadClass}>
            <tr>
              {shown.map((c) => (
                <th
                  key={c.label}
                  scope="col"
                  title={c.title}
                  className={`px-3 h-8 font-medium text-muted whitespace-nowrap ${c.left ? 'text-left' : 'text-right'}`}
                >
                  {c.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {visible.map((r, i) => {
              const key = rowKey(r, i);
              const more = open === key ? detail?.(r) : null;
              return [
                <tr key={key} className="hover:bg-raised/40 transition-colors align-top">
                  {shown.map((c, j) => (
                    <td key={c.label} className={`px-3 py-2 ${c.left ? '' : 'text-right whitespace-nowrap'}`}>
                      {j === 0 && detail ? (
                        <button
                          type="button"
                          aria-expanded={open === key}
                          onClick={() => setOpen(open === key ? null : key)}
                          className="text-left hover:text-accent-text transition-colors"
                        >
                          {c.cell(r)}
                        </button>
                      ) : (
                        c.cell(r)
                      )}
                    </td>
                  ))}
                </tr>,
                more && (
                  <tr key={`${key}-more`} className="bg-canvas/60">
                    <td colSpan={shown.length} className="px-3 py-3">
                      {more}
                    </td>
                  </tr>
                ),
              ];
            })}
          </tbody>
        </table>
      </div>
      {visible.length < rows.length && (
        <button
          type="button"
          onClick={() => setAll(true)}
          className="w-full h-9 border-t border-line text-xs font-medium text-accent-text hover:bg-raised/60 transition-colors"
        >
          Show all {count(rows.length)} {what}
        </button>
      )}
    </div>
  );
}

/** A number with a bar for its part of `max`. */
export function BarValue({ v, max, fmt, title }: { v: Num; max: number; fmt: (v: Num) => string; title?: string }) {
  return (
    <span className="inline-flex items-center justify-end gap-2" title={title}>
      <span className="hidden sm:block w-14 h-1.5 rounded-full bg-raised-2 overflow-hidden" aria-hidden>
        <span
          className="block h-full rounded-full bg-accent"
          style={{ width: `${v && max > 0 ? Math.min(100, Math.max(2, (v / max) * 100)) : 0}%` }}
        />
      </span>
      <span className="sm:min-w-[3.75rem] text-right">
        <Value v={v} fmt={fmt} />
      </span>
    </span>
  );
}

export interface Segment {
  label: string;
  value: number;
  color: string;
}

/** One whole, split into parts. */
export function SplitBar({ segments, whole, fmt }: { segments: Segment[]; whole: number; fmt: (v: number) => string }) {
  const parts = segments.filter((s) => s.value > 0);
  return (
    <div
      className="flex-1 min-w-0 h-4 rounded bg-raised overflow-hidden flex gap-px"
      role="img"
      aria-label={parts.map((s) => `${s.label} ${fmt(s.value)}`).join(', ')}
    >
      {parts.map((s) => (
        <div
          key={s.label}
          title={`${s.label}: ${fmt(s.value)}`}
          className="h-full"
          style={{ width: `${(s.value / whole) * 100}%`, background: s.color }}
        />
      ))}
    </div>
  );
}

export const Swatch = ({ color }: { color: string }) => (
  <span className="w-2 h-2 rounded-sm inline-block shrink-0" style={{ background: color }} aria-hidden />
);

/** The mark of a side when two profiles are compared. */
export function SideTag({ tag }: { tag: 'A' | 'B' }) {
  return (
    <span
      className={`shrink-0 w-5 h-5 rounded-md inline-grid place-items-center text-[11px] font-semibold ${
        tag === 'B' ? 'bg-accent text-on-accent' : 'bg-raised-2 text-fg ring-1 ring-inset ring-line-strong'
      }`}
    >
      {tag}
    </span>
  );
}
