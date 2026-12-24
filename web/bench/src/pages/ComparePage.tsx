import { Fragment, KeyboardEvent, useEffect, useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import {
  AlertTriangle,
  ArrowDownUp,
  ArrowLeftRight,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Columns2,
  Copy,
  Download,
  History,
  Link2,
} from 'lucide-react';
import { isLoadKind, RawResult, RunSummary, SiteMeta } from '../types';
import { LoadComparePage } from './LoadComparePage';
import { planChanged, planChanges } from '../planChanges';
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
  toneClass,
} from '../metrics';
import { copyText, downloadCsv, usePageTitle } from '../export';
import { historyHref } from '../releases';
import { ChangeChart } from '../components/ChangeChart';
import { ScatterCompareChart } from '../components/ScatterCompareChart';
import { QueryDetail } from '../components/QueryDetail';
import { computeConfigDiff, ConfigDiffPanel, MetricPicker } from '../components/RunMetaPanels';
import { RunCombobox } from '../components/RunCombobox';
import { computeTagImpacts, TagBreakdown } from '../components/TagBreakdown';
import {
  Badge,
  Button,
  buttonClass,
  Checkbox,
  PageHeader,
  SearchInput,
  SegmentedControl,
  Select,
  shortId,
  SortHeader,
  tableHeadClass,
} from '../ui/controls';
import { SimulatedStorageNotice } from '../components/SimulatedStorageNotice';
import { Delta } from '../ui/Delta';
import { Arrow } from '../ui/Arrow';
import { EmptyState, ErrorState, Skeleton, SkeletonRows } from '../ui/states';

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
    <div className="flex flex-col gap-2 min-w-0">
      <div className="flex items-center gap-2">
        <span className={`shrink-0 w-6 h-6 rounded-md grid place-items-center text-xs font-semibold ${tone}`} aria-hidden>
          {tag}
        </span>
        <span className="text-[13px] font-semibold text-fg">Side {tag}</span>
      </div>
      <div className="flex min-w-0">
        <RunCombobox runs={runs} value={run} onChange={onRun} ariaLabel={`Run ${tag}`} />
      </div>
      <Select
        value={cfg}
        onChange={(e) => onCfg(e.target.value)}
        aria-label={`Configuration ${tag}`}
        title={cfg}
        className="w-full min-w-0"
      >
        {(run?.configs || []).map((c) => (
          <option key={c.id} value={c.id} title={c.id}>
            {shortId(c.id)}
            {c.failed ? ` · ${c.failed} failed` : ''}
          </option>
        ))}
      </Select>
    </div>
  );
}

/** Two benchmark configurations; load tests and replays (a `w=` workload, or a load run as `a`) compare by level. */
export function ComparePage() {
  const { data: runs } = useJson<RunSummary[]>('/data/runs.json', []);
  const [params] = useSearchParams();
  const a = params.get('a') || '';
  const token = a.startsWith('u:') ? a.slice(2) : null;
  const { data: res } = useJson<{ run_config?: { kind?: string } } | null>(token ? `/u/${encodeURIComponent(token)}/result.json` : null, null);
  const kindA = token ? res?.run_config?.kind : runs.find((r) => r.run_id === a)?.kind;
  if (params.get('w') || isLoadKind(kindA)) return <LoadComparePage />;
  return <BenchmarkCompare />;
}

