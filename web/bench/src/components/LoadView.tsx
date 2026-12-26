import { ReactNode, useMemo, useState } from 'react';
import { Bar, BarChart, CartesianGrid, LabelList, Legend, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { AlertTriangle, ArrowDown, ArrowUp, Download } from 'lucide-react';
import { ConfigDiffRow, DrillGroup, ExperienceDim, ExperienceRow, Pcts, DrillQuery, LevelQueries, LoadAnalysis, LoadEntry, LoadLevel, Latency, PhaseName, TableRead } from '../types';
import { attributeRows, betweenNote, cacheKnown, catalogCacheLabel, change, COMPARE_METRICS, datasetStateNote, DEFAULT_MAX_FAILURE_SHARE, distinctUsersRow, engineLabel, failureIncomparable, formatPartial, formatRefusals, highlights, isTrino, notComparable, pathNum, sortedByCpu, Unit } from '../loadCompare';
import { DatasetPanel } from './RunMetaPanels';
import { fmtBytes, fmtTime } from '../utils';
import { ChartTheme, useChartTheme } from '../ui/chartTheme';
import { Badge, MonoId, Select, shortId, tableHeadClass } from '../ui/controls';

/** One load test or replay, or several runs of the same workload side by side (one line / row per run and
 * configuration). Everything comes from each run's load.json (src/ldbench/report/loadreport.py `analysis`). */

export interface LoadSource {
  analysis: LoadAnalysis;
  basePath: string;
}

interface Entry extends LoadEntry {
  key: string;
  basePath: string;
  /** position among the runs, so a run keeps its color in every chart; -1 is the original window */
  color: number;
  distinct_users?: string | number | null;
}

/** A run's color: the original window is neutral (and dashed in line charts); runs never take green or red, which
 * mean better and worse on this page. */
function runColor(chart: ChartTheme, c: number): string {
  return c < 0 ? chart.muted : chart.series[c % chart.series.length];
}

/** Axis ticks without trailing zeros ("60 MB", "1.2 s"), so that they fit on one line. */
const compact = (s: string) => s.replace(/(\.\d*?)0+(?=\D|$)/, '$1').replace(/\.(?=\D|$)/, '');
/** Percent ticks with a decimal when the range is small, so that 1.5% and 2% are not both "2%". */
const pctTick = (v: number) => `${compact((v * 100).toFixed(v !== 0 && Math.abs(v) < 0.1 ? 2 : 0))}%`;
const NICE_STEPS = [1, 2, 5, 10, 15, 20, 30, 60, 120, 300, 600, 900, 1800, 3600];
/** Round ticks (0, 15, 30, ...) for a time axis of `span` seconds. */
function timeTicks(span: number): number[] {
  const step = NICE_STEPS.find((s) => span / s <= 6) ?? 7200;
  const out = [];
  for (let t = 0; t <= span + 1e-9; t += step) out.push(t);
  return out;
}

const pct = (v?: number | null) => (v === null || v === undefined ? '–' : `${(v * 100).toFixed(0)}%`);
const num = (v?: number | null, digits = 0) => (v === null || v === undefined ? '–' : v.toLocaleString(undefined, { maximumFractionDigits: digits }));
/** A percentile, with its 95% confidence interval on hover. */
const ci = (l?: Latency, p: 50 | 95 = 95): ReactNode => {
  if (!l) return '–';
  const v = fmtTime(l[`p${p}`]);
  const c = l[`p${p}_ci`];
  // the confidence interval on hover: in the cell it doubles the row and pushes the table past the page
  return c ? (
    <span className="underline decoration-dotted decoration-line underline-offset-4 cursor-help" title={`95% confidence interval: ${fmtTime(c[0])} to ${fmtTime(c[1])}`}>
      {v}
    </span>
  ) : (
    v
  );
};
const shortRun = (id: string) => id.split('-')[0].slice(4, 13);
const bps = (v?: number | null) => (v === null || v === undefined ? '–' : `${fmtBytes(v)}/s`);
const fmtUnit = (v: number | null | undefined, unit: Unit) => {
  if (v === null || v === undefined) return '–';
  if (unit === 'ms') return fmtTime(v);
  if (unit === 'bytes') return fmtBytes(v);
  if (unit === 'ratio') return pct(v);
  if (unit === 'x') return `${num(v, 2)}x`;
  return num(v, unit === 'qps' ? 2 : 0);
};
/** Two times side by side in one unit: "66 s → 75 s" rather than "1.1 min → 1.2 min", which hides the change. */
const pairUnit = (v: number | null | undefined, unit: Unit, other?: number | null) => {
  const hi = Math.max(v ?? 0, other ?? 0);
  if (unit !== 'ms' || v === null || v === undefined || hi < 60_000 || hi >= 600_000) return fmtUnit(v, unit);
  const sec = v / 1000;
  return `${sec.toFixed(sec >= 100 ? 0 : sec >= 10 ? 1 : 2)} s`;
};
/** A change written one way everywhere: times, sizes and counts as a one-decimal multiplier with its direction
 * ("↑ 13.5×", "↓ 1.5×"), rates (queries per second, hit ratios) and changes under 10% as a percent. */
const signed = (c?: number, unit?: Unit) => {
  if (c === undefined) return '';
  const r = 1 + c;
  const percent = `${c > 0 ? '+' : '−'}${Math.abs(c * 100).toFixed(Math.abs(c) < 0.1 ? 1 : 0)}%`;
  if (unit === 'qps' || unit === 'ratio' || Math.abs(c) < 0.1) return percent;
  if (r <= 0) return '↓ to 0';
  return r >= 1 ? `↑ ${r.toFixed(1)}×` : `↓ ${(1 / r).toFixed(1)}×`;
};
/** A ratio new / old in words, so that "0.50x" never has to be read as twice as fast. */
const ratioWords = (r?: number | null) =>
  r === null || r === undefined ? '–' : Math.abs(r - 1) < 0.05 ? 'about the same' : r < 1 ? `${(1 / r).toFixed(1)}× faster` : `${r.toFixed(1)}× slower`;
/** The slowest 5% of queries against their own original runs: "1.5× slower or worse", or "still 1.2× faster". */
const tailWords = (r?: number | null) =>
  r === null || r === undefined ? '–' : Math.abs(r - 1) < 0.05 ? 'about the same' : r < 1 ? `still ${(1 / r).toFixed(1)}× faster` : `${r.toFixed(1)}× slower or worse`;
const toneOf = (better?: boolean) => (better === undefined ? 'text-fg-2' : better ? 'text-good' : 'text-bad');
const when = (iso?: string | null) => (iso ? iso.replace('T', ' ').replace(/(:\d\d)(\.\d+)?(\+00:00|Z)$/, '$1 UTC').slice(0, 23) : '–');

/** Every run of the workload, oldest first: a run keeps its place, and so its color, on every page. */
const peerKeys = (peers: LoadSource[]) =>
  peers
    .flatMap((s) => s.analysis.entries.map((e) => ({ key: `${e.run_id}/${e.config_id}`, at: e.started_at || e.run_id })))
    .sort((a, b) => a.at.localeCompare(b.at) || a.key.localeCompare(b.key))
    .map((x) => x.key);

/** The attributes that differ between the runs of the workload: what names a run, on its own page as on the
 * compare page. */
const differingKeys = (runs: LoadEntry[]) => {
  const keys = [...new Set(runs.flatMap((e) => Object.keys(e.attributes || {})))];
  return keys.filter((k) => new Set(runs.map((e) => e.attributes?.[k] ?? '')).size > 1);
};

function entriesOf(sources: LoadSource[], peers: LoadSource[] = sources): Entry[] {
  const multi = sources.length > 1;
  const orig = originalOf(sources[0]?.analysis.entries[0], sources);
  const peerRuns = peers.flatMap((s) => s.analysis.entries);
  const order = peerKeys(peers);
  const workloadKeys = peerRuns.length > 1 ? differingKeys(peerRuns) : [];
  const runs = sources.flatMap((s) =>
    s.analysis.entries.map((e) => ({
      ...e,
      basePath: s.basePath,
      key: `${e.run_id}/${e.config_id}`,
      distinct_users: s.analysis.load?.distinct_users,
      // next to the original window, a lone run goes by its attributes, the name the compare page gives it too,
      // and by "replay" when it has none or they are too long for a sentence; never by its configuration id
      label: orig && !multi && s.analysis.entries.length === 1
        ? workloadKeys.some((k) => e.attributes?.[k] !== undefined)
          ? workloadKeys.filter((k) => e.attributes?.[k] !== undefined).map((k) => `${k}=${e.attributes![k]}`).join(' ')
          : Object.keys(e.attributes || {}).length && runTag(e).length <= 28 ? runTag(e) : 'replay'
        : e.label,
      color: 0,
    })),
  );
  if (multi) {
    // runs side by side are told apart by the attributes that differ (the rest is in the Runs card), and by
    // their start time when those are the same
    const own = differingKeys(runs);
    const differ = workloadKeys.length && workloadKeys.every((k) => own.includes(k)) ? workloadKeys : own;
    const tags = runs.map((e) => (differ.length ? differ.map((k) => `${k}=${e.attributes?.[k] ?? '–'}`).join(' ') : runTag(e)));
    runs.forEach((e, i) => {
      const twin = tags.some((t, j) => j !== i && t === tags[i]);
      e.label = twin ? `${tags[i]} · ${runTime(e.run_id)}${runs.some((x, j) => j !== i && x.run_id === e.run_id) ? ` ${e.config_id}` : ''}` : tags[i];
    });
  }
  const colorOf = (e: Entry, i: number) => (e.original ? -1 : order.includes(e.key) ? order.indexOf(e.key) : order.length + i);
  return (orig ? [orig, ...runs] : runs).map((e, i) => ({ ...e, color: colorOf(e, i) }));
}

/** "19:03" from a run id like 20261213T190323Z-9e3d0b. */
const runTime = (id: string) => {
  const m = /T(\d\d)(\d\d)/.exec(id);
  return m ? `${m[1]}:${m[2]}` : shortRun(id);
};

/** Replays of one window: that window as it originally ran (from the audit table), shaped as the first entry so
 * that every table, chart and comparison puts the replays next to it. */
function originalOf(first: LoadEntry | undefined, sources: LoadSource[]): Entry | null {
  if (!first || sources.some((s) => s.analysis.kind !== 'replay')) return null;
  const windows = new Set(sources.flatMap((s) => s.analysis.entries.map((e) => JSON.stringify(e.replay_window ?? null))));
  if (windows.size !== 1) return null;
  const levels = first.levels
    .filter((l) => l.summary?.original)
    .map((l) => ({ name: l.name, start: 0, end: 0, speed: 1, multiplier: 1, window_from: l.window_from, window_to: l.window_to,
                   summary: { ...l.summary!.original!, level: l.name, status: {}, qps: l.summary!.original!.qps ?? 0 },
                   experience: l.experience_original ?? null }));
  if (!levels.length) return null;
  return {
    label: 'original', run_id: first.run_id, config_id: 'original', key: 'original', basePath: '', color: -1, original: true,
    labels: [], attributes: {}, notes: 'The window as it originally ran, from the query events in the audit table: time, data and cache per query. Cluster samples exist only for the replays.',
    replay_window: first.replay_window, started_at: first.replay_window?.from || '', levels, sql_groups: [],
  };
}

/** What tells a run apart in a comparison: its key=value attributes, else its labels, else its configuration. */
function runTag(e: LoadEntry): string {
  const attrs = Object.entries(e.attributes || {}).map(([k, v]) => `${k}=${v}`);
  if (attrs.length) return attrs.join(' ');
  return e.labels?.length ? e.labels.join('+') : e.config_id;
}

function profileDiff(entries: Entry[]): ConfigDiffRow[] {
  const keys = [...new Set(entries.flatMap((e) => Object.keys(e.cluster_profile_flat || {})))].sort();
  return keys
    .map((key) => ({ key, values: Object.fromEntries(entries.map((e) => [e.label, e.cluster_profile_flat?.[key] ?? null])) }))
    .filter((row) => new Set(Object.values(row.values)).size > 1);
}

/** Which cache each catalog read through, from the cache beans found when the run started: a catalog's
 * own stats bean (io.trino.blob.cache.<kind>:name=<catalog>,type=...cachestats) names the cache it uses. */
const CACHE_KINDS: Record<string, string> = { alluxio: 'file system cache (Alluxio)', memory: 'memory blob cache' };
function catalogCaches(e: Entry): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [k, v] of Object.entries(e.cluster_profile_flat || {})) {
    if (!k.startsWith('discovered.caches_detected.') || typeof v !== 'string') continue;
    for (const m of v.matchAll(/io\.trino\.blob\.cache\.(\w+):name=([^,]+),type=\w*cachestats/g)) out[m[2]] = CACHE_KINDS[m[1]] || `${m[1]} cache`;
  }
  return out;
}

/** A legend of square swatches, right-aligned above a bar chart, as the line legends sit above theirs. */
function KeyRow({ items }: { items: Array<{ name: string; color: string }> }) {
  return (
    <div className="flex flex-wrap justify-end items-center gap-x-4 gap-y-1">
      {items.map((it) => (
        <span key={it.name} className="inline-flex items-center gap-1.5 text-[11.5px] text-fg-2">
          <span className="inline-block w-2.5 h-2.5 rounded-sm" style={{ background: it.color }} />
          {it.name}
        </span>
      ))}
    </div>
  );
}

function Card({ title, hint, children, actions }: { title: string; hint?: ReactNode; children: ReactNode; actions?: ReactNode }) {
  return (
    <section className="ld-card p-4 space-y-3 min-w-0">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-sm font-semibold text-fg">
          {title} {hint && <span className="ml-1 text-xs font-normal text-muted">{hint}</span>}
        </h2>
        {actions}
      </div>
      {children}
    </section>
  );
}

