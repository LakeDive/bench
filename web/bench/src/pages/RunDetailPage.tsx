import { Fragment, useEffect, useMemo, useState } from 'react';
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
import { RawResult, SiteMeta } from '../types';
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
import { copyText, downloadCsv, usePageTitle } from '../export';
import { ChangeChart } from '../components/ChangeChart';
import { ScatterCompareChart } from '../components/ScatterCompareChart';
import { QueryDetail } from '../components/QueryDetail';
import { computeConfigDiff, ConfigDiffPanel, DatasetPanel, MetricPicker } from '../components/RunMetaPanels';
import { ProfilingPanel } from '../components/ProfilingPanel';
import { computeTagImpacts, TagBreakdown } from '../components/TagBreakdown';

export function RunDetailPage() {
  const { runId, token } = useParams();
  const isUnlisted = Boolean(token);
  const basePath = token ? `/u/${encodeURIComponent(token)}` : runId ? `/runs/${encodeURIComponent(runId)}` : null;
  const [params, setParams] = useSearchParams();
  const { data: res, loading, error } = useJson<RawResult | null>(
    basePath ? `${basePath}/result.json` : null,
    null,
  );
  const { data: meta } = useJson<SiteMeta | null>('/data/meta.json', null);
  const [qFilter, setQFilter] = useState(() => params.get('filter') || '');
  const [selectedTag, setSelectedTag] = useState('all');
  const [chartView, setChartView] = useState<'bar' | 'scatter'>('bar');
  const [chartSorted, setChartSorted] = useState(false);
  const [copied, setCopied] = useState<'md' | 'link' | null>(null);

  // Prevent search engines from indexing unlisted share links
  useEffect(() => {
    if (!isUnlisted) return;
    const tag = document.createElement('meta');
    tag.name = 'robots';
    tag.content = 'noindex, nofollow';
    document.head.appendChild(tag);
    return () => {
      document.head.removeChild(tag);
    };
  }, [isUnlisted]);

  const ready = !loading && res && (isUnlisted || res.run_id === runId) ? res : null;
  usePageTitle(ready ? `${ready.name || ready.run_id}${isUnlisted ? ' (Unlisted)' : ''}` : 'Run Detail');

  const configs = useMemo(() => (ready?.configurations || []).filter((c) => c && c.id), [ready]);
  const index = useMemo(() => indexQueries(ready), [ready]);
  const availMetrics = useMemo(() => availableMetrics(ready), [ready]);
  const baseId = configs.some((c) => c.id === params.get('base')) ? params.get('base')! : configs[0]?.id || '';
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
        planChanges: queries.filter((q) => {
          const a = base?.get(q)?.plan_hash;
          const b = m.get(q)?.plan_hash;
          return Boolean(a && b && a !== b);
        }).length,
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

  if (loading) return <div className="p-12 text-center text-slate-400">Loading run…</div>;
  if (error || !ready)
    return (
      <div className="p-12 text-center space-y-3">
        <div className="text-rose-400">
          Could not load {isUnlisted ? 'unlisted run' : `run ${runId}`}: {error || 'not found'}
        </div>
        <Link to={isUnlisted ? '/my-runs' : '/runs'} className="text-sm text-sky-300 hover:underline">
          {isUnlisted ? 'Back to My Runs' : 'Back to runs'}
        </Link>
      </div>
    );

  const fmt = (v?: number | null) => fmtMetricValue(metric, v);
  const lastId = configs[configs.length - 1]?.id || baseId;
  const manifestTargets = ready.run_config?.manifest?.targets || [];
  const reqInfo = ready.run_config?.request;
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
          `| \`${s.id}\` | ${fmt(s.total)} | ${s.id === baseId ? 'baseline' : fmtChange(s.gm)} | ${s.id === baseId ? '–' : s.faster} | ${s.id === baseId ? '–' : s.slower} | ${s.id === baseId ? '–' : s.planChanges} | ${s.problems} |`,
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

  const verdictTone =
    primaryOther?.gm == null
      ? 'border-slate-800 bg-slate-900/75'
      : primaryOther.gm <= 0.95
        ? 'border-teal-400/30 bg-teal-500/10'
        : primaryOther.gm >= 1.05
          ? 'border-rose-400/30 bg-rose-500/10'
          : 'border-slate-700 bg-slate-900/75';

  return (
    <div className="space-y-5">
      {isUnlisted && (
        <div className="rounded-xl border border-amber-400/30 bg-amber-500/10 px-4 py-3 flex flex-wrap items-center justify-between gap-3 text-xs">
          <div className="flex items-center gap-2 text-amber-200">
            <EyeOff className="w-4 h-4 shrink-0 text-amber-300" />
            <span>
              <b>Unlisted Run</b> — excluded from public feeds and search engines. Accessible from{' '}
              <Link to="/my-runs" className="underline hover:text-white">
                My Runs
              </Link>{' '}
              or via this shareable link.
            </span>
          </div>
          <button
            type="button"
            onClick={handleCopyLink}
            className="inline-flex items-center gap-1.5 px-3 py-1 rounded-lg font-semibold bg-amber-400/20 text-amber-100 border border-amber-400/30 hover:bg-amber-400/30"
          >
            {copied === 'link' ? <Check className="w-3.5 h-3.5 text-teal-300" /> : <Copy className="w-3.5 h-3.5" />}
            {copied === 'link' ? 'Share Link Copied' : 'Copy Shareable Link'}
          </button>
        </div>
      )}

      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <Link to={isUnlisted ? '/my-runs' : '/runs'} className="inline-flex items-center gap-1 text-xs text-slate-400 hover:text-sky-300 mb-2">
            <ArrowLeft className="w-3.5 h-3.5" /> {isUnlisted ? 'My runs' : 'All runs'}
          </Link>
          <h1 className="text-2xl font-extrabold text-white">{ready.name || ready.run_id}</h1>
          {ready.run_config?.description && <p className="text-sm text-slate-300 mt-1.5 max-w-3xl">{ready.run_config.description}</p>}
          <div className="flex flex-wrap gap-1.5 mt-2 text-[11px]">
            <Link
              to={`/benchmarks/${encodeURIComponent(bench.name || '')}`}
              title={meta?.benchmarks?.[bench.name]?.short || 'View benchmark overview, queries & SQL'}
              className="px-2 py-0.5 rounded-full bg-sky-500/15 text-sky-200 hover:bg-sky-500/25 font-semibold transition"
            >
              {bench.title || bench.name} SF{bench.scale_factor}
            </Link>
            {bench.layout && <span className="px-2 py-0.5 rounded-full bg-slate-800 text-slate-300">{bench.layout}</span>}
            <span className="px-2 py-0.5 rounded-full bg-slate-800 text-slate-300">{ready.machine?.profile || 'machine'}</span>
            <span className="px-2 py-0.5 rounded-full bg-slate-800 text-slate-300">{queries.length} queries</span>
            <span className="px-2 py-0.5 rounded-full bg-slate-800 text-slate-300">{configs.length} configurations</span>
            <span className="px-2 py-0.5 rounded-full bg-slate-800 text-slate-400">
              {(ready.started_at || '').replace('T', ' ').slice(0, 16)}
              {ready.duration_seconds ? ` · ${Math.round(ready.duration_seconds / 60)} min` : ''}
            </span>
            {ready.settings?.repetitions != null && (
              <span className="px-2 py-0.5 rounded-full bg-slate-800 text-slate-400">
                {ready.settings.repetitions} runs · {ready.settings.warmup ?? 0} warmup · {ready.settings.rounds ?? 1} round(s)
              </span>
            )}
            {reqInfo?.issue && (
              <a
                href={`https://github.com/${reqInfo.repo || 'LakeDive/bench'}/issues/${reqInfo.issue}`}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-slate-800 text-sky-300 hover:bg-slate-700"
              >
                Issue #{reqInfo.issue} <ExternalLink className="w-2.5 h-2.5" />
              </a>
            )}
          </div>
          {ready.machine?.display && <div className="text-[11px] text-slate-500 mt-1.5">{ready.machine.display}</div>}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            onClick={handleCopyMarkdown}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-slate-900 border border-slate-800 text-slate-200 hover:border-sky-500/40"
            title="Copy PR-ready Markdown summary"
          >
            {copied === 'md' ? <Check className="w-3.5 h-3.5 text-teal-300" /> : <Copy className="w-3.5 h-3.5 text-sky-400" />}
            {copied === 'md' ? 'Copied MD' : 'Copy MD'}
          </button>
          <button
            onClick={handleExportCsv}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-slate-900 border border-slate-800 text-slate-200 hover:border-sky-500/40"
            title="Download current metric as CSV"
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
          <a
            href={`${basePath}/result.json`}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-slate-900 border border-slate-800 text-slate-200 hover:border-sky-500/40"
          >
            <FileJson className="w-3.5 h-3.5 text-sky-400" /> JSON
          </a>
          {configs.length > 1 && (
            <Link
              to={`/compare?a=${encodeURIComponent(isUnlisted ? `u:${token}` : ready.run_id)}&ca=${encodeURIComponent(baseId)}&b=${encodeURIComponent(
                isUnlisted ? `u:${token}` : ready.run_id,
              )}&cb=${encodeURIComponent(baseId === lastId ? configs[0].id : lastId)}&m=${metric}`}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-sky-500 text-slate-950 hover:bg-sky-400"
            >
              <Columns2 className="w-3.5 h-3.5" /> Compare two
            </Link>
          )}
        </div>
      </div>

      {/* Verdict banner */}
      {primaryOther && (
        <div className={`rounded-xl border px-5 py-4 flex flex-wrap items-center justify-between gap-4 ${verdictTone}`}>
          <div className="flex items-center gap-4">
            <div className={`text-3xl font-extrabold font-mono ${toneClass(primaryOther.gm)}`}>
              {fmtChange(primaryOther.gm)}
            </div>
            <div>
              <div className="text-sm font-semibold text-white">
                <span className="font-mono">{primaryOther.id}</span> is{' '}
                <span className={toneClass(primaryOther.gm)}>{fmtTimes(primaryOther.gm, metric) || 'comparable'}</span> vs{' '}
                <span className="font-mono">{baseId}</span> ({metricDef.label.toLowerCase()} geomean)
              </div>
              <div className="text-xs text-slate-400 mt-0.5 flex flex-wrap gap-x-3 gap-y-0.5">
                <span className="text-teal-300">{primaryOther.faster} faster (≥5%)</span>
                <span className="text-rose-400">{primaryOther.slower} slower (≥5%)</span>
                <span className="text-amber-300">{primaryOther.planChanges} plan changes</span>
                {primaryOther.problems > 0 ? (
                  <span className="text-rose-300">{primaryOther.problems} failed / wrong result in {primaryOther.id}</span>
                ) : totalRunProblems > 0 ? (
                  <span className="text-amber-300">{totalRunProblems} failed / wrong result across other configs</span>
                ) : (
                  <span className="text-teal-300">all queries succeeded</span>
                )}
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Change under test (Manifest + Commits) */}
      {manifestTargets.some((t) => t.pull_request || (t.commits && t.commits.length)) && (
        <div className="rounded-xl border border-slate-800 bg-slate-900/75 p-4 space-y-3">
          <div className="text-xs font-bold uppercase tracking-wider text-sky-400">Change under test</div>
          {manifestTargets.slice(1).map((t, idx) => {
            const totalCommits = t.total_commits ?? t.commits?.length ?? 0;
            return (
              <div key={idx} className="text-xs text-slate-300 space-y-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-bold text-white">{t.name || t.label || t.spec}</span>
                  {t.pull_request && t.pr_url && (
                    <a
                      href={t.pr_url}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex items-center gap-1 text-sky-300 hover:underline"
                    >
                      {t.pull_request} <ExternalLink className="w-3 h-3" />
                    </a>
                  )}
                  {t.ci_status === 'passed' && (
                    <span className="px-2 py-0.5 rounded-full bg-emerald-500/15 text-emerald-300 font-semibold">
                      upstream tests passed
                    </span>
                  )}
                  {t.ahead_by != null && (
                    <span className="px-2 py-0.5 rounded-full bg-slate-800 text-slate-300">{t.ahead_by} commit(s) ahead</span>
                  )}
                  {t.behind_by != null && t.behind_by > 0 && (
                    <span className="px-2 py-0.5 rounded-full bg-amber-500/15 text-amber-300">
                      {t.behind_by} behind baseline
                    </span>
                  )}
                </div>
                {t.pr_title && <div className="text-slate-400">{t.pr_title}</div>}
                {t.commits && t.commits.length > 0 && (
                  <details className="pt-1">
                    <summary className="cursor-pointer text-slate-400 hover:text-slate-200 select-none inline-flex items-center gap-1">
                      <GitCommit className="w-3.5 h-3.5" />
                      {totalCommits} commit{totalCommits === 1 ? '' : 's'} on top of baseline
                    </summary>
                    <ul className="mt-2 space-y-1 pl-2 border-l border-slate-800">
                      {t.commits.map((c) => (
                        <li key={c.sha} className="flex items-baseline gap-2 text-[11px]">
                          <code className="text-sky-400 shrink-0">{c.sha.slice(0, 10)}</code>
                          <span className="text-slate-300">{c.title}</span>
                        </li>
                      ))}
                      {totalCommits > t.commits.length && (
                        <li className="text-[11px] text-slate-500">… {totalCommits - t.commits.length} more</li>
                      )}
                    </ul>
                  </details>
                )}
              </div>
            );
          })}
        </div>
      )}

      {/* Metric */}
      <div className="flex flex-wrap items-center gap-3">
        <MetricPicker metrics={availMetrics} value={metric} onChange={(m) => set({ m })} />
        {configs.length > 1 && (
          <span className="text-xs text-slate-500 ml-auto">
            Baseline: <span className="font-semibold text-slate-200">{baseId}</span> (click a column header to change)
          </span>
        )}
      </div>

      {/* Configurations overview */}
      <div className={`grid gap-4 ${configs.length > 2 ? 'lg:grid-cols-5' : ''}`}>
        <div className={`overflow-x-auto rounded-xl border border-slate-800 bg-slate-900/75 ${configs.length > 2 ? 'lg:col-span-2' : ''}`}>
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-950/70 text-slate-400 border-b border-slate-800">
              <tr>
                <th className="px-3 py-2.5">Configuration</th>
                <th className="px-3 py-2.5 text-right">
                  {isPeakMetric(metric) ? 'Peak' : 'Total'} {metricDef.short}
                </th>
                <th className="px-3 py-2.5 text-right">vs baseline</th>
                <th className="px-3 py-2.5 text-right">Problems</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {cfgStats.map((s) => (
                <tr
                  key={s.id}
                  onClick={() => set({ base: s.id })}
                  className={`cursor-pointer ${s.id === baseId ? 'bg-slate-800/50' : 'hover:bg-slate-800/30'}`}
                  title="Use as baseline"
                >
                  <td className="px-3 py-2 font-mono text-slate-100 whitespace-nowrap">
                    {s.id}
                    {s.id === baseId && (
                      <span className="ml-2 px-1.5 py-0.5 rounded bg-slate-700 text-slate-200 font-sans text-[10px]">
                        baseline
                      </span>
                    )}
                    {s.start_error && (
                      <div className="text-rose-300 font-sans text-[11px] truncate max-w-xs">
                        did not start: {s.start_error}
                      </div>
                    )}
                  </td>
                  <td className="px-3 py-2 text-right font-mono text-slate-300">{fmt(s.total)}</td>
                  <td className={`px-3 py-2 text-right font-mono font-bold ${toneClass(s.gm)}`} title={fmtTimes(s.gm, metric)}>
                    {s.id === baseId ? '–' : fmtChange(s.gm)}
                  </td>
                  <td className={`px-3 py-2 text-right font-mono ${s.problems ? 'text-rose-300' : 'text-slate-500'}`}>
                    {s.problems}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="px-3 py-2 text-[10px] text-slate-500 border-t border-slate-800">
            &quot;vs baseline&quot; is the geometric mean of the per-query ratios. Click a row to make it the baseline.
          </div>
        </div>

        {configs.length > 2 && (
          <div className="lg:col-span-3 rounded-xl border border-slate-800 bg-slate-900/75 p-4">
            <div className="text-sm font-bold text-white">
              {metricDef.label} vs {baseId}
            </div>
            <div className="text-[11px] text-slate-500 mb-2">Geomean change per configuration, lower is better.</div>
            <div className="h-56">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={trend} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis dataKey="label" stroke="#64748b" fontSize={11} />
                  <YAxis stroke="#64748b" fontSize={11} width={52} tickFormatter={(v) => `${Number(v).toFixed(0)}%`} />
                  <ReferenceLine y={0} stroke="#475569" />
                  <Tooltip
                    contentStyle={{ backgroundColor: '#0f172a', border: '1px solid #334155', borderRadius: 10, fontSize: 12 }}
                    formatter={(v) => [v == null ? '–' : `${Number(v) > 0 ? '+' : ''}${Number(v).toFixed(1)}%`, 'geomean change']}
                    labelFormatter={(_, p) => (p?.[0]?.payload as { id?: string })?.id || ''}
                  />
                  <Line type="linear" dataKey="gm" stroke="#38bdf8" strokeWidth={2} dot={{ r: 3 }} isAnimationActive={false} connectNulls />
                </LineChart>
              </ResponsiveContainer>
            </div>
          </div>
        )}
      </div>

      {/* 2-Config Per-Query Change Chart */}
      {configs.length === 2 && primaryOther && twoCfgPoints.length > 0 && (
        <div className="rounded-2xl border border-slate-800 bg-slate-900/75 p-5">
          <div className="flex flex-wrap items-center justify-between gap-3 mb-3">
            <div>
              <h3 className="font-bold text-sm text-white">
                {chartView === 'bar'
                  ? `${metricDef.label} change per query (${primaryOther.id} vs ${baseId})`
                  : `${metricDef.label}: ${baseId} vs ${primaryOther.id} (log-log scatter)`}
              </h3>
              <div className="text-[11px] text-slate-500 mt-0.5">
                {chartView === 'bar'
                  ? `Below zero: ${primaryOther.id} is better. Log scale. Click a bar to inspect that query.`
                  : `Below the diagonal: ${primaryOther.id} is better. Click a dot to inspect that query.`}
              </div>
            </div>
            <div className="flex items-center gap-3 text-xs">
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
              points={twoCfgPoints}
              metric={metric}
              labelA={baseId}
              labelB={primaryOther.id}
              onSelect={(q) => {
                set({ q });
                setQFilter('');
                setSelectedTag('all');
              }}
            />
          ) : (
            <ScatterCompareChart
              points={twoCfgPoints}
              metric={metric}
              labelA={baseId}
              labelB={primaryOther.id}
              onSelect={(q) => {
                set({ q });
                setQFilter('');
                setSelectedTag('all');
              }}
            />
          )}
        </div>
      )}

      {tagImpacts.length > 0 && (
        <TagBreakdown
          items={tagImpacts}
          selected={selectedTag}
          onSelect={setSelectedTag}
          descriptions={meta?.tags}
        />
      )}

      {/* Query matrix */}
      <div className="space-y-3">
        <div className="flex flex-wrap items-center gap-3">
          <h3 className="text-sm font-bold text-white">Queries</h3>
          <input
            type="search"
            value={qFilter}
            onChange={(e) => setQFilter(e.target.value)}
            placeholder="Filter query id…"
            className="px-3 py-1.5 rounded-lg bg-slate-900 border border-slate-800 text-xs text-slate-100"
          />
          <span className="text-xs text-slate-500 ml-auto">
            Cells show the median and the change against the baseline column. Click a row for every metric and the SQL.
          </span>
        </div>
        <div className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-900/75">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-950/70 text-slate-400 border-b border-slate-800">
              <tr>
                <th className="px-3 py-2.5 sticky left-0 bg-slate-950">Query</th>
                {configs.map((c) => (
                  <th
                    key={c.id}
                    onClick={() => set({ base: c.id })}
                    className={`px-3 py-2.5 text-right whitespace-nowrap cursor-pointer hover:text-white ${
                      c.id === baseId ? 'text-slate-100' : ''
                    }`}
                    title="Use as baseline"
                  >
                    {c.version || c.id}
                    {c.id === baseId && <div className="text-[10px] font-normal text-slate-500">baseline</div>}
                    {c.version &&
                      c.id !== baseId &&
                      c.id.includes('/') &&
                      c.id.split('/').slice(1).join('/') !== 'default' && (
                        <div className="text-[10px] font-normal text-slate-600">{c.id.split('/').slice(1).join('/')}</div>
                      )}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {shown.map((q) => {
                const baseEntry = index.get(baseId)?.get(q);
                const base = metricValue(baseEntry, metric);
                const isOpen = open === q;
                return (
                  <Fragment key={q}>
                    <tr
                      id={`row-${q}`}
                      onClick={() => set({ q: isOpen ? null : q })}
                      className={`cursor-pointer ${isOpen ? 'bg-slate-800/50' : 'hover:bg-slate-800/30'}`}
                    >
                      <td className="px-3 py-1.5 font-mono font-bold text-sky-300 whitespace-nowrap sticky left-0 bg-slate-900">
                        <div>
                          {isOpen ? (
                            <ChevronDown className="inline w-3.5 h-3.5 mr-1 text-slate-500" />
                          ) : (
                            <ChevronRight className="inline w-3.5 h-3.5 mr-1 text-slate-500" />
                          )}
                          {q}
                          {bench.name && (
                            <Link
                              to={`/queries/${encodeURIComponent(bench.name)}/${encodeURIComponent(q)}`}
                              onClick={(e) => e.stopPropagation()}
                              title="Release history for this query"
                              className="ml-1.5 inline-flex text-slate-500 hover:text-sky-400 align-middle"
                            >
                              <History className="w-3 h-3" />
                            </Link>
                          )}
                        </div>
                        {queryMeta?.[q]?.about && (
                          <div className="font-sans font-normal text-[10px] text-slate-500 truncate max-w-[220px]" title={queryMeta[q].about}>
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
                            className="px-3 py-1.5 text-right font-mono whitespace-nowrap"
                            style={bad ? undefined : tintStyle(r, ci?.significant)}
                            title={ciStr ? `95% CI ${ciStr}${ci?.significant ? ' (significant)' : ' (not significant)'}` : undefined}
                          >
                            {!e ? (
                              <span className="text-slate-600">–</span>
                            ) : bad ? (
                              <span className="text-rose-300 font-sans" title={e.error || undefined}>
                                {e.status !== 'ok' ? e.status : 'wrong result'}
                              </span>
                            ) : (
                              <>
                                <div className={c.id === baseId ? 'text-slate-100' : 'text-slate-200'}>
                                  {fmt(v)}
                                  {cv != null && cv >= 0.1 && (
                                    <span className="ml-1 text-[10px] text-amber-300" title={`CV ${(cv * 100).toFixed(1)}%`}>
                                      ±{(cv * 100).toFixed(0)}%
                                    </span>
                                  )}
                                </div>
                                {c.id !== baseId && (
                                  <div className={`text-[10px] ${toneClass(r, ci?.significant)}`}>{fmtChange(r)}</div>
                                )}
                              </>
                            )}
                          </td>
                        );
                      })}
                    </tr>
                    {isOpen && (
                      <tr className="bg-slate-950/60">
                        <td colSpan={configs.length + 1} className="px-5 py-4">
                          <QueryDetail
                            query={q}
                            benchmarkId={bench.name}
                            about={queryMeta?.[q]?.about}
                            tags={queryMeta?.[q]?.tags}
                            tagDescriptions={meta?.tags}
                            sides={[
                              { label: baseId, entry: baseEntry },
                              ...configs
                                .filter((c) => c.id !== baseId)
                                .map((c) => ({ label: c.id, entry: index.get(c.id)?.get(q) })),
                            ]}
                            planSides={[
                              { label: baseId, runId: ready.run_id, basePath: basePath || undefined, configId: baseId, planHash: baseEntry?.plan_hash },
                              ...configs
                                .filter((c) => c.id !== baseId)
                                .map((c) => ({
                                  label: c.id,
                                  runId: ready.run_id,
                                  basePath: basePath || undefined,
                                  configId: c.id,
                                  planHash: index.get(c.id)?.get(q)?.plan_hash,
                                })),
                            ]}
                            sql={sqlFor(ready, q)}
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

      {/* Profiling, Config Diff & Dataset / Iceberg Layout */}
      <ProfilingPanel runId={ready.run_id} basePath={basePath || undefined} hasProfile={ready.has_profile} />
      <ConfigDiffPanel rows={configDiffRows} columns={configs.map((c) => c.id)} />
      <DatasetPanel result={ready} />
    </div>
  );
}
