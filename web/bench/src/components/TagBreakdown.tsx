import { Tag } from 'lucide-react';
import { fmtChange, geomean, toneClass } from '../metrics';

export interface TagImpactItem {
  tag: string;
  count: number;
  gm: number;
}

export function computeTagImpacts(
  rows: Array<{ query: string; ratio: number | null }>,
  queryMeta?: Record<string, { tags: string[] }>,
): TagImpactItem[] {
  if (!queryMeta) return [];
  const buckets = new Map<string, number[]>();
  for (const r of rows) {
    if (r.ratio == null || r.ratio <= 0) continue;
    const tags = queryMeta[r.query]?.tags || [];
    for (const t of tags) {
      if (!buckets.has(t)) buckets.set(t, []);
      buckets.get(t)!.push(r.ratio);
    }
  }
  const out: TagImpactItem[] = [];
  for (const [tag, ratios] of buckets.entries()) {
    const gm = geomean(ratios);
    if (gm != null) out.push({ tag, count: ratios.length, gm });
  }
  out.sort((a, b) => Math.abs(Math.log(b.gm)) - Math.abs(Math.log(a.gm)));
  return out;
}

export function TagBreakdown({
  items,
  selected,
  onSelect,
  descriptions,
}: {
  items: TagImpactItem[];
  selected: string;
  onSelect: (tag: string) => void;
  descriptions?: Record<string, string>;
}) {
  if (!items.length) return null;

  return (
    <section className="ld-card p-4 space-y-3" aria-label="Impact by SQL tag">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-fg flex items-center gap-1.5">
          <Tag className="w-3.5 h-3.5 text-accent-text" aria-hidden />
          Impact by SQL tag
          <span className="text-xs font-normal text-muted">Geomean, click to filter</span>
        </h3>
        {selected !== 'all' && (
          <button
            type="button"
            onClick={() => onSelect('all')}
            className="text-xs font-medium text-accent-text hover:underline"
          >
            Clear tag filter
          </button>
        )}
      </div>
      <div className="flex flex-wrap gap-1.5">
        {items.map((it) => {
          const active = selected === it.tag;
          return (
            <button
              key={it.tag}
              type="button"
              aria-pressed={active}
              onClick={() => onSelect(active ? 'all' : it.tag)}
              title={descriptions?.[it.tag] || it.tag}
              className={`inline-flex items-center gap-1.5 h-7 px-2.5 rounded-lg text-xs font-medium border transition-colors duration-150 ${
                active
                  ? 'bg-accent/10 border-accent/40 text-fg'
                  : 'bg-surface border-line text-fg-2 hover:border-line-strong hover:text-fg'
              }`}
            >
              <span>{it.tag}</span>
              <span className="text-[11px] font-normal text-faint tabular-nums">{it.count}</span>
              <span className={`font-semibold tabular-nums ${toneClass(it.gm)}`}>{fmtChange(it.gm)}</span>
            </button>
          );
        })}
      </div>
    </section>
  );
}
