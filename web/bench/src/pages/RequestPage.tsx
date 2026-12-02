import { ReactNode, useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { ArrowRight, Bot, Check, Copy, ExternalLink, Sparkles, Terminal } from 'lucide-react';
import { SiteMeta } from '../types';
import { useJson } from '../utils';
import { copyText, usePageTitle } from '../export';
import { Button, PageHeader, SegmentedControl, Select, buttonClass, fieldClass } from '../ui/controls';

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

  const copy = async (which: 'cli' | 'mcp', text: string) => {
    if (await copyText(text)) {
      setCopied(which);
      setTimeout(() => setCopied(null), 1800);
    }
  };

  return (
    <div className="space-y-6 max-w-4xl">
      <PageHeader
        icon={<Sparkles />}
        title="Benchmark request builder"
        description="Configure your comparison below to open a pre-filled GitHub benchmark issue, run locally via CLI, or hand off to an AI agent via MCP."
      />

      <div className="ld-card divide-y divide-line">
        {/* Targets */}
        <section className="p-4 sm:p-5 space-y-4" aria-labelledby="req-targets">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <SectionTitle n={1} id="req-targets">Targets to compare</SectionTitle>
            <div className="ld-scroll-x max-w-full">
              <SegmentedControl<'pr' | 'custom'>
                ariaLabel="Target type"
                size="sm"
                value={mode}
                onChange={setMode}
                options={[
                  { value: 'pr', label: 'Trino PR' },
                  { value: 'custom', label: 'Releases / branch / image' },
                ]}
              />
            </div>
          </div>

          {mode === 'pr' ? (
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <Field label="Trino pull request #" htmlFor="req-pr">
                <input
                  id="req-pr"
                  type="text"
                  inputMode="numeric"
                  value={prNumber}
                  onChange={(e) => setPrNumber(e.target.value)}
                  placeholder="e.g. 24123"
                  className={`${fieldClass} w-full h-9 px-3 font-mono`}
                />
              </Field>
              <div className="flex sm:items-end min-w-0">
                <div className="text-xs text-muted w-full leading-relaxed sm:pb-2.5">
                  Compares <code className="font-mono text-fg break-all">{effectiveChange || 'pr:<N>'}</code> against its merge
                  base <code className="font-mono text-fg break-all">{effectiveBaseline || 'pr-base:<N>'}</code>.
                </div>
              </div>
            </div>
          ) : (
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <Field label="Baseline target" htmlFor="req-baseline">
                <input
                  id="req-baseline"
                  type="text"
                  value={baseline}
                  onChange={(e) => setBaseline(e.target.value)}
                  placeholder="483, latest, github:trinodb/trino@master"
                  className={`${fieldClass} w-full h-9 px-3 font-mono`}
                />
              </Field>
              <Field label="Change target" htmlFor="req-change">
                <input
                  id="req-change"
                  type="text"
                  value={change}
                  onChange={(e) => setChange(e.target.value)}
                  placeholder="484, github:you/trino@branch, image:ghcr.io/..."
                  className={`${fieldClass} w-full h-9 px-3 font-mono`}
                />
              </Field>
            </div>
          )}

          <Field label="What are you testing?" hint="Optional" htmlFor="req-desc">
            <input
              id="req-desc"
              type="text"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="e.g. Iceberg row-group pruning"
              className={`${fieldClass} w-full h-9 px-3`}
            />
          </Field>
        </section>

        {/* Benchmark, SF, Profile, Preset */}
        <section className="p-4 sm:p-5 space-y-4" aria-labelledby="req-bench">
          <SectionTitle n={2} id="req-bench">Benchmark and cluster</SectionTitle>
          <div className="grid grid-cols-1 min-[420px]:grid-cols-2 sm:grid-cols-4 gap-3">
            <Field label="Benchmark" htmlFor="req-benchmark">
              <Select id="req-benchmark" className="w-full" value={benchmark} onChange={(e) => setBenchmark(e.target.value)}>
                {benchmarks.map((b) => (
                  <option key={b} value={b}>
                    {meta?.benchmarks?.[b]?.title || b}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Scale factor" htmlFor="req-sf">
              <Select id="req-sf" className="w-full" value={effectiveSf} onChange={(e) => setScaleFactor(e.target.value)}>
                {allowedSfs.map((sf) => (
                  <option key={sf} value={sf}>
                    SF{sf}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Cluster profile" htmlFor="req-profile">
              <Select id="req-profile" className="w-full" value={profile} onChange={(e) => setProfile(e.target.value)}>
                {HOSTED_PROFILES.map((p) => (
                  <option key={p} value={p}>
                    {p}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Repetitions preset" htmlFor="req-preset">
              <Select id="req-preset" className="w-full" value={preset} onChange={(e) => setPreset(e.target.value)}>
                {['quick', 'standard', 'thorough'].map((p) => (
                  <option key={p} value={p}>
                    {p}
                  </option>
                ))}
              </Select>
            </Field>
          </div>
          {(meta?.benchmarks?.[benchmark]?.short || meta?.profiles?.[profile]?.description) && (
            <div className="space-y-1 text-xs text-muted leading-relaxed">
              {meta?.benchmarks?.[benchmark]?.short && (
                <p>
                  {meta.benchmarks[benchmark].short}{' '}
                  <Link
                    to={`/benchmarks/${encodeURIComponent(benchmark)}`}
                    className="inline-flex items-center gap-1 text-accent-text hover:underline font-medium"
                  >
                    View queries and layouts <ArrowRight className="w-3 h-3" />
                  </Link>
                </p>
              )}
              {meta?.profiles?.[profile]?.description && <p>{meta.profiles[profile].description}</p>}
            </div>
          )}
        </section>

        {/* Queries */}
        <section className="p-4 sm:p-5 space-y-4" aria-labelledby="req-queries">
          <SectionTitle n={3} id="req-queries">Query selection</SectionTitle>
          <div className="flex flex-wrap items-center gap-2">
            <div className="ld-scroll-x max-w-full">
              <SegmentedControl<'all' | 'quick' | 'tag' | 'custom'>
                ariaLabel="Query selection"
                value={queryMode}
                onChange={setQueryMode}
                options={[
                  { value: 'quick', label: <>Quick<span className="hidden sm:inline">&nbsp;subset</span></>, title: 'Quick subset' },
                  { value: 'all', label: <>All<span className="hidden sm:inline">&nbsp;queries</span></>, title: 'All queries' },
                  { value: 'tag', label: <>By<span className="hidden sm:inline">&nbsp;SQL</span>&nbsp;tag</>, title: 'By SQL tag' },
                  { value: 'custom', label: <>Custom<span className="hidden sm:inline">&nbsp;list</span></>, title: 'Custom list' },
                ]}
              />
            </div>
            {queryMode === 'tag' && (
              <Select aria-label="SQL tag" value={selectedTag} onChange={(e) => setSelectedTag(e.target.value)}>
                {allTags.map((t) => (
                  <option key={t} value={t}>
                    tag:{t}
                  </option>
                ))}
              </Select>
            )}
            {queryMode === 'custom' && (
              <input
                type="text"
                aria-label="Query list"
                value={customQueries}
                onChange={(e) => setCustomQueries(e.target.value)}
                placeholder="q01,q06,q18"
                className={`${fieldClass} px-2.5 font-mono w-full sm:w-56`}
              />
            )}
          </div>
        </section>

        {/* Primary CTA */}
        <div className="p-4 sm:p-5 bg-surface-2 rounded-b-xl flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <p className="text-xs text-muted leading-relaxed">
            {canSubmit ? (
              <>
                Opens a pre-filled GitHub issue on <code className="font-mono text-fg">{REPO}</code> for bot validation
                and maintainer approval.
              </>
            ) : (
              <span className="text-warn">{mode === 'pr' ? 'Enter a Trino pull request number above to continue.' : 'Enter a baseline and a change target above to continue.'}</span>
            )}
          </p>
          <a
            href={canSubmit ? githubIssueUrl : undefined}
            target="_blank"
            rel="noreferrer"
            aria-disabled={!canSubmit}
            className={buttonClass(
              'primary',
              'md',
              `shrink-0 ${canSubmit ? '' : '!bg-raised-2 !text-muted !shadow-none pointer-events-none'}`,
            )}
          >
            <Sparkles className="w-3.5 h-3.5" />
            Open pre-filled GitHub issue
            <ExternalLink className="w-3.5 h-3.5 opacity-80" />
          </a>
        </div>
      </div>

      {/* Alternative execution: CLI & MCP */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        <div className="ld-card p-4 space-y-2.5 min-w-0">
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-[13px] font-semibold text-fg flex items-center gap-1.5">
              <Terminal className="w-3.5 h-3.5 text-muted" /> Run locally via CLI
            </h2>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => copy('cli', cliCommand)}
              aria-label={copied === 'cli' ? 'Copied CLI command' : 'Copy CLI command'}
              className={copied === 'cli' ? 'text-good hover:text-good' : ''}
            >
              {copied === 'cli' ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />}
              {copied === 'cli' ? 'Copied' : 'Copy'}
            </Button>
          </div>
          <pre className="p-3 rounded-lg bg-surface-2 border border-line font-mono text-[12.5px] leading-relaxed text-fg-2 overflow-x-auto">
            {cliCommand}
          </pre>
        </div>

        <div className="ld-card p-4 space-y-2.5 min-w-0">
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-[13px] font-semibold text-fg flex items-center gap-1.5">
              <Bot className="w-3.5 h-3.5 text-muted" /> Prompt for AI agent (MCP)
            </h2>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => copy('mcp', mcpPrompt)}
              aria-label={copied === 'mcp' ? 'Copied MCP prompt' : 'Copy MCP prompt'}
              className={copied === 'mcp' ? 'text-good hover:text-good' : ''}
            >
              {copied === 'mcp' ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />}
              {copied === 'mcp' ? 'Copied' : 'Copy'}
            </Button>
          </div>
          <pre className="p-3 rounded-lg bg-surface-2 border border-line font-mono text-[12.5px] leading-relaxed text-fg-2 whitespace-pre-wrap break-words">
            {mcpPrompt}
          </pre>
        </div>
      </div>
    </div>
  );
}

function SectionTitle({ n, id, children }: { n: number; id: string; children: ReactNode }) {
  return (
    <h2 id={id} className="flex items-center gap-2.5 text-sm font-semibold text-fg">
      <span
        className="grid place-items-center w-5 h-5 rounded-full bg-raised text-[11px] font-semibold text-fg-2 tabular-nums ring-1 ring-inset ring-line-strong"
        aria-hidden
      >
        {n}
      </span>
      {children}
    </h2>
  );
}

function Field({
  label,
  hint,
  htmlFor,
  children,
}: {
  label: string;
  hint?: string;
  htmlFor: string;
  children: ReactNode;
}) {
  return (
    <div className="min-w-0">
      <label htmlFor={htmlFor} className="flex items-baseline gap-1.5 text-xs font-medium text-fg-2 mb-1.5">
        {label}
        {hint && <span className="font-normal text-faint">{hint}</span>}
      </label>
      {children}
    </div>
  );
}
