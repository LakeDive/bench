import { Fragment, useEffect, useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { AlertTriangle, ArrowDownUp, Check, CheckCircle2, ChevronDown, ChevronRight, Columns2, Copy, Download, History, Link2 } from 'lucide-react';
import { RawResult, RunSummary, SiteMeta } from '../types';
import { useJson } from '../utils';
import {
  aggregateMetric,
  availableMetrics,
  changeRatio,
  CORE_METRIC_KEYS,
  CoreMetricKey,
  fmtChange,
  fmtCiRange,
  fmtMetricValue,
  fmtTimes,
  geomean,
  getMetricDef,
  indexQueries,
  isProblem,
  METRICS,
  MetricKey,
  metricValue,
  queryOrder,
  ratioCi,
  sqlFor,
  tintStyle,
  toneClass,
} from '../metrics';
import { copyText, downloadCsv, usePageTitle } from '../export';
import { ChangeChart } from '../components/ChangeChart';
import { ScatterCompareChart } from '../components/ScatterCompareChart';
import { QueryDetail } from '../components/QueryDetail';
import { computeConfigDiff, ConfigDiffPanel, MetricPicker } from '../components/RunMetaPanels';
import { RunCombobox } from '../components/RunCombobox';
import { computeTagImpacts, TagBreakdown } from '../components/TagBreakdown';

type SortKey = 'query' | 'a' | 'b' | 'change' | 'abs';

function Side({
  tag,
  tone,
  runs,
  run,
  cfg,
  onRun,
  onCfg,
}: {
  tag: string;
  tone: string;
  runs: RunSummary[];
  run?: RunSummary;
  cfg: string;
  onRun: (id: string) => void;
  onCfg: (id: string) => void;
}) {
  return (
    <div className="flex flex-col sm:flex-row sm:items-center gap-2 min-w-0">
      <span className={`shrink-0 w-7 h-7 rounded-lg flex items-center justify-center text-xs font-extrabold ${tone}`}>{tag}</span>
      <RunCombobox runs={runs} value={run} onChange={onRun} ariaLabel={`Run ${tag}`} />
      <select
        value={cfg}
        onChange={(e) => onCfg(e.target.value)}
        className="sm:w-64 min-w-0 px-3 py-2 rounded-lg bg-slate-950 border border-slate-800 text-xs font-semibold text-slate-100"
        aria-label={`Configuration ${tag}`}
      >
        {(run?.configs || []).map((c) => (
          <option key={c.id} value={c.id}>
            {c.id}
            {c.failed ? ` · ${c.failed} failed` : ''}
          </option>
        ))}
      </select>
    </div>
  );
}

export function ComparePage() {
  const { data: runs, loading: runsLoading } = useJson<RunSummary[]>('/data/runs.json', []);
  const { data: meta } = useJson<SiteMeta | null>('/data/meta.json', null);
  const [params, setParams] = useSearchParams();
  const [qFilter, setQFilter] = useState('');
  const [onlyChanged, setOnlyChanged] = useState(false);
  const [onlyCompat, setOnlyCompat] = useState(false);
  const [selectedTag, setSelectedTag] = useState('all');
  const [chartView, setChartView] = useState<'bar' | 'scatter'>('bar');
  const [sort, setSort] = useState<{ key: SortKey; desc: boolean }>({ key: 'query', desc: false });
  const [chartSorted, setChartSorted] = useState(false);
  const [copied, setCopied] = useState<'md' | 'link' | null>(null);

  // The URL is the only state for the selection, so every view is shareable and back/forward work.
  // Supports both published run IDs and unlisted tokens prefixed with `u:<token>`.
  const byId = useMemo(() => new Map(runs.map((r) => [r.run_id, r])), [runs]);
  const rawA = params.get('a') || '';
  const rawB = params.get('b') || '';
  const unlistedTokenA = rawA.startsWith('u:') ? rawA.slice(2) : null;
  const unlistedTokenB = rawB.startsWith('u:') ? rawB.slice(2) : null;

  const sumA = unlistedTokenA ? undefined : byId.get(rawA) || runs[0];
  const sumB = unlistedTokenB
    ? undefined
    : byId.get(rawB) ||
      (sumA && sumA.configs.length > 1 ? sumA : runs.find((r) => r.run_id !== sumA?.run_id) || sumA);

  const basePathA = unlistedTokenA ? `/u/${encodeURIComponent(unlistedTokenA)}` : sumA ? `/runs/${encodeURIComponent(sumA.run_id)}` : null;
  const basePathB = unlistedTokenB ? `/u/${encodeURIComponent(unlistedTokenB)}` : sumB ? `/runs/${encodeURIComponent(sumB.run_id)}` : null;

  const { data: resA, loading: loadA, error: errA } = useJson<RawResult | null>(
    basePathA ? `${basePathA}/result.json` : null,
    null,
  );
  const { data: resB, loading: loadB, error: errB } = useJson<RawResult | null>(
    basePathB ? `${basePathB}/result.json` : null,
    null,
  );
  const readyA = !loadA && resA && (unlistedTokenA || resA.run_id === sumA?.run_id) ? resA : null;
  const readyB = !loadB && resB && (unlistedTokenB || resB.run_id === sumB?.run_id) ? resB : null;

  // Prevent search engines from indexing comparisons that include unlisted runs
  useEffect(() => {
    if (!unlistedTokenA && !unlistedTokenB) return;
    const tag = document.createElement('meta');
    tag.name = 'robots';
    tag.content = 'noindex, nofollow';
    document.head.appendChild(tag);
    return () => {
      document.head.removeChild(tag);
    };
  }, [unlistedTokenA, unlistedTokenB]);

  const cfgsA = sumA?.configs || (readyA?.configurations || []).map((c) => ({ id: c.id, failed: 0 }));
  const cfgsB = sumB?.configs || (readyB?.configurations || []).map((c) => ({ id: c.id, failed: 0 }));
  const cfgA = cfgsA.some((c) => c.id === params.get('ca')) ? params.get('ca')! : cfgsA[0]?.id || '';
  const sameSelection = Boolean((unlistedTokenA && unlistedTokenA === unlistedTokenB) || (!unlistedTokenA && !unlistedTokenB && sumB && sumB.run_id === sumA?.run_id));
  const cfgB = cfgsB.some((c) => c.id === params.get('cb'))
    ? params.get('cb')!
    : sameSelection && cfgsB.length > 1
      ? cfgsB[cfgsB.length - 1].id
      : cfgsB[0]?.id || '';

  const rawMetric = params.get('m') || 'wall';
  const open = params.get('q') || null;
  usePageTitle(cfgA && cfgB ? `${cfgA} vs ${cfgB}` : 'Compare');

  const availMetrics = useMemo(() => availableMetrics(readyA, readyB), [readyA, readyB]);
  const metric: MetricKey = availMetrics.some((m) => m.key === rawMetric) ? rawMetric : 'wall';
  const metricDef = getMetricDef(metric);

  const selKeyA = unlistedTokenA ? `u:${unlistedTokenA}` : sumA?.run_id || '';
  const selKeyB = unlistedTokenB ? `u:${unlistedTokenB}` : sumB?.run_id || '';

  const update = (patch: Record<string, string | null>) => {
    const next: Record<string, string> = {};
    const keepM = readyA && readyB ? metric : rawMetric;
    const cur = { a: selKeyA, ca: cfgA, b: selKeyB, cb: cfgB, m: keepM, q: open || '', ...patch };
    for (const [k, v] of Object.entries(cur)) if (v) next[k] = v;
    setParams(next, { replace: true });
  };
  const setOpen = (q: string | null) => update({ q });

  useEffect(() => {
    setSelectedTag('all');
  }, [readyA?.benchmark?.name]);

  useEffect(() => {
    if (!readyA || !readyB || !open) return;
    const t = setTimeout(() => document.getElementById(`row-${open}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' }), 80);
    return () => clearTimeout(t);
  }, [readyA, readyB, open]);

  const rows = useMemo(() => {
    if (!readyA || !readyB) return [];
    const mA = indexQueries(readyA).get(cfgA) || new Map();
    const mB = indexQueries(readyB).get(cfgB) || new Map();
    return [...new Set([...mA.keys(), ...mB.keys()])].sort(queryOrder).map((q) => {
      const ea = mA.get(q);
      const eb = mB.get(q);
      const bad = isProblem(ea) || isProblem(eb) || !ea || !eb;
      const val = {} as Record<CoreMetricKey, { a: number | null; b: number | null; r: number | null }>;
      for (const m of CORE_METRIC_KEYS) {
        const a = metricValue(ea, m);
        const b = metricValue(eb, m);
        val[m] = { a, b, r: bad ? null : changeRatio(a, b) };
      }
      const curA = metricValue(ea, metric);
      const curB = metricValue(eb, metric);
      const curCi = bad ? null : ratioCi(ea, eb, metric);
      return {
        query: q,
        ea,
        eb,
        val,
        cur: { a: curA, b: curB, r: bad ? null : curCi?.ratio ?? changeRatio(curA, curB), ci: curCi },
        plan_changed: Boolean(ea?.plan_hash && eb?.plan_hash && ea.plan_hash !== eb.plan_hash),
        problem: bad,
      };
    });
  }, [readyA, readyB, cfgA, cfgB, metric]);

  const stats = useMemo(() => {
    const out = {} as Record<CoreMetricKey, { gm: number | null; a: number; b: number; n: number }>;
    for (const m of CORE_METRIC_KEYS) {
      const both = rows.filter((r) => r.val[m].r != null);
      out[m] = {
        gm: geomean(both.map((r) => r.val[m].r)),
        a: aggregateMetric(both.map((r) => r.val[m].a), m),
        b: aggregateMetric(both.map((r) => r.val[m].b), m),
        n: both.length,
      };
    }
    const rs = rows.map((r) => r.cur.r);
    return {
      byMetric: out,
      faster: rs.filter((r) => r != null && r <= 0.95).length,
      slower: rs.filter((r) => r != null && r >= 1.05).length,
      plans: rows.filter((r) => r.plan_changed).length,
      problems: rows.filter((r) => r.problem).length,
    };
  }, [rows]);

  const runsForB = useMemo(() => {
    if (!onlyCompat || !sumA) return runs;
    return runs.filter(
      (r) =>
        r.benchmark_id === sumA.benchmark_id &&
        String(r.scale_factor) === String(sumA.scale_factor) &&
        r.fingerprint === sumA.fingerprint,
    );
  }, [runs, onlyCompat, sumA]);

  const queryMeta = readyA?.benchmark?.name ? meta?.benchmarks?.[readyA.benchmark.name]?.queries : undefined;

  const tagImpacts = useMemo(
    () =>
      computeTagImpacts(
        rows.map((r) => ({ query: r.query, ratio: r.cur.r })),
        queryMeta,
      ),
    [rows, queryMeta],
  );

  const filtered = useMemo(() => {
    const term = qFilter.trim().toLowerCase();
    const xs = rows.filter((r) => {
      if (term && !r.query.toLowerCase().includes(term)) return false;
      if (selectedTag !== 'all' && !(queryMeta?.[r.query]?.tags || []).includes(selectedTag)) return false;
      if (onlyChanged && !(r.plan_changed || r.problem || (r.cur.r != null && Math.abs(r.cur.r - 1) >= 0.05))) return false;
      return true;
    });
    const key = (r: (typeof rows)[number]): number | string => {
      if (sort.key === 'query') return r.query;
      const v = r.cur;
      if (sort.key === 'abs') return v.a != null && v.b != null ? v.b - v.a : Number.NEGATIVE_INFINITY;
      const x = sort.key === 'a' ? v.a : sort.key === 'b' ? v.b : v.r;
      return x == null ? Number.NEGATIVE_INFINITY : x;
    };
    xs.sort((p, q) => {
      const a = key(p);
      const b = key(q);
      const c = typeof a === 'string' ? queryOrder(a, b as string) : a === b ? 0 : (a as number) - (b as number);
      return sort.desc ? -c : c;
    });
    return xs;
  }, [rows, qFilter, selectedTag, queryMeta, onlyChanged, sort]);

  const chartPoints = useMemo(() => {
    const pts = rows.map((r) => ({ query: r.query, ratio: r.cur.r, ci: r.cur.ci, a: r.cur.a, b: r.cur.b }));
    if (chartSorted) pts.sort((p, q) => (p.ratio ?? 1) - (q.ratio ?? 1));
    return pts;
  }, [rows, chartSorted]);

  const configDiffRows = useMemo(() => {
    if (!readyA || !readyB) return [];
    const ca = readyA.configurations.find((c) => c.id === cfgA);
    const cb = readyB.configurations.find((c) => c.id === cfgB);
    return computeConfigDiff([
      { label: `A · ${cfgA}`, cfg: ca },
      { label: `B · ${cfgB}`, cfg: cb },
    ]);
  }, [readyA, readyB, cfgA, cfgB]);

  const sameMachine = readyA && readyB && readyA.machine?.fingerprint === readyB.machine?.fingerprint;
  const sameBench =
    readyA &&
    readyB &&
    readyA.benchmark?.name === readyB.benchmark?.name &&
    String(readyA.benchmark?.scale_factor) === String(readyB.benchmark?.scale_factor);
  const labelA = `A · ${cfgA}`;
  const labelB = `B · ${cfgB}`;
  const fmt = (v?: number | null) => fmtMetricValue(metric, v);

  const toggleSort = (key: SortKey) =>
    setSort((s) => (s.key === key ? { key, desc: !s.desc } : { key, desc: key !== 'query' }));
  const sortMark = (key: SortKey) => (sort.key === key ? (sort.desc ? ' ↓' : ' ↑') : '');

  const handleCopyMarkdown = async () => {
    if (!readyA || !readyB) return;
    const lines = [
      `### LakeDive Bench Comparison: \`${cfgB}\` vs \`${cfgA}\``,
      `${readyA.benchmark?.title || readyA.benchmark?.name} SF${readyA.benchmark?.scale_factor} · ${readyA.machine?.profile || readyA.machine?.display || ''}`,
      '',
      '| Metric | A | B | Change (geomean) |',
      '|---|---:|---:|---:|',
      ...CORE_METRIC_KEYS.map((m) => {
        const s = stats.byMetric[m];
        return `| ${METRICS[m].label} | ${METRICS[m].fmt(s.a)} | ${METRICS[m].fmt(s.b)} | ${fmtChange(s.gm)} |`;
      }),
      '',
      `Better (≥5%): **${stats.faster}** · Worse (≥5%): **${stats.slower}** · Plan changes: **${stats.plans}** · Problems: **${stats.problems}**`,
      '',
      `Compare link: ${window.location.href}`,
    ];
    if (await copyText(lines.join('\n'))) {
      setCopied('md');
      setTimeout(() => setCopied(null), 2000);
    }
  };

  const handleCopyLink = async () => {
    if (await copyText(window.location.href)) {
      setCopied('link');
      setTimeout(() => setCopied(null), 2000);
    }
  };

  const handleExportCsv = () => {
    const headers = ['query', `a_${metric}`, `b_${metric}`, `${metric}_ratio`, 'cpu_ratio', 'input_ratio', 'mem_ratio', 'plan_changed'];
    const csvRows = rows.map((r) => [
      r.query,
      r.cur.a,
      r.cur.b,
      r.cur.r != null ? Number(r.cur.r.toFixed(4)) : null,
      r.val.cpu.r != null ? Number(r.val.cpu.r.toFixed(4)) : null,
      r.val.input.r != null ? Number(r.val.input.r.toFixed(4)) : null,
      r.val.mem.r != null ? Number(r.val.mem.r.toFixed(4)) : null,
      r.plan_changed ? 'yes' : 'no',
    ]);
    downloadCsv(`compare-${cfgA}-vs-${cfgB}-${metric}.csv`, headers, csvRows);
  };

  if (runsLoading) return <div className="p-12 text-center text-slate-400">Loading runs…</div>;
  if (!runs.length && !unlistedTokenA && !unlistedTokenB) return <div className="p-12 text-center text-slate-400">No published runs yet.</div>;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-extrabold text-white flex items-center gap-2.5">
            <Columns2 className="w-6 h-6 text-sky-400" />
            Compare
          </h1>
          <p className="text-sm text-slate-400 mt-1">
            Pick a configuration A and a configuration B, from the same run or from two runs. Changes are B relative to A.
          </p>
        </div>
        {readyA && readyB && (
          <div className="flex flex-wrap items-center gap-2">
            <button
              onClick={handleCopyMarkdown}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-slate-900 border border-slate-800 text-slate-200 hover:border-sky-500/40"
              title="Copy PR-ready Markdown table"
            >
              {copied === 'md' ? <Check className="w-3.5 h-3.5 text-teal-300" /> : <Copy className="w-3.5 h-3.5 text-sky-400" />}
              {copied === 'md' ? 'Copied MD' : 'Copy MD'}
            </button>
            <button
              onClick={handleExportCsv}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-slate-900 border border-slate-800 text-slate-200 hover:border-sky-500/40"
              title="Download per-query comparison as CSV"
            >
              <Download className="w-3.5 h-3.5 text-sky-400" /> CSV
            </button>
            <button
              onClick={handleCopyLink}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-slate-900 border border-slate-800 text-slate-200 hover:border-sky-500/40"
              title="Copy shareable link"
            >
              {copied === 'link' ? <Check className="w-3.5 h-3.5 text-teal-300" /> : <Link2 className="w-3.5 h-3.5 text-sky-400" />}
              {copied === 'link' ? 'Copied' : 'Share'}
            </button>
          </div>
        )}
      </div>

      {/* Selection */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/75 p-4 space-y-2.5">
        <div className="flex gap-3 items-center">
          <div className="flex-1 min-w-0 space-y-2">
            <Side
              tag="A"
              tone="bg-slate-700 text-slate-100"
              runs={runs}
              run={
                sumA ||
                (readyA
                  ? ({
                      run_id: selKeyA,
                      name: `${readyA.name} (unlisted)`,
                      benchmark: readyA.benchmark.title,
                      benchmark_id: readyA.benchmark.name,
                      scale_factor: readyA.benchmark.scale_factor,
                      layout: readyA.benchmark.layout,
                      started_at: readyA.started_at,
                      verified: true,
                      configs: cfgsA,
                    } as RunSummary)
                  : undefined)
              }
              cfg={cfgA}
              onRun={(id) => update({ a: id, ca: null })}
              onCfg={(id) => update({ ca: id })}
            />
            <Side
              tag="B"
              tone="bg-sky-500 text-slate-950"
              runs={runsForB}
              run={
                sumB ||
                (readyB
                  ? ({
                      run_id: selKeyB,
                      name: `${readyB.name} (unlisted)`,
                      benchmark: readyB.benchmark.title,
                      benchmark_id: readyB.benchmark.name,
                      scale_factor: readyB.benchmark.scale_factor,
                      layout: readyB.benchmark.layout,
                      started_at: readyB.started_at,
                      verified: true,
                      configs: cfgsB,
                    } as RunSummary)
                  : undefined)
              }
              cfg={cfgB}
              onRun={(id) => update({ b: id, cb: null })}
              onCfg={(id) => update({ cb: id })}
            />
          </div>
          <button
            onClick={() => update({ a: selKeyB || null, ca: cfgB, b: selKeyA || null, cb: cfgA })}
            title="Swap A and B"
            className="shrink-0 p-2 rounded-lg bg-slate-800 text-slate-300 hover:bg-slate-700 hover:text-white"
          >
            <ArrowDownUp className="w-4 h-4" />
          </button>
        </div>
        <label className="inline-flex items-center gap-1.5 text-xs text-slate-400 cursor-pointer">
          <input
            type="checkbox"
            checked={onlyCompat}
            onChange={(e) => {
              const checked = e.target.checked;
              setOnlyCompat(checked);
              if (checked && sumA) {
                const compat = runs.filter(
                  (r) =>
                    r.benchmark_id === sumA.benchmark_id &&
                    String(r.scale_factor) === String(sumA.scale_factor) &&
                    r.fingerprint === sumA.fingerprint,
                );
                if (compat.length && !compat.some((r) => r.run_id === sumB?.run_id)) {
                  const pick = compat.find((r) => r.run_id !== sumA.run_id) || compat[0];
                  update({ b: pick.run_id, cb: null });
                }
              }
            }}
            className="accent-sky-400"
          />
          Limit Side B to runs compatible with Side A (same benchmark, SF &amp; machine)
        </label>
      </div>

      {(errA || errB) && (
        <div className="rounded-xl border border-rose-500/30 bg-rose-950/30 px-4 py-3 text-xs text-rose-200">
          Could not load {errA ? 'run A' : 'run B'}: {errA || errB}
        </div>
      )}
      {(loadA || loadB) && !(readyA && readyB) && <div className="p-8 text-center text-slate-400 text-sm">Loading results…</div>}

      {readyA && readyB && (
        <>
          {cfgA === cfgB && readyA.run_id === readyB.run_id && (
            <div className="rounded-xl px-4 py-3 text-xs border bg-slate-800/50 border-slate-700 text-slate-300">
              A and B are the same configuration. Pick a different configuration for B.
            </div>
          )}
          <div
            className={`rounded-xl px-4 py-2.5 text-xs flex items-center gap-2.5 border ${
              sameMachine && sameBench
                ? 'bg-teal-500/5 border-teal-400/20 text-teal-200'
                : 'bg-amber-500/10 border-amber-400/25 text-amber-200'
            }`}
          >
            {sameMachine && sameBench ? (
              <>
                <CheckCircle2 className="w-4 h-4 shrink-0" />
                <span>
                  Comparable: same benchmark (
                  <Link
                    to={`/benchmarks/${encodeURIComponent(readyA.benchmark?.name || '')}`}
                    className="underline decoration-teal-400/50 hover:text-white"
                  >
                    {readyA.benchmark?.title}
                  </Link>{' '}
                  SF{readyA.benchmark?.scale_factor}) on the same machine class (
                  {readyA.machine?.profile || readyA.machine?.display}).
                </span>
              </>
            ) : (
              <>
                <AlertTriangle className="w-4 h-4 shrink-0" />
                <span>
                  {!sameBench ? 'Different benchmark or scale factor' : 'Different machine class'}: wall times are not
                  comparable. CPU time, input bytes and plans still say something.
                </span>
              </>
            )}
          </div>

          {/* Totals */}
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
            {CORE_METRIC_KEYS.map((m) => {
              const s = stats.byMetric[m];
              return (
                <button
                  key={m}
                  onClick={() => update({ m })}
                  className={`text-left rounded-xl border p-4 transition ${
                    metric === m ? 'border-sky-400/50 bg-sky-500/10' : 'border-slate-800 bg-slate-900/75 hover:border-slate-600'
                  }`}
                >
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">{METRICS[m].label}</div>
                  <div className={`text-2xl font-extrabold mt-1 ${toneClass(s.gm)}`}>{fmtChange(s.gm)}</div>
                  <div className="text-[11px] text-slate-400 mt-0.5">{fmtTimes(s.gm, m) || 'no data'} (geomean)</div>
                  <div className="text-[11px] text-slate-500 mt-1 font-mono">
                    {METRICS[m].fmt(s.a)} → {METRICS[m].fmt(s.b)}
                  </div>
                </button>
              );
            })}
          </div>

          {availMetrics.length > CORE_METRIC_KEYS.length && (
            <MetricPicker metrics={availMetrics} value={metric} onChange={(m) => update({ m })} />
          )}

          {/* Chart */}
          <div className="rounded-2xl border border-slate-800 bg-slate-900/75 p-5">
            <div className="flex flex-wrap items-center justify-between gap-3 mb-3">
              <div>
                <h3 className="font-bold text-sm text-white">
                  {chartView === 'bar'
                    ? `${metricDef.label} change per query`
                    : `${metricDef.label}: A vs B (log-log scatter)`}
                </h3>
                <div className="text-[11px] text-slate-500 mt-0.5">
                  {chartView === 'bar'
                    ? 'Below zero: B is better. Log scale, so 2x better and 2x worse are the same length. Click a bar for details.'
                    : 'Below the diagonal: B is faster/smaller. Click a dot to inspect that query.'}
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-3 text-xs">
                <span className="text-teal-300">{stats.faster} better</span>
                <span className="text-rose-400">{stats.slower} worse</span>
                <span className="text-amber-300">{stats.plans} plan changes</span>
                {stats.problems > 0 && <span className="text-rose-300">{stats.problems} with problems</span>}
                <div className="inline-flex rounded-lg bg-slate-950 border border-slate-800 p-0.5">
                  <button
                    type="button"
                    onClick={() => setChartView('bar')}
                    className={`px-2 py-0.5 rounded font-semibold ${
                      chartView === 'bar' ? 'bg-sky-500/20 text-sky-200' : 'text-slate-400 hover:text-slate-200'
                    }`}
                  >
                    Bars
                  </button>
                  <button
                    type="button"
                    onClick={() => setChartView('scatter')}
                    className={`px-2 py-0.5 rounded font-semibold ${
                      chartView === 'scatter' ? 'bg-sky-500/20 text-sky-200' : 'text-slate-400 hover:text-slate-200'
                    }`}
                  >
                    Scatter
                  </button>
                </div>
                {chartView === 'bar' && (
                  <label className="inline-flex items-center gap-1.5 text-slate-300 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={chartSorted}
                      onChange={(e) => setChartSorted(e.target.checked)}
                      className="accent-sky-400"
                    />
                    Sort by change
                  </label>
                )}
              </div>
            </div>
            {chartView === 'bar' ? (
              <ChangeChart
                points={chartPoints}
                metric={metric}
                labelA={labelA}
                labelB={labelB}
                onSelect={(q) => {
                  setOpen(q);
                  setQFilter('');
                  setSelectedTag('all');
                  setOnlyChanged(false);
                }}
              />
            ) : (
              <ScatterCompareChart
                points={chartPoints}
                metric={metric}
                labelA={labelA}
                labelB={labelB}
                onSelect={(q) => {
                  setOpen(q);
                  setQFilter('');
                  setSelectedTag('all');
                  setOnlyChanged(false);
                }}
              />
            )}
          </div>

          <TagBreakdown
            items={tagImpacts}
            selected={selectedTag}
            onSelect={setSelectedTag}
            descriptions={meta?.tags}
          />

          {/* Table */}
          <div className="space-y-3">
            <div className="flex flex-wrap items-center gap-3">
              <input
                type="search"
                value={qFilter}
                onChange={(e) => setQFilter(e.target.value)}
                placeholder="Filter query id…"
                className="px-3 py-1.5 rounded-lg bg-slate-900 border border-slate-800 text-xs text-slate-100"
              />
              <label className="inline-flex items-center gap-1.5 text-xs text-slate-300 cursor-pointer">
                <input type="checkbox" checked={onlyChanged} onChange={(e) => setOnlyChanged(e.target.checked)} className="accent-sky-400" />
                Only changes (≥5%, plan or problems)
              </label>
              <span className="text-xs text-slate-500 ml-auto">
                {filtered.length} of {rows.length} queries · click a row for every metric and the SQL
              </span>
            </div>

            <div className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-900/75">
              <table className="w-full text-left text-xs">
                <thead className="bg-slate-950/70 text-slate-400 border-b border-slate-800 select-none">
                  <tr>
                    <th className="px-3 py-2.5 cursor-pointer hover:text-white" onClick={() => toggleSort('query')}>
                      Query{sortMark('query')}
                    </th>
                    <th className="px-3 py-2.5 text-right cursor-pointer hover:text-white" onClick={() => toggleSort('a')}>
                      A {metricDef.short}
                      {sortMark('a')}
                    </th>
                    <th className="px-3 py-2.5 text-right cursor-pointer hover:text-white" onClick={() => toggleSort('b')}>
                      B {metricDef.short}
                      {sortMark('b')}
                    </th>
                    <th className="px-3 py-2.5 text-right cursor-pointer hover:text-white" onClick={() => toggleSort('change')}>
                      Change{sortMark('change')}
                    </th>
                    <th className="px-3 py-2.5 text-right cursor-pointer hover:text-white" onClick={() => toggleSort('abs')}>
                      Abs Δ{sortMark('abs')}
                    </th>
                    {CORE_METRIC_KEYS.filter((m) => m !== metric).slice(0, 3).map((m) => (
                      <th key={m} className="px-3 py-2.5 text-right">
                        {METRICS[m].short} Δ
                      </th>
                    ))}
                    <th className="px-3 py-2.5">Notes</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70">
                  {filtered.map((r) => {
                    const v = r.cur;
                    const ciStr = fmtCiRange(v.ci);
                    const absDiff = v.a != null && v.b != null ? v.b - v.a : null;
                    const isOpen = open === r.query;
                    const extraCols = CORE_METRIC_KEYS.filter((m) => m !== metric).slice(0, 3);
                    return (
                      <Fragment key={r.query}>
                        <tr
                          id={`row-${r.query}`}
                          onClick={() => setOpen(isOpen ? null : r.query)}
                          className={`cursor-pointer ${isOpen ? 'bg-slate-800/50' : 'hover:bg-slate-800/30'}`}
                        >
                          <td className="px-3 py-2 font-mono font-semibold text-white whitespace-nowrap">
                            {isOpen ? (
                              <ChevronDown className="inline w-3.5 h-3.5 mr-1 text-slate-500" />
                            ) : (
                              <ChevronRight className="inline w-3.5 h-3.5 mr-1 text-slate-500" />
                            )}
                            {r.query}
                            {readyA.benchmark?.name && (
                              <Link
                                to={`/queries/${encodeURIComponent(readyA.benchmark.name)}/${encodeURIComponent(r.query)}`}
                                onClick={(e) => e.stopPropagation()}
                                title="Release history for this query"
                                className="ml-1.5 inline-flex text-slate-500 hover:text-sky-400 align-middle"
                              >
                                <History className="w-3 h-3" />
                              </Link>
                            )}
                          </td>
                          <td className="px-3 py-2 text-right font-mono text-slate-400">{fmt(v.a)}</td>
                          <td className="px-3 py-2 text-right font-mono text-slate-100">{fmt(v.b)}</td>
                          <td className="px-3 py-2 text-right font-mono font-bold">
                            <span
                              className={`px-1.5 py-0.5 rounded ${toneClass(v.r, v.ci?.significant)}`}
                              style={tintStyle(v.r, v.ci?.significant)}
                            >
                              {fmtChange(v.r)}
                            </span>
                            {ciStr && <div className="text-[10px] font-normal text-slate-500 mt-0.5">{ciStr}</div>}
                          </td>
                          <td className={`px-3 py-2 text-right font-mono whitespace-nowrap ${toneClass(v.r, v.ci?.significant)}`}>
                            {absDiff == null ? '–' : `${absDiff > 0 ? '+' : absDiff < 0 ? '-' : ''}${fmt(Math.abs(absDiff))}`}
                          </td>
                          {extraCols.map((m) => (
                            <td key={m} className={`px-3 py-2 text-right font-mono ${toneClass(r.val[m].r)}`}>
                              {fmtChange(r.val[m].r)}
                            </td>
                          ))}
                          <td className="px-3 py-2 whitespace-nowrap space-x-1">
                            {r.plan_changed && <span className="px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-300">plan</span>}
                            {!r.ea && <span className="px-1.5 py-0.5 rounded bg-slate-800 text-slate-400">only in B</span>}
                            {!r.eb && <span className="px-1.5 py-0.5 rounded bg-slate-800 text-slate-400">only in A</span>}
                            {(isProblem(r.ea) || isProblem(r.eb)) && (
                              <span className="px-1.5 py-0.5 rounded bg-rose-500/15 text-rose-300">failed</span>
                            )}
                          </td>
                        </tr>
                        {isOpen && (
                          <tr className="bg-slate-950/60">
                            <td colSpan={6 + extraCols.length} className="px-5 py-4">
                              <QueryDetail
                                query={r.query}
                                benchmarkId={readyA.benchmark?.name}
                                about={queryMeta?.[r.query]?.about}
                                tags={queryMeta?.[r.query]?.tags}
                                tagDescriptions={meta?.tags}
                                sides={[
                                  { label: labelA, entry: r.ea },
                                  { label: labelB, entry: r.eb },
                                ]}
                                planSides={[
                                  { label: labelA, runId: readyA.run_id, basePath: basePathA || undefined, configId: cfgA, planHash: r.ea?.plan_hash },
                                  { label: labelB, runId: readyB.run_id, basePath: basePathB || undefined, configId: cfgB, planHash: r.eb?.plan_hash },
                                ]}
                                sql={sqlFor(readyB, r.query) || sqlFor(readyA, r.query)}
                              />
                            </td>
                          </tr>
                        )}
                      </Fragment>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>

          <ConfigDiffPanel rows={configDiffRows} columns={[labelA, labelB]} />

          <div className="text-xs text-slate-500 space-x-3">
            <Link to={basePathA || `/runs/${encodeURIComponent(readyA.run_id)}`} className="text-sky-300 hover:underline">
              All configurations of run A
            </Link>
            {selKeyB !== selKeyA && (
              <Link to={basePathB || `/runs/${encodeURIComponent(readyB.run_id)}`} className="text-sky-300 hover:underline">
                All configurations of run B
              </Link>
            )}
          </div>
        </>
      )}
    </div>
  );
}