function BenchmarkCompare() {
  const { data: allRuns, loading: runsLoading } = useJson<RunSummary[]>('/data/runs.json', []);
  const runs = useMemo(() => allRuns.filter((r) => !isLoadKind(r.kind)), [allRuns]);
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
        plan_changed: planChanged(ea, eb),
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
      plans: planChanges(rows.map((r) => [r.ea, r.eb])),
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

  const engineA = readyA?.configurations.find((c) => c.id === cfgA)?.engine;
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
      `Better (≥5%): **${stats.faster}** · Worse (≥5%): **${stats.slower}** · Plan changes: **${stats.plans ?? 'plans not captured'}** · Problems: **${stats.problems}**`,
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
      r.plan_changed === null ? 'plans not captured' : r.plan_changed ? 'yes' : 'no',
    ]);
    downloadCsv(`compare-${cfgA}-vs-${cfgB}-${metric}.csv`, headers, csvRows);
  };

  const onRowKey = (e: KeyboardEvent<HTMLElement>, fn: () => void) => {
    if (e.target !== e.currentTarget) return;
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      fn();
    }
  };
  const selectQuery = (q: string) => {
    setOpen(q);
    setQFilter('');
    setSelectedTag('all');
    setOnlyChanged(false);
  };
  const extraCols = CORE_METRIC_KEYS.filter((m) => m !== metric).slice(0, 3);

  if (runsLoading)
    return (
      <div className="space-y-6" aria-busy="true">
        <div className="space-y-2">
          <Skeleton className="h-7 w-40" />
          <Skeleton className="h-4 w-96 max-w-full" />
        </div>
        <div className="ld-card p-4 grid gap-4 md:grid-cols-2">
          {[0, 1].map((i) => (
            <div key={i} className="space-y-2">
              <Skeleton className="h-4 w-16" />
              <Skeleton className="h-9 w-full" />
              <Skeleton className="h-8 w-full" />
            </div>
          ))}
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
          {Array.from({ length: 4 }).map((_, i) => (
            <div key={i} className="ld-card p-4 space-y-2">
              <Skeleton className="h-3 w-20" />
              <Skeleton className="h-7 w-24" />
              <Skeleton className="h-3 w-32" />
            </div>
          ))}
        </div>
      </div>
    );
  if (!runs.length && !unlistedTokenA && !unlistedTokenB)
    return (
      <div className="ld-card">
        <EmptyState title="No published runs yet" icon={<Columns2 className="w-5 h-5" />}>
          Once a benchmark run is published you can compare any two of its configurations here.
        </EmptyState>
      </div>
    );

  const runA =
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
      : undefined);
  const runB =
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
      : undefined);

  return (
    <div className="space-y-6">
      <PageHeader
        icon={<Columns2 />}
        title="Compare"
        description="Pick a configuration A and a configuration B, from the same run or from two runs. Changes are B relative to A."
        actions={
          readyA && readyB ? (
            <>
              <Button variant="secondary" size="sm" onClick={handleCopyMarkdown} title="Copy PR-ready Markdown table">
                {copied === 'md' ? <Check className="w-3.5 h-3.5 text-good" aria-hidden /> : <Copy className="w-3.5 h-3.5" aria-hidden />}
                {copied === 'md' ? 'Copied MD' : 'Copy MD'}
              </Button>
              <Button variant="secondary" size="sm" onClick={handleExportCsv} title="Download per-query comparison as CSV">
                <Download className="w-3.5 h-3.5" aria-hidden /> CSV
              </Button>
              <Button variant="secondary" size="sm" onClick={handleCopyLink} title="Copy shareable link">
                {copied === 'link' ? <Check className="w-3.5 h-3.5 text-good" aria-hidden /> : <Link2 className="w-3.5 h-3.5" aria-hidden />}
                {copied === 'link' ? 'Copied' : 'Share'}
              </Button>
            </>
          ) : undefined
        }
      />

      {/* Selection */}
      <section className="ld-card p-4 space-y-3" aria-label="Selection">
        <div className="grid grid-cols-1 md:grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)] gap-3 md:gap-4 items-stretch">
          <Side
            tag="A"
            tone="bg-raised-2 text-fg ring-1 ring-inset ring-line-strong"
            runs={runs}
            run={runA}
            cfg={cfgA}
            onRun={(id) => update({ a: id, ca: null })}
            onCfg={(id) => update({ ca: id })}
          />
          <div className="flex md:flex-col items-center justify-center gap-2">
            <span className="h-px flex-1 bg-line md:hidden" aria-hidden />
            <button
              type="button"
              onClick={() => update({ a: selKeyB || null, ca: cfgB, b: selKeyA || null, cb: cfgA })}
              title="Swap A and B"
              aria-label="Swap A and B"
              className={buttonClass('secondary', 'sm', 'shrink-0 md:flex-col md:h-auto md:py-2 md:px-2 gap-1')}
            >
              <ArrowDownUp className="w-4 h-4 md:hidden" aria-hidden />
              <ArrowLeftRight className="w-4 h-4 hidden md:block" aria-hidden />
              <span className="text-[11px]">Swap</span>
            </button>
            <span className="h-px flex-1 bg-line md:hidden" aria-hidden />
          </div>
          <Side
            tag="B"
            tone="bg-accent text-on-accent"
            runs={runsForB}
            run={runB}
            cfg={cfgB}
            onRun={(id) => update({ b: id, cb: null })}
            onCfg={(id) => update({ cb: id })}
          />
        </div>
        <div className="border-t border-line pt-2">
          <Checkbox
            checked={onlyCompat}
            onChange={(checked) => {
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
            className="h-auto min-h-8 py-1 items-start sm:items-center"
          >
            Limit side B to runs compatible with side A (same benchmark, SF and machine)
          </Checkbox>
        </div>
      </section>

      {(errA || errB) && (
        <div className="ld-card">
          <ErrorState title={`Could not load ${errA ? 'run A' : 'run B'}`} detail={errA || errB} />
        </div>
      )}
      {(loadA || loadB) && !(readyA && readyB) && (
        <div className="space-y-4" aria-busy="true">
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
            {Array.from({ length: 4 }).map((_, i) => (
              <div key={i} className="ld-card p-4 space-y-2">
                <Skeleton className="h-3 w-20" />
                <Skeleton className="h-7 w-24" />
                <Skeleton className="h-3 w-32" />
              </div>
            ))}
          </div>
          <div className="ld-card overflow-hidden">
            <SkeletonRows rows={6} cols={6} />
          </div>
        </div>
      )}

      {readyA && readyB && (
        <>
          {cfgA === cfgB && readyA.run_id === readyB.run_id && (
            <div role="note" className="rounded-xl px-4 py-3 text-xs border bg-raised/50 border-line-strong text-fg-2">
              A and B are the same configuration. Pick a different configuration for B.
            </div>
          )}
          <div
            role="note"
            className={`rounded-xl px-4 py-2.5 text-xs flex items-start gap-2.5 border leading-relaxed ${
              sameMachine && sameBench ? 'bg-good/5 border-good/20 text-fg-2' : 'bg-warn/10 border-warn/25 text-fg-2'
            }`}
          >
            {sameMachine && sameBench ? (
              <>
                <CheckCircle2 className="w-4 h-4 shrink-0 text-good mt-px" aria-hidden />
                <span className="min-w-0">
                  <span className="font-medium text-good">Comparable:</span> same benchmark (
                  <Link
                    to={`/benchmarks/${encodeURIComponent(readyA.benchmark?.name || '')}`}
                    className="font-medium text-fg underline underline-offset-2 decoration-line-strong hover:text-accent-text"
                  >
                    {readyA.benchmark?.title}
                  </Link>{' '}
                  SF{readyA.benchmark?.scale_factor}) on the same machine class (
                  {readyA.machine?.profile || readyA.machine?.display}).
                </span>
              </>
            ) : (
              <>
                <AlertTriangle className="w-4 h-4 shrink-0 text-warn mt-px" aria-hidden />
                <span className="min-w-0">
                  <span className="font-medium text-warn">
                    {!sameBench ? 'Different benchmark or scale factor' : 'Different machine class'}:
                  </span>{' '}
                  wall times are not comparable. CPU time, input bytes and plans still say something.
                </span>
              </>
            )}
          </div>

          <SimulatedStorageNotice res={readyA} label="A" />
          <SimulatedStorageNotice res={readyB} label="B" />

          {/* Totals */}
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3" role="group" aria-label="Summary by metric">
            {CORE_METRIC_KEYS.map((m) => {
              const s = stats.byMetric[m];
              const active = metric === m;
              return (
                <button
                  key={m}
                  type="button"
                  aria-pressed={active}
                  onClick={() => update({ m })}
                  className={`ld-card text-left p-4 min-w-0 transition-colors duration-150 ${
                    active ? 'border-accent/50 ring-1 ring-inset ring-accent/30' : 'hover:border-line-strong hover:bg-surface-2'
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className={`text-xs font-medium ${active ? 'text-fg' : 'text-muted'}`}>{METRICS[m].label}</span>
                    {active && <Badge tone="accent">Selected</Badge>}
                  </div>
                  <div className="mt-1.5">
                    <Delta neutralBand={0.05} ratio={s.gm} size="xl" />
                  </div>
                  <div className="text-xs text-muted mt-0.5">{fmtTimes(s.gm, m) || 'no data'} (per-query geomean)</div>
                  <div className="text-[11px] text-faint mt-2 pt-2 border-t border-line tabular-nums inline-flex items-center gap-1 w-full">
                    <span className="text-faint mr-1">{m === 'mem' ? 'Max peak' : 'Total'}</span>
                    {METRICS[m].fmt(s.a)} <Arrow /> {METRICS[m].fmt(s.b)}
                  </div>
                </button>
              );
            })}
          </div>

          {availMetrics.length > CORE_METRIC_KEYS.length && (
            <div className="flex items-center justify-between gap-3">
              <MetricPicker metrics={availMetrics} value={metric} onChange={(m) => update({ m })} extraOnly />
            </div>
          )}

          {/* Chart */}
          <section className="ld-card p-4 sm:p-5 min-w-0" aria-label="Per-query change">
            <div className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between mb-4">
              <div className="min-w-0">
                <h2 className="text-sm font-semibold text-fg">
                  {chartView === 'bar' ? `${metricDef.label} change per query` : `${metricDef.label}: A vs B (log-log scatter)`}
                </h2>
                <p className="text-xs text-muted mt-0.5">
                  {chartView === 'bar'
                    ? 'Below zero: B is better. Log scale, so 2x better and 2x worse are the same length. Click a bar for details.'
                    : 'Below the diagonal: B is faster/smaller. Click a dot to inspect that query.'}
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-x-3 gap-y-2 text-xs shrink-0">
                <span className="text-good">
                  <span className="tabular-nums font-medium">{stats.faster}</span> better
                </span>
                <span className="text-bad">
                  <span className="tabular-nums font-medium">{stats.slower}</span> worse
                </span>
                {stats.plans === null ? (
                  <span className="text-muted">plans not captured</span>
                ) : (
                  <span className="text-warn">
                    <span className="tabular-nums font-medium">{stats.plans}</span> plan changes
                  </span>
                )}
                {stats.problems > 0 && (
                  <span className="text-bad">
                    <span className="tabular-nums font-medium">{stats.problems}</span> with problems
                  </span>
                )}
                <SegmentedControl
                  ariaLabel="Chart type"
                  size="sm"
                  value={chartView}
                  onChange={setChartView}
                  options={[
                    { value: 'bar', label: 'Bars' },
                    { value: 'scatter', label: 'Scatter' },
                  ]}
                />
                {chartView === 'bar' && (
                  <Checkbox checked={chartSorted} onChange={setChartSorted}>
                    Sort by change
                  </Checkbox>
                )}
              </div>
            </div>
            {chartView === 'bar' ? (
              <ChangeChart points={chartPoints} metric={metric} labelA={labelA} labelB={labelB} onSelect={selectQuery} />
            ) : (
              <ScatterCompareChart points={chartPoints} metric={metric} labelA={labelA} labelB={labelB} onSelect={selectQuery} />
            )}
          </section>

          <TagBreakdown items={tagImpacts} selected={selectedTag} onSelect={setSelectedTag} descriptions={meta?.tags} />

          {/* Table */}
          <section className="space-y-3" aria-label="Queries">
            <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-center sm:gap-3">
              <SearchInput
                value={qFilter}
                onChange={(e) => setQFilter(e.target.value)}
                placeholder="Filter query id…"
                aria-label="Filter queries"
                className="w-full sm:w-56"
              />
              <Checkbox checked={onlyChanged} onChange={setOnlyChanged}>
                Only changes (5%+, plan or problems)
              </Checkbox>
              <span className="text-xs text-faint sm:ml-auto">
                <span className="tabular-nums">
                  {filtered.length} of {rows.length}
                </span>{' '}
                queries · click a row for every metric and the SQL
              </span>
            </div>

            <div className="ld-card overflow-hidden">
              {filtered.length === 0 ? (
                <EmptyState title="No queries match">
                  {rows.length === 0
                    ? 'These two configurations have no queries in common.'
                    : 'Clear the query filter, the tag filter or "Only changes" to see more queries.'}
                </EmptyState>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead className={tableHeadClass}>
                      <tr>
                        <SortHeader
                          label="Query"
                          active={sort.key === 'query'}
                          desc={sort.desc}
                          onClick={() => toggleSort('query')}
                          className="sticky left-0 z-10 bg-surface-2"
                        />
                        <SortHeader
                          label={`A ${metricDef.short}`}
                          align="right"
                          active={sort.key === 'a'}
                          desc={sort.desc}
                          onClick={() => toggleSort('a')}
                          className="whitespace-nowrap"
                        />
                        <SortHeader
                          label={`B ${metricDef.short}`}
                          align="right"
                          active={sort.key === 'b'}
                          desc={sort.desc}
                          onClick={() => toggleSort('b')}
                          className="whitespace-nowrap"
                        />
                        <SortHeader label="Change" align="right" active={sort.key === 'change'} desc={sort.desc} onClick={() => toggleSort('change')} />
                        <SortHeader
                          label="Abs Δ"
                          align="right"
                          active={sort.key === 'abs'}
                          desc={sort.desc}
                          onClick={() => toggleSort('abs')}
                          className="whitespace-nowrap"
                          title="Absolute difference, B minus A"
                        />
                        {extraCols.map((m) => (
                          <th key={m} scope="col" className="px-3 h-9 font-medium text-muted text-right whitespace-nowrap">
                            {METRICS[m].short} Δ
                          </th>
                        ))}
                        <th scope="col" className="px-3 h-9 font-medium text-muted text-left">
                          Notes
                        </th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-line">
                      {filtered.map((r) => {
                        const v = r.cur;
                        const ciStr = fmtCiRange(v.ci);
                        const absDiff = v.a != null && v.b != null ? v.b - v.a : null;
                        const isOpen = open === r.query;
                        const toggle = () => setOpen(isOpen ? null : r.query);
                        return (
                          <Fragment key={r.query}>
                            <tr
                              id={`row-${r.query}`}
                              tabIndex={0}
                              aria-expanded={isOpen}
                              onClick={toggle}
                              onKeyDown={(e) => onRowKey(e, toggle)}
                              className={`group cursor-pointer transition-colors ${isOpen ? 'bg-raised/60' : 'hover:bg-raised/40'}`}
                            >
                              <td
                                className={`px-3 py-2 whitespace-nowrap sticky left-0 transition-colors ${
                                  isOpen ? 'bg-raised' : 'bg-surface group-hover:bg-raised'
                                }`}
                              >
                                <div className="flex items-center gap-1">
                                  {isOpen ? (
                                    <ChevronDown className="w-3.5 h-3.5 text-faint shrink-0" aria-hidden />
                                  ) : (
                                    <ChevronRight className="w-3.5 h-3.5 text-faint shrink-0" aria-hidden />
                                  )}
                                  <span className="font-mono font-medium text-fg">{r.query}</span>
                                  {readyA.benchmark?.name && (
                                    <Link
                                      to={historyHref(readyA.benchmark.name, r.query, engineA)}
                                      onClick={(e) => e.stopPropagation()}
                                      title="Release history for this query"
                                      aria-label={`Release history for ${r.query}`}
                                      className="ml-1 inline-grid place-items-center w-5 h-5 rounded text-faint hover:text-accent-text hover:bg-raised-2 transition-colors"
                                    >
                                      <History className="w-3 h-3" aria-hidden />
                                    </Link>
                                  )}
                                </div>
                              </td>
                              <td className="px-3 py-2 text-right text-muted whitespace-nowrap">{fmt(v.a)}</td>
                              <td className="px-3 py-2 text-right text-fg font-medium whitespace-nowrap">{fmt(v.b)}</td>
                              <td className="px-3 py-2 text-right whitespace-nowrap">
                                <Delta neutralBand={0.05} ratio={v.r} variant="chip" size="xs" significant={v.ci?.significant} />
                                {ciStr && <div className="text-[11px] text-faint mt-0.5">{ciStr}</div>}
                              </td>
                              <td className={`px-3 py-2 text-right whitespace-nowrap ${toneClass(v.r, v.ci?.significant)}`}>
                                {absDiff == null ? '–' : `${absDiff > 0 ? '+' : absDiff < 0 ? '\u2212' : ''}${fmt(Math.abs(absDiff))}`}
                              </td>
                              {extraCols.map((m) => (
                                <td key={m} className="px-3 py-2 text-right whitespace-nowrap">
                                  <Delta neutralBand={0.05} ratio={r.val[m].r} size="xs" arrow={false} />
                                </td>
                              ))}
                              <td className="px-3 py-2 whitespace-nowrap">
                                <div className="flex items-center gap-1">
                                  {r.plan_changed && <Badge tone="warn">Plan</Badge>}
                                  {!r.ea && <Badge>Only in B</Badge>}
                                  {!r.eb && <Badge>Only in A</Badge>}
                                  {(isProblem(r.ea) || isProblem(r.eb)) && <Badge tone="bad">Failed</Badge>}
                                </div>
                              </td>
                            </tr>
                            {isOpen && (
                              <tr className="bg-canvas/60">
                                <td colSpan={6 + extraCols.length} className="px-3 sm:px-5 py-4">
                                  <QueryDetail
                                    query={r.query}
                                    benchmarkId={readyA.benchmark?.name}
                                    engine={engineA}
                                    about={queryMeta?.[r.query]?.about}
                                    tags={queryMeta?.[r.query]?.tags}
                                    tagDescriptions={meta?.tags}
                                    sides={[
                                      { label: labelA, entry: r.ea, sql: r.ea && sqlFor(readyA, r.query, r.ea) },
                                      { label: labelB, entry: r.eb, sql: r.eb && sqlFor(readyB, r.query, r.eb) },
                                    ]}
                                    planSides={[
                                      { label: labelA, runId: readyA.run_id, basePath: basePathA || undefined, configId: cfgA, planHash: r.ea?.plan_hash, hasProfile: readyA.has_profile },
                                      { label: labelB, runId: readyB.run_id, basePath: basePathB || undefined, configId: cfgB, planHash: r.eb?.plan_hash, hasProfile: readyB.has_profile },
                                    ]}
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
              )}
            </div>
          </section>

          <ConfigDiffPanel rows={configDiffRows} columns={[labelA, labelB]} />

          <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs">
            <Link to={basePathA || `/runs/${encodeURIComponent(readyA.run_id)}`} className="font-medium text-accent-text hover:underline">
              All configurations of run A
            </Link>
            {selKeyB !== selKeyA && (
              <Link to={basePathB || `/runs/${encodeURIComponent(readyB.run_id)}`} className="font-medium text-accent-text hover:underline">
                All configurations of run B
              </Link>
            )}
          </div>
        </>
      )}
    </div>
  );
}
