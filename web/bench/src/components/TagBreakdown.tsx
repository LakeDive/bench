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
    <div className="rounded-xl border border-slate-800 bg-slate-900/75 p-4 space-y-2.5">
      <div className="flex items-center justify-between gap-2">
        <div className="text-xs font-bold text-white flex items-center gap-1.5">
          <Tag className="w-3.5 h-3.5 text-sky-400" />
          Impact by SQL Tag
          <span className="font-normal text-slate-500">(geomean; click to filter)</span>
        </div>
        {selected !== 'all' && (
          <button
            type="button"
            onClick={() => onSelect('all')}
            className="text-[11px] text-sky-400 hover:underline"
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
              onClick={() => onSelect(active ? 'all' : it.tag)}
              title={descriptions?.[it.tag] || it.tag}
              className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-xs border transition ${
                active
                  ? 'bg-sky-500/20 border-sky-400/50 text-white'
                  : 'bg-slate-950/70 border-slate-800 text-slate-300 hover:border-slate-600'
              }`}
            >
              <span>{it.tag}</span>
              <span className="text-[10px] text-slate-500">({it.count})</span>
              <span className={`font-mono font-bold ${toneClass(it.gm)}`}>{fmtChange(it.gm)}</span>
            </button>
          );
        })}
      </div>
    </div>
  );
}