function Table({ head, rows, left = 1 }: { head: ReactNode[]; rows: ReactNode[][]; /** leading columns aligned left */ left?: number }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-[12.5px]">
        <thead className={tableHeadClass}>
          <tr>
            {head.map((h, i) => (
              <th key={i} scope="col" className={`px-2.5 h-8 font-medium text-muted whitespace-nowrap ${i >= left ? 'text-right' : ''}`}>
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {rows.map((r, i) => (
            <tr key={i} className="hover:bg-raised/40">
              {r.map((c, j) => (
                <td key={j} className={`px-2.5 py-2 align-top tabular-nums ${j >= left ? 'text-right whitespace-nowrap' : j ? 'whitespace-nowrap' : 'text-fg'}`}>
                  {c}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

type Series = { name: string; color?: number; dashed?: boolean; data: Array<{ x: number; y: number | null | undefined }> };

interface ChartSpec {
  title: string;
  series: Series[];
  xLabel?: string;
  yFormat?: (v: number) => string;
  /** axis ticks, when they need another format than the tooltip */
  tick?: (v: number) => string;
  stepped?: boolean;
  /** counts of things (queries, splits): whole-number ticks */
  integer?: boolean;
}

/** The points of each line inside the level, and the lines that have any (a run that does not report a metric
 * gets no line and no legend entry). */
function linesOf(series: Series[], span?: number): Series[] {
  return series
    .map((s) => ({ ...s, data: s.data.filter((p) => p.y !== null && p.y !== undefined && p.x >= 0 && (span === undefined || p.x <= span + 1e-9)) }))
    .filter((s) => s.data.length);
}

/** A chart with nothing to draw: no run reports it, or it stays at 0 throughout. */
function flatOf(spec: ChartSpec, span?: number): 'none' | 'zero' | 'const' | null {
  const lines = linesOf(spec.series, span);
  if (!lines.length) return 'none';
  if (lines.every((l) => l.data.every((p) => p.y === 0))) return 'zero';
  const ys = lines.flatMap((l) => l.data.map((p) => p.y)).filter((y): y is number => typeof y === 'number');
  return ys.length > 2 && ys.every((y) => Math.abs(y - ys[0]) < 1e-9) ? 'const' : null;
}

/** The one value a flat chart holds, the way its axis would print it. */
function constOf(spec: ChartSpec, span?: number): string {
  const y = linesOf(spec.series, span).flatMap((l) => l.data.map((p) => p.y)).find((v) => typeof v === 'number') as number;
  return (spec.yFormat ?? spec.tick ?? ((v: number) => compact(String(+v.toPrecision(3)))))(y);
}

/** Round axis ticks from 0: steps of 1, 2, 2.5 or 5 times a power of ten (whole numbers for counts). */
function niceTicks(max: number, integer?: boolean): number[] {
  if (!(max > 0)) return [0, 1];
  const raw = max / 4;
  const pow = 10 ** Math.floor(Math.log10(raw));
  let step = [1, 2, 2.5, 5, 10].map((m) => m * pow).find((x) => x >= raw) ?? 10 * pow;
  if (integer) step = Math.max(1, Math.ceil(step));
  const out = [];
  for (let t = 0; t < max + step - 1e-9; t += step) out.push(+t.toPrecision(12));
  return out;
}

/** A line per run over the level's seconds. Straight segments between buckets (a smoothed curve would draw values
 * that never happened), one time axis for every chart of a level (`span`), round ticks. */
function SeriesChart({ title, series, xLabel = ' s', yFormat, tick, stepped, integer, span, legend = true, limit }: ChartSpec & { span?: number; legend?: boolean; limit?: number | null }) {
  const chart = useChartTheme();
  const lines = linesOf(series, span);
  const head = <div className="text-xs font-medium text-fg-2 mb-1">{title}</div>;
  const flat = flatOf({ title, series }, span);
  if (flat) {
    return (
      <div className="min-w-0">
        {head}
        <div className="rounded-lg border border-dashed border-line px-3 py-2.5 text-xs text-muted">
          {flat === 'zero' ? `0 throughout${lines.length > 1 ? ' in every run' : ''}.` : 'Not reported for this level.'}
        </div>
      </div>
    );
  }
  // a limit gets headroom above it, so the line that runs along it stays visible under its label
  const max = Math.max(limit ? limit * 1.25 : 0, ...lines.flatMap((s) => s.data.map((p) => p.y as number)));
  const yTicks = niceTicks(max, integer);
  const ticks = span !== undefined ? timeTicks(span) : undefined;
  const fmtTick = (v: number) => (v === 0 ? '0' : compact(tick ? tick(v) : yFormat ? yFormat(v) : num(v, 2)));
  return (
    <div className="min-w-0">
      {head}
      <div className="h-[210px]">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart margin={{ top: 6, right: typeof limit === 'number' ? 52 : 12, bottom: 4, left: 0 }}>
            <CartesianGrid stroke={chart.grid} strokeDasharray="3 3" />
            <XAxis type="number" dataKey="x" tick={chart.tick} stroke={chart.axis} domain={span !== undefined ? [0, span] : [0, 'dataMax']}
              ticks={ticks} unit={xLabel} allowDuplicatedCategory={false} allowDataOverflow={span !== undefined} />
            <YAxis tick={chart.tick} stroke={chart.axis} width={76} domain={[0, yTicks[yTicks.length - 1]]} ticks={yTicks} tickFormatter={fmtTick} />
            <Tooltip contentStyle={chart.tooltip} labelStyle={chart.tooltipLabel} itemStyle={chart.tooltipItem}
              formatter={(v: number) => (yFormat ? yFormat(v) : num(v, 2))} labelFormatter={(l) => `${l}${xLabel}`} />
            {legend && lines.length > 1 && <Legend wrapperStyle={{ fontSize: 11 }} />}
            {typeof limit === 'number' && (
              <ReferenceLine y={limit} stroke={chart.muted} strokeDasharray="2 3" label={{ value: `limit ${limit}`, position: 'right', fontSize: 10, fill: chart.muted }} />
            )}
            {lines.map((s, i) => (
              <Line key={s.name} name={s.name} data={s.data} dataKey="y" stroke={runColor(chart, s.color ?? i)}
                strokeDasharray={s.dashed ? '5 4' : undefined} dot={s.data.length <= 8} strokeWidth={s.dashed ? 1.4 : 1.7}
                type={stepped ? 'stepAfter' : 'linear'} isAnimationActive={false} />
            ))}
          </LineChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}

/** Charts of one topic in a grid; the ones with nothing to draw become one line of text under it, so that a
 * page of runs without failures is not a page of empty boxes. */
/** Columns on a wide screen that leave no chart alone on its last row: 4 charts as 2x2, 7 as 4+3. */
function xlCols(n: number, cols: 2 | 3): string {
  if (cols === 2 || n <= 2 || n === 4) return '';
  if (n % 3 === 1) return 'xl:grid-cols-4';
  return 'xl:grid-cols-3';
}

/** A level's name as people say it: s1-m1 is the replay at 1x speed with one copy, u8 is 8 users. */
const levelName = (n: string) => {
  const r = /^s([\d.]+)-m(\d+)(?:-r(\d+))?$/.exec(n);
  if (r) return `${r[1]}x speed${r[2] !== '1' ? `, ${r[2]} copies` : ''}${r[3] ? `, round ${r[3]}` : ''}`;
  const u = /^(?:r(\d+)-)?u(\d+)$/.exec(n);
  return u ? `${u[2]} users${u[1] ? `, round ${u[1]}` : ''}` : n;
};
const sentence = (t: string) => t.charAt(0).toUpperCase() + t.slice(1);
const listText = (xs: string[], and = 'and') => (xs.length < 2 ? xs.join('') : `${xs.slice(0, -1).join(', ')} ${and} ${xs[xs.length - 1]}`);

function ChartGrid({ title, specs: given, span, cols = 3, quiet }: { title?: string; specs: ChartSpec[]; span?: number; cols?: 2 | 3; /** say nothing about charts without data */ quiet?: boolean }) {
  const specs = quiet ? given.filter((s) => flatOf(s, span) !== 'none') : given;
  const drawn = specs.filter((s) => !flatOf(s, span));
  const zero = specs.filter((s) => flatOf(s, span) === 'zero').map((s) => s.title.toLowerCase());
  const none = specs.filter((s) => flatOf(s, span) === 'none').map((s) => s.title.toLowerCase());
  const consts = specs.filter((s) => flatOf(s, span) === 'const').map((s) => `${s.title.toLowerCase()} stayed at ${constOf(s, span)}`);
  const chart = useChartTheme();
  if (!drawn.length && !zero.length && !none.length && !consts.length) return null;
  // the same lines in every chart of the section: one legend above them instead of one under each chart
  const union = drawn
    .flatMap((s) => linesOf(s.series, span).map((l, i) => ({ ...l, color: l.color ?? i })))
    .filter((l, i, all) => all.findIndex((x) => x.name === l.name) === i);
  // one legend style on the whole page: above the charts, even over a single chart
  const shared = union.length > 1;
  return (
    <>
      {(title || shared) && (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 pt-1">
          {title && <h3 className="text-xs font-semibold text-fg-2 mr-auto">{title}</h3>}
          {shared &&
            union.map((l, i) => (
              <span key={l.name} className="inline-flex items-center gap-1.5 text-[11.5px] text-fg-2">
                <svg width="16" height="6" aria-hidden>
                  <line x1="0" y1="3" x2="16" y2="3" stroke={runColor(chart, l.color ?? i)} strokeWidth="2" strokeDasharray={l.dashed ? '4 3' : undefined} />
                </svg>
                {l.name}
              </span>
            ))}
        </div>
      )}
      {drawn.length > 0 && (
        <div className={`grid grid-cols-1 ${drawn.length > 1 ? `md:grid-cols-2 ${xlCols(drawn.length, cols)}` : ''} gap-4`}>
          {drawn.map((s) => (
            <SeriesChart key={s.title} {...s} span={span} legend={!shared} />
          ))}
        </div>
      )}
      {(zero.length > 0 || none.length > 0 || consts.length > 0) && (
        <p className="text-xs text-muted">
          {consts.length > 0 && <>{sentence(consts.join(', '))} throughout. </>}
          {zero.length > 0 && <>{sentence(listText(zero))} stayed at 0 throughout. </>}
          {none.length > 0 && <>Not reported: {none.join(', ')}.</>}
        </p>
      )}
    </>
  );
}

/** Two series that draw the same line (replays of one window start their queries at the same times). */
function sameLines(series: Series[]): boolean {
  const ls = linesOf(series);
  if (ls.length < 2) return false;
  const key = (s: Series) => s.data.filter((p) => p.y !== 0).map((p) => `${p.x}:${(p.y as number).toFixed(3)}`).join('|');
  return ls.every((l) => key(l) === key(ls[0]));
}

export function LoadView({ sources, peers }: { sources: LoadSource[]; /** every run of the workload, for colors, names and limits */ peers?: LoadSource[] }) {
  const chart = useChartTheme();
  const entries = useMemo(() => entriesOf(sources, peers?.length ? peers : sources), [sources, peers]);
  // other runs of the workload, by the names they have on the compare page: they lend limits a run did not record
  const lenders = useMemo(() => {
    const shown = new Set(sources.flatMap((s) => s.analysis.entries.map((e) => e.run_id)));
    const rest = (peers || []).filter((s) => s.analysis.entries.some((e) => !shown.has(e.run_id)));
    return rest.length ? entriesOf(peers!, peers).filter((e) => !e.original && !shown.has(e.run_id)) : [];
  }, [sources, peers]);
  const levelNames = useMemo(() => [...new Set(entries.flatMap((e) => e.levels.map((l) => l.name)))], [entries]);
  const [levelPick, setLevel] = useState<string | null>(null);
  const level = levelPick && levelNames.includes(levelPick) ? levelPick : levelNames[0];
  const at = (e: Entry): LoadLevel | undefined => e.levels.find((l) => l.name === level);
  const groups = useMemo(
    () => [...new Set(entries.flatMap((e) => (at(e)?.resource_groups || []).map((g) => g.group)))].sort(),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [entries, level],
  );
  const [groupPick, setGroup] = useState<string | null>(null);
  const [allGroups, setAllGroups] = useState(false);
  const [moreCluster, setMoreCluster] = useState(false);
  // the group most queries ran in opens first (a parent group such as "global" counts none of its own)
  const busiest = useMemo(() => {
    const n = new Map<string, number>();
    for (const e of entries) {
      for (const g of e.levels.find((l) => l.name === level)?.resource_groups || []) n.set(g.group, (n.get(g.group) || 0) + (g.queries || 0));
    }
    return [...n.entries()].sort((a, b) => b[1] - a[1])[0]?.[0];
  }, [entries, level]);
  const group = groupPick && groups.includes(groupPick) ? groupPick : busiest && groups.includes(busiest) ? busiest : groups[0];
  const kind = sources[0]?.analysis.kind;
  const templates = Object.assign({}, ...sources.map((s) => s.analysis.sql_templates || {}));
  const diff = sources.length > 1 ? profileDiff(entries.filter((e) => !e.original)) : sources[0]?.analysis.profile_diff || [];
  const isReplay = kind === 'replay';

  if (!entries.length) return <div className="ld-card p-6 text-sm text-muted">This run has no load results.</div>;

  const runs = entries.filter((e) => !e.original);
  // other engines report less: what no run reports is left out instead of listed as missing
  const quiet = !runs.some(isTrino);
  const maxFailureShare: number | null = isReplay
    ? null
    : Math.min(
        ...sources.map((s) => (typeof s.analysis.load?.max_failure_share === 'number' ? s.analysis.load.max_failure_share : DEFAULT_MAX_FAILURE_SHARE)),
      );
  const between = entries.some((e) => at(e)?.summary?.between_ms !== undefined);
  const hasFailures = entries.some((e) => formatRefusals(at(e)?.summary) !== null);
  const levelRows = entries.map((e) => {
    const s = at(e)?.summary;
    const cl = (s?.cluster || {}) as Record<string, number>;
    const refTxt = formatRefusals(s);
    const failBad = failureIncomparable(s, maxFailureShare);
    const readPartial = formatPartial(s, 'input_bytes_total');
    const latNote = refTxt ? <span className={`block text-[11px] ${failBad ? 'text-bad font-medium' : 'text-warn'}`}>{refTxt}</span> : null;
    return [
      e.original ? <span className="font-medium">original</span> : (
        <span title={e.key}>
          {e.label}
          {s?.disturbed && <span className="text-warn" title={s.disturbed}> (disturbed)</span>}
          {!s?.disturbed && failBad && <span className="text-warn" title={failBad}> (not comparable)</span>}
          {s?.stopped_early && <span className="text-warn" title={s.stopped_early}> (stopped early)</span>}
        </span>
      ),
      num(s?.executions),
      pct(s?.success_rate),
      ...(hasFailures ? [refTxt ? <span className={failBad ? 'text-bad font-medium' : 'text-warn'}>{refTxt}</span> : '0'] : []),
      num(s?.qps, 2),
      ...(between ? [<span title={s?.between_share !== undefined ? `${pct(s.between_share)} of the time of a user` : undefined}>{fmtTime(s?.between_ms)}</span>] : []),
      <span>{ci(s?.wall_ms, 50)}{latNote}</span>,
      <span>{ci(s?.wall_ms, 95)}{latNote}</span>,
      fmtTime(s?.wall_ms?.p99),
      fmtTime(s?.queued_ms?.p95),
      cl.peak_running === null || cl.peak_running === undefined ? '–' : `${num(cl.peak_running)} / ${num(cl.peak_queued)}`,
      pct(cl.peak_cpu_load),
      pct(cl.peak_heap_frac),
      fmtTime(cl.gc_ms),
      fmtBytes(cl.spilled_bytes),
      readPartial
        ? (
          <span title={`covers ${readPartial} executions`}>
            {fmtBytes(s?.input_bytes_total)}<span className="text-[11px] text-muted"> ({readPartial})</span>
          </span>
        )
        : fmtBytes(s?.input_bytes_total),
      (() => {
        const h = s?.cache_hit_ratio ?? (typeof cl.cache_hit_ratio === 'number' ? cl.cache_hit_ratio : null);
        if (h !== null) return pct(h);
        if (e.original) return '–';
        return cacheKnown(e) ? <span className="text-muted">no cache</span> : <span className="text-muted">not reported</span>;
      })(),
    ];
  });
  const levelHead = ['run', 'queries', 'ok', ...(hasFailures ? ['refused / failed'] : []), 'QPS', ...(between ? ['between queries'] : []), 'p50', 'p95', 'p99', 'queued p95', 'peak run / queue', 'peak CPU', 'peak heap', 'GC', 'spill', 'read', 'cache hit'];
  const kept = levelHead.map((_, i) => !quiet || levelRows.some((r) => r[i] !== '–'));
  const xOf = (l: LoadLevel) => (isReplay ? l.speed ?? 1 : l.users ?? 0);
  const overview = (pick: (l: LoadLevel) => number | null | undefined) =>
    entries.map((e) => ({
      name: e.label,
      color: e.color,
      data: e.levels
        .filter((l) => !isReplay || (l.multiplier ?? 1) === 1)
        .map((l) => ({ x: xOf(l), y: pick(l) }))
        .sort((a, b) => a.x - b.x),
    }));
  type Point = Record<string, number | null | undefined>;
  const origEntry = entries.find((e) => e.original);
  // the original window on the replay's time axis: the same arrivals, each query taking its original time
  const origLine = origEntry ? (runs.map((e) => at(e)?.timeline?.original).find((o) => o?.length) as Point[] | undefined) : undefined;
  // the last bucket of the per-bucket series holds only the tail of the level: a drop to 0 there is not real
  const whole = <T,>(ps: T[], src: string) => (src === 'latency' && ps.length > 3 ? ps.slice(0, -1) : ps);
  const tl = (pick: (p: Point) => number | null | undefined, src: 'telemetry' | 'latency' = 'telemetry'): Series[] => [
    ...(src === 'latency' && origLine && origEntry
      ? [{ name: origEntry.label, color: -1, dashed: true, data: whole(origLine, src).map((p) => ({ x: p.t as number, y: pick(p) })) }]
      : []),
    ...runs.map((e) => ({
      name: e.label,
      color: e.color,
      data: whole((at(e)?.timeline?.[src] || []) as unknown as Point[], src).map((p) => ({ x: p.t as number, y: pick(p) })),
    })),
  ];
  // a run without the file system cache reports no cache numbers: it gets no line, not a line at 0
  const hasCache = (e: Entry) => (at(e)?.timeline?.telemetry || []).some((p) => typeof p.cache_hit === 'number');
  const cached = (ss: Series[]): Series[] =>
    runs.length === 1 ? (hasCache(runs[0]) ? ss : []) : ss.filter((x) => !runs.some((e) => e.label === x.name && !hasCache(e)));
  // one time axis for every chart of the level: as long as the longest run's level
  const span = Math.max(
    1,
    ...runs.map((e) => {
      const l = at(e);
      const fromTimes = l && l.end && l.start ? l.end - l.start : 0;
      const fromData = Math.max(0, ...(l?.timeline?.latency || []).map((p) => p.t + (l?.timeline?.bucket_s || 0)));
      return Math.max(fromTimes, fromData);
    }),
  );
  const gseries = (key: 'running' | 'queued') =>
    entries
      .filter((e) => at(e)?.timeline?.groups?.[group || ''])
      .map((e) => ({ name: e.label, color: e.color, data: (at(e)!.timeline!.groups[group!] || []).map((p) => ({ x: p.t, y: p[key] })) }));
  const notes = runs.some((e) => at(e)?.compare?.note);
  // by CPU time when every run reports it (the order of the file), else by wall time
  const byCpu = runs.every((e) => !e.sql_groups.length || sortedByCpu(e.sql_groups));
  const ranked = (e: Entry) => (byCpu ? e.sql_groups : [...e.sql_groups].sort((a, b) => (b.wall_ms_total ?? 0) - (a.wall_ms_total ?? 0)));
  const topGroups = [...new Set(runs.flatMap((e, i) => ranked(e).slice(0, i === 0 ? 15 : 5).map((g) => g.group)))];
  const most = byCpu ? 'CPU' : 'wall time';
  const leftOut = sources.flatMap((s) => s.analysis.load?.left_out || []).filter((x, i, xs) => xs.findIndex((y) => y.query === x.query && y.configuration === x.configuration) === i);
  const dsNote = !isReplay
    ? datasetStateNote(
        sources.map((s) => ({
          label: s.analysis.entries[0]?.label || s.analysis.runs[0] || 'run',
          datasets: s.analysis.datasets,
          dataset: s.analysis.dataset,
          benchmark: s.analysis.benchmark,
        })),
      ) || sources[0]?.analysis.dataset_diff || null
    : null;

  return (
    <div className="space-y-5">
      {new Set(sources.map((x) => x.analysis.workload_id)).size > 1 && (
        <div className="ld-card p-3 text-xs text-warn">
          These runs did different work (another window, filters or levels): levels with the same name are compared, but the
          queries behind them differ.
        </div>
      )}
      {dsNote && (
        <div className="ld-card p-3 text-xs text-warn flex items-start gap-2">
          <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" aria-hidden />
          <span>{dsNote}</span>
        </div>
      )}
      {level && <VerdictCard entries={entries} level={level} diff={diff} lenders={lenders} maxFailureShare={maxFailureShare} />}

      <RunsCard entries={entries} isReplay={isReplay} workloadKeys={peers && peers.length > 1 ? differingKeys(peers.flatMap((x) => x.analysis.entries)) : []} />

      {isReplay && runs.some((e) => at(e)?.compare) && (
        <Card title="Query by query against the original" hint="each replayed query next to its own execution in the audit table">
          {(() => {
            const cmp = runs.filter((e) => at(e)?.compare);
            // counters that stayed 0 for every run fold into one line under the table
            const COUNTS: Array<[string, 'slower_2x' | 'newly_failed' | 'still_failing' | 'rows_differ' | 'resource_group_differs']> = [
              ['queries 2× slower or more', 'slower_2x'],
              ['failed, but not originally', 'newly_failed'],
              ['failed both times', 'still_failing'],
              ['returned different rows', 'rows_differ'],
              ['ran in another group', 'resource_group_differs'],
            ];
            // what no query did, as one sentence: "No query failed, returned different rows or ran in another group."
            const NONE: Record<string, string> = { newly_failed: 'failed', still_failing: 'failed originally', rows_differ: 'returned different rows', resource_group_differs: 'ran in another group', slower_2x: 'got 2× slower' };
            const live = COUNTS.filter(([, k]) => cmp.some((e) => at(e)?.compare?.[k]));
            const zeroKeys = COUNTS.filter((c) => !live.includes(c)).map(([, k]) => k as string);
            const zero = zeroKeys.includes('newly_failed') && zeroKeys.includes('still_failing')
              ? ['failed, then or now', ...zeroKeys.filter((k) => !k.endsWith('failed') && k !== 'still_failing').map((k) => NONE[k])]
              : zeroKeys.map((k) => NONE[k]);
            return (
              <>
                <Table
                  head={['run', 'queries matched', 'the median query', 'the 95th percentile query', ...live.map(([l]) => l), ...(notes ? ['note'] : [])]}
                  rows={cmp.map((e) => {
                    const c = at(e)?.compare;
                    return [
                      shortLabel(e, entries),
                      num(c?.matched),
                      <span className={ratioTone(c?.wall_ratio?.p50)}>{ratioWords(c?.wall_ratio?.p50)}</span>,
                      <span className={ratioTone(c?.wall_ratio?.p95)}>{tailWords(c?.wall_ratio?.p95)}</span>,
                      ...live.map(([, k]) => (c?.[k] && c?.matched ? `${num(c[k])} of ${num(c.matched)} (${pct(Number(c[k]) / Number(c.matched))})` : num(c?.[k]))),
                      ...(notes ? [<span className="text-warn">{c?.note || ''}</span>] : []),
                    ];
                  })}
                />
                <p className="text-xs text-muted">
                  Each query against its own original run, while the verdict above compares the p95 of all queries: a run can be
                  faster there and still slow down some of the queries.{' '}
                  {zero.length > 0 && <>No query {listText(zero, 'or')}{cmp.length > 1 ? ' in any run' : ''}.</>}
                </p>
              </>
            );
          })()}
          {runs[0]?.skipped && Object.keys(runs[0].skipped).length > 0 && (
            <p className="text-xs text-muted">
              Not replayed:{' '}
              {Object.entries(runs[0].skipped)
                .map(([k, v]) => `${k} ${v}`)
                .join(', ')}
            </p>
          )}
        </Card>
      )}

      {level && entries.some((e) => at(e)?.experience) && <ExperienceCard entries={entries} level={level} span={span} isReplay={isReplay} maxFailureShare={maxFailureShare} />}

      {level && entries.some((e) => at(e)?.summary?.phases) && <PhasesCard entries={entries} level={level} />}

      {levelNames.length > 1 && (
        <Card title={isReplay ? 'Speed levels' : 'User levels'} hint={isReplay ? 'multiplier 1x, by speed' : 'where throughput stops growing and latency grows'}>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <SeriesChart title="Queries per second" xLabel={isReplay ? 'x' : ' users'} series={overview((l) => l.summary?.qps)} />
            <SeriesChart title="p95 wall time" xLabel={isReplay ? 'x' : ' users'} yFormat={(v) => fmtTime(v)} series={overview((l) => l.summary?.wall_ms?.p95)} />
          </div>
          {runs.flatMap((e) =>
            e.levels
              .filter((l) => l.summary?.stopped_early || failureIncomparable(l.summary, maxFailureShare))
              .map((l) => (
                <p key={`${e.key}-${l.name}`} className="text-xs text-warn">
                  <span className="font-medium">{e.label}</span> ({levelName(l.name)}):{' '}
                  {l.summary?.stopped_early
                    ? `${l.summary.stopped_early}${l.summary.skipped_users?.length ? `; skipped higher user levels: ${l.summary.skipped_users.join(', ')}` : ''}.`
                    : `not comparable: ${failureIncomparable(l.summary, maxFailureShare)}.`}
                </p>
              )),
          )}
        </Card>
      )}

      <Card
        title={isReplay ? 'Over time' : 'Level'}
        hint={[
          isReplay && level ? levelText(entries.map(at).find(Boolean)) : '',
          entries.length > 1 ? 'one row per run and configuration' : '',
          !quiet && 'CPU and heap peaks are of the busiest node',
        ].filter(Boolean).join(' · ') || undefined}
        actions={
          <Select aria-label="Level" value={level} onChange={(e) => setLevel(e.target.value)}>
            {levelNames.map((n) => (
              <option key={n} value={n}>
                {levelName(n)}
              </option>
            ))}
          </Select>
        }
      >
        <Table
          head={levelHead.filter((_, i) => kept[i])}
          rows={levelRows.map((r) => r.filter((_, i) => kept[i]))}
        />
        <p className="text-xs text-muted pt-1">
          Seconds from the start{runs.length > 1 ? ', one line per run' : ''}.
          {origLine ? ' The dashed line is the original window: the same arrivals, each query taking the time it took originally.' : ''}
        </p>
        <ChartGrid
          title="Throughput and latency"
          quiet={quiet}
          span={span}
          specs={[
            { title: 'Queries finished per second', series: tl((p) => p.qps, 'latency') },
            ...(runs.length === 1 && !origLine
              ? [{
                  title: 'Queries started and finished per second',
                  series: [
                    { name: 'started', color: -1, dashed: true, data: whole(at(runs[0])?.timeline?.latency || [], 'latency').map((p) => ({ x: p.t, y: p.started_qps })) },
                    { name: 'finished', color: runs[0].color, data: whole(at(runs[0])?.timeline?.latency || [], 'latency').map((p) => ({ x: p.t, y: p.qps })) },
                  ],
                }]
              : sameLines(tl((p) => p.started_qps, 'latency'))
                ? []
                : [{ title: 'Queries started per second', series: tl((p) => p.started_qps, 'latency') }]),
            { title: 'p95 wall time', yFormat: (v: number) => fmtTime(v), series: tl((p) => p.p95, 'latency') },
            { title: 'p95 time in queue', yFormat: (v: number) => fmtTime(v), series: tl((p) => p.queued_p95, 'latency') },
            { title: 'CPU cores used by the queries', yFormat: (v: number) => num(v, 1), series: tl((p) => p.cpu_cores, 'latency') },
            { title: 'Failed queries', integer: true, series: tl((p) => p.failed, 'latency') },
          ]}
        />
        <ChartGrid
          title="Cluster"
          quiet={quiet}
          span={span}
          specs={[
            { title: 'Running queries', integer: true, series: tl((p) => p.running) },
            { title: 'Queued queries', integer: true, series: tl((p) => p.queued) },
            { title: 'CPU load (mean of nodes)', yFormat: (v: number) => pct(v), tick: pctTick, series: tl((p) => p.cpu) },
            { title: 'Heap used (max node)', yFormat: (v: number) => pct(v), tick: pctTick, series: tl((p) => p.heap) },
            ...(moreCluster
              ? [
                  { title: 'Memory pool used', yFormat: (v: number) => pct(v), tick: pctTick, series: tl((p) => p.pool) },
                  { title: 'Query memory', yFormat: (v: number) => fmtBytes(v), series: tl((p) => p.memory) },
                  { title: 'Running splits', integer: true, series: tl((p) => p.splits) },
                  { title: 'Blocked queries', integer: true, series: tl((p) => p.blocked) },
                ]
              : []),
          ]}
        />
        {!quiet && (
          <button className="text-xs text-accent-text hover:underline" onClick={() => setMoreCluster(!moreCluster)}>
            {moreCluster ? 'Fewer cluster metrics' : 'More cluster metrics: memory pool, query memory, splits, blocked queries'}
          </button>
        )}
        <ChartGrid
          title="Data and cache"
          quiet={quiet}
          span={span}
          specs={[
            { title: 'Data read by the queries', yFormat: (v: number) => bps(v), series: tl((p) => p.input_bps, 'latency') },
            { title: 'File system cache hit ratio (cluster)', yFormat: (v: number) => pct(v), tick: pctTick, series: cached(tl((p) => p.cache_hit)) },
            runs.length === 1
              ? {
                  title: 'Read from cache and from storage (cluster)',
                  yFormat: (v: number) => bps(v),
                  series: cached([
                    { name: 'cache', color: runs[0].color, data: (at(runs[0])?.timeline?.telemetry || []).map((p) => ({ x: p.t, y: p.cache_read_bps })) },
                    { name: 'storage', color: -1, dashed: true, data: (at(runs[0])?.timeline?.telemetry || []).map((p) => ({ x: p.t, y: p.external_read_bps })) },
                  ]),
                }
              : { title: 'Read from storage with the cache on (cluster)', yFormat: (v: number) => bps(v), series: cached(tl((p) => p.external_read_bps)) },
          ]}
        />
        {!quiet && (
          <p className="text-xs text-muted">
            The cluster reports cache numbers only with the file system cache on, and only on Trino versions that expose its metrics.
          </p>
        )}
      </Card>

      {entries.length > 1 && level && <ChangesCard entries={entries} level={level} maxFailureShare={maxFailureShare} />}


      {level && entries.some((e) => at(e)?.summary?.tables?.length) && <TablesCard entries={entries} level={level} />}

      {groups.length > 0 && (
        <Card
          title="Resource groups"
          hint="running and queued from cluster samples; queries from the query events"
          actions={
            <Select aria-label="Resource group" value={group} onChange={(e) => setGroup(e.target.value)}>
              {groups.map((g) => (
                <option key={g} value={g}>
                  {g}
                </option>
              ))}
            </Select>
          }
        >
          {(() => {
            const multi = runs.length > 1;
            const anyRejected = runs.some((e) => (at(e)?.resource_groups || []).some((g) => g.rejected));
            const every = [...new Set(runs.flatMap((e) => (at(e)?.resource_groups || []).map((g) => g.group)))];
            // parent groups that ran no query themselves add rows of zeros: they wait behind a toggle
            const busy = every.filter((n) => runs.some((e) => (at(e)?.resource_groups || []).some((g) => g.group === n && (g.queries || 0) > 0)));
            const names = allGroups || !busy.length ? every : busy;
            const hidden = every.filter((n) => !names.includes(n));
            const rows = names.flatMap((n) => runs.flatMap((e) => (at(e)?.resource_groups || []).filter((g) => g.group === n).map((g) => ({ e, g }))));
            // a group's limits as a run recorded them, else as another run of the workload did (named then)
            const limOf = (name: string): { lim?: Record<string, string | number>; from?: Entry } => {
              const own = rows.find(({ g }) => g.group === name && limitsText(g.limits) !== '–');
              if (own) return { lim: own.g.limits };
              const lent = lenders.find((x) => limitsText(x.levels.find((l) => l.name === level)?.resource_groups?.find((g) => g.group === name)?.limits) !== '–');
              return lent ? { lim: lent.levels.find((l) => l.name === level)!.resource_groups!.find((g) => g.group === name)!.limits, from: lent } : {};
            };
            const anyLimits = names.some((n) => limOf(n).lim);
            // the share of samples at the group's concurrency limit; a run that did not record the limit is measured
            // against the one another run recorded
            const atLimit = (e: Entry, g: NonNullable<ReturnType<typeof at>>['resource_groups'] extends (infer R)[] | undefined ? R : never) => {
              if (typeof g.time_at_limit === 'number') return pct(g.time_at_limit);
              const { lim, from } = limOf(g.group);
              const hard = Number(lim?.hardConcurrencyLimit);
              const pts = at(e)?.timeline?.groups?.[g.group] || [];
              if (!hard || !pts.length) return '–';
              const share = pts.filter((p) => (p.running ?? 0) >= hard).length / pts.length;
              const who = from ? from.label : shortLabel(rows.find(({ g: o }) => o.group === g.group && limitsText(o.limits) !== '–')!.e, entries);
              return <span title={`against the limit of ${hard} that ${who} recorded`}>{pct(share)}</span>;
            };
            const anyAtLimit = rows.some(({ g }) => typeof g.time_at_limit === 'number') || (anyLimits && rows.some(({ e, g }) => at(e)?.timeline?.groups?.[g.group]?.length));
            const first = (i: number) => i === 0 || rows[i - 1].g.group !== rows[i].g.group;
            return (
              <>
                <Table
                  left={multi ? 2 : 1}
                  head={['group', ...(multi ? ['run'] : []), ...(anyLimits ? ['limits'] : []), 'peak running', ...(anyAtLimit ? ['at limit'] : []), 'peak queued', 'with a queue', 'queries', ...(anyRejected ? ['rejected'] : []), 'queued p50 / p95', 'wall p95', 'CPU']}
                  rows={rows.map(({ e, g }, i) => [
                    !first(i) ? '' : (
                      <button className={`font-mono text-left hover:underline ${g.group === group ? 'text-fg font-semibold underline decoration-line underline-offset-4' : 'text-fg-2'}`} onClick={() => setGroup(g.group)}>{g.group}</button>
                    ),
                    ...(multi ? [<span className="inline-flex items-center gap-1.5 whitespace-nowrap"><span className="inline-block w-2 h-2 rounded-full" style={{ background: runColor(chart, e.color) }} />{shortLabel(e, entries)}</span>] : []),
                    ...(anyLimits
                      ? [first(i) ? (() => {
                          const { lim, from } = limOf(g.group);
                          return lim ? (
                            <span className="block whitespace-normal max-w-[190px] ml-auto text-fg-2 leading-snug">
                              {limitsText(lim).split(', ').map((part, j, all) => (
                                <span key={j} className="whitespace-nowrap">{part}{j < all.length - 1 ? ', ' : ''}</span>
                              ))}
                              {from && <span className="block text-[11px] text-muted">as {from.label} recorded them</span>}
                            </span>
                          ) : <span className="text-faint">not recorded</span>;
                        })() : '']
                      : []),
                    num(g.peak_running),
                    ...(anyAtLimit ? [atLimit(e, g)] : []),
                    num(g.peak_queued),
                    pct(g.time_with_queue),
                    `${num(g.queries)}${g.from_other_group ? ` (${g.from_other_group} moved)` : ''}`,
                    ...(anyRejected ? [num(g.rejected ?? 0)] : []),
                    `${fmtTime(g.queued_ms?.p50)} / ${fmtTime(g.queued_ms?.p95)}`,
                    fmtTime(g.wall_ms?.p95),
                    (() => {
                      const pt = formatPartial(g, 'cpu_ms');
                      return <span title={pt ? `covers ${pt} executions` : undefined}>{fmtTime(g.cpu_ms)}{pt && <span className="text-[11px] text-muted"> ({pt})</span>}</span>;
                    })(),
                  ])}
                />
                <p className="text-xs text-muted">
                  {!anyLimits && 'The cluster did not report limits for these groups. '}
                  {hidden.length > 0 && <>Hidden: {hidden.join(', ')}, which ran no query of their own. </>}
                  {busy.length > 0 && busy.length < every.length && (
                    <button className="text-accent-text hover:underline" onClick={() => setAllGroups(!allGroups)}>
                      {allGroups ? 'Only the groups that ran queries' : 'Show every group'}
                    </button>
                  )}
                </p>
              </>
            );
          })()}
          {group && (
            <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
              <SeriesChart span={span} title={`Running in ${group}`} stepped series={gseries('running')} legend={false}
                limit={[...runs, ...lenders].map((e) => (at(e)?.resource_groups || []).find((g) => g.group === group)?.limits?.hardConcurrencyLimit).find((v) => v !== undefined && v !== null && v !== '') as number | undefined} />
              <SeriesChart span={span} title={`Queued in ${group}`} stepped series={gseries('queued')} legend={false} />
              <SeriesChart
                span={span}
                title={`p95 time in queue in ${group} (by start time)`}
                legend={false}
                yFormat={(v) => fmtTime(v)}
                series={runs
                  .filter((e) => at(e)?.timeline?.group_waits?.[group])
                  .map((e) => ({ name: e.label, color: e.color, data: (at(e)!.timeline!.group_waits![group] || []).map((p) => ({ x: p.t, y: p.queued_p95 })) }))}
              />
            </div>
          )}
        </Card>
      )}

      {level && runs.some((e) => at(e)?.queries) && <DrillDown entries={runs} level={level} />}

      {topGroups.length > 0 && (
        <Card title={`${isReplay ? 'SQL groups' : 'Queries'} with the most ${most}`} hint={isReplay ? 'statements that differ only in literals are one group' : undefined}>
          <Table
            head={[isReplay ? 'group' : 'query', ...runs.map((e) => (runs.length > 1 ? shortLabel(e, entries) : `${most}, p95 wall`)), ...(isReplay ? ['template'] : [])]}
            rows={topGroups.map((gid) => [
              <code className="font-mono">{gid}</code>,
              ...runs.map((e) => {
                const g = e.sql_groups.find((x) => x.group === gid);
                if (!g) return '–';
                const orig = g.orig_cpu_share !== undefined ? ` (originally ${pct(g.orig_cpu_share)})` : '';
                const cpuPt = formatPartial(g, 'cpu_ms');
                const rej = g.rejected || 0;
                const otherErr = Math.max(0, (g.errors || 0) - rej);
                const errParts: string[] = [];
                if (rej) errParts.push(`${rej} refused (${pct(rej / g.count)})`);
                if (otherErr) errParts.push(`${otherErr} failed (${pct(otherErr / g.count)})`);
                return (
                  <span className="inline-flex flex-col items-end leading-tight">
                    <span>
                      {byCpu && g.cpu_ms !== undefined ? `CPU ${fmtTime(g.cpu_ms)}${cpuPt ? ` (${cpuPt})` : ''}` : `wall ${fmtTime(g.wall_ms_total)}`} <span className="text-fg-2">· p95 {fmtTime(g.wall_ms_p95)}</span>
                    </span>
                    <span className="text-[11px] text-muted">
                      {num(g.count)} queries{byCpu && g.cpu_share !== undefined && ` · ${pct(g.cpu_share)} of CPU`}{orig}
                      {errParts.length > 0 && <span className="text-bad"> · {errParts.join(', ')}</span>}
                    </span>
                  </span>
                );
              }),
              ...(isReplay ? [<code className="font-mono text-[11px] text-fg-2 whitespace-normal block max-w-[520px] text-left">{(templates[gid] || '').slice(0, 300)}</code>] : []),
            ])}
          />
        </Card>
      )}

      {leftOut.length > 0 && (
        <Card title="Left out" hint="queries that a configuration cannot run">
          <Table left={3} head={['query', 'configuration', 'reason']} rows={leftOut.map((x) => [<code className="font-mono">{x.query}</code>, x.configuration, <span className="whitespace-normal">{x.reason}</span>])} />
        </Card>
      )}

      {diff.length > 0 && <div id="profile-diff" className="scroll-mt-20"><ProfileDiffCard diff={diff} runs={runs} /></div>}

      <Card title={quiet ? 'Engine and notes' : 'Cluster and notes'}>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
          {runs.map((e) => {
            const prov = (e.cluster_profile?.provided || {}) as Record<string, unknown>;
            const disc = (e.cluster_profile?.discovered || {}) as Record<string, unknown>;
            const rg = prov.resource_groups as { text?: string } | undefined;
            return (
              <div key={e.key} className="rounded-lg border border-line p-3 space-y-1.5 text-xs min-w-0">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="font-medium text-fg">{e.label}</span>
                  {e.version && <Badge>{engineLabel(e.engine)} {e.version}</Badge>}
                  {e.client === 'in-process' && <Badge title="without a network in between">on the harness's machine</Badge>}
                  {e.client === 'network' && <Badge title="the times include sending the rows over the network">on its own server</Badge>}
                  {(e.labels || []).map((l) => (
                    <Badge key={l} tone="accent">
                      {l}
                    </Badge>
                  ))}
                </div>
                {e.notes && <p className="text-fg-2 whitespace-pre-wrap">{e.notes}</p>}
                <p className="text-muted">
                  {String(disc.environment || '')} {disc.workers !== undefined ? `· ${disc.workers} worker${Number(disc.workers) === 1 ? '' : 's'}` : ''}
                  {prov.caching ? ` · caching: ${String(prov.caching)}` : ''}
                </p>
                {rg?.text && (
                  <details>
                    <summary className="cursor-pointer text-accent-text">Resource group configuration</summary>
                    <pre className="mt-1 p-2 rounded bg-surface-2 overflow-x-auto max-h-64">{rg.text}</pre>
                  </details>
                )}
                <div className="flex flex-wrap gap-2 pt-1">
                  {['load.json', 'events.csv', 'telemetry.csv', 'resource_groups.csv', 'sql_groups.csv', 'tables.csv', 'result.json'].map((f) => (
                    <a key={f} href={`${e.basePath}/${f}`} className="inline-flex items-center gap-1 text-accent-text hover:underline" download>
                      <Download className="w-3 h-3" /> {f}
                    </a>
                  ))}
                </div>
                <div className="text-faint font-mono">{shortId(e.run_id, 20)}</div>
              </div>
            );
          })}
        </div>
      </Card>
      {!isReplay && (
        sources.length > 1 && dsNote ? (
          <div className="space-y-3">
            {sources.map((s, idx) => (
              <DatasetPanel
                key={s.analysis.runs[0] || idx}
                title={`Datasets and Iceberg layout — ${s.analysis.entries[0]?.label || s.analysis.runs[0] || `run ${idx + 1}`}`}
                result={{ datasets: s.analysis.datasets, dataset: s.analysis.dataset, benchmark: s.analysis.benchmark }}
                showWhenEmpty
              />
            ))}
          </div>
        ) : (
          <DatasetPanel
            result={{ datasets: sources[0].analysis.datasets, dataset: sources[0].analysis.dataset, benchmark: sources[0].analysis.benchmark }}
            showWhenEmpty
          />
        )
      )}
    </div>
  );
}

/** A setting's value as people read it: Java's "no limit" (Long.MAX_VALUE) as unlimited. */
function settingText(v: unknown): string {
  if (v === null || v === undefined) return '–';
  const t = String(v);
  return t === '9223372036854775807' || t === '2147483647' ? 'unlimited' : t;
}

/** Settings whose values differ between the runs. Fields that only some runs recorded (the cluster was not asked
 * the same questions) are counted apart, so they do not read as differences. */
/** A setting that holds a list (cache MBeans, plugins): its items, else null. */
function listOf(v: unknown): string[] | null {
  if (Array.isArray(v)) return v.map(String);
  const t = typeof v === 'string' ? v : '';
  const parts = t.split(', ');
  return parts.length > 1 && (t.length > 100 || parts.every((x) => /[:=]/.test(x))) ? parts : null;
}

/** A list setting told apart by what only this run has, with the items every run has counted. */
function ListDiff({ items, others }: { items: string[]; others: string[][] }) {
  const common = items.filter((x) => others.every((o) => o.includes(x)));
  const own = items.filter((x) => !common.includes(x));
  return (
    <span className="inline-flex flex-col items-end gap-0.5 leading-tight" title={items.join('\n')}>
      {own.length ? (
        own.slice(0, 3).map((x) => (
          <code key={x} className="font-mono text-[11px] text-fg break-all">
            + {x}
          </code>
        ))
      ) : (
        <span className="text-fg-2">nothing the others lack</span>
      )}
      <span className="text-[11px] text-muted">
        {own.length > 3 ? `and ${own.length - 3} more of its own · ` : ''}
        {common.length} shared with every run
      </span>
    </span>
  );
}

function ProfileDiffCard({ diff, runs }: { diff: ConfigDiffRow[]; runs: Entry[] }) {
  const [all, setAll] = useState(false);
  const real = diff.filter((d) => runs.every((e) => d.values[e.label] !== null && d.values[e.label] !== undefined));
  const partial = diff.filter((d) => !real.includes(d));
  const missing = runs
    .map((e) => ({ e, n: partial.filter((d) => d.values[e.label] === null || d.values[e.label] === undefined).length }))
    .filter((x) => x.n);
  const shown = all ? [...real, ...partial] : real.slice(0, 12);
  return (
    <Card
      title="Cluster profile and settings that differ"
      hint="discovered from the cluster or provided with the run"
      actions={
        real.length > 12 || partial.length ? (
          <button className="text-xs text-accent-text hover:underline" onClick={() => setAll(!all)}>
            {all ? 'Only the differences' : `All ${diff.length} fields`}
          </button>
        ) : undefined
      }
    >
      {shown.length > 0 ? (
        <Table
          head={['field', ...runs.map((e) => shortLabel(e, runs))]}
          rows={shown.map((d) => [
            <code className="font-mono text-[11px] break-all">{d.key.replace(/^discovered\./, '')}</code>,
            ...runs.map((e) => {
              const lists = runs.map((r) => listOf(d.values[r.label]));
              const mine = listOf(d.values[e.label]);
              const one = (v: unknown) => listOf(v) ?? (typeof v === 'string' && /[:=]/.test(v) ? [v] : null);
              if (lists.some(Boolean)) {
                const all = runs.map((r) => one(d.values[r.label]));
                const me = one(d.values[e.label]);
                if (me && all.every(Boolean)) return <ListDiff items={me} others={all.filter((l, i) => runs[i] !== e) as string[][]} />;
              }
              if (mine && lists.filter(Boolean).length > 1) return <ListDiff items={mine} others={lists.filter((l, i) => l && runs[i] !== e) as string[][]} />;
              return (
              <span className="block whitespace-normal break-all max-w-[360px] ml-auto" title={String(d.values[e.label] ?? '')}>
                {settingText(d.values[e.label]).slice(0, 160)}
              </span>
              );
            }),
          ])}
        />
      ) : (
        <p className="text-xs text-muted">No setting that every run recorded differs.</p>
      )}
      {!all && missing.length > 0 && (
        <p className="text-xs text-muted">
          {missing.map(({ e, n }) => `${n} field${n === 1 ? '' : 's'} not recorded for ${shortLabel(e, runs)}`).join('; ')} (resource groups and caches are read
          from the cluster when it allows it).
        </p>
      )}
    </Card>
  );
}

/** A metric of a level against the same level of another run: values only when they cannot be compared. */
function against(base: LoadLevel | undefined, other: LoadLevel | undefined, path: string, better: 'higher' | 'lower' | null, maxFailureShare: number | null = DEFAULT_MAX_FAILURE_SHARE) {
  const [b, o] = [pathNum(base, path), pathNum(other, path)];
  return notComparable(base, other, maxFailureShare) ? { baseline: b, value: o } : change(b, o, better);
}

/** The verdict first, the way a benchmark run opens: for several runs (the original window first for replays)
 * how much faster or slower the p95 wall time got and what else moved; for one run, its key numbers. */
const KPIS: Array<[string, string, Unit, 'higher' | 'lower' | null]> = [
  ['queries per second', 'summary.qps', 'qps', 'higher'],
  ['wall p50', 'summary.wall_ms.p50', 'ms', 'lower'],
  ['wall p95', 'summary.wall_ms.p95', 'ms', 'lower'],
  ['queued p95', 'summary.queued_ms.p95', 'ms', 'lower'],
  ['data read', 'summary.input_bytes_total', 'bytes', null],
  ['read time, all scans', 'summary.read_ms_total', 'ms', 'lower'],
  ['cache hit', 'summary.cache_hit_ratio', 'ratio', 'higher'],
  ['succeeded', 'summary.success_rate', 'ratio', 'higher'],
];

/** A verdict's headline number: how many times faster or slower, the way the sentence next to it says it. */
function Times({ ratio, small }: { ratio: number | null; small?: boolean }) {
  const size = small ? 'text-base sm:w-28' : 'text-2xl sm:w-28';
  if (ratio === null) return <span className={`${size} font-semibold text-faint shrink-0`}>–</span>;
  const same = Math.abs(ratio - 1) < 0.05;
  const n = ratio < 1 ? 1 / ratio : ratio;
  const tone = same ? 'text-fg-2' : ratio < 1 ? 'text-good' : 'text-bad';
  const Icon = ratio < 1 ? ArrowDown : ArrowUp;
  return (
    <span className={`inline-flex items-center gap-1 ${size} font-semibold tabular-nums whitespace-nowrap shrink-0 ${tone}`}>
      {!same && <Icon className={small ? 'w-4 h-4' : 'w-5 h-5'} aria-hidden />}
      {same ? '≈1×' : `${n.toFixed(1)}×`}
    </span>
  );
}

/** Why the runs differ, in plain sentences built from the level's own numbers: how much of the time was spent in
 * the queue, which groups held the queue, how the read time compares with the fastest run, whether the cache was
 * warm from the start, and which settings differ besides the attributes. Falls back to the level's own verdict. */
type Cause = { run?: Entry; text: string; warn: boolean; caveat?: boolean };
function causes(entries: Entry[], others: Entry[], level: string, diff: ConfigDiffRow[], lenders: Entry[] = []): Cause[] {
  const at = (e: Entry) => e.levels.find((l) => l.name === level);
  const num = (e: Entry, path: string) => pathNum(at(e), path);
  const many = others.length > 1;
  const out: Cause[] = [];
  const best = (path: string) => [...others].filter((o) => num(o, path)).sort((x, y) => num(x, path)! - num(y, path)!)[0];
  for (const o of others) {
    const add = (text: string, warn = true) => out.push({ run: many ? o : undefined, text, warn });
    // what this run is measured against: the best other run, or the original window on a run's own page
    const refOf = (path: string) => (many ? best(path) : entries[0]?.original ? entries[0] : undefined);
    const against = (x: Entry) => (x.original ? 'originally' : `in ${shortLabel(x, entries)}`);
    const chain: string[] = [];
    const r = num(o, 'summary.read_ms_total'), fr = refOf('summary.read_ms_total');
    const rr = fr && fr !== o ? num(fr, 'summary.read_ms_total') : null;
    if (r && rr && r / rr >= 1.5)
      chain.push(`reading data took ${(r / rr).toFixed(1)}× as long as ${against(fr!)} (${pairUnit(rr, 'ms', r)} → ${pairUnit(r, 'ms', rr)})`);
    const ex = num(o, 'summary.phases.execution.p95'), fx = refOf('summary.phases.execution.p95');
    const xr = fx && fx !== o ? num(fx, 'summary.phases.execution.p95') : null;
    if (ex && xr && ex / xr >= 1.2)
      chain.push(`${chain.length ? 'so ' : ''}each query held its slot ${(ex / xr).toFixed(1)}× as long (execution p95 ${fmtTime(xr)} → ${fmtTime(ex)})`);
    if (chain.length) add(sentence(chain.join(', ')) + '.');
    const q = num(o, 'summary.queued_ms.p95'), w = num(o, 'summary.wall_ms.p95');
    if (q && w && q / w >= 0.25) {
      const groups = (at(o)?.resource_groups || []).filter((g) => (g.queries || 0) > 0 && (g.time_with_queue || 0) >= 0.5);
      const peakQ = Math.max(0, ...((at(o)?.timeline?.telemetry || []) as { queued?: number | null }[]).map((p) => p.queued ?? 0));
      const wait = `queries waited p95 ${fmtTime(q)} of their p95 ${fmtTime(w)}`;
      let line = '';
      if (groups.length) {
        // the limit as the run itself recorded it, else as another run of the same cluster did
        const limitOf = (name: string) => {
          for (const x of [o, ...entries.filter((y) => y !== o), ...lenders]) {
            const v = (at(x)?.resource_groups || []).find((g) => g.group === name)?.limits?.hardConcurrencyLimit;
            if (v !== undefined) return { v: Number(v), from: x };
          }
          return null;
        };
        const caps = groups.map((g) => `${g.group.replace(/^global\./, '')} ${g.peak_running}`).join(', ');
        const lims = groups.map((g) => limitOf(g.group));
        const atLimit = lims.every((l, i) => l && l.v === groups[i].peak_running);
        const from = lims.find((l) => l && l.from !== o)?.from;
        const who = groups.length === 1 ? 'Its group' : 'Every group';
        line = atLimit
          ? `${who} ran at its concurrency limit (${caps}${from ? (entries.includes(from) ? `, as ${shortLabel(from, entries)} recorded the limits` : `, as the ${from.label} run of this workload recorded the limits`) : ''})`
          : `${who} had queries waiting most of the time while running at most ${caps} at once`;
        line += peakQ ? `, so the queue grew to ${Math.round(peakQ)} and ${wait}.` : `, so ${wait}.`;
      } else line = peakQ ? `The queue grew to ${Math.round(peakQ)}, and ${wait}.` : `${sentence(wait)}.`;
      add(line);
    }
    const tel = (at(o)?.timeline?.telemetry || []) as { t?: number; cache_hit?: number | null }[];
    const first = tel.find((p) => typeof p.cache_hit === 'number' && (p.t ?? 0) >= 0);
    if (first && (first.cache_hit as number) >= 0.95) add(`The cache was warm from the start: ${pct(first.cache_hit as number)} hits in the first sample.`, false);
    const ratio = (at(o)?.compare as { wall_ratio?: { p50?: number } } | undefined)?.wall_ratio?.p50;
    if (!out.some((c) => c.run === (many ? o : undefined)) && ratio && ratio > 1.2) add(`The median query took ${ratio.toFixed(1)}× its own original time.`);
  }
  // settings that differ besides the attributes: the caches first, by their own names
  const real = diff.filter((d) => others.every((o) => d.values[o.label] !== null && d.values[o.label] !== undefined));
  const keys = real.filter((d) => !d.key.startsWith('attributes.')).map((d) => d.key.replace(/^discovered\./, ''));
  const caches = keys.filter((k) => /cache/i.test(k)).map((k) => k.split('.').pop()!.replace(/_/g, ' ').replace('filesystem', 'file system'));
  const rest = keys.length - caches.length;
  if (many && keys.length) {
    // a run that still read through a cache it was not meant to have: named with its hits, since that changes what the result means
    const mem = others
      .map((o) => ({ o, hits: num(o, 'summary.cluster.memory_cache_hits') }))
      .filter((x) => x.hits && x.hits > 0)
      .map((x) => `the memory blob cache served ${Math.round(x.hits!).toLocaleString()} reads in ${shortLabel(x.o, entries)}`);
    // the sharper fact when the beans say it: which cache each catalog actually read through, run by run
    const catDiff = [...new Set(others.flatMap((o) => Object.keys(catalogCaches(o))))]
      .map((cat) => ({ cat, by: others.map((o) => ({ o, c: catalogCacheLabel(o, catalogCaches(o)[cat]) })) }))
      .filter(({ by }) => new Set(by.map((x) => x.c)).size > 1);
    const catText = catDiff
      .map(({ cat, by }) => `${cat} read through ${listText(by.map(({ o, c }) => `${c === 'not reported' ? 'not reported' : `the ${c}`} in ${shortLabel(o, entries)}`))}`)
      .join('; ');
    out.push({
      text:
        (catText
          ? `${sentence(catText)}${rest ? `, and ${rest} other settings differ` : ''}, so the gap is not one setting alone.`
          : caches.length
          ? `The clusters also differ in ${listText([...new Set(caches)])}${rest ? ` and ${rest} other settings` : ''}, so the gap is not one setting alone.`
          : `The clusters also differ in ${keys.length} other settings, so the gap is not the attributes alone.`) +
        (mem.length ? ` ${sentence(listText(mem))}.` : ''),
      warn: true,
      caveat: true,
    });
  }
  if (!out.length) return others.flatMap((o) => (at(o)?.verdict || []).map((v) => ({ run: many ? o : undefined, text: v, warn: true })));
  return out;
}

function VerdictCard({ entries, level, diff, lenders, maxFailureShare }: { entries: Entry[]; level: string; diff: ConfigDiffRow[]; lenders: Entry[]; maxFailureShare: number | null }) {
  const chart = useChartTheme();
  const at = (e: Entry) => e.levels.find((l) => l.name === level);
  const base = entries[0];
  const others = entries.slice(1).filter((e) => at(e));
  const kpis = KPIS.filter(([, path]) => entries.some((e) => pathNum(at(e), path) !== null));
  const partialKeyFor = (path: string) => (path.startsWith('summary.') ? path.slice('summary.'.length) : '');
  const tile = (label: string, value: ReactNode, sub?: ReactNode) => (
    <div key={label} className="rounded-lg border border-line px-3 py-2.5 min-w-0">
      <div className="text-xs text-muted">{label}</div>
      <div className="text-lg font-semibold text-fg tabular-nums leading-snug">{value}</div>
      {sub && <div className="text-[11.5px] tabular-nums leading-snug mt-0.5 space-y-0.5">{sub}</div>}
    </div>
  );
  if (!others.length) {
    const baseSummary = at(base)?.summary;
    const restarted = baseSummary?.disturbed;
    const failWhy = failureIncomparable(baseSummary, maxFailureShare);
    const refTxt = formatRefusals(baseSummary);
    return (
      <section className="ld-card p-4 space-y-2.5" aria-label={`Level ${level}`}>
        {restarted && <p className="text-xs text-warn">Not comparable: {restarted}.</p>}
        {failWhy && <p className="text-xs text-warn">Not comparable: {failWhy}.</p>}
        {baseSummary?.stopped_early && (
          <p className="text-xs text-warn">
            {sentence(baseSummary.stopped_early)}
            {baseSummary.skipped_users?.length ? `; skipped higher user levels: ${baseSummary.skipped_users.join(', ')}` : ''}.
          </p>
        )}
        <div className="grid grid-cols-2 sm:grid-cols-4 xl:grid-cols-8 gap-2.5">
          {kpis.map(([label, path, unit]) => {
            const pt = formatPartial(baseSummary, partialKeyFor(path));
            const isLat = path === 'summary.wall_ms.p50' || path === 'summary.wall_ms.p95';
            const sub = isLat && refTxt
              ? <span className={failWhy ? 'text-bad' : 'text-warn'}>{refTxt}</span>
              : pt
                ? <span className="text-muted">covers {pt} execs</span>
                : undefined;
            return tile(label, fmtUnit(pathNum(at(base), path), unit), sub);
          })}
        </div>
      </section>
    );
  }
  const whyNot = (o: Entry) => notComparable(at(base), at(o), maxFailureShare);
  const engines = betweenNote(entries, level);
  const p95 = (e: Entry) => pathNum(at(e), 'summary.wall_ms.p95');
  // two or more runs next to the original window: how the runs compare with each other, fastest against slowest
  const timed = others.filter((o) => p95(o) && !at(o)?.summary?.disturbed && !failureIncomparable(at(o)?.summary, maxFailureShare)).sort((a, b) => p95(a)! - p95(b)!);
  const pair = base.original && timed.length >= 2 && p95(timed[timed.length - 1])! / p95(timed[0])! >= 1.05
    ? (() => {
        const fast = timed[0], slow = timed[timed.length - 1];
        const r = p95(fast)! / p95(slow)!;
        return { fast, slow, ratio: r, words: `${(1 / r).toFixed(1)}× faster` };
      })()
    : null;
  const why = causes(entries, others, level, diff, lenders);
  return (
    <section className="ld-card px-4 sm:px-5 py-4 space-y-3.5" aria-label="Verdict">
      {pair && (
        <div className="flex flex-col sm:flex-row sm:items-center gap-2 sm:gap-5">
          <Times ratio={pair.ratio} />
          <div className="text-[15px] font-semibold text-fg leading-relaxed min-w-0">
            <MonoId value={pair.fast.label} className="text-[14px]" /> is <span className="text-good">{pair.words}</span> than{' '}
            <MonoId value={pair.slow.label} className="text-[14px]" />{' '}
            <span className="font-normal text-muted text-[13px]">
              p95 wall time {fmtTime(p95(pair.fast))} against {fmtTime(p95(pair.slow))}
            </span>
          </div>
        </div>
      )}
      <div className={pair ? 'space-y-1.5 border-t border-line pt-3' : 'space-y-3.5'}>
        {others.map((o) => {
          const b = p95(base), v = p95(o);
          const no = whyNot(o);
          const ratio = b && v !== null && !no ? v / b : null;
          const words = ratio === null ? 'not comparable' : Math.abs(ratio - 1) < 0.05 ? 'about the same' : ratio < 1 ? `${(1 / ratio).toFixed(1)}× faster` : `${ratio.toFixed(1)}× slower`;
          const oRef = formatRefusals(at(o)?.summary);
          const bRef = formatRefusals(at(base)?.summary);
          const stopped = at(o)?.summary?.stopped_early;
          const skipped = at(o)?.summary?.skipped_users;
          return (
            <div key={o.key} className={`flex flex-col sm:flex-row sm:items-center gap-2 sm:gap-5 ${pair ? 'text-[13px]' : 'text-sm font-semibold'}`}>
              <Times ratio={ratio} small={!!pair} />
              <div className="text-fg leading-relaxed min-w-0">
                <MonoId value={o.label} className="text-[13px]" /> is{' '}
                <span className={ratio === null || Math.abs(ratio - 1) < 0.05 ? 'text-fg-2' : ratio < 1 ? 'text-good' : 'text-bad'}>{words}</span> {ratio === null ? 'with' : 'than'}{' '}
                <MonoId value={base.label} className="text-[13px]" />{' '}
                <span className="font-normal text-muted">
                  p95 wall time {fmtTime(v)}{oRef ? <span className="text-warn"> ({oRef})</span> : null} against {fmtTime(b)}{bRef ? <span className="text-warn"> ({bRef})</span> : null}
                </span>
                {no && <span className="block font-normal text-warn">{sentence(no)}.</span>}
                {stopped && (
                  <span className="block font-normal text-warn">
                    {sentence(stopped)}{skipped?.length ? `; skipped higher user levels: ${skipped.join(', ')}` : ''}.
                  </span>
                )}
              </div>
            </div>
          );
        })}
      </div>
      {engines && <p className="text-xs text-muted">{engines}</p>}
      {why.length > 0 && (
        <div className="space-y-2 text-[13px] text-fg-2 border-t border-line pt-3" aria-label="Why">
          {[...new Set(why.map((w) => w.run))].map((run) => (
            <div key={run?.key ?? 'all'} className="flex items-start gap-2.5">
              {run ? (
                <span className="inline-flex items-center gap-1.5 shrink-0 w-[92px] font-medium text-fg">
                  <span className="inline-block w-2 h-2 rounded-full" style={{ background: runColor(chart, run.color) }} />
                  {shortLabel(run, entries)}
                </span>
              ) : (
                <span className={`shrink-0 w-[92px] font-medium ${why.some((w) => !w.run && w.caveat) ? 'text-warn' : 'text-fg'}`}>{why.some((w) => !w.run && w.caveat) ? 'caveat' : 'why'}</span>
              )}
              <p className="leading-relaxed min-w-0">
                {why.filter((w) => w.run === run).map((w, i) => (
                  <span key={i} className={w.caveat ? 'text-fg' : w.warn ? '' : 'text-muted'}>{i > 0 ? ' ' : ''}{w.text}</span>
                ))}
                {!run && why.some((w) => !w.run && w.caveat) && (
                  <a href="#profile-diff" className="ml-1 text-accent-text hover:underline">Settings that differ</a>
                )}
              </p>
            </div>
          ))}
        </div>
      )}
      {others.length > 1 && (
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-fg-2 border-t border-line pt-3">
          {others.map((o) => (
            <span key={o.key} className="inline-flex items-center gap-1.5">
              <span className="inline-block w-2 h-2 rounded-full" style={{ background: runColor(chart, o.color) }} />
              {shortLabel(o, entries)}
            </span>
          ))}
          <span className="text-muted">against {base.original ? 'the original window' : base.label}</span>
        </div>
      )}
      <div className={`grid grid-cols-2 sm:grid-cols-4 gap-2.5 ${others.length === 1 ? 'xl:grid-cols-8' : ''}`}>
        {kpis.map(([label, path, unit, better]) => {
          const bv = pathNum(at(base), path);
          const ptKey = partialKeyFor(path);
          const isLat = path === 'summary.wall_ms.p50' || path === 'summary.wall_ms.p95';
          const show = (e: Entry, v: number | null | undefined) => {
            if ((v === null || v === undefined) && path === 'summary.cache_hit_ratio') {
              return cacheKnown(e)
                ? <span className="text-muted" title="the file system cache was off">no cache</span>
                : <span className="text-muted" title="this engine does not report cache metrics">not reported</span>;
            }
            const pt = formatPartial(at(e)?.summary, ptKey);
            return (
              <>
                {pairUnit(v, unit, bv)}
                {pt && <span className="text-[11px] font-normal text-muted"> ({pt})</span>}
              </>
            );
          };
          const cs = others.map((o) => ({ o, c: against(at(base), at(o), path, better, maxFailureShare) }));
          const chip = (c: ReturnType<typeof change>) =>
            c.change !== undefined && Math.abs(c.change) >= 0.005 ? <span className={`text-xs font-semibold ${toneOf(c.better)}`}>{signed(c.change, unit)}</span> : null;
          return others.length === 1
            ? tile(
                label,
                <span className="inline-flex items-baseline gap-1.5">{show(cs[0].o, cs[0].c.value)} {chip(cs[0].c)}</span>,
                <>
                  {isLat && formatRefusals(at(cs[0].o)?.summary) && (
                    <div className={failureIncomparable(at(cs[0].o)?.summary, maxFailureShare) ? 'text-bad' : 'text-warn'}>
                      {formatRefusals(at(cs[0].o)?.summary)}
                    </div>
                  )}
                  <span className="text-faint">{base.original ? 'originally' : 'was'} {pairUnit(bv, unit, cs[0].c.value)}</span>
                </>,
              )
            : (
              <div key={label} className="rounded-lg border border-line px-3 py-2.5 min-w-0">
                <div className="text-xs text-muted">{label}</div>
                <div className="mt-1 space-y-1">
                  {cs.map(({ o, c }) => {
                    const oRef = isLat ? formatRefusals(at(o)?.summary) : null;
                    return (
                      <div key={o.key} className="min-w-0" title={o.label}>
                        <div className="flex items-baseline gap-1.5 min-w-0">
                          <span className="inline-block w-2 h-2 rounded-full shrink-0 self-center" style={{ background: runColor(chart, o.color) }} />
                          <span className={`text-[15px] font-semibold tabular-nums whitespace-nowrap ${c.value === null || c.value === undefined ? 'text-muted' : 'text-fg'}`}>{show(o, c.value)}</span>
                          {chip(c)}
                        </div>
                        {oRef && <div className="text-[11px] text-warn pl-3.5">{oRef}</div>}
                      </div>
                    );
                  })}
                </div>
                <div className="text-[11.5px] text-faint tabular-nums mt-1.5 pt-1.5 border-t border-line">
                  {base.original ? 'originally' : shortLabel(base, entries)} {pairUnit(bv, unit, Math.max(...cs.map(({ c }) => c.value ?? 0)))}
                </div>
              </div>
            );
        })}
      </div>
    </section>
  );
}

/** What tells a run apart from the others in a few characters: the values of the attributes that differ. */
function shortLabel(e: Entry, entries: Entry[]): string {
  if (e.original) return 'original';
  const differ = attributeRows(entries.filter((x) => !x.original)).filter((a) => a.differs).map((a) => a.key);
  const vals = differ.map((k) => (e.attributes?.[k] ? `${k}=${e.attributes[k]}` : null)).filter(Boolean);
  return vals.length ? vals.join(' ') : e.label;
}

function levelText(l?: LoadLevel): string {
  if (!l) return '';
  const parts = [`${l.speed ?? 1}x speed${(l.multiplier ?? 1) > 1 ? `, ${l.multiplier} copies` : ''}`];
  if (l.window_from) parts.push(`window ${when(l.window_from)} to ${when(l.window_to).slice(11)}`);
  return parts.join(', ');
}

/** Every run: when, the replayed window and speeds, its notes, and its key=value attributes lined up by key. */
function RunsCard({ entries, isReplay, workloadKeys = [] }: { entries: Entry[]; isReplay: boolean; workloadKeys?: string[] }) {
  // the original window has no attributes: what differs is decided among the runs themselves, or among every run
  // of the workload when the page shows one
  const runsOnly = entries.filter((e) => !e.original);
  const differ = new Set([...attributeRows(runsOnly.length > 1 ? runsOnly : runsOnly.length ? [] : entries).filter((a) => a.differs).map((a) => a.key), ...(runsOnly.length === 1 ? workloadKeys : [])]);
  const attrs = attributeRows(entries).map((a) => ({ ...a, differs: differ.has(a.key) }));
  const multi = entries.length > 1;
  const distinctRow = distinctUsersRow(entries);
  if (!multi && !attrs.length && !isReplay && !distinctRow) return null;
  const windowOf = (e: Entry) => {
    const w = e.replay_window || {};
    return w.from ? `${when(w.from)} to ${when(w.to).slice(11)}` : '–';
  };
  const speeds = (e: Entry) => [...new Set(e.levels.map((l) => `${l.speed ?? 1}x${(l.multiplier ?? 1) > 1 ? `·${l.multiplier}` : ''}`))].join(', ');
  // what tells the runs apart first, then what they share (in muted text)
  const shared = (label: string, vals: string[]) => {
    const same = multi && vals.every((v) => v === vals[0]);
    return { same, row: [label, ...vals.map((v) => <span className={v === 'not reported' ? 'text-muted' : same ? 'text-fg-2' : 'text-fg'}>{v}</span>)] as ReactNode[] };
  };
  const facts = [
    ...(isReplay ? [shared('replayed window', entries.map(windowOf)), shared('speed', entries.map(speeds))] : []),
    ...(distinctRow ? [{
      same: distinctRow.same,
      row: [
        <span className={!distinctRow.same && multi ? 'text-warn font-semibold' : 'text-fg-2'}>session users</span>,
        ...distinctRow.values.map((v) => (
          <span className={v === 'not reported' || v === 'n/a' ? 'text-muted' : !distinctRow.same && multi ? 'font-semibold text-fg' : 'text-fg-2'}>{v}</span>
        )),
      ] as ReactNode[],
    }] : []),
  ];
  const attrRow = (a: (typeof attrs)[number]) => [
      <code className={`font-mono ${a.differs ? 'text-fg font-semibold' : 'text-fg-2'}`}>{a.key}</code>,
      // the original window has no attributes: the audit table records none
      ...a.values.map((v, i) => (entries[i]?.original
        ? <span className="text-muted" title="the audit table records no attributes">n/a</span>
        : <span className={a.differs ? 'font-semibold text-fg' : 'text-fg-2'}>{v ?? '–'}</span>)),
    ];
  // caches found on one cluster and not the other: a setting the attributes do not name, so it sits with them
  const cats = new Map(runsOnly.map((e) => [e, catalogCaches(e)]));
  const catalogs = [...new Set([...cats.values()].flatMap((c) => Object.keys(c)))].sort();
  const cacheRows: ReactNode[][] = catalogs.map((cat) => {
    const vals = runsOnly.map((e) => catalogCacheLabel(e, cats.get(e)![cat]));
    const differs = runsOnly.length > 1 && new Set(vals).size > 1;
    return [
      <span className={differs ? 'text-warn font-semibold' : 'text-fg-2'} title="the cache this catalog read through, from the cluster's cache beans when the run started">{cat} reads through</span>,
      ...entries.map((e) => {
        if (e.original) return <span className="text-muted">n/a</span>;
        const lbl = catalogCacheLabel(e, cats.get(e)![cat]);
        return <span className={lbl === 'not reported' ? 'text-muted' : differs ? 'font-semibold text-fg' : 'text-fg-2'}>{lbl}</span>;
      }),
    ];
  });
  const rows: ReactNode[][] = [
    ...attrs.filter((a) => a.differs).map(attrRow),
    ...cacheRows,
    ...facts.filter((f) => !f.same).map((f) => f.row),
    ['started', ...entries.map((e) => when(e.started_at))],
    ...facts.filter((f) => f.same).map((f) => f.row),
    ...attrs.filter((a) => !a.differs).map(attrRow),
    ['notes', ...entries.map((e) => <span className="whitespace-normal block max-w-[340px] text-left text-fg-2">{e.notes || '–'}</span>)],
  ];
  return (
    <Card
      title={multi ? 'Runs' : 'Run'}
      hint={attrs.length ? 'attributes (key=value) side by side by key, the ones that differ first' : 'add --attr key=value (or key=value run labels) to compare runs by key'}
    >
      <Table head={['', ...entries.map((e) => e.label)]} rows={rows} left={entries.length + 1} />
    </Card>
  );
}

/** What changed against the first run at one level: the largest changes, then every metric. */
function ChangesCard({ entries: all0, level, maxFailureShare }: { entries: Entry[]; level: string; maxFailureShare: number | null }) {
  const [all, setAll] = useState(false);
  const [baseKey, setBase] = useState(all0[0].key);
  const baseEntry = all0.find((e) => e.key === baseKey) || all0[0];
  const entries = [baseEntry, ...all0.filter((e) => e !== baseEntry)];
  // moves of a few milliseconds are noise however large the percent; the cards go run by run
  const order = entries.map((e) => e.label);
  // the tiles above already show the headline metrics, and their close cousins say the same thing again
  const shownAbove = new Set(['wall_p99_ms', 'queued_p50_ms', ...COMPARE_METRICS.filter(([, , path]) => KPIS.some((k) => k[1] === path)).map(([m]) => m)]);
  const top = highlights(entries, level, 0.1, 60, maxFailureShare)
    .filter((h) => !shownAbove.has(h.metric))
    .filter((h) => !(h.unit === 'ms' && (Math.abs((h.value ?? 0) - (h.baseline ?? 0)) < 50 || Math.min(h.value ?? 0, h.baseline ?? 0) < 20)))
    .sort((a, b) => order.indexOf(a.run) - order.indexOf(b.run) || Math.abs(b.change) - Math.abs(a.change))
    .filter((h, i, all) => all.slice(0, i).filter((x) => x.run === h.run).length < 6);
  const at = (e: Entry) => e.levels.find((l) => l.name === level);
  const base = at(entries[0]);
  const ptKey = (path: string) => (path.startsWith('summary.') ? path.slice('summary.'.length) : '');
  const rows = COMPARE_METRICS.filter(([, , path]) => entries.some((e) => pathNum(at(e), path) !== null)).map(([, label, path, unit, better]) => {
    const basePt = formatPartial(base?.summary, ptKey(path));
    return [
      label,
      <span>{fmtUnit(pathNum(base, path), unit)}{basePt && <span className="text-[11px] text-muted"> ({basePt})</span>}</span>,
      ...entries.slice(1).map((e) => {
        const c = against(base, at(e), path, better, maxFailureShare);
        const pt = formatPartial(at(e)?.summary, ptKey(path));
        return (
          <span className={toneOf(c.better)}>
            {pairUnit(c.value, unit, pathNum(base, path))}
            {pt && <span className="text-[11px] text-muted"> ({pt})</span>}{' '}
            {c.change !== undefined && <span className="text-[11px]">{signed(c.change, unit)}</span>}
          </span>
        );
      }),
    ];
  });
  return (
    <Card title={`Other changes at ${levelName(level)}`} hint={`beyond the numbers above, against ${entries[0].label}; green is better, red is worse`}
      actions={
        <div className="flex flex-wrap items-center gap-2">
          {all0.length > 2 && (
            <Select aria-label="Compare against" value={baseEntry.key} onChange={(ev) => setBase(ev.target.value)}>
              {all0.map((e) => (
                <option key={e.key} value={e.key}>
                  against {e.label}
                </option>
              ))}
            </Select>
          )}
          <button className="text-xs text-accent-text hover:underline" onClick={() => setAll(!all)}>{all ? 'Largest changes' : 'Every metric'}</button>
        </div>
      }>
      {!all ? (
        top.length ? (
          (() => {
            // one row per metric, one column per run: the same change reads across, not scattered over cards
            const metrics = [...new Set(top.map((h) => h.metric))];
            const runsShown = [...new Set(top.map((h) => h.run))];
            const label = (run: string) => shortLabel(entries.find((e) => e.label === run) || entries[0], entries);
            return (
              <Table
                head={['metric', ...runsShown.map(label)]}
                rows={metrics.map((m) => [
                  top.find((h) => h.metric === m)!.label,
                  ...runsShown.map((run) => {
                    const h = top.find((x) => x.metric === m && x.run === run);
                    if (!h) {
                      // a smaller change, still shown so the row reads across every run
                      const def = COMPARE_METRICS.find(([k]) => k === m);
                      const e = entries.find((x) => x.label === run);
                      if (!def || !e) return <span className="text-faint">n/a</span>;
                      const [, , path, unit, better] = def;
                      const c = against(base, at(e), path, better, maxFailureShare);
                      return (
                        <span className="tabular-nums text-fg-2">
                          {pairUnit(pathNum(base, path), unit, c.value)} → {pairUnit(c.value, unit, pathNum(base, path))}{' '}
                          {c.change !== undefined && <span className="text-[11px]">{signed(c.change, unit)}</span>}
                        </span>
                      );
                    }
                    return (
                      <span className="tabular-nums">
                        <span className="text-fg-2">{pairUnit(h.baseline, h.unit, h.value)}</span> → <span className={`font-semibold ${toneOf(h.better)}`}>{pairUnit(h.value, h.unit, h.baseline)}</span>{' '}
                        <span className={`text-[11px] ${toneOf(h.better)}`}>{signed(h.change, h.unit)}</span>
                      </span>
                    );
                  }),
                ])}
              />
            );
          })()
        ) : (
          <p className="text-xs text-muted">
            {entries.slice(1).every((e) => notComparable(base, at(e), maxFailureShare))
              ? `Not comparable: ${[...new Set(entries.slice(1).map((e) => notComparable(base, at(e), maxFailureShare)))].join('; ')}.`
              : 'No metric changed by 10% or more at this level.'}
          </p>
        )
      ) : (
        <Table head={['metric', entries[0].label, ...entries.slice(1).map((e) => e.label)]} rows={rows} />
      )}
    </Card>
  );
}

type Measure = 'wall_ms' | 'queued_ms' | 'run_ms' | 'cpu_ms' | 'peak_mem';
type Pick = 'p50' | 'p90' | 'p95' | 'p99';
const MEASURES: Array<[Measure, string, (v: number) => string]> = [
  ['wall_ms', 'total time', (v) => fmtTime(v)],
  ['queued_ms', 'time in the queue', (v) => fmtTime(v)],
  ['run_ms', 'running time', (v) => fmtTime(v)],
  ['cpu_ms', 'CPU per query', (v) => fmtTime(v)],
  ['peak_mem', 'peak memory per query', (v) => fmtBytes(v)],
];
/** CPU and memory per query carry p50 and p95 only. */
const picksOf = (m: Measure): Pick[] => (m === 'cpu_ms' || m === 'peak_mem' ? ['p50', 'p95'] : ['p50', 'p90', 'p95', 'p99']);
const SHOW_NAMES = 10;

/** What each user (source, resource group, SQL group) went through, run by run: the percentile of the time their
 * queries took, waited in the queue or ran, the CPU and memory per query; how that moved over the level for one
 * of them; and the whole latency distribution. Runs of one replay window ran the same queries at the same times,
 * so a setting change (resource groups, memory, CPU, workers, a new version) shows up as who got faster and who
 * slower. */
function ExperienceCard({ entries, level, span, isReplay, maxFailureShare }: { entries: Entry[]; level: string; span: number; isReplay: boolean; maxFailureShare: number | null }) {
  const chart = useChartTheme();
  const exp = (e: Entry) => e.levels.find((l) => l.name === level)?.experience;
  const shown = entries.filter((e) => exp(e));
  const DIMS: Array<[ExperienceDim, string]> = [
    ['user', 'user'],
    ['source', 'source'],
    ['resource_group', 'resource group'],
    ['sql_group', isReplay ? 'SQL group' : 'query'],
  ];
  // a dimension with one name in every run (load tests run as one user) tells nothing apart
  const dims = DIMS.filter(([d]) => shown.some((e) => (exp(e)?.by[d] || []).filter((r) => r.name !== '–').length > 1));
  const [dimPick, setDim] = useState<ExperienceDim | null>(null);
  const dim = dims.find(([d]) => d === dimPick)?.[0] ?? dims[0]?.[0] ?? 'sql_group';
  const dimLabel = DIMS.find(([d]) => d === dim)![1];
  const [measure, setMeasure] = useState<Measure>('wall_ms');
  const [pickRaw, setPick] = useState<Pick>('p95');
  const pick: Pick = picksOf(measure).includes(pickRaw) ? pickRaw : 'p95';
  const measures = MEASURES.filter(([m]) => m === measure || shown.some((e) => (exp(e)?.by[dim] || []).some((r) => r[m])));
  const [fmtM, label] = [MEASURES.find(([m]) => m === measure)![2], MEASURES.find(([m]) => m === measure)![1]];
  const runsOnly = shown.filter((e) => !e.original);
  const [baseKey, setBase] = useState<string | null>(null);
  // against the first replay when there are several: they differ by a setting, the original by the whole cluster
  const base = shown.find((e) => e.key === baseKey) ?? (runsOnly.length > 1 ? runsOnly[0] : shown[0]);
  const rowsOf = (e: Entry) => new Map((exp(e)?.by[dim] || []).map((r) => [r.name, r]));
  const tables = new Map(shown.map((e) => [e.key, rowsOf(e)]));
  const val = (e: Entry, name: string): number | null => {
    const r = tables.get(e.key)?.get(name);
    const v = (r?.[measure] as Pcts | undefined)?.[pick];
    return typeof v === 'number' ? v : null;
  };
  const names = [...new Set(shown.flatMap((e) => [...(tables.get(e.key)?.keys() || [])]))].sort(
    (a, b) => (tables.get(base.key)?.get(b)?.queries ?? 0) - (tables.get(base.key)?.get(a)?.queries ?? 0) || a.localeCompare(b),
  );
  const [all, setAll] = useState(false);
  const listed = all ? names : names.slice(0, SHOW_NAMES);
  const withSeries = names.filter((n) => shown.some((e) => exp(e)?.over_time[dim]?.[n]?.length));
  const [focusPick, setFocus] = useState<string | null>(null);
  const focus = focusPick && withSeries.includes(focusPick) ? focusPick : withSeries[0];

  // who got faster and who got slower against the base, in one line per run
  const moved = (e: Entry) => {
    const out: Array<{ name: string; from: number; to: number; c: number }> = [];
    if (whyNot(e)) return out;
    for (const n of names) {
      const from = val(base, n);
      const to = val(e, n);
      if (from === null || to === null || !from) continue;
      const c = (to - from) / from;
      const small = measure === 'peak_mem' ? Math.abs(to - from) < 1 << 20 : Math.abs(to - from) < 50;
      if (Math.abs(c) >= 0.1 && !small) out.push({ name: n, from, to, c });
    }
    return out.sort((a, b) => Math.abs(b.c) - Math.abs(a.c));
  };
  const others = shown.filter((e) => e !== base);
  const whyNot = (e: Entry) => notComparable(...([base, e].map((x) => x.levels.find((l) => l.name === level)) as [LoadLevel?, LoadLevel?]), maxFailureShare);
  const phrase = (xs: Array<{ name: string; from: number; to: number }>) =>
    listText(xs.slice(0, 3).map((x) => `${x.name} (${fmtM(x.from)} → ${fmtM(x.to)})`));

  const data = listed.map((n) => ({ name: n === '–' ? '(none)' : n, ...Object.fromEntries(shown.map((e) => [e.key, val(e, n)])) }));
  const longest = Math.max(...data.map((d) => d.name.length), 4);
  const series = (key: 'p50' | 'p95' | 'queued_p95') =>
    shown
      .filter((e) => exp(e)?.over_time[dim]?.[focus || ''])
      .map((e) => ({ name: e.label, color: e.color, dashed: !!e.original, data: exp(e)!.over_time[dim]![focus!].map((p) => ({ x: p.t, y: p[key] })) }));
  const distKey: 'wall_ms' | 'queued_ms' | 'run_ms' = measure === 'queued_ms' || measure === 'run_ms' ? measure : 'wall_ms';
  const dist = shown
    .filter((e) => exp(e)?.distribution[distKey]?.length)
    .map((e) => ({ name: e.label, color: e.color, dashed: !!e.original, data: exp(e)!.distribution[distKey]!.map(([p, v]) => ({ x: p, y: v })) }));
  const overPick = pick === 'p50' ? 'p50' : 'p95';

  return (
    <Card
      title={`By ${dimLabel}`}
      hint={isReplay ? 'every run replayed the same queries at the same times: who got faster, who waited longer' : 'the same queries at the same number of users in every run'}
      actions={
        <div className="flex flex-wrap items-center gap-2">
          {dims.length > 1 && (
            <Select aria-label="Group by" value={dim} onChange={(ev) => { setDim(ev.target.value as ExperienceDim); setFocus(null); }}>
              {dims.map(([d, l]) => <option key={d} value={d}>by {l}</option>)}
            </Select>
          )}
          <Select aria-label="Measure" value={measure} onChange={(ev) => setMeasure(ev.target.value as Measure)}>
            {measures.map(([m, l]) => <option key={m} value={m}>{l}</option>)}
          </Select>
          <Select aria-label="Percentile" value={pick} onChange={(ev) => setPick(ev.target.value as Pick)}>
            {picksOf(measure).map((p) => <option key={p} value={p}>{p}</option>)}
          </Select>
          {shown.length > 2 && (
            <Select aria-label="Compare against" value={base.key} onChange={(ev) => setBase(ev.target.value)}>
              {shown.map((e) => <option key={e.key} value={e.key}>against {e.label}</option>)}
            </Select>
          )}
        </div>
      }
    >
      {others.length > 0 && (
        <ul className="space-y-1 text-[12.5px] text-fg-2">
          {others.map((e) => {
            const m = moved(e);
            const better = m.filter((x) => x.c < 0);
            const worse = m.filter((x) => x.c > 0);
            return (
              <li key={e.key}>
                <span className="font-medium text-fg">{e.label}</span> against {base.label}, {pick} {label}:{' '}
                {!m.length && (whyNot(e) ? 'not comparable.' : 'no ' + dimLabel + ' moved by 10% or more.')}
                {better.length > 0 && <span className="text-good">lower for {phrase(better)}</span>}
                {better.length > 0 && worse.length > 0 && '; '}
                {worse.length > 0 && <span className="text-bad">higher for {phrase(worse)}</span>}
                {m.length > 0 && '.'}
              </li>
            );
          })}
        </ul>
      )}
      <KeyRow items={shown.map((e) => ({ name: e.label, color: runColor(chart, e.color) }))} />
      <div style={{ height: 40 + listed.length * (10 + shown.length * 11) }}>
        <ResponsiveContainer width="100%" height="100%">
          <BarChart layout="vertical" data={data} margin={{ top: 4, right: 64, bottom: 4, left: 0 }} barCategoryGap={6} barGap={1}>
            <CartesianGrid stroke={chart.grid} strokeDasharray="3 3" horizontal={false} />
            <XAxis type="number" tick={chart.tick} stroke={chart.axis} tickFormatter={(v) => (v === 0 ? '0' : compact(fmtM(v)))} />
            <YAxis type="category" dataKey="name" tick={chart.tick} stroke={chart.axis} width={Math.min(220, 24 + 7 * longest)} />
            <Tooltip contentStyle={chart.tooltip} labelStyle={chart.tooltipLabel} itemStyle={chart.tooltipItem}
              formatter={(v: number) => (typeof v === 'number' ? fmtM(v) : '–')} />
            {shown.map((e) => (
              <Bar key={e.key} dataKey={e.key} name={e.label} fill={runColor(chart, e.color)} isAnimationActive={false} legendType="none">
                <LabelList dataKey={e.key} content={(p: { x?: number | string; y?: number | string; width?: number | string; height?: number | string; value?: unknown }) =>
                  typeof p.value === 'number' ? (
                    <text x={Number(p.x) + Number(p.width) + 4} y={Number(p.y) + Number(p.height) / 2} dominantBaseline="middle" fontSize={10} fill={chart.muted}>
                      {compact(fmtM(p.value))}
                    </text>
                  ) : null} />
              </Bar>
            ))}
          </BarChart>
        </ResponsiveContainer>
      </div>
      <Table
        head={[dimLabel, 'queries', ...shown.map((e) => `${e.label}${e === base && others.length ? ' (base)' : ''}`), 'time queued']}
        rows={listed.map((n) => [
          <button className={`text-left hover:underline ${n === focus ? 'font-semibold text-fg' : ''}`} disabled={!withSeries.includes(n)}
            title={withSeries.includes(n) ? 'Show over time' : 'only the busiest names have a series over time'} onClick={() => setFocus(n)}>
            {n === '–' ? '(none)' : n}
          </button>,
          num(tables.get(base.key)?.get(n)?.queries ?? Math.max(...shown.map((e) => tables.get(e.key)?.get(n)?.queries ?? 0))),
          ...shown.map((e) => {
            const v = val(e, n);
            const row = tables.get(e.key)?.get(n);
            const failNote = row && row.failed ? <span className="block text-[11px] text-warn">{row.failed} failed ({pct(row.failed / row.queries)})</span> : null;
            if (e === base || !others.length) return <span>{v === null ? '–' : fmtM(v)}{failNote}</span>;
            const c = whyNot(e) ? {} : change(val(base, n), v, 'lower');
            return (
              <span className={toneOf(c.better)}>
                {v === null ? '–' : fmtM(v)} {c.change !== undefined && <span className="text-[11px]">{signed(c.change, 'ms')}</span>}
                {failNote}
              </span>
            );
          }),
          // of the time these queries took, the part they waited in the queue, per run
          shown.map((e) => pct(tables.get(e.key)?.get(n)?.queued_share)).join(' · '),
        ])}
      />
      <div className="flex flex-wrap items-center gap-3 text-xs text-muted">
        {names.length > SHOW_NAMES && (
          <button className="text-accent-text hover:underline" onClick={() => setAll(!all)}>
            {all ? `The ${SHOW_NAMES} with the most queries` : `All ${names.length} (${SHOW_NAMES} with the most queries shown)`}
          </button>
        )}
        <span>
          Total time is wall time; running time is wall time minus the time in the queue. Time queued is the share of their
          time these queries spent in the queue{shown.length > 1 ? ', run by run' : ''}. Click a name to see it over time.
        </span>
      </div>
      {focus && (
        <ChartGrid
          title={`${focus === '–' ? '(none)' : focus} over the level, by the time each query arrived`}
          span={span}
          cols={2}
          specs={[
            { title: `${overPick} total time`, yFormat: (v: number) => fmtTime(v), series: series(overPick) },
            { title: 'p95 time in the queue', yFormat: (v: number) => fmtTime(v), series: series('queued_p95') },
          ]}
        />
      )}
      {dist.length > 0 && (
        <>
          <h3 className="text-xs font-semibold text-fg-2 pt-1">
            Every query of the level: {distKey === 'wall_ms' ? 'total time' : distKey === 'queued_ms' ? 'time in the queue' : 'running time'} at each percentile
          </h3>
          <SeriesChart title="" xLabel="%" yFormat={(v) => fmtTime(v)} series={dist} legend={false} />
          <p className="text-xs text-muted">
            Read across: the line at 50% is the median query, at 95% the slowest 5%. A setting that protects light users moves
            the left part of the curve down; one that only shifts the waiting moves the right end.
          </p>
        </>
      )}
    </Card>
  );
}

const PHASES: Array<[PhaseName, string]> = [
  ['queued', 'queued'],
  ['resource_wait', 'waiting for resources'],
  ['analysis', 'analysis'],
  ['planning', 'planning'],
  ['execution', 'execution'],
];

/** Where the time of a query went, per run: the mean of each phase as one bar, then p50 / p95 per phase. */
function PhasesCard({ entries, level }: { entries: Entry[]; level: string }) {
  const chart = useChartTheme();
  // phases have colors of their own, none of them a run's color and none the original's grey: the two kinds of
  // waiting are amber, the engine's own phases go from light teal to slate
  const colors = ['#d9a21b', '#a8740f', '#9cc9bd', '#3f9a8c', '#4a5d75'];
  const at = (e: Entry) => e.levels.find((l) => l.name === level)?.summary?.phases || {};
  const shown = entries.filter((e) => Object.keys(at(e)).length);
  const data = shown.map((e) => {
    const m = Object.fromEntries(PHASES.map(([k]) => [k, at(e)[k]?.mean ?? 0])) as Record<PhaseName, number>;
    return { name: e.label, ...m, total: fmtTime(PHASES.reduce((t, [k]) => t + (m[k] || 0), 0)) };
  });
  const longest = Math.max(1, ...data.map((d) => PHASES.reduce((t, [k]) => t + ((d as Record<string, unknown>)[k] as number || 0), 0)));
  // a phase too thin to see in any bar gets no legend entry (the table below still has it)
  const visible = (k: PhaseName) => data.some((d) => ((d as Record<string, unknown>)[k] as number) / longest >= 0.002);
  const drawn = PHASES.filter(([k]) => data.some((d) => (d as Record<string, unknown>)[k]));
  const base = at(shown[0]);
  const row = (k: PhaseName, label: string, p: 'p50' | 'p95') => [
    `${label} ${p}`,
    ...shown.map((e, i) => {
      const v = at(e)[k]?.[p];
      if (!i) return fmtTime(v);
      const c = change(base[k]?.[p] ?? null, v ?? null, 'lower');
      return (
        <span className={toneOf(c.better)}>
          {fmtTime(v)} {c.change !== undefined && <span className="text-[11px]">{signed(c.change, 'ms')}</span>}
        </span>
      );
    }),
  ];
  return (
    <Card title="Where the time went" hint="the mean query, phase by phase; the p50 and p95 of each phase are under the chart">
      <KeyRow items={drawn.filter(([k]) => visible(k)).map(([k, label]) => ({ name: label, color: colors[PHASES.findIndex(([p]) => p === k) % colors.length] }))} />
      <div style={{ height: 64 + shown.length * 40 }}>
        <ResponsiveContainer width="100%" height="100%">
          <BarChart layout="vertical" data={data} margin={{ top: 4, right: 56, bottom: 4, left: 0 }} barCategoryGap={8}>
            <CartesianGrid stroke={chart.grid} strokeDasharray="3 3" horizontal={false} />
            <XAxis type="number" tick={chart.tick} stroke={chart.axis} tickFormatter={(v) => (v === 0 ? "0" : compact(fmtTime(v)))} />
            <YAxis type="category" dataKey="name" tick={chart.tick} stroke={chart.axis} width={Math.min(240, 24 + 7 * Math.max(...data.map((d) => d.name.length)))} />
            <Tooltip contentStyle={chart.tooltip} labelStyle={chart.tooltipLabel} itemStyle={chart.tooltipItem} formatter={(v: number) => fmtTime(v)} />
            {drawn.map(([k, label], i) => (
              <Bar key={k} dataKey={k} name={label} stackId="t" fill={colors[PHASES.findIndex(([p]) => p === k) % colors.length]} isAnimationActive={false}
                legendType={visible(k) ? 'square' : 'none'}>
                {i === drawn.length - 1 && <LabelList dataKey="total" content={(p: { x?: number | string; y?: number | string; width?: number | string; height?: number | string; value?: unknown }) => (
                  <text x={Number(p.x) + Number(p.width) + 6} y={Number(p.y) + Number(p.height) / 2} dominantBaseline="middle" fontSize={11} fill={chart.muted}>{String(p.value ?? '')}</text>
                )} />}
              </Bar>
            ))}
          </BarChart>
        </ResponsiveContainer>
      </div>
      <details>
        <summary className="cursor-pointer text-xs text-accent-text">p50 and p95 of every phase{shown.length > 1 ? `, against ${shown[0].label}` : ''}</summary>
        <Table
          head={['phase', ...shown.map((e) => e.label)]}
          rows={[...PHASES, ['reading', 'reading'] as [PhaseName, string]].flatMap(([k, label]) =>
            shown.some((e) => at(e)[k]) ? [row(k, label, 'p50'), row(k, label, 'p95')] : [],
          )}
        />
      </details>
    </Card>
  );
}

type Rollup = 'table' | 'schema' | 'catalog';
type TableMetric = 'bytes' | 'read_ms' | 'cache_hit_ratio' | 'rows';
const TABLE_METRICS: Record<TableMetric, [string, (v: number) => string]> = {
  bytes: ['data read', (v) => fmtBytes(v)],
  read_ms: ['time reading', (v) => fmtTime(v)],
  cache_hit_ratio: ['cache hit', (v) => pct(v)],
  rows: ['rows read', (v) => num(v)],
};

/** Rows of `tables` summed per schema or catalog (the cache hit ratio and share follow from the sums). */
function rollup(rows: TableRead[], by: Rollup): TableRead[] {
  if (by === 'table') return rows;
  const acc = new Map<string, TableRead>();
  const total = rows.reduce((t, r) => t + (r.bytes || 0), 0) || null;
  for (const r of rows) {
    const name = (by === 'schema' ? r.schema : r.catalog) || r.table.split('.').slice(0, by === 'schema' ? 2 : 1).join('.');
    const cur = acc.get(name) || { table: name, queries: 0 };
    cur.queries = Math.max(cur.queries, r.queries);
    for (const k of ['bytes', 'rows', 'read_ms', 'cache_bytes', 'storage_bytes'] as const) {
      if (typeof r[k] === 'number') cur[k] = (cur[k] || 0) + r[k]!;
    }
    acc.set(name, cur);
  }
  return [...acc.values()]
    .map((r) => {
      const seen = (r.cache_bytes || 0) + (r.storage_bytes || 0);
      return { ...r, share: total ? (r.bytes || 0) / total : undefined, cache_hit_ratio: seen && r.cache_bytes !== undefined ? r.cache_bytes / seen : undefined };
    })
    .sort((a, b) => (b.bytes || 0) - (a.bytes || 0));
}

/** What the queries read, per table (or schema, or catalog): the hot tables, how much of them came from the
 * file system cache, and for several runs (the original window first, for replays) how that changed. */
function TablesCard({ entries, level }: { entries: Entry[]; level: string }) {
  const chart = useChartTheme();
  const [by, setBy] = useState<Rollup>('table');
  const [metricPick, setMetric] = useState<TableMetric | null>(null);
  const [more, setMore] = useState(false);
  const shown = entries.filter((e) => e.levels.find((l) => l.name === level)?.summary?.tables?.length);
  const rowsOf = (e: Entry) => rollup(e.levels.find((l) => l.name === level)?.summary?.tables || [], by);
  const per = shown.map((e) => new Map(rowsOf(e).map((r) => [r.table, r])));
  const names = [...new Set(shown.flatMap((e) => rowsOf(e).map((r) => r.table)))].sort(
    (a, b) => Math.max(...per.map((m) => m.get(b)?.bytes || 0)) - Math.max(...per.map((m) => m.get(a)?.bytes || 0)),
  );
  // every table in one catalog and schema: that goes into the hint, and the rows name the table alone
  const prefixes = new Set(names.map((n) => n.split('.').slice(0, -1).join('.')));
  const common = by === 'table' && prefixes.size === 1 ? [...prefixes][0] : '';
  const short = (n: string) => (common ? n.slice(common.length + 1) : by === 'table' ? n.split('.').slice(-2).join('.') : n);
  // runs that read the same bytes differ in how long reading them took: that opens first
  const sameBytes = shown.length > 1 && names.slice(0, 10).every((n) => {
    const b = per.map((m) => m.get(n)?.bytes || 0);
    return Math.max(...b) - Math.min(...b) <= 0.01 * Math.max(...b, 1);
  });
  const timedRuns = per.filter((m) => [...m.values()].some((r) => typeof r.read_ms === 'number')).length;
  const metric: TableMetric = metricPick ?? (sameBytes && timedRuns >= 1 ? 'read_ms' : 'bytes');
  // the rows in the order of the metric shown, largest first
  const metricOf = (n: string) => Math.max(...per.map((m) => Number(m.get(n)?.[metric] ?? 0)));
  if (metric !== 'bytes') names.sort((a, b) => metricOf(b) - metricOf(a));
  const top = names.slice(0, more ? 40 : 10);
  const fmt = TABLE_METRICS[metric][1];
  // a run that does not have the metric (the original window has no read time) gets no bars
  const charted = shown.map((e, i) => ({ e, i })).filter(({ i }) => [...per[i].values()].some((r) => typeof r[metric] === 'number'));
  const data = top.slice(0, 10).map((n) => ({ name: short(n), ...Object.fromEntries(charted.map(({ e, i }) => [e.label, per[i].get(n)?.[metric] ?? 0])) }));
  const single = shown.length === 1;
  // the runs read the same tables: queries and bytes go once next to the table, the runs' columns hold what differs,
  // and a run without the picked metric (the original window has no read time) gets no column
  const shared = !single && sameBytes && metric !== 'bytes';
  const cols = metric === 'bytes' ? shown.map((e, i) => ({ e, i })) : charted;
  const dropped = shown.filter((_, i) => !cols.some((c) => c.i === i));
  const cell = (r: TableRead | undefined, b: TableRead | undefined, i: number) => {
    if (!r) return <span className="text-faint">not read</span>;
    const c = i && b ? change(b.bytes ?? null, r.bytes ?? null, null) : null;
    // read time against the first run that has one (the original window has none)
    const tb = per.find((m) => typeof m.get(r.table)?.read_ms === 'number')?.get(r.table);
    const rt = tb && tb !== r ? change(tb.read_ms ?? null, r.read_ms ?? null, 'lower') : null;
    return (
      <span className="inline-flex flex-col items-end leading-tight">
        {metric === 'bytes' ? (
          <span>
            {fmtBytes(r.bytes)}
            {c?.change !== undefined && Math.abs(c.change) >= 0.01 && <span className="text-[11px] text-fg-2"> {signed(c.change, 'bytes')}</span>}
          </span>
        ) : (
          <span className={metric === 'read_ms' && rt ? `font-medium ${toneOf(rt.better)}` : ''}>
            {typeof r[metric] === 'number' ? fmt(r[metric] as number) : <span className="text-faint">not recorded</span>}
            {metric === 'read_ms' && rt?.change !== undefined && <span className="text-[11px]"> {signed(rt.change, 'ms')}</span>}
          </span>
        )}
        <span className="text-[11px] text-muted">
          {shared ? '' : `${num(r.queries)} q${metric !== 'bytes' ? ` · ${fmtBytes(r.bytes)}` : ''}`}
          {metric !== 'cache_hit_ratio' && (r.cache_hit_ratio !== undefined ? `${shared ? '' : ' · '}cache ${pct(r.cache_hit_ratio)}` : '')}
          {metric !== 'read_ms' && r.read_ms !== undefined && r.read_ms !== null && (
            <>
              {' · '}
              <span className={rt ? toneOf(rt.better) : ''}>read {fmtTime(r.read_ms)}</span>
            </>
          )}
        </span>
      </span>
    );
  };
  const bar = (share?: number) => (
    <span className="inline-flex items-center gap-1.5">
      <span className="inline-block h-1.5 w-16 rounded bg-surface-2 overflow-hidden align-middle">
        <span className="block h-full bg-accent" style={{ width: `${Math.round((share || 0) * 100)}%` }} />
      </span>
      {pct(share)}
    </span>
  );
  return (
    <Card
      title="Data read per source"
      hint={`${single ? 'the tables read most, and how much of them came from the file system cache' : cols.length > 1 ? `per ${by}, against ${shortLabel(cols[0].e, entries)}` : `per ${by}, largest first`}${common ? ` · in ${common}` : ''}`}
      actions={
        <div className="flex flex-wrap gap-2">
          <Select aria-label="Metric" value={metric} onChange={(e) => setMetric(e.target.value as TableMetric)}>
            {(Object.keys(TABLE_METRICS) as TableMetric[]).map((k) => (
              <option key={k} value={k}>
                {TABLE_METRICS[k][0]}
              </option>
            ))}
          </Select>
          <Select aria-label="Group by" value={by} onChange={(e) => setBy(e.target.value as Rollup)}>
            <option value="table">per table</option>
            <option value="schema">per schema</option>
            <option value="catalog">per catalog</option>
          </Select>
        </div>
      }
    >
      {charted.length > 1 && <KeyRow items={charted.map(({ e }) => ({ name: shortLabel(e, entries), color: runColor(chart, e.color) }))} />}
      <div style={{ height: 40 + data.length * (single ? 26 : 16 + shown.length * 10) }}>
        <ResponsiveContainer width="100%" height="100%">
          <BarChart layout="vertical" data={data} margin={{ top: 4, right: 12, bottom: 4, left: 0 }} barCategoryGap={4}>
            <CartesianGrid stroke={chart.grid} strokeDasharray="3 3" horizontal={false} />
            <XAxis type="number" tick={chart.tick} stroke={chart.axis} tickFormatter={(v) => (v === 0 ? "0" : compact(fmt(v)))} domain={metric === 'cache_hit_ratio' ? [0, 1] : undefined} />
            <YAxis type="category" dataKey="name" tick={chart.tick} stroke={chart.axis} width={common ? 110 : 200} />
            <Tooltip contentStyle={chart.tooltip} labelStyle={chart.tooltipLabel} itemStyle={chart.tooltipItem} formatter={(v: number) => fmt(v)} />
            {charted.map(({ e }) => (
              <Bar key={e.key} dataKey={e.label} name={e.label} fill={runColor(chart, e.color)} isAnimationActive={false} radius={[0, 3, 3, 0]} />
            ))}
          </BarChart>
        </ResponsiveContainer>
      </div>
      {single ? (
        <Table
          head={[by, 'queries', 'data read', 'share', 'rows', 'time reading', 'from cache', 'from storage', 'cache hit', 'p95 wall']}
          rows={top.map((n) => {
            const r = per[0].get(n)!;
            return [
              <code className="font-mono text-[11.5px]" title={n}>{short(n)}</code>,
              num(r.queries),
              fmtBytes(r.bytes),
              bar(r.share),
              num(r.rows),
              fmtTime(r.read_ms),
              fmtBytes(r.cache_bytes),
              fmtBytes(r.storage_bytes),
              pct(r.cache_hit_ratio),
              fmtTime(r.wall_p95_ms),
            ];
          })}
        />
      ) : (
        <Table
          head={[by, ...(shared ? [cols.length > 1 ? 'read by every run' : 'queries and data read'] : []), ...cols.map(({ e }) => shortLabel(e, entries))]}
          left={shared ? 2 : 1}
          rows={top.map((n) => {
            const any = per.map((m) => m.get(n)).find(Boolean);
            return [
              <code className="font-mono text-[11.5px]" title={n}>{short(n)}</code>,
              ...(shared ? [<span className="text-fg-2 tabular-nums">{num(any?.queries)} queries · {fmtBytes(any?.bytes)}</span>] : []),
              ...cols.map(({ i }) => cell(per[i].get(n), per[0].get(n), i)),
            ];
          })}
        />
      )}
      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted">
        <span>
          {dropped.some((e) => e.original) ? 'The original window read the same tables; the audit table has no read time per table, so it has no column here. ' : ''}
          {(metric === 'cache_hit_ratio' || single) && 'The cache hit ratio is empty when the catalog reported no file system cache.'}
        </span>
        {names.length > 10 && (
          <button className="text-accent-text hover:underline" onClick={() => setMore(!more)}>
            {more ? 'Top 10' : `All ${Math.min(names.length, 40)}`}
          </button>
        )}
      </div>
    </Card>
  );
}

/** A Trino query id without the parts every row shares: 20261213_190244_00261_nxare reads 19:02:44 #261. */
const queryName = (id: string) => {
  const m = /^\d{8}_(\d\d)(\d\d)(\d\d)_(\d+)_\w+$/.exec(id);
  return m ? `${m[1]}:${m[2]}:${m[3]} #${Number(m[4])}` : shortId(id, 28);
};
const DRILL_LISTS: Array<[keyof LevelQueries, string]> = [
  ['slowest', 'Slowest'],
  ['longest_queued', 'Longest in queue'],
  ['most_input', 'Most data read'],
  ['most_cpu', 'Most CPU'],
  ['failed', 'Failed'],
  ['slower_than_original', 'Slower than originally'],
];
const DRILL_GROUPS: Array<[keyof LevelQueries, string]> = [
  ['by_resource_group', 'By resource group'],
  ['by_source', 'By source'],
  ['by_user', 'By user'],
  ['by_sql_group', 'By SQL group'],
  ['by_status', 'By status'],
];

/** The queries of one level to look into, for one run at a time. Every query is in events.csv. */
function DrillDown({ entries, level }: { entries: Entry[]; level: string }) {
  // the run with the slowest p95 opens first: that is usually the one to look into
  const worst = [...entries].sort((a, b) => (pathNum(b.levels.find((l) => l.name === level), 'summary.wall_ms.p95') ?? 0) - (pathNum(a.levels.find((l) => l.name === level), 'summary.wall_ms.p95') ?? 0))[0];
  const [runKey, setRun] = useState(worst.key);
  const [view, setView] = useState<keyof LevelQueries>('slowest');
  const e = entries.find((x) => x.key === runKey) || entries[0];
  const q = e.levels.find((l) => l.name === level)?.queries || {};
  const isGroup = DRILL_GROUPS.some(([k]) => k === view);
  const [sortPick, setSort] = useState<'list' | 'wall' | 'queued' | 'execution' | null>(null);
  // a list opens sorted by the column it is named for, so the arrow says what "slowest" means
  const sort = sortPick ?? (view === 'slowest' ? 'wall' : view === 'longest_queued' ? 'queued' : 'list');
  const exec = (r: DrillQuery) => (r.wall_ms !== undefined ? r.wall_ms - (r.queued_ms || 0) : undefined);
  const listed = (q[view] || []) as Array<DrillQuery | DrillGroup>;
  const rows = isGroup || sort === 'list'
    ? listed
    : [...(listed as DrillQuery[])].sort((a, b) => {
        const v = (r: DrillQuery) => (sort === 'execution' ? exec(r) : sort === 'wall' ? r.wall_ms : r.queued_ms) ?? -1;
        return v(b) - v(a);
      });
  const allOk = !isGroup && (rows as DrillQuery[]).every((r) => !r.status || r.status === 'ok');
  const anyOrig = !isGroup && (rows as DrillQuery[]).some((r) => r.orig_wall_ms !== undefined);
  const sortHead = (k: 'wall' | 'queued' | 'execution', label: string) => (
    <button className={`hover:underline ${sort === k ? 'text-fg font-semibold' : ''}`} onClick={() => setSort(sort === k ? 'list' : k)} title={`Sort by ${label}`}>
      {label}{sort === k ? ' ↓' : ''}
    </button>
  );
  return (
    <Card
      title="Drill down"
      hint={`at ${levelName(level)}; every query is in events.csv`}
      actions={
        <div className="flex flex-wrap gap-2">
          {entries.length > 1 && (
            <Select aria-label="Run" value={e.key} onChange={(ev) => setRun(ev.target.value)}>
              {entries.map((x) => (
                <option key={x.key} value={x.key}>
                  {x.label}
                </option>
              ))}
            </Select>
          )}
          <Select aria-label="View" value={view} onChange={(ev) => { setView(ev.target.value as keyof LevelQueries); setSort(null); }}>
            {[...DRILL_LISTS, ...DRILL_GROUPS].map(([k, label]) => (
              <option key={k} value={k}>
                {label}
              </option>
            ))}
          </Select>
        </div>
      }
    >
      {!rows.length ? (
        <p className="text-xs text-muted">Nothing to show.</p>
      ) : isGroup ? (
        <Table
          head={['name', 'queries', 'failed', 'wall p50 / p95', 'queued p95', 'CPU', 'data read', 'cache hit']}
          rows={(rows as DrillGroup[]).map((g) => [
            <code className="font-mono">{g.name}</code>,
            num(g.queries),
            g.failed ? <span className="text-warn">{num(g.failed)} ({pct(g.failed / g.queries)})</span> : '0',
            `${fmtTime(g.wall_p50_ms)} / ${fmtTime(g.wall_p95_ms)}`,
            fmtTime(g.queued_p95_ms),
            fmtTime(g.cpu_ms),
            fmtBytes(g.input_bytes),
            pct(g.cache_hit_ratio),
          ])}
        />
      ) : (
        <Table
          left={3}
          head={['query', 'group', 'source', 'started at', ...(allOk ? [] : ['status']), sortHead('wall', 'wall'), sortHead('queued', 'queued'), sortHead('execution', 'running'), 'CPU', 'data read', ...(anyOrig ? ['originally', 'vs originally'] : [])]}
          rows={(rows as DrillQuery[]).map((r) => [
            <span className="font-mono text-[11px]" title={[r.key, ...(Array.isArray(r.query_ids) ? r.query_ids : [r.query_ids || ''])].filter(Boolean).join('\n')}>
              {queryName(r.key || '')}
              {r.group && <span className="text-faint"> · {r.group}</span>}
            </span>,
            r.resource_group || '–',
            r.source || r.user || '–',
            `${r.t.toFixed(1)} s`,
            ...(allOk
              ? []
              : [
                  <span className={r.status === 'ok' ? '' : 'text-bad'} title={r.error_name}>
                    {r.status || '–'}
                  </span>,
                ]),
            fmtTime(r.wall_ms),
            fmtTime(r.queued_ms),
            fmtTime(exec(r)),
            fmtTime(r.cpu_ms),
            fmtBytes(r.input_bytes),
            ...(anyOrig
              ? [fmtTime(r.orig_wall_ms), r.wall_ratio !== undefined ? <span className={ratioTone(r.wall_ratio)}>{ratioWords(r.wall_ratio)}</span> : '–']
              : []),
          ])}
        />
      )}
    </Card>
  );
}

/** A query's time against its original time: faster (green) or clearly slower (red). */
function ratioTone(r?: number | null): string {
  if (r === null || r === undefined) return '';
  return r <= 0.95 ? 'text-good' : r >= 1.05 ? 'text-bad' : 'text-fg-2';
}

function limitsText(lim?: Record<string, string | number>): string {
  if (!lim || !Object.keys(lim).length) return '–';
  const parts = [];
  if (lim.hardConcurrencyLimit !== undefined) parts.push(`run ≤${lim.hardConcurrencyLimit}`);
  if (lim.maxQueued !== undefined) parts.push(`queue ≤${lim.maxQueued}`);
  const mem = lim.softMemoryLimit || (lim.softMemoryLimitBytes ? fmtBytes(Number(lim.softMemoryLimitBytes)) : null);
  if (mem) parts.push(`mem ${mem}`);
  if (lim.schedulingPolicy) parts.push(String(lim.schedulingPolicy).toLowerCase());
  return parts.join(', ');
}
