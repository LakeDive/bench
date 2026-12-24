import { ReactNode, useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { ArrowRight, Bot, Check, Copy, ExternalLink, Sparkles, Terminal } from 'lucide-react';
import { ProfileMeta, SiteIndex, SiteMeta } from '../types';
import { siteForge } from '../forge';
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
  ['replay_source_from', 'Replay source from'],
  ['replay_client_tags_from', 'Replay client tags from'],
];

const sfsOf = (p: ProfileMeta | undefined, bench: string): string[] => {
  const s = p?.scale_factors;
  if (!s) return [];
  return (Array.isArray(s) ? s : s[bench] || []).map(String);
};

/** Target forms the bot accepts (src/ldbench/request.py TARGET_PATTERNS), checked here so a typo shows before the issue. */
const NAME = '[A-Za-z0-9_.-]+';
const REF = '[A-Za-z0-9_./-]+';
const TARGET_RX = new RegExp(
  '^(?:' +
    [
      'latest',
      'external',
      '(?:release:|trino:)?\\d{3,4}',
      `image:[a-z0-9.-]+(?::\\d+)?(?:/${NAME})+(?::${NAME}|@sha256:[0-9a-f]{64})?`,
      `github:${NAME}/${NAME}@${REF}`,
      `https://github\\.com/${NAME}/${NAME}/(?:tree|commit)/${REF}`,
      `pr(?:-base)?:(?:${NAME}/${NAME}#)?\\d+`,
    ].join('|') +
    ')$',
);

type TargetMode = 'pr' | 'branch' | 'image' | 'release';

