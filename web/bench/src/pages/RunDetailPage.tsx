import { Fragment, KeyboardEvent, useEffect, useMemo, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import {
  ArrowLeft,
  Check,
  ChevronDown,
  ChevronRight,
  Columns2,
  Copy,
  Download,
  ExternalLink,
  EyeOff,
  FileJson,
  GitCommit,
  History,
  Link2,
} from 'lucide-react';
import { issueUrl, siteForge } from '../forge';
import { isLoadKind, RawResult, SiteIndex, SiteMeta } from '../types';
import { LoadRunPage } from './LoadRunPage';
import { planChanges } from '../planChanges';
import { useJson } from '../utils';
import {
  aggregateMetric,
  availableMetrics,
  changeRatio,
  fmtChange,
  fmtCiRange,
  fmtMetricValue,
  fmtTimes,
  geomean,
  getMetricDef,
  indexQueries,
  isPeakMetric,
  isProblem,
  metricCv,
  MetricKey,
  metricValue,
  queryOrder,
  ratioCi,
  sqlFor,
  tintStyle,
  toneClass,
} from '../metrics';
import { copyText, downloadCsv, useNoIndex, usePageTitle } from '../export';
import { historyHref } from '../releases';
import { ChangeChart } from '../components/ChangeChart';
import { ScatterCompareChart } from '../components/ScatterCompareChart';
import { QueryDetail } from '../components/QueryDetail';
import { computeConfigDiff, ConfigDiffPanel, DatasetPanel, MetricPicker, TimeUsePanel } from '../components/RunMetaPanels';
import { ProfilingPanel } from '../components/ProfilingPanel';
import { SimulatedStorageNotice } from '../components/SimulatedStorageNotice';
import { computeTagImpacts, TagBreakdown } from '../components/TagBreakdown';
import { useChartTheme } from '../ui/chartTheme';
import {
  Badge,
  Button,
  buttonClass,
  Checkbox,
  MonoId,
  PageHeader,
  SearchInput,
  SegmentedControl,
  shortId,
  tableHeadClass,
} from '../ui/controls';
import { Delta } from '../ui/Delta';
import { EmptyState, ErrorState, Skeleton, SkeletonRows } from '../ui/states';

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;

/** A run page: load tests and replays have levels of concurrent queries instead of per-query repetitions. */
export function RunDetailPage() {
  const { runId, token } = useParams();
  const basePath = token ? `/u/${encodeURIComponent(token)}` : runId ? `/runs/${encodeURIComponent(runId)}` : null;
  const { data: res, loading } = useJson<RawResult | null>(basePath ? `${basePath}/result.json` : null, null);
  const ready = !loading && res && (token || res.run_id === runId) ? res : null;
  if (ready && basePath && isLoadKind(ready.run_config?.kind)) {
    return <LoadRunPage res={ready} basePath={basePath} unlisted={Boolean(token)} />;
  }
  return <BenchmarkRunDetail />;
}

function BenchmarkRunDetail() {
  const { runId, token } = useParams();
  const isUnlisted = Boolean(token);
  const basePath = token ? `/u/${encodeURIComponent(token)}` : runId ? `/runs/${encodeURIComponent(runId)}` : null;
  const [params, setParams] = useSearchParams();
  const chart = useChartTheme();
  const { data: res, loading, error } = useJson<RawResult | null>(
    basePath ? `${basePath}/result.json` : null,
    null,
  );
  const { data: meta } = useJson<SiteMeta | null>('/data/meta.json', null);
  const { data: siteIndex } = useJson<SiteIndex | null>('/data/index.json', null);
  const [qFilter, setQFilter] = useState(() => params.get('filter') || '');
  const [selectedTag, setSelectedTag] = useState('all');
  const [chartView, setChartView] = useState<'bar' | 'scatter'>('bar');
  const [chartSorted, setChartSorted] = useState(false);
  const [copied, setCopied] = useState<'md' | 'link' | null>(null);
  const [showAllQueries, setShowAllQueries] = useState(false);

  useNoIndex(isUnlisted);

  const ready = !loading && res && (isUnlisted || res.run_id === runId) ? res : null;
  usePageTitle(ready ? `${ready.name || ready.run_id}${isUnlisted ? ' (Unlisted)' : ''}` : 'Run Detail');

  const configs = useMemo(() => (ready?.configurations || []).filter((c) => c && c.id), [ready]);
  const index = useMemo(() => indexQueries(ready), [ready]);
  const availMetrics = useMemo(() => availableMetrics(ready), [ready]);
  const baseId = configs.some((c) => c.id === params.get('base')) ? params.get('base')! : configs[0]?.id || '';
  const baseEngine = configs.find((c) => c.id === baseId)?.engine;
  const rawMetric = params.get('m') || 'wall';
  const metric: MetricKey = availMetrics.some((m) => m.key === rawMetric) ? rawMetric : 'wall';
  const metricDef = getMetricDef(metric);
  const open = params.get('q') || null;

  const set = (patch: Record<string, string | null>) => {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(patch)) {
      if (v === null || v === '') next.delete(k);
      else next.set(k, v);
    }
    setParams(next, { replace: true });
  };

  const queries = useMemo(() => {
    const s = new Set<string>();
    for (const m of index.values()) for (const q of m.keys()) s.add(q);
    return [...s].sort(queryOrder);
  }, [index]);

  // Reset tag filter when switching runs
  useEffect(() => {
    setSelectedTag('all');
  }, [runId, token]);

  // Auto-scroll to deep-linked ?q=<query> once data loads
  useEffect(() => {
    if (!ready || !open) return;
    const timer = setTimeout(() => {
      document.getElementById(`row-${open}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }, 80);
    return () => clearTimeout(timer);
  }, [ready, open]);

  const cfgStats = useMemo(() => {
    const base = index.get(baseId);
    return configs.map((c) => {
      const m = index.get(c.id) || new Map();
      const ratios = queries.map((q) => {
        const be = base?.get(q);
        const me = m.get(q);
        if (!be || !me || isProblem(be) || isProblem(me)) return null;
        return changeRatio(metricValue(be, metric), metricValue(me, metric));
      });
      const total = aggregateMetric(
        queries.map((q) => {
          const me = m.get(q);
          return me && !isProblem(me) ? metricValue(me, metric) : null;
        }),
        metric,
      );
      const problems = c.start_error
        ? queries.length || 1
        : queries.filter((q) => isProblem(m.get(q)) || (m.size > 0 && !m.get(q))).length;
      return {
        id: c.id,
        version: c.version,
        start_error: c.start_error,
        total,
        gm: c.id === baseId ? null : geomean(ratios),
        faster: ratios.filter((r) => r != null && r <= 0.95).length,
        slower: ratios.filter((r) => r != null && r >= 1.05).length,
        planChanges: planChanges(queries.map((q) => [base?.get(q), m.get(q)])),
        problems,
        ran: m.size,
      };
    });
  }, [configs, index, queries, baseId, metric]);

  const totalRunProblems = useMemo(() => cfgStats.reduce((s, c) => s + c.problems, 0), [cfgStats]);

  const primaryOther = useMemo(() => {
    const others = cfgStats.filter((s) => s.id !== baseId && !s.start_error);
    if (!others.length) return null;
    return ready?.run_config?.kind === 'sweep' ? others[others.length - 1] : others[0];
  }, [cfgStats, baseId, ready?.run_config?.kind]);

  const twoCfgPoints = useMemo(() => {
    if (configs.length !== 2 || !primaryOther) return [];
    const base = index.get(baseId);
    const other = index.get(primaryOther.id);
    const pts = queries.map((q) => {
      const ea = base?.get(q);
      const eb = other?.get(q);
      const a = metricValue(ea, metric);
      const b = metricValue(eb, metric);
      const ci = ratioCi(ea, eb, metric);
      return { query: q, a, b, ratio: ci?.ratio ?? changeRatio(a, b), ci };
    });
    if (chartSorted) pts.sort((p, q) => (p.ratio ?? 1) - (q.ratio ?? 1));
    return pts;
  }, [configs.length, primaryOther, index, baseId, queries, metric, chartSorted]);

  const configDiffRows = useMemo(() => {
    if (!ready) return [];
    if (ready.config_diff && ready.config_diff.length > 0) return ready.config_diff;
    return computeConfigDiff(configs.map((c) => ({ label: c.id, cfg: c })));
  }, [ready, configs]);

  const queryMeta = ready?.benchmark?.name ? meta?.benchmarks?.[ready.benchmark.name]?.queries : undefined;

  const tagImpacts = useMemo(() => {
    if (!primaryOther) return [];
    const base = index.get(baseId);
    const other = index.get(primaryOther.id);
    return computeTagImpacts(
      queries.map((q) => ({ query: q, ratio: changeRatio(metricValue(base?.get(q), metric), metricValue(other?.get(q), metric)) })),
      queryMeta,
    );
  }, [primaryOther, index, baseId, queries, metric, queryMeta]);

  const shown = useMemo(() => {
    const term = qFilter.trim().toLowerCase();
    return queries.filter((q) => {
      if (selectedTag !== 'all' && !(queryMeta?.[q]?.tags || []).includes(selectedTag)) return false;
      if (term && !q.toLowerCase().includes(term)) return false;
      return true;
    });
  }, [queries, qFilter, selectedTag, queryMeta]);

  // Long suites (TPC-DS has 99 queries) start with the first rows; filters, a selected query or
  // "Show all" lift the limit.
  const QUERY_LIMIT = 25;
  const selectedQueryIndex = shown.indexOf(params.get('q') || '');
  const limitQueries =
    !showAllQueries && !qFilter.trim() && selectedTag === 'all' && shown.length > QUERY_LIMIT + 5 && selectedQueryIndex < QUERY_LIMIT;
  const visibleQueries = limitQueries ? shown.slice(0, QUERY_LIMIT) : shown;

  if (loading)
    return (
      <div className="space-y-5" aria-busy="true">
        <div className="space-y-3">
          <Skeleton className="h-3 w-20" />
          <Skeleton className="h-7 w-80 max-w-full" />
          <div className="flex flex-wrap gap-1.5">
            {Array.from({ length: 5 }).map((_, i) => (
              <Skeleton key={i} className="h-5 w-20" />
            ))}
          </div>
        </div>
        <div className="ld-card p-5 flex items-center gap-4">
          <Skeleton className="h-8 w-24" />
          <div className="flex-1 space-y-2">
            <Skeleton className="h-4 w-72 max-w-full" />
            <Skeleton className="h-3 w-56 max-w-full" />
          </div>
        </div>
        <div className="ld-card overflow-hidden">
          <SkeletonRows rows={8} cols={4} />
        </div>
      </div>
    );
  if (error || !ready)
    return (
      <div className="ld-card">
        <ErrorState
          title={`Could not load ${isUnlisted ? 'unlisted run' : 'this run'}`}
          detail={`${isUnlisted ? '' : `${runId}: `}${error || 'not found'}`}
        />
        <div className="pb-8 -mt-4 text-center">
          <Link to={isUnlisted ? '/my-runs' : '/runs'} className="text-sm font-medium text-accent-text hover:underline">
            {isUnlisted ? 'Back to My Runs' : 'Back to runs'}
          </Link>
        </div>
      </div>
    );

  const fmt = (v?: number | null) => fmtMetricValue(metric, v);
  const lastId = configs[configs.length - 1]?.id || baseId;
  const manifestTargets = ready.run_config?.manifest?.targets || [];
  const reqInfo = ready.run_config?.request;
  const forge = siteForge(siteIndex);
  const issueHref = reqInfo?.issue
    ? reqInfo.repo ? `https://github.com/${reqInfo.repo}/issues/${reqInfo.issue}` : forge && issueUrl(forge, reqInfo.issue)
    : null;
  const bench = ready.benchmark || ({} as RawResult['benchmark']);
  const trend = cfgStats.map((s) => ({
    id: s.id,
    label: s.version || s.id,
    gm: s.id === baseId ? 0 : s.gm != null ? (s.gm - 1) * 100 : null,
  }));

  const buildMarkdown = () => {
    const lines = [
      `### LakeDive Bench: ${ready.name || ready.run_id}`,
      `${bench.title || bench.name} SF${bench.scale_factor}${bench.layout ? ` · layout \`${bench.layout}\`` : ''} · ${ready.machine?.profile || ready.machine?.display || ''}`,
      '',
      `| Configuration | Total ${metricDef.short} | vs \`${baseId}\` (geomean) | Better (≥5%) | Worse (≥5%) | Plan diffs | Problems |`,
      '|---|---:|---:|---:|---:|---:|---:|',
      ...cfgStats.map(
        (s) =>
          `| \`${s.id}\` | ${fmt(s.total)} | ${s.id === baseId ? 'baseline' : fmtChange(s.gm)} | ${s.id === baseId ? '–' : s.faster} | ${s.id === baseId ? '–' : s.slower} | ${s.id === baseId ? '–' : s.planChanges ?? 'plans not captured'} | ${s.problems} |`,
      ),
      '',
      `Report: ${window.location.href}`,
    ];
    return lines.join('\n');
  };

  const handleCopyMarkdown = async () => {
    if (await copyText(buildMarkdown())) {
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
    const headers = ['query', ...configs.flatMap((c) => [`${c.id}_${metric}`, ...(c.id === baseId ? [] : [`${c.id}_ratio`])])];
    const csvRows = queries.map((q) => {
      const bVal = metricValue(index.get(baseId)?.get(q), metric);
      return [
        q,
        ...configs.flatMap((c) => {
          const v = metricValue(index.get(c.id)?.get(q), metric);
          if (c.id === baseId) return [v];
          const r = changeRatio(bVal, v);
          return [v, r != null ? Number(r.toFixed(4)) : null];
        }),
      ];
    });
    downloadCsv(`${ready.run_id}-${metric}.csv`, headers, csvRows);
  };

  const onRowKey = (e: KeyboardEvent<HTMLElement>, fn: () => void) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      fn();
    }
  };
  const selectQuery = (q: string) => {
    set({ q });
    setQFilter('');
    setSelectedTag('all');
  };

  return (
    <div className="space-y-6">
      {isUnlisted && (
        <div
          role="note"
          className="rounded-xl border border-warn/25 bg-warn/10 px-4 py-3 flex flex-col sm:flex-row sm:items-center justify-between gap-3 text-xs"
        >
          <div className="flex items-start gap-2 text-fg-2 min-w-0">
            <EyeOff className="w-4 h-4 shrink-0 text-warn mt-px" aria-hidden />
            <span className="leading-relaxed">
              <span className="font-semibold text-warn">Unlisted run.</span> Excluded from public feeds and search
              engines. Accessible from{' '}
              <Link to="/my-runs" className="font-medium text-fg underline underline-offset-2 hover:text-accent-text">
                My Runs
              </Link>{' '}
              or via this shareable link.
            </span>
          </div>
          <Button variant="secondary" size="sm" onClick={handleCopyLink} className="self-start sm:self-auto">
            {copied === 'link' ? <Check className="w-3.5 h-3.5 text-good" aria-hidden /> : <Copy className="w-3.5 h-3.5" aria-hidden />}
            {copied === 'link' ? 'Share link copied' : 'Copy shareable link'}
          </Button>
        </div>
      )}

      {ready.engine_results && (
        <div role="note" className="rounded-xl border border-warn/25 bg-warn/10 px-4 py-3 space-y-2 text-xs text-fg-2">
          {(
            [
              ['Engines returned different results', ready.engine_results.difference],
              ['Results of different engines not compared', ready.engine_results.not_compared],
            ] as const
          ).map(
            ([title, found]) =>
              found && (
                <details key={title}>
                  <summary className="cursor-pointer leading-relaxed">
                    <span className="font-semibold text-warn">{title}:</span> {Object.keys(found).join(', ')}
                  </summary>
                  <ul className="mt-1 space-y-1 break-words">
                    {Object.entries(found).map(([q, details]) => (
                      <li key={q}>
                        {q}: {details.join('; ')}
                      </li>
                    ))}
                  </ul>
                </details>
              ),
          )}
        </div>
      )}

      {/* Header */}
      <div className="space-y-3">
        <Link
          to={isUnlisted ? '/my-runs' : '/runs'}
          className="inline-flex items-center gap-1 text-xs font-medium text-muted hover:text-fg transition-colors"
        >
          <ArrowLeft className="w-3.5 h-3.5" aria-hidden /> {isUnlisted ? 'My runs' : 'All runs'}
        </Link>
        <PageHeader
          title={<span className="min-w-0 break-words">{ready.name || ready.run_id}</span>}
          description={
            ready.run_config?.description && ready.run_config.description !== ready.name ? ready.run_config.description : undefined
          }
          actions={
            <>
              <Button variant="secondary" size="sm" onClick={handleCopyMarkdown} title="Copy PR-ready Markdown summary">
                {copied === 'md' ? <Check className="w-3.5 h-3.5 text-good" aria-hidden /> : <Copy className="w-3.5 h-3.5" aria-hidden />}
                {copied === 'md' ? 'Copied MD' : 'Copy MD'}
              </Button>
              <Button variant="secondary" size="sm" onClick={handleExportCsv} title="Download current metric as CSV">
                <Download className="w-3.5 h-3.5" aria-hidden /> CSV
              </Button>
              <Button variant="secondary" size="sm" onClick={handleCopyLink} title="Copy shareable link">
                {copied === 'link' ? <Check className="w-3.5 h-3.5 text-good" aria-hidden /> : <Link2 className="w-3.5 h-3.5" aria-hidden />}
                {copied === 'link' ? 'Copied' : 'Share'}
              </Button>
              <a href={`${basePath}/result.json`} target="_blank" rel="noreferrer" className={buttonClass('secondary', 'sm')}>
                <FileJson className="w-3.5 h-3.5" aria-hidden /> JSON
              </a>
              {configs.length > 1 && (
                <Link
                  to={`/compare?a=${encodeURIComponent(isUnlisted ? `u:${token}` : ready.run_id)}&ca=${encodeURIComponent(baseId)}&b=${encodeURIComponent(
                    isUnlisted ? `u:${token}` : ready.run_id,
                  )}&cb=${encodeURIComponent(baseId === lastId ? configs[0].id : lastId)}&m=${metric}`}
                  className={buttonClass('primary', 'sm', 'order-first sm:order-none')}
                >
                  <Columns2 className="w-3.5 h-3.5" aria-hidden /> Compare two
                </Link>
              )}
            </>
          }
        >
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5 mt-3 text-xs text-muted">
            <Link
              to={`/benchmarks/${encodeURIComponent(bench.name || '')}`}
              title={meta?.benchmarks?.[bench.name]?.short || 'View benchmark overview, queries & SQL'}
              className="rounded-md hover:opacity-80 transition-opacity"
            >
              <Badge tone="accent">
                {bench.title || bench.name} SF{bench.scale_factor}
              </Badge>
            </Link>
            {bench.layout && <Badge>{bench.layout}</Badge>}
            {ready.machine?.profile && <Badge tone="info">{ready.machine.profile}</Badge>}
            <span className="tabular-nums">{queries.length} queries</span>
            <span aria-hidden className="text-line-strong">·</span>
            <span className="tabular-nums">{configs.length} configs</span>
            <span aria-hidden className="text-line-strong">·</span>
            <span className="tabular-nums">
              {(ready.started_at || '').replace('T', ' ').slice(0, 16)}
              {ready.duration_seconds ? ` (${Math.round(ready.duration_seconds / 60)} min)` : ''}
            </span>
            {ready.settings?.repetitions != null && (
              <>
                <span aria-hidden className="text-line-strong">·</span>
                <span className="tabular-nums">
                  {plural(ready.settings.repetitions, 'run')}, {ready.settings.warmup ?? 0} warmup, {plural(ready.settings.rounds ?? 1, 'round')}
                </span>
              </>
            )}
            {reqInfo?.issue && issueHref && (
              <a
                href={issueHref}
                target="_blank"
                rel="noreferrer"
                className="rounded-md hover:opacity-80 transition-opacity"
              >
                <Badge tone="accent" icon={<ExternalLink className="w-3 h-3" aria-hidden />}>
                  Issue #{reqInfo.issue}
                </Badge>
              </a>
            )}
          </div>
          {ready.machine?.display && <div className="text-[11px] text-faint mt-1.5 break-words">{ready.machine.display}</div>}
        </PageHeader>
      </div>

      <SimulatedStorageNotice res={ready} />

      {/* Verdict */}
      {primaryOther && (
        <section
          className={`ld-card px-5 py-4 flex flex-col sm:flex-row sm:items-center gap-4 sm:gap-6 ${
            primaryOther.gm != null && primaryOther.gm <= 0.95
              ? 'ld-verdict-good'
              : primaryOther.gm != null && primaryOther.gm >= 1.05
                ? 'ld-verdict-bad'
                : ''
          }`}
          aria-label="Verdict"
        >
          <Delta neutralBand={0.05} ratio={primaryOther.gm} size="xl" className="shrink-0" title={fmtTimes(primaryOther.gm, metric) || undefined} />
          <div className="min-w-0 flex-1">
            <div className="text-sm font-semibold text-fg leading-relaxed">
              <MonoId value={primaryOther.id} className="text-[13px]" /> is{' '}
              <span className={toneClass(primaryOther.gm)}>{fmtTimes(primaryOther.gm, metric) || 'comparable'}</span> vs{' '}
              <MonoId value={baseId} className="text-[13px]" />{' '}
              <span className="font-normal text-muted">({metricDef.label.toLowerCase()} geomean)</span>
            </div>
            <div className="mt-2 flex flex-wrap items-center gap-1.5 text-xs">
              <Badge tone="good" title="Queries at least 5% faster">
                <span className="tabular-nums">{primaryOther.faster}</span> faster
              </Badge>
              <Badge tone={primaryOther.slower > 0 ? 'bad' : 'neutral'} title="Queries at least 5% slower">
                <span className="tabular-nums">{primaryOther.slower}</span> slower
              </Badge>
              {primaryOther.planChanges === null && <Badge>plans not captured</Badge>}
              {(primaryOther.planChanges ?? 0) > 0 && (
                <Badge tone="warn">
                  <span className="tabular-nums">{primaryOther.planChanges}</span> plan {primaryOther.planChanges === 1 ? 'change' : 'changes'}
                </Badge>
              )}
              {primaryOther.problems > 0 ? (
                <Badge tone="bad">
                  <span className="tabular-nums">{primaryOther.problems}</span> failed / wrong
                </Badge>
              ) : totalRunProblems > 0 ? (
                <Badge tone="warn">
                  <span className="tabular-nums">{totalRunProblems}</span> failed in other configs
                </Badge>
              ) : (
                <Badge tone="good">All queries succeeded</Badge>
              )}
              <span className="text-[11px] text-faint ml-1">±5% threshold</span>
            </div>
          </div>
        </section>
      )}

      {/* Change under test (Manifest + Commits) */}
      {manifestTargets.some((t) => t.pull_request || (t.commits && t.commits.length)) && (
        <section className="ld-card p-4 space-y-3" aria-label="Change under test">
          <h2 className="text-sm font-semibold text-fg">Change under test</h2>
          {manifestTargets.slice(1).map((t, idx) => {
            const totalCommits = t.total_commits ?? t.commits?.length ?? 0;
            return (
              <div key={idx} className="text-xs text-fg-2 space-y-2 min-w-0">
                <div className="flex flex-wrap items-center gap-2 min-w-0">
                  <span className="font-semibold text-fg break-all">{t.name || t.label || t.spec}</span>
                  {t.pull_request && t.pr_url && (
                    <a
                      href={t.pr_url}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex items-center gap-1 font-medium text-accent-text hover:underline"
                    >
                      {t.pull_request} <ExternalLink className="w-3 h-3" aria-hidden />
                    </a>
                  )}
                  {t.ci_status === 'passed' && <Badge tone="good">Upstream tests passed</Badge>}
                  {t.ahead_by != null && <Badge>{plural(t.ahead_by, 'commit')} ahead</Badge>}
                  {t.behind_by != null && t.behind_by > 0 && <Badge tone="warn">{t.behind_by} behind baseline</Badge>}
                </div>
                {t.pr_title && <div className="text-muted break-words">{t.pr_title}</div>}
                {t.commits && t.commits.length > 0 && (
                  <details className="pt-1">
                    <summary className="cursor-pointer text-muted hover:text-fg select-none inline-flex items-center gap-1 font-medium transition-colors">
                      <GitCommit className="w-3.5 h-3.5" aria-hidden />
                      {totalCommits} commit{totalCommits === 1 ? '' : 's'} on top of baseline
                    </summary>
                    <ul className="mt-2 space-y-1 pl-3 border-l border-line">
                      {t.commits.map((c) => (
                        <li key={c.sha} className="flex items-baseline gap-2 text-[11px] min-w-0">
                          <code className="font-mono text-accent-text shrink-0" title={c.sha}>
                            {c.sha.slice(0, 10)}
                          </code>
                          <span className="text-fg-2 min-w-0 break-words">{c.title}</span>
                        </li>
                      ))}
                      {totalCommits > t.commits.length && (
                        <li className="text-[11px] text-faint">… {totalCommits - t.commits.length} more</li>
                      )}
                    </ul>
                  </details>
                )}
              </div>
            );
          })}
        </section>
      )}

      {/* Metric */}
      <div className="flex flex-col gap-2 lg:flex-row lg:items-center lg:justify-between">
        <MetricPicker metrics={availMetrics} value={metric} onChange={(m) => set({ m })} />
        {configs.length > 1 && (
          <span className="text-xs text-muted min-w-0">
            Baseline: <MonoId value={baseId} className="font-medium text-fg" /> (click a configuration row to change it)
          </span>
        )}
      </div>

      {/* Configurations overview */}
      <div className={`grid gap-4 ${configs.length > 2 ? 'lg:grid-cols-5' : ''}`}>
        <section className={`ld-card overflow-hidden min-w-0 ${configs.length > 2 ? 'lg:col-span-2' : ''}`} aria-label="Configurations">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className={tableHeadClass}>
                <tr>
                  <th scope="col" className="px-3 h-9 font-medium text-muted text-left">Configuration</th>
                  <th scope="col" className="px-3 h-9 font-medium text-muted text-right whitespace-nowrap">
                    {isPeakMetric(metric) ? 'Peak' : 'Total'} {metricDef.short}
                  </th>
                  <th scope="col" className="px-3 h-9 font-medium text-muted text-right whitespace-nowrap">vs baseline</th>
                  <th scope="col" className="px-3 h-9 font-medium text-muted text-right">Problems</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {cfgStats.map((s) => (
                  <tr
                    key={s.id}
                    tabIndex={0}
                    onClick={() => set({ base: s.id })}
                    onKeyDown={(e) => onRowKey(e, () => set({ base: s.id }))}
                    className={`cursor-pointer transition-colors ${s.id === baseId ? 'bg-accent/5' : 'hover:bg-raised/50'}`}
                    title="Use as baseline"
                  >
                    <td className="px-3 py-2.5 text-fg max-w-[16rem]">
                      <div className="flex items-center gap-2 min-w-0">
                        <MonoId value={s.id} className="truncate min-w-0" />
                        {s.id === baseId && <Badge tone="accent">Baseline</Badge>}
                      </div>
                      {s.start_error && (
                        <div className="text-bad text-[11px] truncate" title={s.start_error}>
                          Did not start: {s.start_error}
                        </div>
                      )}
                    </td>
                    <td className="px-3 py-2.5 text-right text-fg-2 whitespace-nowrap">{fmt(s.total)}</td>
                    <td className="px-3 py-2.5 text-right whitespace-nowrap" title={fmtTimes(s.gm, metric)}>
                      {s.id === baseId ? <span className="text-faint">–</span> : <Delta neutralBand={0.05} ratio={s.gm} variant="chip" size="xs" />}
                    </td>
                    <td className={`px-3 py-2.5 text-right ${s.problems ? 'text-bad font-medium' : 'text-faint'}`}>{s.problems}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="px-3 py-2 text-[11px] text-faint border-t border-line">
            &quot;vs baseline&quot; is the geometric mean of the per-query ratios. Click a row to make it the baseline.
          </div>
        </section>

        {configs.length > 2 && (
          <section className="lg:col-span-3 ld-card p-4 sm:p-5 min-w-0" aria-label="Geomean change per configuration">
            <h2 className="text-sm font-semibold text-fg min-w-0 truncate" title={`${metricDef.label} vs ${baseId}`}>
              {metricDef.label} vs <MonoId value={baseId} className="text-[13px]" />
            </h2>
            <p className="text-xs text-muted mt-0.5 mb-3">Geomean change per configuration, lower is better.</p>
            <div className="h-56 -ml-1">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={trend} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                  <CartesianGrid stroke={chart.grid} vertical={false} />
                  <XAxis
                    dataKey="label"
                    stroke={chart.grid}
                    tick={chart.tick}
                    tickLine={false}
                    axisLine={{ stroke: chart.grid }}
                    interval="preserveStartEnd"
                    minTickGap={8}
                    tickFormatter={(v) => shortId(String(v))}
                  />
                  <YAxis
                    stroke={chart.grid}
                    tick={chart.tick}
                    tickLine={false}
                    axisLine={false}
                    width={52}
                    tickFormatter={(v) => `${Number(v).toFixed(0)}%`}
                  />
                  <ReferenceLine y={0} stroke={chart.ref} strokeDasharray="3 3" />
                  <Tooltip
                    contentStyle={chart.tooltip}
                    labelStyle={chart.tooltipLabel}
                    itemStyle={chart.tooltipItem}
                    cursor={{ stroke: chart.ref, strokeDasharray: '3 3' }}
                    formatter={(v) => [v == null ? '–' : `${Number(v) > 0 ? '+' : ''}${Number(v).toFixed(1)}%`, 'geomean change']}
                    labelFormatter={(_, p) => (p?.[0]?.payload as { id?: string })?.id || ''}
                  />
                  <Line
                    type="linear"
                    dataKey="gm"
                    stroke={chart.series[0]}
                    strokeWidth={2}
                    dot={{ r: 3, fill: chart.tooltipBg, stroke: chart.series[0], strokeWidth: 1.5 }}
                    activeDot={{ r: 5, fill: chart.series[0], stroke: chart.tooltipBg, strokeWidth: 2 }}
                    isAnimationActive={false}
                    connectNulls
                  />
                </LineChart>
              </ResponsiveContainer>
            </div>
          </section>
        )}
      </div>

      {/* 2-Config Per-Query Change Chart */}
      {configs.length === 2 && primaryOther && twoCfgPoints.length > 0 && (
        <section className="ld-card p-4 sm:p-5 min-w-0" aria-label="Per-query change">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between mb-4">
            <div className="min-w-0">
              <h2 className="text-sm font-semibold text-fg break-words">
                {chartView === 'bar' ? (
                  <>
                    {metricDef.label} change per query (<MonoId value={primaryOther.id} className="text-[13px]" /> vs{' '}
                    <MonoId value={baseId} className="text-[13px]" />)
                  </>
                ) : (
                  <>
                    {metricDef.label}: <MonoId value={baseId} className="text-[13px]" /> vs{' '}
                    <MonoId value={primaryOther.id} className="text-[13px]" /> (log-log scatter)
                  </>
                )}
              </h2>
              <p className="text-xs text-muted mt-0.5">
                {chartView === 'bar' ? (
                  <>
                    Below zero: <MonoId value={primaryOther.id} className="text-[11px]" /> is better. Log scale. Click a bar to
                    inspect that query.
                  </>
                ) : (
                  <>
                    Below the diagonal: <MonoId value={primaryOther.id} className="text-[11px]" /> is better. Click a dot to
                    inspect that query.
                  </>
                )}
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-3 shrink-0">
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
            <ChangeChart points={twoCfgPoints} metric={metric} labelA={baseId} labelB={primaryOther.id} onSelect={selectQuery} />
          ) : (
            <ScatterCompareChart
              points={twoCfgPoints}
              metric={metric}
              labelA={baseId}
              labelB={primaryOther.id}
              onSelect={selectQuery}
            />
          )}
        </section>
      )}

      {tagImpacts.length > 0 && (
        <TagBreakdown items={tagImpacts} selected={selectedTag} onSelect={setSelectedTag} descriptions={meta?.tags} />
      )}

      {/* Query matrix */}
      <section className="space-y-3" aria-label="Queries">
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:gap-3">
          <h2 className="text-sm font-semibold text-fg shrink-0">
            Queries <span className="font-normal text-muted tabular-nums">{shown.length}</span>
          </h2>
          <SearchInput
            value={qFilter}
            onChange={(e) => setQFilter(e.target.value)}
            placeholder="Filter query id…"
            aria-label="Filter queries"
            className="w-full sm:w-56"
          />
          <span className="text-xs text-faint sm:ml-auto">
            Cells show the median and the change against the baseline column. Click a row for every metric and the SQL.
          </span>
        </div>
        <div className="ld-card overflow-hidden">
          {shown.length === 0 ? (
            <EmptyState title="No queries match">
              Clear the query filter{selectedTag !== 'all' ? ' or the tag filter' : ''} to see every query.
            </EmptyState>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className={tableHeadClass}>
                  <tr>
                    <th scope="col" className="px-3 h-10 font-medium text-muted text-left sticky left-0 z-10 bg-surface-2">
                      Query
                    </th>
                    {(() => {
                      const versionCounts = new Map<string, number>();
                      for (const cfg of configs) {
                        if (cfg.version) versionCounts.set(cfg.version, (versionCounts.get(cfg.version) || 0) + 1);
                      }
                      return configs.map((c) => {
                        const dupVersion = Boolean(c.version && (versionCounts.get(c.version) || 0) > 1);
                        const primaryLabel = c.version && !dupVersion ? c.version : shortId(c.id);
                        const subLabel =
                          c.id === baseId
                            ? 'Baseline'
                            : dupVersion && c.version
                              ? c.version
                              : c.version && c.id.includes('/') && c.id.split('/').slice(1).join('/') !== 'default'
                                ? c.id.split('/').slice(1).join('/')
                                : null;
                        return (
                          <th
                            key={c.id}
                            scope="col"
                            className={`px-3 py-2 font-medium text-right whitespace-nowrap align-bottom ${c.id === baseId ? 'text-fg' : 'text-muted'}`}
                          >
                            <button
                              type="button"
                              onClick={() => set({ base: c.id })}
                              title={`Use ${c.id} as baseline`}
                              aria-pressed={c.id === baseId}
                              className="inline-flex flex-col items-end rounded hover:text-fg transition-colors"
                            >
                              <span className={c.version && !dupVersion ? '' : 'font-mono text-[11px]'}>{primaryLabel}</span>
                              {subLabel && (
                                <span className={`text-[11px] font-normal ${c.id === baseId ? 'text-accent-text' : 'text-faint'}`}>
                                  {subLabel}
                                </span>
                              )}
                            </button>
                          </th>
                        );
                      });
                    })()}
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {visibleQueries.map((q) => {
                    const baseEntry = index.get(baseId)?.get(q);
                    const base = metricValue(baseEntry, metric);
                    const isOpen = open === q;
                    const toggle = () => set({ q: isOpen ? null : q });
                    return (
                      <Fragment key={q}>
                        <tr
                          id={`row-${q}`}
                          tabIndex={0}
                          aria-expanded={isOpen}
                          onClick={toggle}
                          onKeyDown={(e) => {
                            if (e.target === e.currentTarget) onRowKey(e, toggle);
                          }}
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
                              <span className="font-mono font-medium text-fg">{q}</span>
                              {bench.name && (
                                <Link
                                  to={historyHref(bench.name, q, baseEngine)}
                                  onClick={(e) => e.stopPropagation()}
                                  title="Release history for this query"
                                  aria-label={`Release history for ${q}`}
                                  className="ml-1 inline-grid place-items-center w-5 h-5 rounded text-faint hover:text-accent-text hover:bg-raised-2 transition-colors"
                                >
                                  <History className="w-3 h-3" aria-hidden />
                                </Link>
                              )}
                            </div>
                            {queryMeta?.[q]?.about && (
                              <div className="pl-[18px] text-[11px] text-faint truncate max-w-[300px]" title={queryMeta[q].about}>
                                {queryMeta[q].about}
                              </div>
                            )}
                          </td>
                          {configs.map((c) => {
                            const e = index.get(c.id)?.get(q);
                            const v = metricValue(e, metric);
                            const cv = metricCv(e, metric);
                            const bad = isProblem(e);
                            const baseBad = isProblem(baseEntry);
                            const ci = c.id === baseId || bad || baseBad ? null : ratioCi(baseEntry, e, metric);
                            const r = ci?.ratio ?? (c.id === baseId || bad || baseBad ? null : changeRatio(base, v));
                            const ciStr = fmtCiRange(ci);
                            return (
                              <td
                                key={c.id}
                                className="px-3 py-2 text-right whitespace-nowrap"
                                style={bad ? undefined : tintStyle(r, ci?.significant)}
                                title={ciStr ? `95% CI ${ciStr}${ci?.significant ? ' (significant)' : ' (not significant)'}` : undefined}
                              >
                                {!e ? (
                                  <span className="text-faint">–</span>
                                ) : bad ? (
                                  <span className="text-bad font-medium" title={e.error || undefined}>
                                    {e.status !== 'ok' ? e.status : 'wrong result'}
                                  </span>
                                ) : (
                                  <>
                                    <div className="text-fg">
                                      {fmt(v)}
                                      {cv != null && cv >= 0.1 && (
                                        <span className="ml-1 text-[11px] text-warn" title={`CV ${(cv * 100).toFixed(1)}%`}>
                                          ±{(cv * 100).toFixed(0)}%
                                        </span>
                                      )}
                                    </div>
                                    {c.id !== baseId && (
                                      <div className={`text-[11px] font-medium ${toneClass(r, ci?.significant)}`}>{fmtChange(r)}</div>
                                    )}
                                  </>
                                )}
                              </td>
                            );
                          })}
                        </tr>
                        {isOpen && (
                          <tr className="bg-canvas/60">
                            <td colSpan={configs.length + 1} className="px-3 sm:px-5 py-4">
                              <QueryDetail
                                query={q}
                                benchmarkId={bench.name}
                                engine={baseEngine}
                                about={queryMeta?.[q]?.about}
                                tags={queryMeta?.[q]?.tags}
                                tagDescriptions={meta?.tags}
                                sides={[
                                  { label: baseId, entry: baseEntry, sql: sqlFor(ready, q, baseEntry) },
                                  ...configs
                                    .filter((c) => c.id !== baseId)
                                    .map((c) => ({ label: c.id, entry: index.get(c.id)?.get(q) }))
                                    .map((s) => ({ ...s, sql: s.entry && sqlFor(ready, q, s.entry) })),
                                ]}
                                planSides={[
                                  { label: baseId, runId: ready.run_id, basePath: basePath || undefined, configId: baseId, planHash: baseEntry?.plan_hash, hasProfile: ready.has_profile },
                                  ...configs
                                    .filter((c) => c.id !== baseId)
                                    .map((c) => ({
                                      label: c.id,
                                      runId: ready.run_id,
                                      basePath: basePath || undefined,
                                      configId: c.id,
                                      planHash: index.get(c.id)?.get(q)?.plan_hash,
                                      hasProfile: ready.has_profile,
                                    })),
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
          {limitQueries && (
            <div className="border-t border-line p-2">
              <button
                type="button"
                onClick={() => setShowAllQueries(true)}
                className="w-full h-10 rounded-lg text-[13px] font-medium text-accent-text hover:bg-raised/60 transition-colors"
              >
                Show all {shown.length} queries
              </button>
            </div>
          )}
        </div>
      </section>

      {/* Profiling, Config Diff & Dataset / Iceberg Layout */}
      <ProfilingPanel runId={ready.run_id} basePath={basePath || undefined} hasProfile={ready.has_profile} />
      <ConfigDiffPanel rows={configDiffRows} columns={configs.map((c) => c.id)} />
      <DatasetPanel result={ready} />
      <TimeUsePanel result={ready} />
    </div>
  );
}
