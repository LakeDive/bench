import { ReactNode, useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { ArrowRight, Bot, Check, Copy, ExternalLink, Sparkles, Terminal } from 'lucide-react';
import { ProfileMeta, SiteIndex, SiteMeta } from '../types';
import { useJson } from '../utils';
import { copyText, usePageTitle } from '../export';
import { Button, PageHeader, SegmentedControl, Select, buttonClass, fieldClass } from '../ui/controls';

type Kind = 'benchmark' | 'load' | 'replay';

/** Issue-form headings, in the order the bots parse them (src/ldbench/request.py ISSUE_FIELDS). */
const HEADINGS: Array<[string, string]> = [
  ['description', 'What are you testing?'],
  ['baseline', 'Baseline'],
  ['change', 'Change'],
  ['more', 'More targets'],
  ['benchmark', 'Benchmark'],
  ['layouts', 'Table layouts'],
  ['scale_factor', 'Scale factor'],
  ['profile', 'Cluster profile'],
  ['preset', 'Repetitions'],
  ['queries', 'Queries'],
  ['match', 'Query filter'],
  ['variants', 'Settings variants'],
  ['access_control', 'Access control'],
  ['profile_mode', 'Profile mode'],
  ['load_preset', 'Load test'],
  ['run_labels', 'Run labels'],
  ['resource_groups_config', 'Resource groups configuration'],
  ['caching', 'Caching'],
  ['replay_table', 'Replay audit table'],
  ['replay_from', 'Replay from'],
  ['replay_to', 'Replay to'],
  ['replay_filters', 'Replay filters'],
  ['replay_speed', 'Replay speed'],
  ['replay_multiplier', 'Replay multiplier'],
  ['replay_identity', 'Replay identity'],
  ['replay_source', 'Replay source'],
  ['replay_client_tags', 'Replay client tags'],
];

const sfsOf = (p: ProfileMeta | undefined, bench: string): string[] => {
  const s = p?.scale_factors;
  if (!s) return [];
  return (Array.isArray(s) ? s : s[bench] || []).map(String);
};

/** The request page of every deployment (hosted or on-prem, GitHub or GitLab): every choice comes from the site's
 * meta.json (the deployment's reviewed profiles, presets, variants, load tests and replay tables), and the request is
 * opened as an issue where the deployment's bot validates and runs it. */
export function RequestPage() {
  usePageTitle('Request a run');
  const [searchParams] = useSearchParams();
  const { data: meta } = useJson<SiteMeta | null>('/data/meta.json', null);
  const { data: index } = useJson<SiteIndex | null>('/data/index.json', null);
  const forge = index?.forge || { provider: 'github' as const, repo_url: `https://github.com/${index?.repo || 'LakeDive/bench'}` };

  const [kind, setKind] = useState<Kind>((searchParams.get('kind') as Kind) || 'benchmark');
  const [mode, setMode] = useState<'pr' | 'custom'>('pr');
  const [prNumber, setPrNumber] = useState('');
  const [baseline, setBaseline] = useState('483');
  const [change, setChange] = useState('484');
  const [description, setDescription] = useState('');
  const [benchmark, setBenchmark] = useState(() => searchParams.get('bench') || 'tpch');
  const [scaleFactor, setScaleFactor] = useState('1');
  const [profilePick, setProfile] = useState(searchParams.get('profile') || '');
  const [preset, setPreset] = useState('quick');
  const [variants, setVariants] = useState('none');
  const [access, setAccess] = useState('none');
  const [loadPreset, setLoadPreset] = useState('quick');
  const [queryMode, setQueryMode] = useState<'all' | 'quick' | 'tag' | 'custom'>('quick');
  const [selectedTag, setSelectedTag] = useState('window');
  const [customQueries, setCustomQueries] = useState('q01,q06');
  const [labels, setLabels] = useState('');
  const [rgConfig, setRgConfig] = useState('');
  const [caching, setCaching] = useState('');
  const [tablePick, setTable] = useState('');
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const [filters, setFilters] = useState('');
  const [speed, setSpeed] = useState('1');
  const [multiplier, setMultiplier] = useState('1');
  const [identity, setIdentity] = useState('impersonate');
  const [sourceFrom, setSourceFrom] = useState('audit');
  const [clientTagsFrom, setClientTagsFrom] = useState('audit');
  const [copied, setCopied] = useState<'cli' | 'mcp' | 'body' | null>(null);

  const available = useMemo(
    () => Object.entries(meta?.profiles || {}).filter(([, p]) => !p.status || p.status === 'available'),
    [meta],
  );
  const profiles = available.filter(([, p]) => (kind === 'load' ? p.load : kind === 'replay' ? p.replay : true)).map(([n]) => n);
  // like the issue form: the free GitHub runner, which starts without a maintainer, where the deployment offers it
  const defaultProfile = profiles.includes('gh-standard') ? 'gh-standard' : profiles[0] || '';
  const profile = profiles.includes(profilePick) ? profilePick : defaultProfile;
  const prof = meta?.profiles?.[profile];
  const external = prof?.cluster_type === 'external';
  const benchmarks = useMemo(() => (meta?.benchmarks ? Object.keys(meta.benchmarks) : ['tpch']), [meta]);
  const allTags = useMemo(() => (meta?.tags ? Object.keys(meta.tags) : ['window']), [meta]);
  const allowedSfs = sfsOf(prof, benchmark).length ? sfsOf(prof, benchmark) : (meta?.benchmarks?.[benchmark]?.scale_factors || ['1']).map(String);
  const sf = allowedSfs.includes(scaleFactor) ? scaleFactor : allowedSfs[0] || '1';
  const tables = prof?.replay?.tables || [];
  const table = tables.includes(tablePick) ? tablePick : tables[0] || '';
  const identities = prof?.replay?.identity || ['impersonate', 'single-user'];
  const loadPresets = Object.entries(meta?.load_presets || {});
  const maxUsers = prof?.load ? (prof.load.max_users_by_benchmark?.[benchmark] ?? prof.load.max_users ?? 1) : 0;
  const presetUsers = Math.max(0, ...(meta?.load_presets?.[loadPreset]?.users || [0]));
  const accessChoices = ['none', ...(prof?.access_control || [])];

  const prClean = prNumber.trim().replace(/^#/, '');
  const targets: string[] = external
    ? ['external']
    : mode === 'pr'
      ? prClean ? [`pr-base:${prClean}`, `pr:${prClean}`] : []
      : [baseline.trim(), change.trim()].filter(Boolean);
  const queries =
    queryMode === 'all' ? 'all' : queryMode === 'quick' ? 'quick' : queryMode === 'tag' ? `tag:${selectedTag}` : customQueries.replace(/\s*,\s*/g, ',').trim() || 'quick';

  // field id -> value of the request (blank fields are left out)
  const fields: Record<string, string> = {
    description: description.trim(),
    baseline: targets[0] || '',
    change: targets[1] || '',
    profile,
    ...(kind !== 'replay'
      ? {
          benchmark,
          scale_factor: sf,
          preset,
          queries,
          variants: variants === 'none' ? 'defaults' : variants,
          access_control: access === 'none' ? 'defaults' : access,
          load_preset: kind === 'load' ? loadPreset : 'no',
        }
      : {
          replay_table: table,
          replay_from: from.trim(),
          replay_to: to.trim(),
          replay_filters: filters.trim(),
          replay_speed: speed.trim() || '1',
          replay_multiplier: multiplier.trim() || '1',
          replay_identity: identity,
          replay_source: sourceFrom,
          replay_client_tags: clientTagsFrom,
        }),
    run_labels: labels.trim(),
    ...(external ? { resource_groups_config: rgConfig.trim(), caching: caching.trim() } : {}),
  };

  const title =
    kind === 'replay'
      ? `Replay: ${table || 'audit table'} ${from || '?'} on ${profile}`
      : kind === 'load'
        ? `Load test ${loadPreset}: ${targets.join(' vs ') || 'targets'} on ${benchmark} SF${sf}`
        : `Benchmark: ${targets[1] || 'change'} vs ${targets[0] || 'baseline'} on ${benchmark} SF${sf}`;

  // GitHub prefills issue-form dropdowns only with their exact option text
  const optionText = (id: string, value: string) =>
    (meta?.form_options?.[id] || []).find((o) => o.split(/\s/)[0] === value) || value;
  const body = [
    '<!-- ldbench:benchmark -->',
    '',
    ...HEADINGS.flatMap(([id, h]) => [`### ${h}`, '', fields[id] || '_No response_', '']),
  ].join('\n');
  const issueUrl = useMemo(() => {
    if (forge.provider === 'gitlab') {
      const p = new URLSearchParams({ 'issue[title]': title, 'issue[description]': body });
      return `${forge.repo_url}/-/issues/new?${p.toString()}`;
    }
    const p = new URLSearchParams({ template: 'benchmark.yml', title });
    for (const [id, v] of Object.entries(fields)) if (v) p.set(id, meta?.form_options?.[id] ? optionText(id, v) : v);
    return `${forge.repo_url}/issues/new?${p.toString()}`;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [forge.provider, forge.repo_url, title, body, JSON.stringify(fields), meta]);

  const q = (s: string) => `'${s.replace(/'/g, `'\\''`)}'`;
  const labelFlags = labels.split(/[,\s]+/).filter(Boolean).map((l) => ` --label ${q(l)}`).join('');
  const cli =
    kind === 'replay'
      ? `uv run ldbench replay run --profile ${profile} --table ${table || '<table>'} --from ${from || '<from>'} --to ${to || '<to>'}` +
        `${filters.trim() ? ` --filter ${q(filters.trim().split('\n').join('; '))}` : ''} --speed ${speed || 1} --multiplier ${multiplier || 1} --identity ${identity} --source-from ${sourceFrom} --client-tags-from ${clientTagsFrom}` +
        `${description.trim() ? ` --notes ${q(description.trim())}` : ''}${labelFlags}`
      : `uv run ldbench ${kind === 'load' ? 'load' : 'compare'} ${targets.join(' ') || '<targets>'} -b ${benchmark} --sf ${sf} -q ${q(queries)}` +
        `${kind === 'load' ? ` --users ${(meta?.load_presets?.[loadPreset]?.users || [1, 4]).join(',')} --duration ${meta?.load_presets?.[loadPreset]?.duration || '1m'}` : ''}` +
        `${variants !== 'none' ? ` --variants src/ldbench/profiles/variants/${variants}.yaml` : ''}${access !== 'none' ? ` --access-control ${access}` : ''}` +
        `${kind === 'load' && description.trim() ? ` --notes ${q(description.trim())}` : ''}${kind === 'load' ? labelFlags : ''}`;
  const mcpArgs = Object.fromEntries(Object.entries(fields).filter(([, v]) => v && v !== 'defaults' && v !== 'no'));
  const mcpPrompt = `Use the LakeDive MCP tool open_benchmark_issue with ${JSON.stringify(mcpArgs)}.`;

  const problems: string[] = [];
  if (!profile) problems.push(kind === 'replay' ? 'No cluster profile of this deployment can replay (an existing cluster whose profile lists its audit tables).' : 'No cluster profile can run this.');
  if (!targets.length) problems.push(mode === 'pr' ? 'Enter a Trino pull request number.' : 'Enter a baseline target.');
  if (kind === 'load' && presetUsers > maxUsers) problems.push(`Load test ${loadPreset} runs ${presetUsers} users; ${profile} allows ${maxUsers} for ${benchmark}.`);
  if (kind === 'replay' && (!from.trim() || !to.trim())) problems.push('Enter the start and end of the window (at most one hour).');
  if (issueUrl.length > 8000) problems.push('The request is too long for a prefilled link: copy the issue body instead.');
  const canSubmit = problems.length === 0;

  const copy = async (which: 'cli' | 'mcp' | 'body', text: string) => {
    if (await copyText(text)) {
      setCopied(which);
      setTimeout(() => setCopied(null), 1800);
    }
  };
  const input = (id: string, value: string, set: (v: string) => void, placeholder = '', mono = true) => (
    <input id={id} type="text" value={value} onChange={(e) => set(e.target.value)} placeholder={placeholder}
      className={`${fieldClass} w-full h-9 px-3 ${mono ? 'font-mono' : ''}`} />
  );

  return (
    <div className="space-y-6 max-w-4xl">
      <PageHeader
        icon={<Sparkles />}
        title="Request a run"
        description={`Benchmarks compare builds query by query, load tests run the queries with concurrent users, replays re-run a window of a cluster's own queries. The request opens as an issue on ${forge.repo_url.replace(/^https?:\/\//, '')}, where the bot validates it. ${forge.provider === 'gitlab' ? 'A maintainer approves it before it runs.' : 'On the free GitHub runners it starts automatically; other profiles wait for a maintainer.'}`}
      />

      <div className="ld-card divide-y divide-line">
        <section className="p-4 sm:p-5 space-y-4">
          <SectionTitle n={1}>What to run</SectionTitle>
          <div className="ld-scroll-x max-w-full">
            <SegmentedControl<Kind>
              ariaLabel="Kind of run"
              size="sm"
              value={kind}
              onChange={setKind}
              options={[
                { value: 'benchmark', label: 'Benchmark' },
                { value: 'load', label: 'Load test' },
                { value: 'replay', label: 'Replay' },
              ]}
            />
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <Field label="Cluster profile" htmlFor="req-profile">
              <Select id="req-profile" className="w-full" value={profile} onChange={(e) => setProfile(e.target.value)}>
                {profiles.map((p) => (
                  <option key={p} value={p}>
                    {p}
                    {meta?.profiles?.[p]?.cluster_type === 'external' ? ' (existing cluster)' : ''}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="What are you testing?" hint="optional" htmlFor="req-desc">
              {input('req-desc', description, setDescription, 'e.g. adhoc hardConcurrencyLimit 20 -> 40', false)}
            </Field>
          </div>
          {prof?.description && <p className="text-xs text-muted">{prof.description}</p>}
        </section>

        <section className="p-4 sm:p-5 space-y-4">
          <SectionTitle n={2}>Targets</SectionTitle>
          {external ? (
            <p className="text-xs text-muted">
              <code className="font-mono text-fg">{profile}</code> is an existing cluster: the run measures the Trino version it runs
              (target <code className="font-mono text-fg">external</code>).
            </p>
          ) : (
            <>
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
              {mode === 'pr' ? (
                <Field label="Trino pull request #" htmlFor="req-pr">
                  {input('req-pr', prNumber, setPrNumber, 'e.g. 24123')}
                </Field>
              ) : (
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <Field label="Baseline target" htmlFor="req-baseline">
                    {input('req-baseline', baseline, setBaseline, '483, latest, github:trinodb/trino@master')}
                  </Field>
                  <Field label="Change target" hint="optional" htmlFor="req-change">
                    {input('req-change', change, setChange, '484, github:you/trino@branch')}
                  </Field>
                </div>
              )}
            </>
          )}
        </section>

        {kind !== 'replay' ? (
          <section className="p-4 sm:p-5 space-y-4">
            <SectionTitle n={3}>{kind === 'load' ? 'Benchmark and load' : 'Benchmark'}</SectionTitle>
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
                <Select id="req-sf" className="w-full" value={sf} onChange={(e) => setScaleFactor(e.target.value)}>
                  {allowedSfs.map((x) => (
                    <option key={x} value={x}>
                      SF{x}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="Repetitions / rounds" htmlFor="req-preset">
                <Select id="req-preset" className="w-full" value={preset} onChange={(e) => setPreset(e.target.value)}>
                  {Object.entries(meta?.presets || { quick: { description: '' } }).map(([p, v]) => (
                    <option key={p} value={p} title={v.description}>
                      {p}
                    </option>
                  ))}
                </Select>
              </Field>
              {kind === 'load' && (
                <Field label="Load test" htmlFor="req-load">
                  <Select id="req-load" className="w-full" value={loadPreset} onChange={(e) => setLoadPreset(e.target.value)}>
                    {loadPresets.map(([p, v]) => (
                      <option key={p} value={p} title={v.title}>
                        {p} ({v.users.join(', ')} users)
                      </option>
                    ))}
                  </Select>
                </Field>
              )}
              <Field label="Settings variants" htmlFor="req-variants">
                <Select id="req-variants" className="w-full" value={variants} onChange={(e) => setVariants(e.target.value)}>
                  <option value="ignore">ignore</option>
                  {Object.entries(meta?.variants || {}).map(([v, d]) => (
                    <option key={v} value={v} title={d.title}>
                      {v}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="Access control" htmlFor="req-access">
                <Select id="req-access" className="w-full" value={accessChoices.includes(access) ? access : 'none'} onChange={(e) => setAccess(e.target.value)}>
                  {accessChoices.map((a) => (
                    <option key={a} value={a}>
                      {a}
                    </option>
                  ))}
                </Select>
              </Field>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <SegmentedControl<'all' | 'quick' | 'tag' | 'custom'>
                ariaLabel="Query selection"
                size="sm"
                value={queryMode}
                onChange={setQueryMode}
                options={[
                  { value: 'quick', label: 'Quick subset' },
                  { value: 'all', label: 'All queries' },
                  { value: 'tag', label: 'By SQL tag' },
                  { value: 'custom', label: 'Custom list' },
                ]}
              />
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
                <input type="text" aria-label="Query list" value={customQueries} onChange={(e) => setCustomQueries(e.target.value)}
                  className={`${fieldClass} px-2.5 font-mono w-full sm:w-56`} />
              )}
            </div>
            {meta?.benchmarks?.[benchmark]?.short && (
              <p className="text-xs text-muted">
                {meta.benchmarks[benchmark].short}{' '}
                <Link to={`/benchmarks/${encodeURIComponent(benchmark)}`} className="inline-flex items-center gap-1 text-accent-text hover:underline">
                  View queries and layouts <ArrowRight className="w-3 h-3" />
                </Link>
              </p>
            )}
          </section>
        ) : (
          <section className="p-4 sm:p-5 space-y-4">
            <SectionTitle n={3}>Replay window</SectionTitle>
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
              <Field label="Audit table" htmlFor="req-table">
                <Select id="req-table" className="w-full" value={table} onChange={(e) => setTable(e.target.value)}>
                  {tables.map((t) => (
                    <option key={t} value={t}>
                      {t}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="From" hint="UTC" htmlFor="req-from">
                {input('req-from', from, setFrom, '2026-11-29T10:00:00Z')}
              </Field>
              <Field label="To" hint="at most 1 hour later" htmlFor="req-to">
                {input('req-to', to, setTo, '2026-11-29T11:00:00Z')}
              </Field>
              <Field label="Speed levels" hint=">= 1" htmlFor="req-speed">
                {input('req-speed', speed, setSpeed, '1,1.5,2')}
              </Field>
              <Field label="Multiplier levels" htmlFor="req-mult">
                {input('req-mult', multiplier, setMultiplier, '1,2')}
              </Field>
              <Field label="Identity" htmlFor="req-identity">
                <Select id="req-identity" className="w-full" value={identity} onChange={(e) => setIdentity(e.target.value)}>
                  {identities.map((i) => (
                    <option key={i} value={i}>
                      {i}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="Source" hint="audit: as originally; ignore: client default" htmlFor="req-source">
                <Select id="req-source" className="w-full" value={sourceFrom} onChange={(e) => setSourceFrom(e.target.value)}>
                  <option value="audit">audit</option>
                  <option value="ignore">ignore</option>
                </Select>
              </Field>
              <Field label="Client tags" hint="audit: as originally; ignore: replay tag only" htmlFor="req-client-tags">
                <Select id="req-client-tags" className="w-full" value={clientTagsFrom} onChange={(e) => setClientTagsFrom(e.target.value)}>
                  <option value="audit">audit</option>
                  <option value="ignore">ignore</option>
                </Select>
              </Field>
            </div>
            <Field label="Filters" hint={`one per line: field=values keeps, !field=values leaves out; fields: ${(meta?.replay_filters || []).join(', ')}`} htmlFor="req-filters">
              <textarea id="req-filters" value={filters} onChange={(e) => setFilters(e.target.value)} rows={4}
                placeholder={'sources=superset,tableau\n!users=svc_backup\nstates=FINISHED,FAILED'}
                className={`${fieldClass} w-full px-3 py-2 font-mono text-[12.5px]`} />
            </Field>
          </section>
        )}

        <section className="p-4 sm:p-5 space-y-4">
          <SectionTitle n={4}>Labels and cluster notes</SectionTitle>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <Field label="Run labels" hint="comma separated; key=value labels are attributes compared by key" htmlFor="req-labels">
              {input('req-labels', labels, setLabels, 'cache=on, worker_memory=16GB, rg-v2')}
            </Field>
            {external && (
              <Field label="Caching" hint="optional" htmlFor="req-caching">
                {input('req-caching', caching, setCaching, 'alluxio fs cache 200GB/worker', false)}
              </Field>
            )}
          </div>
          {external && (
            <Field label="Resource groups configuration" hint="optional JSON, stored with the run" htmlFor="req-rg">
              <textarea id="req-rg" value={rgConfig} onChange={(e) => setRgConfig(e.target.value)} rows={4}
                className={`${fieldClass} w-full px-3 py-2 font-mono text-[12.5px]`} placeholder='{"rootGroups": [...], "selectors": [...]}' />
            </Field>
          )}
        </section>

        <div className="p-4 sm:p-5 bg-surface-2 rounded-b-xl flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div className="text-xs text-muted leading-relaxed">
            {canSubmit ? (
              <>
                Opens a prefilled {forge.provider === 'gitlab' ? 'GitLab' : 'GitHub'} issue.{' '}
                {forge.provider === 'github' && prof?.auto_approve
                  ? 'It starts automatically once the bot has checked it.'
                  : 'A maintainer approves it before it runs.'}
              </>
            ) : (
              problems.map((p) => (
                <div key={p} className="text-fg-2">
                  {p}
                </div>
              ))
            )}
          </div>
          <div className="flex gap-2 shrink-0">
            <Button variant="ghost" size="md" onClick={() => copy('body', body)}>
              {copied === 'body' ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />} Issue body
            </Button>
            <a href={canSubmit ? issueUrl : undefined} target="_blank" rel="noreferrer" aria-disabled={!canSubmit}
              className={buttonClass('primary', 'md', canSubmit ? '' : '!bg-raised-2 !text-muted !shadow-none pointer-events-none')}>
              <Sparkles className="w-3.5 h-3.5" /> Open the request <ExternalLink className="w-3.5 h-3.5 opacity-80" />
            </a>
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        <CopyCard title="Run from your machine (CLI)" icon={<Terminal className="w-3.5 h-3.5 text-muted" />} text={cli}
          copied={copied === 'cli'} onCopy={() => copy('cli', cli)} />
        <CopyCard title="Prompt for an AI agent (MCP)" icon={<Bot className="w-3.5 h-3.5 text-muted" />} text={mcpPrompt}
          copied={copied === 'mcp'} onCopy={() => copy('mcp', mcpPrompt)} />
      </div>
    </div>
  );
}

function CopyCard({ title, icon, text, copied, onCopy }: { title: string; icon: ReactNode; text: string; copied: boolean; onCopy: () => void }) {
  return (
    <div className="ld-card p-4 space-y-2.5 min-w-0">
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-[13px] font-semibold text-fg flex items-center gap-1.5">
          {icon} {title}
        </h2>
        <Button variant="ghost" size="sm" onClick={onCopy} className={copied ? 'text-good hover:text-good' : ''}>
          {copied ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />}
          {copied ? 'Copied' : 'Copy'}
        </Button>
      </div>
      <pre className="p-3 rounded-lg bg-surface-2 border border-line font-mono text-[12.5px] leading-relaxed text-fg-2 whitespace-pre-wrap break-words">{text}</pre>
    </div>
  );
}

function SectionTitle({ n, children }: { n: number; children: ReactNode }) {
  return (
    <h2 className="flex items-center gap-2.5 text-sm font-semibold text-fg">
      <span className="grid place-items-center w-5 h-5 rounded-full bg-raised text-[11px] font-semibold text-fg-2 tabular-nums ring-1 ring-inset ring-line-strong" aria-hidden>
        {n}
      </span>
      {children}
    </h2>
  );
}

function Field({ label, hint, htmlFor, children }: { label: string; hint?: string; htmlFor: string; children: ReactNode }) {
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