/** A pull request as the user may type it: 24123, #24123, a pull request link (any repository) or owner/repo#24123. */
export function prRef(raw: string): string | null {
  const s = raw.trim();
  let m = s.match(/^#?(\d+)$/);
  if (m) return m[1];
  m = s.match(/^(?:https?:\/\/)?github\.com\/([\w.-]+)\/([\w.-]+)\/pull\/(\d+)/);
  if (m) return m[1].toLowerCase() === 'trinodb' && m[2].toLowerCase() === 'trino' ? m[3] : `${m[1]}/${m[2]}#${m[3]}`;
  m = s.match(/^([\w.-]+)\/([\w.-]+)#(\d+)$/);
  if (m) return `${m[1]}/${m[2]}#${m[3]}`;
  return null;
}

/** A branch as the user may type it: a GitHub link to a branch, tag or commit, owner/repo@branch, or the
 * repository (owner/repo) and the branch in two fields. */
export function branchTarget(repo: string, ref: string): string | null {
  const r = repo.trim().replace(/\/+$/, '');
  const m = r.match(/^(?:https?:\/\/)?github\.com\/([\w.-]+)\/([\w.-]+?)(?:\.git)?(?:\/(?:tree|commit)\/(.+))?$/);
  if (m && m[3]) return `github:${m[1]}/${m[2]}@${m[3]}`;
  const at = r.match(/^(?:github:)?([\w.-]+)\/([\w.-]+)@(.+)$/);
  if (at) return `github:${at[1]}/${at[2]}@${at[3]}`;
  const name = m ? `${m[1]}/${m[2]}` : r.replace(/^github:/, '');
  if (!/^[\w.-]+\/[\w.-]+$/.test(name) || !ref.trim()) return null;
  return `github:${name}@${ref.trim()}`;
}

/** An image as the user may type it, with or without the `image:` prefix (docker pull syntax). */
export function imageTarget(raw: string): string | null {
  const s = raw.trim().replace(/^image:/, '').replace(/^docker\.io\//, '');
  return s ? `image:${s}` : null;
}

/** A release as the user may type it: 484, trino-484, `latest`. */
const releaseTarget = (raw: string) => raw.trim().replace(/^(?:trino[-:]?|release:)/i, '').toLowerCase();

/** datetime-local value (read as UTC) -> 2026-11-29T10:00:00Z */
const utc = (v: string) => (v ? `${v.length === 16 ? `${v}:00` : v}Z` : '');

const ONPREM_DOCS = '/docs/install';
const REPLAY_DOCS = 'https://github.com/LakeDive/bench/blob/main/docs/how-to.md#load-tests-and-workload-replay';

/** The request page of every deployment (hosted or on-prem, GitHub or GitLab): every choice comes from the site's
 * meta.json (the deployment's reviewed profiles, presets, variants, load tests and replay tables), and the request is
 * opened as an issue where the deployment's bot validates and runs it. A private GitHub install without the request
 * form starts its runs from a workflow instead. */
export function RequestPage() {
  const { data: index } = useJson<SiteIndex | null>('/data/index.json', null);
  const forge = siteForge(index);
  if (!forge) return <NoRequests />;
  return forge.run_workflow ? <RunFromWorkflow url={forge.run_workflow} /> : <RequestForm />;
}

function NoRequests() {
  usePageTitle('Request a run');
  return (
    <div className="space-y-6 max-w-4xl">
      <PageHeader
        icon={<Sparkles />}
        title="Request a run"
        description="This site shows results only. Its runs are measured and added by the people who publish it."
      />
    </div>
  );
}

function RunFromWorkflow({ url }: { url: string }) {
  usePageTitle('Request a run');
  return (
    <div className="space-y-6 max-w-4xl">
      <PageHeader
        icon={<Sparkles />}
        title="Request a run"
        description="Runs of this site start from a workflow in its own GitHub repository. Press “Run workflow” there and fill in the fields; the run appears here when it has finished."
        actions={
          <a href={url} target="_blank" rel="noreferrer" className={buttonClass('primary', 'md')}>
            <Sparkles className="w-3.5 h-3.5" /> Open the workflow <ExternalLink className="w-3.5 h-3.5 opacity-80" />
          </a>
        }
      />
    </div>
  );
}

function RequestForm() {
  usePageTitle('Request a run');
  const [searchParams] = useSearchParams();
  const { data: meta } = useJson<SiteMeta | null>('/data/meta.json', null);
  const { data: index } = useJson<SiteIndex | null>('/data/index.json', null);
  const forge = index?.forge || { provider: 'github' as const, repo_url: `https://github.com/${index?.repo || 'LakeDive/bench'}` };

  const [kind, setKind] = useState<Kind>((searchParams.get('kind') as Kind) || 'benchmark');
  const [mode, setMode] = useState<TargetMode>(() => {
    const m = searchParams.get('target') as TargetMode | null;
    return m && ['pr', 'branch', 'image', 'release'].includes(m) ? m : 'pr';
  });
  const [prNumber, setPrNumber] = useState(searchParams.get('pr') || '');
  const [branchRepo, setBranchRepo] = useState('');
  const [branchRef, setBranchRef] = useState('');
  const [branchBase, setBranchBase] = useState('github:trinodb/trino@master');
  const [image, setImage] = useState('');
  const [imageBase, setImageBase] = useState('');
  const [relBase, setRelBase] = useState('');
  const [relChange, setRelChange] = useState('');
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
  const [customQueries, setCustomQueries] = useState('');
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
  const profileHelp = `Where Trino runs. ${prof?.description || ''}`.trim();
  const accessChoices = ['none', ...(prof?.access_control || [])];

  const pr = prRef(prNumber);
  const branch = branchTarget(branchRepo, branchRef);
  const rawTargets: string[] = external
    ? ['external']
    : mode === 'pr'
      ? pr ? [`pr-base:${pr}`, `pr:${pr}`] : []
      : mode === 'branch'
        ? branch ? [branchBase.trim(), branch] : []
        : mode === 'image'
          ? imageTarget(image) ? [releaseTarget(imageBase) || 'latest', imageTarget(image)!] : []
          : [releaseTarget(relBase), releaseTarget(relChange)].filter(Boolean);
  const targets = rawTargets.filter(Boolean);
  const badTargets = targets.filter((t) => t.length > 200 || !TARGET_RX.test(t));
  const queries =
    queryMode === 'all' ? 'all' : queryMode === 'quick' ? 'quick' : queryMode === 'tag' ? `tag:${selectedTag}` : customQueries.replace(/\s*,\s*/g, ',').trim();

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
          replay_from: utc(from),
          replay_to: utc(to),
          replay_filters: filters.trim(),
          replay_speed: speed.trim() || '1',
          replay_multiplier: multiplier.trim() || '1',
          replay_identity: identity,
          replay_source_from: sourceFrom,
          replay_client_tags_from: clientTagsFrom,
        }),
    run_labels: labels.trim(),
    ...(external ? { resource_groups_config: rgConfig.trim(), caching: caching.trim() } : {}),
  };

  const title =
    kind === 'replay'
      ? `Replay: ${table || 'audit table'} ${utc(from) || '?'} on ${profile}`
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
      ? `uv run ldbench replay run --profile ${profile} --table ${table || '<table>'} --from ${utc(from) || '<from>'} --to ${utc(to) || '<to>'}` +
        `${filters.trim() ? ` --filter ${q(filters.trim().split('\n').join('; '))}` : ''} --speed ${speed || 1} --multiplier ${multiplier || 1} --identity ${identity} --source-from ${sourceFrom} --client-tags-from ${clientTagsFrom}` +
        `${description.trim() ? ` --notes ${q(description.trim())}` : ''}${labelFlags}`
      : `uv run ldbench ${kind === 'load' ? 'load' : 'compare'} ${targets.join(' ') || '<targets>'} -b ${benchmark} --sf ${sf} -q ${q(queries)}` +
        `${kind === 'load' ? ` --users ${(meta?.load_presets?.[loadPreset]?.users || [1, 4]).join(',')} --duration ${meta?.load_presets?.[loadPreset]?.duration || '1m'}` : ''}` +
        `${variants !== 'none' ? ` --variants src/ldbench/profiles/variants/${variants}.yaml` : ''}${access !== 'none' ? ` --access-control ${access}` : ''}` +
        `${kind === 'load' && description.trim() ? ` --notes ${q(description.trim())}` : ''}${kind === 'load' ? labelFlags : ''}`;
  const mcpArgs = Object.fromEntries(Object.entries(fields).filter(([, v]) => v && v !== 'defaults' && v !== 'no'));
  const mcpPrompt = `Use the LakeDive MCP tool open_benchmark_issue with ${JSON.stringify(mcpArgs)}.`;

  const windowMinutes = from && to ? (Date.parse(utc(to)) - Date.parse(utc(from))) / 60000 : NaN;
  const noReplayProfile = kind === 'replay' && !profile;
  const problems: string[] = [];
  if (noReplayProfile) problems.push('This site has no cluster to replay: replay needs LakeDive installed next to your own Trino cluster.');
  else if (!profile) problems.push('No cluster profile can run this.');
  if (!external && !noReplayProfile && !targets.length) {
    problems.push(
      mode === 'pr'
        ? 'Enter the Trino pull request: its number or its link.'
        : mode === 'branch'
          ? 'Enter your repository (owner/repo or its GitHub link) and the branch, tag or commit.'
          : mode === 'image'
            ? 'Enter the image, e.g. ghcr.io/you/trino:my-tag.'
            : 'Enter at least the baseline release, e.g. 483.',
    );
  }
  if (!external && !noReplayProfile && mode === 'pr' && prNumber.trim() && !pr) problems.push('Use the pull request number (24123) or its link (https://github.com/trinodb/trino/pull/24123).');
  if (!noReplayProfile) for (const t of badTargets) problems.push(`"${t}" is not a target the bot accepts; see the examples under the field.`);
  if (kind !== 'replay' && queryMode === 'custom' && !customQueries.trim()) problems.push('Enter the query names, e.g. q01,q06,q17.');
  if (kind === 'load' && presetUsers > maxUsers) problems.push(`Load test ${loadPreset} runs ${presetUsers} users; ${profile} allows ${maxUsers} for ${benchmark}.`);
  if (kind === 'replay' && profile && (!from || !to)) problems.push('Pick the start and the end of the window (at most one hour, UTC).');
  if (kind === 'replay' && !Number.isNaN(windowMinutes) && (windowMinutes <= 0 || windowMinutes > 60)) problems.push('The window must end after it starts and last at most one hour.');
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
        description={`Benchmarks compare builds query by query, load tests run the queries with concurrent users, replays re-run a window of a cluster's own queries. The request opens as an issue on ${forge.repo_url.replace(/^https?:\/\//, '')}, where the bot validates it. ${forge.writers_start ? 'It starts at once if you have write access to that repository.' : forge.provider === 'gitlab' ? 'A maintainer approves it before it runs.' : 'On the free GitHub runners it starts automatically; other profiles wait for a maintainer.'}`}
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
          {!noReplayProfile && <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <Field label="Cluster profile" htmlFor="req-profile" help={profileHelp}>
              <Select id="req-profile" className="w-full" value={profile} onChange={(e) => setProfile(e.target.value)}>
                {profiles.map((p) => (
                  <option key={p} value={p}>
                    {p}
                    {meta?.profiles?.[p]?.cluster_type === 'external' ? ' (existing cluster)' : p === 'gh-standard' ? ' (free, usual)' : ''}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="What are you testing?" hint="optional" htmlFor="req-desc" help="One line, shown in the issue and the report.">
              {input('req-desc', description, setDescription, kind === 'benchmark' ? 'e.g. Faster avg() on decimals' : kind === 'load' ? 'e.g. 16 users with resource groups v2' : 'e.g. adhoc hardConcurrencyLimit 20 -> 40', false)}
            </Field>
          </div>}
        </section>

        {noReplayProfile ? (
          <ReplayNeedsCluster />
        ) : (
          <>
        <section className="p-4 sm:p-5 space-y-4">
          <SectionTitle n={2}>Targets</SectionTitle>
          {external ? (
            <p className="text-xs text-muted">
              <code className="font-mono text-fg">{profile}</code> is an existing cluster: the run measures the Trino version it runs
              (target <code className="font-mono text-fg">external</code>).
            </p>
          ) : (
            <>
              <p className="text-xs text-muted leading-relaxed">
                A run compares a <b className="font-medium text-fg-2">baseline</b> (what you measure against) with your{' '}
                <b className="font-medium text-fg-2">change</b>. Pick what your change is; the page writes the targets for you.
              </p>
              <div className="ld-scroll-x max-w-full">
                <SegmentedControl<TargetMode>
                  ariaLabel="What is your change"
                  size="sm"
                  value={mode}
                  onChange={setMode}
                  options={[
                    { value: 'pr', label: 'A Trino pull request' },
                    { value: 'branch', label: 'A branch or commit' },
                    { value: 'image', label: 'A Docker image' },
                    { value: 'release', label: 'Two releases' },
                  ]}
                />
              </div>
              {mode === 'pr' && (
                <Field label="Pull request" htmlFor="req-pr"
                  help={<>The number or the link of a pull request on trinodb/trino (a pull request link of a fork works too). The run measures the pull request's latest commit against the commit it branches from, so only the change differs. Both are built from source, which takes a while the first time.</>}>
                  {input('req-pr', prNumber, setPrNumber, '24123  or  https://github.com/trinodb/trino/pull/24123')}
                </Field>
              )}
              {mode === 'branch' && (
                <div className="space-y-3">
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <Field label="Repository" htmlFor="req-repo"
                      help={<>Your fork as <code className="font-mono">owner/repo</code>, or paste the GitHub link of the branch or commit (then leave the next field empty).</>}>
                      {input('req-repo', branchRepo, setBranchRepo, 'you/trino')}
                    </Field>
                    <Field label="Branch, tag or commit" htmlFor="req-ref" help="The exact name of the branch on GitHub, or a commit hash. It must be pushed.">
                      {input('req-ref', branchRef, setBranchRef, 'my-feature')}
                    </Field>
                  </div>
                  <Field label="Compare against" htmlFor="req-branch-base"
                    help={<>Fairest is the commit your branch starts from (<code className="font-mono">git merge-base master my-feature</code>), written as <code className="font-mono">github:trinodb/trino@&lt;commit&gt;</code>. <code className="font-mono">github:trinodb/trino@master</code> also measures everything merged since. A release number (<code className="font-mono">484</code>) works too. Opened a pull request already? Use the pull request tab, which picks the base for you.</>}>
                    {input('req-branch-base', branchBase, setBranchBase, 'github:trinodb/trino@master')}
                  </Field>
                </div>
              )}
              {mode === 'image' && (
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <Field label="Image" htmlFor="req-image"
                    help={<>A Trino server image you pushed to a public registry, as you would <code className="font-mono">docker pull</code> it (built like the official <code className="font-mono">trinodb/trino</code> image). Nothing is built, so it starts fastest.</>}>
                    {input('req-image', image, setImage, 'ghcr.io/you/trino:my-tag')}
                  </Field>
                  <Field label="Compare against" htmlFor="req-image-base"
                    help={<>The Trino release your image is built from, or another image (<code className="font-mono">image:ghcr.io/you/trino:base</code>). Leave it empty for the newest release.</>}>
                    {input('req-image-base', imageBase, setImageBase, '484  or  latest')}
                  </Field>
                </div>
              )}
              {mode === 'release' && (
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <Field label="Baseline release" htmlFor="req-rel-base" help="A Trino release number, or latest for the newest release.">
                    {input('req-rel-base', relBase, setRelBase, '483  or  latest')}
                  </Field>
                  <Field label="Change release" hint="optional" htmlFor="req-rel-change" help="Leave it empty to measure one release on its own.">
                    {input('req-rel-change', relChange, setRelChange, '484')}
                  </Field>
                </div>
              )}
              {targets.length > 0 && (
                <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted">
                  <span>The request will compare</span>
                  <code className="font-mono text-fg px-1.5 py-0.5 rounded bg-surface-2 border border-line">{targets[0]}</code>
                  {targets[1] && (
                    <>
                      <span>(baseline) with</span>
                      <code className="font-mono text-fg px-1.5 py-0.5 rounded bg-surface-2 border border-line">{targets[1]}</code>
                      <span>(change)</span>
                    </>
                  )}
                </div>
              )}
            </>
          )}
        </section>

        {kind !== 'replay' ? (
          <section className="p-4 sm:p-5 space-y-4">
            <SectionTitle n={3}>{kind === 'load' ? 'Benchmark and load' : 'Benchmark'}</SectionTitle>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <Field label="Benchmark" htmlFor="req-benchmark" help="The set of queries and data. TPC-H is the smallest and quickest; TPC-DS has 99 more complex queries.">
                <Select id="req-benchmark" className="w-full" value={benchmark} onChange={(e) => setBenchmark(e.target.value)}>
                  {benchmarks.map((b) => (
                    <option key={b} value={b}>
                      {meta?.benchmarks?.[b]?.title || b}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="Scale factor" htmlFor="req-sf" help="Data size: SF1 is about 1 GB and fast, SF10 about 10 GB. Only the sizes this cluster profile can run are listed.">
                <Select id="req-sf" className="w-full" value={sf} onChange={(e) => setScaleFactor(e.target.value)}>
                  {allowedSfs.map((x) => (
                    <option key={x} value={x}>
                      SF{x}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="Repetitions" htmlFor="req-preset" help={`How often each query runs. quick: fast feedback; standard and thorough give tighter numbers but take longer.${meta?.presets?.[preset]?.description ? ` ${preset}: ${meta.presets[preset].description}` : ''}`}>
                <Select id="req-preset" className="w-full" value={preset} onChange={(e) => setPreset(e.target.value)}>
                  {Object.entries(meta?.presets || { quick: { description: '' } }).map(([p, v]) => (
                    <option key={p} value={p} title={v.description}>
                      {p}
                    </option>
                  ))}
                </Select>
              </Field>
              {kind === 'load' && (
                <Field label="Load test" htmlFor="req-load" help="How many users run queries at the same time, one level after the other. The quick preset is enough to see a difference.">
                  <Select id="req-load" className="w-full" value={loadPreset} onChange={(e) => setLoadPreset(e.target.value)}>
                    {loadPresets.map(([p, v]) => (
                      <option key={p} value={p} title={v.title}>
                        {p} ({v.users.join(', ')} users)
                      </option>
                    ))}
                  </Select>
                </Field>
              )}
              <Field label="Settings variants" htmlFor="req-variants" help={variants === 'none' ? 'none: Trino with its default settings (usual). A variant runs every target again with a reviewed set of settings.' : meta?.variants?.[variants]?.description || meta?.variants?.[variants]?.title}>
                <Select id="req-variants" className="w-full" value={variants} onChange={(e) => setVariants(e.target.value)}>
                  <option value="none">none</option>
                  {Object.entries(meta?.variants || {}).map(([v, d]) => (
                    <option key={v} value={v} title={d.title}>
                      {v}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="Access control" htmlFor="req-access" help="none (usual), or Trino with Open Policy Agent checks: opa sends one request per check, opa-batched batches them. Needed for most logistics queries.">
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
                <input type="text" aria-label="Query list" placeholder="q01,q06,q17" value={customQueries} onChange={(e) => setCustomQueries(e.target.value)}
                  className={`${fieldClass} px-2.5 font-mono w-full sm:w-56`} />
              )}
            </div>
            <p className="text-[11.5px] leading-relaxed text-muted">
              Which queries run. Quick subset: one query per main pattern, for fast feedback (usual). All queries: the whole
              benchmark. By SQL tag: one kind of query, e.g. window functions. Custom list: query names, comma separated.
            </p>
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
            <p className="text-xs text-muted leading-relaxed">
              Replay re-runs the read queries your cluster already ran in a window of at most one hour, each at its original
              time and as its original user, so you see how a change in settings or version handles your real traffic.
            </p>
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
              <Field label="Audit table" htmlFor="req-table" help="The table where your cluster's event listener records every finished query. The profile lists the ones you may use.">
                <Select id="req-table" className="w-full" value={table} onChange={(e) => setTable(e.target.value)}>
                  {tables.map((t) => (
                    <option key={t} value={t}>
                      {t}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="From" hint="UTC" htmlFor="req-from" help="When the window starts, in UTC (not your local time).">
                <input id="req-from" type="datetime-local" value={from}
                  onChange={(e) => {
                    setFrom(e.target.value);
                    if (!to && e.target.value) setTo(new Date(Date.parse(utc(e.target.value)) + 3600_000).toISOString().slice(0, 16));
                  }}
                  className={`${fieldClass} w-full h-9 px-3 font-mono`} />
              </Field>
              <Field label="To" hint="UTC, at most 1 hour later" htmlFor="req-to" help="Filled in one hour after the start; make it shorter if you like.">
                <input id="req-to" type="datetime-local" value={to} onChange={(e) => setTo(e.target.value)}
                  className={`${fieldClass} w-full h-9 px-3 font-mono`} />
              </Field>
              <Field label="Speed" htmlFor="req-speed" help="1 = as fast as it was recorded, 2 = twice as fast. Several levels run one after the other: 1,1.5,2.">
                {input('req-speed', speed, setSpeed, '1,1.5,2')}
              </Field>
              <Field label="Multiplier" htmlFor="req-mult" help="1 = every query once, 2 = every query sent twice at the same moment (double the load). Several levels: 1,2.">
                {input('req-mult', multiplier, setMultiplier, '1,2')}
              </Field>
              <Field label="Run queries as" htmlFor="req-identity"
                help="impersonate: each query runs as the user who ran it (the profile's login needs the impersonation right). single-user: all as the profile's login.">
                <Select id="req-identity" className="w-full" value={identity} onChange={(e) => setIdentity(e.target.value)}>
                  {identities.map((i) => (
                    <option key={i} value={i}>
                      {i}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="Source" htmlFor="req-source"
                help="audit: each query is sent with the source it had originally, so resource group selectors on the source see it. ignore: the client's default source.">
                <Select id="req-source" className="w-full" value={sourceFrom} onChange={(e) => setSourceFrom(e.target.value)}>
                  <option value="audit">audit</option>
                  <option value="ignore">ignore</option>
                </Select>
              </Field>
              <Field label="Client tags" htmlFor="req-client-tags"
                help="audit: each query is sent with the client tags it had originally. ignore: only the replay tag.">
                <Select id="req-client-tags" className="w-full" value={clientTagsFrom} onChange={(e) => setClientTagsFrom(e.target.value)}>
                  <option value="audit">audit</option>
                  <option value="ignore">ignore</option>
                </Select>
              </Field>
            </div>
            <Field label="Filters" hint="optional" htmlFor="req-filters"
              help={<>One per line. <code className="font-mono">field=values</code> keeps only those queries, <code className="font-mono">!field=values</code> leaves them out (values comma separated). Leave empty to replay every read query in the window. Fields: {(meta?.replay_filters || []).join(', ')}.</>}>
              <textarea id="req-filters" value={filters} onChange={(e) => setFilters(e.target.value)} rows={4}
                placeholder={'sources=superset,tableau\n!users=svc_backup\nstates=FINISHED,FAILED'}
                className={`${fieldClass} w-full px-3 py-2 font-mono text-[12.5px]`} />
            </Field>
          </section>
        )}

        <section className="p-4 sm:p-5 space-y-4">
          <SectionTitle n={4}>Labels and cluster notes</SectionTitle>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <Field label="Run labels" hint="optional" htmlFor="req-labels" help="Words to find and group your runs later, comma separated. key=value labels (cache=on) line runs up by key when you compare them.">
              {input('req-labels', labels, setLabels, 'cache=on, worker_memory=16GB, rg-v2')}
            </Field>
            {external && (
              <Field label="Caching" hint="optional" htmlFor="req-caching" help="The caching your cluster runs with, as a note stored with the run.">
                {input('req-caching', caching, setCaching, 'alluxio fs cache 200GB/worker', false)}
              </Field>
            )}
          </div>
          {external && (
            <Field label="Resource groups configuration" hint="optional" htmlFor="req-rg" help="The JSON of your cluster's file-based resource groups, stored with the run (a running cluster does not show its selectors).">
              <textarea id="req-rg" value={rgConfig} onChange={(e) => setRgConfig(e.target.value)} rows={4}
                className={`${fieldClass} w-full px-3 py-2 font-mono text-[12.5px]`} placeholder='{"rootGroups": [...], "selectors": [...]}' />
            </Field>
          )}
        </section>

          </>
        )}

        <div className="p-4 sm:p-5 bg-surface-2 rounded-b-xl flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div className="text-xs text-muted leading-relaxed">
            {canSubmit ? (
              <>
                Opens the request as a prefilled {forge.provider === 'gitlab' ? 'GitLab' : 'GitHub'} issue: check it there and press{' '}
                <b className="font-medium text-fg-2">Create</b>. A bot comments what will run,{' '}
                {forge.writers_start
                  ? 'it starts at once, and the issue links to the results. You need write access to the repository.'
                  : `${forge.provider === 'github' && prof?.auto_approve ? 'starts it on its own' : 'a maintainer approves it'}, and the results are posted in the issue.${forge.provider === 'github' ? ' You need a GitHub account.' : ''}`}
              </>
            ) : (
              problems.map((p) => (
                <div key={p} className="text-fg-2">
                  {p}
                </div>
              ))
            )}
          </div>
          {!noReplayProfile && <div className="flex gap-2 shrink-0">
            <Button variant="ghost" size="md" onClick={() => copy('body', body)}>
              {copied === 'body' ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />} Copy issue text
            </Button>
            <a href={canSubmit ? issueUrl : undefined} target="_blank" rel="noreferrer" aria-disabled={!canSubmit}
              className={buttonClass('primary', 'md', canSubmit ? '' : '!bg-raised-2 !text-muted !shadow-none pointer-events-none')}>
              <Sparkles className="w-3.5 h-3.5" /> Open the request <ExternalLink className="w-3.5 h-3.5 opacity-80" />
            </a>
          </div>}
        </div>
      </div>

      {!noReplayProfile && <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        <CopyCard title="Run from your machine (CLI)" icon={<Terminal className="w-3.5 h-3.5 text-muted" />} text={cli}
          copied={copied === 'cli'} onCopy={() => copy('cli', cli)} />
        {/* the MCP server of a private GitHub install only reads */}
        {!forge.writers_start && <CopyCard title="Prompt for an AI agent (MCP)" icon={<Bot className="w-3.5 h-3.5 text-muted" />} text={mcpPrompt}
          copied={copied === 'mcp'} onCopy={() => copy('mcp', mcpPrompt)} />}
      </div>}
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

function ReplayNeedsCluster() {
  return (
    <section className="p-4 sm:p-5 space-y-3">
      <SectionTitle n={2}>Replay needs your own cluster</SectionTitle>
      <p className="text-sm text-fg-2 leading-relaxed">
        Replay re-runs a window (up to one hour) of the queries your Trino cluster already ran, read from its audit table, at
        their original times and as their original users. This site runs its benchmarks on free GitHub runners with a
        Trino it starts itself, so it has no cluster of yours to replay.
      </p>
      <p className="text-sm text-fg-2 leading-relaxed">
        To replay your traffic, install LakeDive next to your cluster (Kubernetes, Docker Compose or GitLab alone, also
        air-gapped). Your own LakeDive site then shows this form with your cluster's audit tables.
      </p>
      <div className="flex flex-wrap gap-3 text-sm">
        <a href={ONPREM_DOCS} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-accent-text hover:underline">
          Install guide <ExternalLink className="w-3 h-3" />
        </a>
        <a href={REPLAY_DOCS} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-accent-text hover:underline">
          How replay works <ExternalLink className="w-3 h-3" />
        </a>
      </div>
    </section>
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

function Field({ label, hint, help, htmlFor, children }: { label: string; hint?: string; help?: ReactNode; htmlFor: string; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <label htmlFor={htmlFor} className="flex items-baseline gap-1.5 text-xs font-medium text-fg-2 mb-1.5">
        {label}
        {hint && <span className="font-normal text-faint">{hint}</span>}
      </label>
      {children}
      {help && <p className="mt-1.5 text-[11.5px] leading-relaxed text-muted">{help}</p>}
    </div>
  );
}
