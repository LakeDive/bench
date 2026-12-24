import { Fragment, useState } from 'react';
import { Link } from 'react-router-dom';
import { ArrowRight, History, Tag } from 'lucide-react';
import { RawQueryEntry } from '../types';
import { fmtTime } from '../utils';
import { historyHref } from '../releases';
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
import { QueryProfileLinks } from './profile/Links';
import { SqlBlock } from './SqlBlock';
import { useChartTheme } from '../ui/chartTheme';
import { Badge, MonoId, buttonClass, shortId, tableHeadClass } from '../ui/controls';

const PHASE_SEGMENTS = [
  { key: 'queued_ms', label: 'Queued' },
  { key: 'analysis_ms', label: 'Analysis' },
  { key: 'planning_ms', label: 'Planning' },
  { key: 'execution_ms', label: 'Execution' },
] as const;

function TimeBreakdown({ sides }: { sides: Array<{ label: string; entry?: RawQueryEntry }> }) {
  const chart = useChartTheme();
  const phaseColor: Record<(typeof PHASE_SEGMENTS)[number]['key'], string> = {
    queued_ms: chart.axis,
    analysis_ms: chart.series[3],
    planning_ms: chart.series[1],
    execution_ms: chart.series[0],
  };
  const phases = PHASE_SEGMENTS.map((p) => ({ ...p, color: phaseColor[p.key] }));
  const data = sides.map((s) => {
    const segs = phases.map((p) => ({ ...p, val: metricValue(s.entry, p.key) || 0 }));
    const total = segs.reduce((acc, x) => acc + x.val, 0);
    return { label: s.label, segs, total };
  });
  const maxTotal = Math.max(...data.map((d) => d.total), 0);
  if (maxTotal <= 0) return null;

  return (
    <div className="rounded-lg border border-line bg-surface-2 p-3 space-y-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h4 className="text-xs font-semibold text-fg">Engine time breakdown</h4>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-muted">
          {phases.map((p) => (
            <span key={p.key} className="inline-flex items-center gap-1.5">
              <span className="w-2 h-2 rounded-sm inline-block" style={{ backgroundColor: p.color }} aria-hidden />
              {p.label}
            </span>
          ))}
        </div>
      </div>
      <div className="space-y-1.5">
        {data.map((d, idx) => (
          <div key={d.label + idx} className="flex items-center gap-2.5">
            <span className="w-24 sm:w-36 truncate font-mono text-[11px] text-muted shrink-0" title={d.label}>
              {shortId(d.label)}
            </span>
            <div className="flex-1 min-w-0 h-3 rounded bg-raised overflow-hidden flex gap-px">
              {d.segs.map((seg) =>
                seg.val > 0 ? (
                  <div
                    key={seg.key}
                    style={{ width: `${(seg.val / maxTotal) * 100}%`, backgroundColor: seg.color }}
                    title={`${seg.label}: ${fmtTime(seg.val)} (${((seg.val / d.total) * 100).toFixed(1)}%)`}
                    className="h-full transition-[width] duration-150"
                  />
                ) : null,
              )}
            </div>
            <span className="w-16 text-right tabular-nums text-[11px] font-medium text-fg-2 shrink-0">{fmtTime(d.total)}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

function StatusBadge({ q }: { q?: RawQueryEntry }) {
  if (!q) return <span className="text-faint">not run</span>;
  const v = validationStatus(q);
  const bad = q.status !== 'ok' || v === 'mismatch';
  return (
    <span className="inline-flex flex-wrap justify-end gap-1">
      <Badge tone={q.status === 'ok' ? 'good' : 'bad'}>{q.status}</Badge>
      {v && (
        <Badge tone={v === 'match' ? 'good' : bad ? 'bad' : 'neutral'} title={validationDetail(q) || undefined}>
          {v}
        </Badge>
      )}
    </span>
  );
}

const GROUPS: MetricGroup[] = ['Core', 'Timing', 'Iceberg & Scan', 'Memory & I/O', 'Access Control'];

/** Every metric of one query for two or more configurations, the first one is the reference. */
export function QueryDetail({
  sides,
  query,
  benchmarkId,
  engine,
  about,
  tags,
  tagDescriptions,
  planSides,
}: {
  sides: Array<{ label: string; entry?: RawQueryEntry; sql?: string | null }>;
  query?: string;
  benchmarkId?: string;
  /** whose release history the link opens */
  engine?: string;
  about?: string;
  tags?: string[];
  tagDescriptions?: Record<string, string>;
  planSides?: PlanSideRef[];
}) {
  // configurations that ran the same text share a block
  const sqls = [...sides.reduce((m, s) => (s.sql ? m.set(s.sql, [...(m.get(s.sql) || []), s]) : m), new Map<string, typeof sides>())];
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
    <div className="space-y-3.5 text-xs sticky left-0 min-w-0 max-w-[calc(100vw-4rem)] xl:max-w-[74rem]">
      {(about || (tags && tags.length > 0) || (benchmarkId && query)) && (
        <div className="rounded-lg border border-line bg-surface-2 p-3 space-y-2.5">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div className="text-[13px] text-fg-2 leading-relaxed min-w-0">
              {about || <span className="text-muted">Query {query}</span>}
            </div>
            {benchmarkId && query && (
              <Link
                to={historyHref(benchmarkId, query, engine)}
                className={buttonClass('ghost', 'sm', 'text-accent-text hover:text-accent-text shrink-0 -my-1')}
              >
                <History className="w-3.5 h-3.5" aria-hidden />
                History and runs
                <ArrowRight className="w-3.5 h-3.5" aria-hidden />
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
                  className="inline-flex items-center gap-1 h-6 px-2 rounded-md bg-surface border border-line text-[11px] font-medium text-fg-2 hover:text-accent-text hover:border-accent/40 transition-colors"
                >
                  <Tag className="w-3 h-3 text-accent-text" aria-hidden />
                  {t}
                </Link>
              ))}
            </div>
          )}
        </div>
      )}

      <TimeBreakdown sides={sides} />
      {query && planSides?.some((s) => s.hasProfile) && <QueryProfileLinks query={query} sides={planSides} />}

      <div className="overflow-x-auto rounded-lg border border-line">
        <table className="w-full text-left text-xs">
          <thead className={tableHeadClass}>
            <tr>
              <th scope="col" className="px-3 h-8 font-medium text-muted text-left whitespace-nowrap">
                Metric (median)
              </th>
              {sides.map((s, i) => (
                <th key={s.label + i} scope="col" className="px-3 h-8 font-medium text-muted text-right whitespace-nowrap">
                  <MonoId value={s.label} className="text-[11px]" />
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {grouped.map(({ group, defs }) => (
              <Fragment key={group}>
                {showAllMetrics && (
                  <tr>
                    <td colSpan={sides.length + 1} className="px-3 pt-3 pb-1 text-[11px] font-semibold text-fg bg-surface-2">
                      {group}
                    </td>
                  </tr>
                )}
                {defs.map((def) => {
                  const bVal = metricValue(base, def.key);
                  return (
                    <tr key={def.key} className="border-t border-line hover:bg-raised/40 transition-colors">
                      <td className="px-3 py-1.5 text-muted whitespace-nowrap">{def.label}</td>
                      {sides.map((s, i) => {
                        const sum = metricSummary(s.entry, def.key);
                        const val = sum?.median ?? null;
                        const ci = i === 0 ? null : ratioCi(base, s.entry, def.key);
                        const ch = ci ? ci.ratio : i === 0 ? null : changeRatio(bVal, val);
                        const ciStr = fmtCiRange(ci);
                        const cv = sum?.cv;
                        return (
                          <td key={s.label + i} className="px-3 py-1.5 text-right whitespace-nowrap">
                            <span className="text-fg font-medium">{fmtMetric(val, def.kind)}</span>
                            {cv != null && cv > 0 && (
                              <span
                                className={`ml-1 text-[11px] ${cv >= 0.1 ? 'text-warn' : 'text-faint'}`}
                                title={`Coefficient of variation: ${(cv * 100).toFixed(1)}%`}
                              >
                                ±{(cv * 100).toFixed(0)}%
                              </span>
                            )}
                            {i > 0 && ch != null && (
                              <span className={`ml-2 font-semibold ${toneClass(ch, ci?.significant)}`}>{fmtChange(ch)}</span>
                            )}
                            {i > 0 && ciStr && (
                              <div className="text-[11px] text-faint">
                                95% CI {ciStr}
                                {ci?.significant === true && <span className="ml-1 text-accent-text">sig</span>}
                              </div>
                            )}
                            {sum?.n != null && sum.n > 1 && sum.min != null && sum.max != null && def.key === 'wall' && (
                              <div className="text-[11px] text-faint">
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
            <tr className="border-t border-line">
              <td className="px-3 py-2 text-muted">Result</td>
              {sides.map((s, i) => (
                <td key={s.label + i} className="px-3 py-2 text-right">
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
          className="text-xs font-medium text-accent-text hover:underline"
        >
          {showAllMetrics ? 'Show core metrics only' : `Show all ${presentDefs.length} metrics (+${extraCount} Iceberg, timing, engine)`}
        </button>
      )}

      {planDiffers && !planSides?.length && (
        <div className="text-warn font-medium">The query plan differs between these configurations.</div>
      )}

      {query && planSides && planSides.length > 0 && anyHasPlan && (
        <PlanDiff query={query} sides={planSides} planDiffers={planDiffers} />
      )}

      {errors.map((s) => (
        <div key={s.label} role="alert" className="rounded-lg border border-bad/25 bg-bad/10 p-3">
          <div className="font-semibold text-bad mb-1 min-w-0 truncate" title={s.label}>
            <MonoId value={s.label} className="text-xs" /> error
          </div>
          <pre className="whitespace-pre-wrap break-all font-mono text-[11px] text-bad max-h-40 overflow-auto">{s.entry?.error}</pre>
        </div>
      ))}
      {details.map((x) => (
        <div key={x.label} className="text-muted break-words">
          <MonoId value={x.label} className="font-medium text-fg-2" />: {x.d}
        </div>
      ))}

      {sqls.length > 0 && (
        <details>
          <summary className="cursor-pointer text-[13px] font-medium text-fg-2 hover:text-fg select-none transition-colors">SQL</summary>
          {sqls.map(([sql, ran]) => (
            <div key={sql} className="mt-2">
              {(sqls.length > 1 || ran[0].entry?.translated) && (
                <div className="mb-1 text-muted break-words">
                  <MonoId value={ran.map((s) => s.label).join(', ')} className="font-medium text-fg-2" />
                  {ran[0].entry?.translated && `: translated from the ${ran[0].entry.translated.from} SQL by ${ran[0].entry.translated.by}`}
                </div>
              )}
              <SqlBlock sql={sql} maxHeight="max-h-72" />
            </div>
          ))}
        </details>
      )}
    </div>
  );
}
