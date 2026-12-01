import { useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { Bot, Check, Copy, ExternalLink, Sparkles, Terminal } from 'lucide-react';
import { SiteMeta } from '../types';
import { useJson } from '../utils';
import { copyText, usePageTitle } from '../export';

const REPO = 'LakeDive/bench';

const BENCH_FORM_OPTION: Record<string, string> = {
  tpch: 'tpch (TPC-H derived, 22 queries)',
  tpcds: 'tpcds (TPC-DS derived, 99 queries)',
  clickbench: 'clickbench (ClickBench derived, 43 queries on one wide table)',
  hierarchy: 'hierarchy (recursive queries over 30-level trees with 15+ joins, on TPC-DS tables)',
  logistics: 'logistics (access control - row filters, column masks, metadata - needs access control for most queries)',
};

const HOSTED_PROFILES = ['gh-standard', 'gh-distributed', 'colab-highmem'];

export function RequestPage() {
  usePageTitle('Request Benchmark');
  const [searchParams] = useSearchParams();
  const { data: meta } = useJson<SiteMeta | null>('/data/meta.json', null);

  const [mode, setMode] = useState<'pr' | 'custom'>('pr');
  const [prNumber, setPrNumber] = useState('');
  const [baseline, setBaseline] = useState('483');
  const [change, setChange] = useState('484');
  const [description, setDescription] = useState('');
  const [benchmark, setBenchmark] = useState(() => searchParams.get('bench') || 'tpch');
  const [scaleFactor, setScaleFactor] = useState('1');
  const [profile, setProfile] = useState('gh-standard');
  const [preset, setPreset] = useState('quick');
  const [queryMode, setQueryMode] = useState<'all' | 'quick' | 'tag' | 'custom'>('quick');
  const [selectedTag, setSelectedTag] = useState('window');
  const [customQueries, setCustomQueries] = useState('q01,q06');
  const [copied, setCopied] = useState<'cli' | 'mcp' | null>(null);

  const benchmarks = useMemo(
    () => (meta?.benchmarks ? Object.keys(meta.benchmarks) : ['tpch', 'tpcds', 'clickbench', 'hierarchy', 'logistics']),
    [meta],
  );
  const allTags = useMemo(() => (meta?.tags ? Object.keys(meta.tags) : ['window', 'many-joins', 'aggregation', 'recursive', 'point-lookup']), [meta]);

  const allowedSfs = useMemo(() => {
    const profSfs = meta?.profiles?.[profile]?.scale_factors?.[benchmark];
    if (profSfs && profSfs.length > 0) return profSfs.map(String);
    const benchSfs = meta?.benchmarks?.[benchmark]?.scale_factors;
    if (benchSfs && benchSfs.length > 0) return benchSfs.map(String);
    return ['1', '10'];
  }, [meta, profile, benchmark]);

  const effectiveSf = allowedSfs.includes(scaleFactor) ? scaleFactor : allowedSfs[0] || '1';
  const prClean = prNumber.trim().replace(/^#/, '');
  const effectiveBaseline = mode === 'pr' ? (prClean ? `pr-base:${prClean}` : '') : baseline.trim();
  const effectiveChange = mode === 'pr' ? (prClean ? `pr:${prClean}` : '') : change.trim();
  const effectiveQueries =
    queryMode === 'all'
      ? 'all'
      : queryMode === 'quick'
        ? 'quick'
        : queryMode === 'tag'
          ? `tag:${selectedTag}`
          : customQueries.replace(/\s*,\s*/g, ',').trim() || 'quick';

  const issueTitle = `Benchmark: ${effectiveChange || 'change'} vs ${effectiveBaseline || 'baseline'} on ${benchmark} SF${effectiveSf}`;

  const githubIssueUrl = useMemo(() => {
    const p = new URLSearchParams({
      template: 'benchmark.yml',
      title: issueTitle,
      description: description.trim() || `Compare ${effectiveChange} against ${effectiveBaseline} on ${benchmark} SF${effectiveSf}.`,
      baseline: effectiveBaseline,
      change: effectiveChange,
      benchmark: BENCH_FORM_OPTION[benchmark] || benchmark,
      scale_factor: effectiveSf,
      profile,
      preset,
      queries: effectiveQueries,
    });
    return `https://github.com/${REPO}/issues/new?${p.toString()}`;
  }, [issueTitle, description, effectiveBaseline, effectiveChange, benchmark, effectiveSf, profile, preset, effectiveQueries]);

  const cliCommand = `uv run ldbench compare ${effectiveBaseline || 'pr-base:<N>'} ${effectiveChange || 'pr:<N>'} -b ${benchmark} --sf ${effectiveSf} -q '${effectiveQueries}'`;
  const mcpPrompt = `Use the LakeDive MCP tool open_benchmark_issue to benchmark ${effectiveChange || 'pr:<N>'} against ${effectiveBaseline || 'pr-base:<N>'} on ${benchmark} SF${effectiveSf} using profile ${profile}, preset ${preset}, queries "${effectiveQueries}".${description.trim() ? ` Description: ${description.trim()}` : ''}`;

  const canSubmit = Boolean(effectiveBaseline && effectiveChange);

  return (
    <div className="space-y-6 max-w-4xl">
      <div>
        <h1 className="text-2xl font-extrabold text-white flex items-center gap-2.5">
          <Sparkles className="w-6 h-6 text-sky-400" />
          Benchmark Request Builder
        </h1>
        <p className="text-sm text-slate-400 mt-1">
          Configure your comparison below to open a pre-filled GitHub benchmark issue, run locally via CLI, or hand off to an AI agent via MCP.
        </p>
      </div>

      <div className="rounded-2xl border border-slate-800 bg-slate-900/75 p-5 space-y-5">
        {/* Targets */}
        <div className="space-y-3">
          <div className="flex items-center justify-between gap-2">
            <label className="text-xs font-bold uppercase tracking-wider text-sky-400">1. Targets to Compare</label>
            <div className="inline-flex rounded-lg bg-slate-950 border border-slate-800 p-0.5 text-xs">
              <button
                type="button"
                onClick={() => setMode('pr')}
                className={`px-2.5 py-1 rounded-md font-semibold ${
                  mode === 'pr' ? 'bg-sky-500/20 text-sky-200' : 'text-slate-400 hover:text-slate-200'
                }`}
              >
                Trino PR
              </button>
              <button
                type="button"
                onClick={() => setMode('custom')}
                className={`px-2.5 py-1 rounded-md font-semibold ${
                  mode === 'custom' ? 'bg-sky-500/20 text-sky-200' : 'text-slate-400 hover:text-slate-200'
                }`}
              >
                Releases / Branch / Image
              </button>
            </div>
          </div>

          {mode === 'pr' ? (
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label className="block text-xs text-slate-400 mb-1">Trino Pull Request #</label>
                <input
                  type="text"
                  value={prNumber}
                  onChange={(e) => setPrNumber(e.target.value)}
                  placeholder="e.g. 24123"
                  className="w-full px-3 py-2 rounded-lg bg-slate-950 border border-slate-800 text-sm text-slate-100 font-mono"
                />
              </div>
              <div className="flex items-end">
                <div className="text-xs text-slate-400 bg-slate-950/70 border border-slate-800 rounded-lg px-3 py-2 w-full">
                  Compares <code className="text-sky-300">{effectiveChange || 'pr:<N>'}</code> against its merge base{' '}
                  <code className="text-sky-300">{effectiveBaseline || 'pr-base:<N>'}</code>.
                </div>
              </div>
            </div>
          ) : (
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label className="block text-xs text-slate-400 mb-1">Baseline target</label>
                <input
                  type="text"
                  value={baseline}
                  onChange={(e) => setBaseline(e.target.value)}
                  placeholder="483, latest, github:trinodb/trino@master"
                  className="w-full px-3 py-2 rounded-lg bg-slate-950 border border-slate-800 text-sm text-slate-100 font-mono"
                />
              </div>
              <div>
                <label className="block text-xs text-slate-400 mb-1">Change target</label>
                <input
                  type="text"
                  value={change}
                  onChange={(e) => setChange(e.target.value)}
                  placeholder="484, github:you/trino@branch, image:ghcr.io/..."
                  className="w-full px-3 py-2 rounded-lg bg-slate-950 border border-slate-800 text-sm text-slate-100 font-mono"
                />
              </div>
            </div>
          )}

          <div>
            <label className="block text-xs text-slate-400 mb-1">What are you testing? (optional)</label>
            <input
              type="text"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="e.g. Push dynamic filter bounds into Iceberg row-group pruning"
              className="w-full px-3 py-2 rounded-lg bg-slate-950 border border-slate-800 text-sm text-slate-100"
            />
          </div>
        </div>

        {/* Benchmark, SF, Profile, Preset */}
        <div className="space-y-3 pt-2 border-t border-slate-800">
          <label className="text-xs font-bold uppercase tracking-wider text-sky-400 block">2. Benchmark &amp; Cluster</label>
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
            <div>
              <label className="block text-xs text-slate-400 mb-1">Benchmark</label>
              <select
                value={benchmark}
                onChange={(e) => setBenchmark(e.target.value)}
                className="w-full px-3 py-2 rounded-lg bg-slate-950 border border-slate-800 text-xs font-semibold text-slate-100"
              >
                {benchmarks.map((b) => (
                  <option key={b} value={b}>
                    {meta?.benchmarks?.[b]?.title || b}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-xs text-slate-400 mb-1">Scale Factor</label>
              <select
                value={effectiveSf}
                onChange={(e) => setScaleFactor(e.target.value)}
                className="w-full px-3 py-2 rounded-lg bg-slate-950 border border-slate-800 text-xs font-semibold text-slate-100"
              >
                {allowedSfs.map((sf) => (
                  <option key={sf} value={sf}>
                    SF{sf}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-xs text-slate-400 mb-1">Cluster Profile</label>
              <select
                value={profile}
                onChange={(e) => setProfile(e.target.value)}
                className="w-full px-3 py-2 rounded-lg bg-slate-950 border border-slate-800 text-xs font-semibold text-slate-100"
              >
                {HOSTED_PROFILES.map((p) => (
                  <option key={p} value={p}>
                    {p}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-xs text-slate-400 mb-1">Repetitions Preset</label>
              <select
                value={preset}
                onChange={(e) => setPreset(e.target.value)}
                className="w-full px-3 py-2 rounded-lg bg-slate-950 border border-slate-800 text-xs font-semibold text-slate-100"
              >
                {['quick', 'standard', 'thorough'].map((p) => (
                  <option key={p} value={p}>
                    {p}
                  </option>
                ))}
              </select>
            </div>
          </div>
          {meta?.benchmarks?.[benchmark]?.short && (
            <div className="text-[11px] text-slate-400">
              {meta.benchmarks[benchmark].short}{' '}
              <Link to={`/benchmarks/${encodeURIComponent(benchmark)}`} className="text-sky-400 hover:underline">
                View queries &amp; layouts →
              </Link>
            </div>
          )}
          {meta?.profiles?.[profile]?.description && (
            <div className="text-[11px] text-slate-400">{meta.profiles[profile].description}</div>
          )}
        </div>

        {/* Queries */}
        <div className="space-y-3 pt-2 border-t border-slate-800">
          <label className="text-xs font-bold uppercase tracking-wider text-sky-400 block">3. Query Selection</label>
          <div className="flex flex-wrap items-center gap-2">
            {(
              [
                ['quick', 'Quick subset'],
                ['all', 'All queries'],
                ['tag', 'By SQL tag'],
                ['custom', 'Custom list'],
              ] as const
            ).map(([k, lbl]) => (
              <button
                key={k}
                type="button"
                onClick={() => setQueryMode(k)}
                className={`px-3 py-1.5 rounded-lg text-xs font-semibold transition ${
                  queryMode === k ? 'bg-sky-500 text-slate-950' : 'bg-slate-950 border border-slate-800 text-slate-300 hover:border-slate-600'
                }`}
              >
                {lbl}
              </button>
            ))}
            {queryMode === 'tag' && (
              <select
                value={selectedTag}
                onChange={(e) => setSelectedTag(e.target.value)}
                className="px-3 py-1.5 rounded-lg bg-slate-950 border border-slate-800 text-xs text-slate-100"
              >
                {allTags.map((t) => (
                  <option key={t} value={t}>
                    tag:{t}
                  </option>
                ))}
              </select>
            )}
            {queryMode === 'custom' && (
              <input
                type="text"
                value={customQueries}
                onChange={(e) => setCustomQueries(e.target.value)}
                placeholder="q01,q06,q18"
                className="px-3 py-1.5 rounded-lg bg-slate-950 border border-slate-800 text-xs font-mono text-slate-100"
              />
            )}
          </div>
        </div>

        {/* Primary CTA */}
        <div className="pt-3 border-t border-slate-800 flex flex-wrap items-center justify-between gap-3">
          <div className="text-xs text-slate-400">
            Opens a pre-filled GitHub issue on <code className="text-sky-300">{REPO}</code> for bot validation &amp; maintainer approval.
          </div>
          <a
            href={canSubmit ? githubIssueUrl : undefined}
            target="_blank"
            rel="noreferrer"
            className={`inline-flex items-center gap-2 px-4 py-2.5 rounded-xl text-xs font-bold transition ${
              canSubmit
                ? 'bg-gradient-to-r from-sky-400 to-teal-300 text-slate-950 hover:brightness-110 shadow-lg shadow-sky-500/20'
                : 'bg-slate-800 text-slate-500 pointer-events-none'
            }`}
          >
            <Sparkles className="w-4 h-4" />
            Open Pre-Filled GitHub Issue
            <ExternalLink className="w-3.5 h-3.5" />
          </a>
        </div>
      </div>

      {/* Alternative execution: CLI & MCP */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        <div className="rounded-xl border border-slate-800 bg-slate-900/75 p-4 space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-xs font-bold text-white flex items-center gap-1.5">
              <Terminal className="w-3.5 h-3.5 text-sky-400" /> Run Locally via CLI
            </span>
            <button
              type="button"
              onClick={async () => {
                if (await copyText(cliCommand)) {
                  setCopied('cli');
                  setTimeout(() => setCopied(null), 1800);
                }
              }}
              className="inline-flex items-center gap-1 text-[11px] text-slate-300 hover:text-white"
            >
              {copied === 'cli' ? <Check className="w-3 h-3 text-teal-300" /> : <Copy className="w-3 h-3" />}
              {copied === 'cli' ? 'Copied' : 'Copy'}
            </button>
          </div>
          <pre className="p-3 rounded-lg bg-slate-950 border border-slate-800 text-[11px] text-slate-200 overflow-x-auto">
            {cliCommand}
          </pre>
        </div>

        <div className="rounded-xl border border-violet-500/25 bg-slate-900/75 p-4 space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-xs font-bold text-white flex items-center gap-1.5">
              <Bot className="w-3.5 h-3.5 text-violet-300" /> Prompt for AI Agent (MCP)
            </span>
            <button
              type="button"
              onClick={async () => {
                if (await copyText(mcpPrompt)) {
                  setCopied('mcp');
                  setTimeout(() => setCopied(null), 1800);
                }
              }}
              className="inline-flex items-center gap-1 text-[11px] text-slate-300 hover:text-white"
            >
              {copied === 'mcp' ? <Check className="w-3 h-3 text-teal-300" /> : <Copy className="w-3 h-3" />}
              {copied === 'mcp' ? 'Copied' : 'Copy'}
            </button>
          </div>
          <pre className="p-3 rounded-lg bg-slate-950 border border-slate-800 text-[11px] text-slate-200 whitespace-pre-wrap">
            {mcpPrompt}
          </pre>
        </div>
      </div>
    </div>
  );
}
