import { Fragment, useState } from 'react';
import { Link } from 'react-router-dom';
import { History, Tag } from 'lucide-react';
import { RawQueryEntry } from '../types';
import { fmtTime } from '../utils';
import {
  changeRatio,
  fmtChange,
  fmtCiRange,
  fmtMetric,
  METRIC_CATALOG,
  MetricGroup,
  metricSummary,
  metricValue,
  ratioCi,
  toneClass,
  validationDetail,
  validationStatus,
} from '../metrics';
import { PlanDiff, PlanSideRef } from './PlanDiff';
import { SqlBlock } from './SqlBlock';

const PHASE_SEGMENTS = [
  { key: 'queued_ms', label: 'Queued', color: '#94a3b8' },
  { key: 'analysis_ms', label: 'Analysis', color: '#a78bfa' },
  { key: 'planning_ms', label: 'Planning', color: '#f59e0b' },
  { key: 'execution_ms', label: 'Execution', color: '#38bdf8' },
] as const;

function TimeBreakdown({ sides }: { sides: Array<{ label: string; entry?: RawQueryEntry }> }) {
  const data = sides.map((s) => {
    const segs = PHASE_SEGMENTS.map((p) => ({ ...p, val: metricValue(s.entry, p.key) || 0 }));
    const total = segs.reduce((acc, x) => acc + x.val, 0);
    return { label: s.label, segs, total };
  });
  const maxTotal = Math.max(...data.map((d) => d.total), 0);
  if (maxTotal <= 0) return null;

  return (
    <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-3 space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="font-semibold text-slate-300">Engine Time Breakdown</span>
        <div className="flex flex-wrap items-center gap-3 text-[11px] text-slate-400">
          {PHASE_SEGMENTS.map((p) => (
            <span key={p.key} className="inline-flex items-center gap-1">
              <span className="w-2.5 h-2.5 rounded-sm inline-block" style={{ backgroundColor: p.color }} />
              {p.label}
            </span>
          ))}
        </div>
      </div>
      <div className="space-y-1.5">
        {data.map((d, idx) => (
          <div key={d.label + idx} className="flex items-center gap-2.5">
            <span className="w-36 truncate font-mono text-[11px] text-slate-400 shrink-0" title={d.label}>
              {d.label}
            </span>
            <div className="flex-1 h-4 rounded bg-slate-900 overflow-hidden flex">
              {d.segs.map((seg) =>
                seg.val > 0 ? (
                  <div
                    key={seg.key}
                    style={{ width: `${(seg.val / maxTotal) * 100}%`, backgroundColor: seg.color }}
                    title={`${seg.label}: ${fmtTime(seg.val)} (${((seg.val / d.total) * 100).toFixed(1)}%)`}
                    className="h-full transition-all"
                  />
                ) : null,
              )}
            </div>
            <span className="w-16 text-right font-mono text-[11px] text-slate-300 shrink-0">{fmtTime(d.total)}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

function StatusBadge({ q }: { q?: RawQueryEntry }) {
  if (!q) return <span className="text-slate-500">not run</span>;
  const v = validationStatus(q);
  const bad = q.status !== 'ok' || v === 'mismatch';
  return (
    <span className="inline-flex flex-wrap gap-1">
      <span className={`px-1.5 py-0.5 rounded ${q.status === 'ok' ? 'bg-teal-500/15 text-teal-300' : 'bg-rose-500/15 text-rose-300'}`}>
        {q.status}
      </span>
      {v && (
        <span
          className={`px-1.5 py-0.5 rounded ${
            v === 'match' ? 'bg-teal-500/10 text-teal-300' : bad ? 'bg-rose-500/15 text-rose-300' : 'bg-slate-800 text-slate-400'
          }`}
          title={validationDetail(q) || undefined}
        >
          {v}
        </span>
      )}
    </span>
  );
}

const GROUPS: MetricGroup[] = ['Core', 'Timing', 'Iceberg & Scan', 'Memory & I/O', 'Access Control'];

/** Every metric of one query for two or more configurations, the first one is the reference. */
export function QueryDetail({
  sides,
  sql,
  query,
  benchmarkId,
  about,
  tags,
  tagDescriptions,
  planSides,
}: {
  sides: Array<{ label: string; entry?: RawQueryEntry }>;
  sql?: string | null;
  query?: string;
  benchmarkId?: string;
  about?: string;
  tags?: string[];
  tagDescriptions?: Record<string, string>;
  planSides?: PlanSideRef[];
}) {
  const [showAllMetrics, setShowAllMetrics] = useState(false);
  const base = sides[0]?.entry;

  const presentDefs = METRIC_CATALOG.filter((m) => sides.some((s) => metricValue(s.entry, m.key) != null));
  const coreDefs = presentDefs.filter((m) => m.group === 'Core' || m.key === 'planning_ms' || m.key === 'internal_network_input_bytes' || m.key === 'spilled_bytes');
  const shownDefs = showAllMetrics ? presentDefs : coreDefs;
  const extraCount = presentDefs.length - coreDefs.length;

  const grouped = GROUPS.map((g) => ({
    group: g,
    defs: shownDefs.filter((m) => m.group === g),
  })).filter((g) => g.defs.length > 0);

  const errors = sides.filter((s) => s.entry?.error);
  const details = sides
    .filter((s) => validationDetail(s.entry) && validationStatus(s.entry) !== 'match')
    .map((s) => ({ label: s.label, d: validationDetail(s.entry) }));
  const plans = new Set(sides.map((s) => s.entry?.plan_hash).filter(Boolean));
  const planDiffers = plans.size > 1;
  const anyHasPlan = sides.some((s) => s.entry?.has_plan || s.entry?.plan_hash);

  return (
    <div className="space-y-3.5 text-xs sticky left-0 max-w-[calc(100vw-4rem)] xl:max-w-[74rem]">
      {(about || (tags && tags.length > 0) || (benchmarkId && query)) && (
        <div className="rounded-lg border border-slate-800 bg-slate-900/70 p-3 space-y-2">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div className="text-slate-200 leading-relaxed">
              {about || <span className="text-slate-500">Query {query}</span>}
            </div>
            {benchmarkId && query && (
              <Link
                to={`/queries/${encodeURIComponent(benchmarkId)}/${encodeURIComponent(query)}`}
                className="inline-flex items-center gap-1 text-sky-400 hover:text-sky-300 font-semibold shrink-0"
              >
                <History className="w-3.5 h-3.5" />
                History &amp; runs →
              </Link>
            )}
          </div>
          {tags && tags.length > 0 && (
            <div className="flex flex-wrap gap-1.5">
              {tags.map((t) => (
                <Link
                  key={t}
                  to={benchmarkId ? `/benchmarks/${encodeURIComponent(benchmarkId)}?tag=${encodeURIComponent(t)}` : `/explore?tag=${encodeURIComponent(t)}`}
                  title={tagDescriptions?.[t] || t}
                  className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-slate-950 border border-slate-800 text-[11px] text-slate-300 hover:text-sky-300 hover:border-sky-500/40"
                >
                  <Tag className="w-2.5 h-2.5 text-sky-400" />
                  {t}
                </Link>
              ))}
            </div>
          )}
        </div>
      )}

      <TimeBreakdown sides={sides} />

      <div className="overflow-x-auto">
        <table className="text-left">
          <thead className="text-slate-500">
            <tr>
              <th className="pr-6 py-1 font-medium">Metric (median)</th>
              {sides.map((s, i) => (
                <th key={s.label + i} className="pr-6 py-1 font-medium text-right whitespace-nowrap">
                  {s.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {grouped.map(({ group, defs }) => (
              <Fragment key={group}>
                {showAllMetrics && (
                  <tr>
                    <td colSpan={sides.length + 1} className="pt-3 pb-1 text-[10px] font-bold uppercase tracking-wider text-sky-400">
                      {group}
                    </td>
                  </tr>
                )}
                {defs.map((def) => {
                  const bVal = metricValue(base, def.key);
                  return (
                    <tr key={def.key} className="border-t border-slate-800/60">
                      <td className="pr-6 py-1.5 text-slate-400 whitespace-nowrap">{def.label}</td>
                      {sides.map((s, i) => {
                        const sum = metricSummary(s.entry, def.key);
                        const val = sum?.median ?? null;
                        const ci = i === 0 ? null : ratioCi(base, s.entry, def.key);
                        const ch = ci ? ci.ratio : i === 0 ? null : changeRatio(bVal, val);
                        const ciStr = fmtCiRange(ci);
                        const cv = sum?.cv;
                        return (
                          <td key={s.label + i} className="pr-6 py-1.5 text-right font-mono whitespace-nowrap">
                            <span className="text-slate-100">{fmtMetric(val, def.kind)}</span>
                            {cv != null && cv > 0 && (
                              <span
                                className={`ml-1 text-[10px] ${cv >= 0.1 ? 'text-amber-300' : 'text-slate-500'}`}
                                title={`Coefficient of variation: ${(cv * 100).toFixed(1)}%`}
                              >
                                ±{(cv * 100).toFixed(0)}%
                              </span>
                            )}
                            {i > 0 && ch != null && (
                              <span className={`ml-2 ${toneClass(ch, ci?.significant)}`}>{fmtChange(ch)}</span>
                            )}
                            {i > 0 && ciStr && (
                              <div className="text-[10px] text-slate-500">
                                95% CI {ciStr}
                                {ci?.significant === true && <span className="ml-1 text-sky-400">sig</span>}
                              </div>
                            )}
                            {sum?.n != null && sum.n > 1 && sum.min != null && sum.max != null && def.key === 'wall' && (
                              <div className="text-[10px] text-slate-500">
                                {fmtMetric(sum.min, def.kind)} – {fmtMetric(sum.max, def.kind)} · n={sum.n}
                              </div>
                            )}
                          </td>
                        );
                      })}
                    </tr>
                  );
                })}
              </Fragment>
            ))}
            <tr className="border-t border-slate-800/60">
              <td className="pr-6 py-1.5 text-slate-400">Result</td>
              {sides.map((s, i) => (
                <td key={s.label + i} className="pr-6 py-1.5 text-right">
                  <StatusBadge q={s.entry} />
                </td>
              ))}
            </tr>
          </tbody>
        </table>
      </div>

      {extraCount > 0 && (
        <button
          type="button"
          onClick={() => setShowAllMetrics((v) => !v)}
          className="text-sky-400 hover:text-sky-300 font-medium"
        >
          {showAllMetrics ? 'Show core metrics only' : `Show all ${presentDefs.length} metrics (+${extraCount} Iceberg / timing / engine)`}
        </button>
      )}

      {planDiffers && !planSides?.length && (
        <div className="text-amber-300">The query plan differs between these configurations.</div>
      )}

      {query && planSides && planSides.length > 0 && anyHasPlan && (
        <PlanDiff query={query} sides={planSides} planDiffers={planDiffers} />
      )}

      {errors.map((s) => (
        <div key={s.label} className="rounded-lg border border-rose-500/30 bg-rose-950/30 p-2.5">
          <div className="font-semibold text-rose-300 mb-1">{s.label} error</div>
          <pre className="whitespace-pre-wrap break-words text-rose-200/90 max-h-40 overflow-auto">{s.entry?.error}</pre>
        </div>
      ))}
      {details.map((x) => (
        <div key={x.label} className="text-slate-400">
          <span className="font-semibold text-slate-300">{x.label}:</span> {x.d}
        </div>
      ))}

      {sql && (
        <details>
          <summary className="cursor-pointer text-slate-400 hover:text-slate-200 select-none">SQL</summary>
          <div className="mt-2">
            <SqlBlock sql={sql} maxHeight="max-h-72" />
          </div>
        </details>
      )}
    </div>
  );
}
