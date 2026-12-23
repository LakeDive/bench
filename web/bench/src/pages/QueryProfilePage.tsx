import { ReactNode, useState } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { ArrowLeft, FileJson, Gauge, Scissors } from 'lucide-react';
import { RawResult, SiteMeta } from '../types';
import { indexQueries, metricValue } from '../metrics';
import { PROFILE_FORMAT, profileEntry, ProfileIndex, profileUrl, QueryProfile, useProfileIndex } from '../queryProfile';
import { useJson } from '../utils';
import { useNoIndex, usePageTitle } from '../export';
import { Badge, buttonClass, MonoId, PageHeader, SegmentedControl, Select, shortId } from '../ui/controls';
import { EmptyState, ErrorState, Skeleton } from '../ui/states';
import { SimulatedStorageNotice } from '../components/SimulatedStorageNotice';
import { Findings, Phases, Side, Work } from '../components/profile/Overview';
import { Stages } from '../components/profile/Stages';
import { OperatorChanges, Operators } from '../components/profile/Operators';
import { Missing, PlanningSteps, Scans, Storage, Timeline, Traffic } from '../components/profile/Data';
import { count, ms, SideTag } from '../components/profile/parts';

const byName = (a: string, b: string) => a.localeCompare(b, undefined, { numeric: true });

function Loading() {
  return (
    <div className="space-y-4" role="status" aria-label="Loading query profile">
      <Skeleton className="h-32 w-full" />
      <Skeleton className="h-56 w-full" />
      <Skeleton className="h-72 w-full" />
    </div>
  );
}

/** The documents of one or two configurations. Remounted (key) when another one is chosen. */
function Profiles({ basePath, index, query, configs, timed }: {
  basePath: string;
  index: ProfileIndex;
  query: string;
  configs: string[];
  timed: (config: string) => number | null;
}) {
  const [urlA, urlB] = [0, 1].map((i) => (configs[i] ? profileUrl(basePath, index, configs[i], query) : null));
  const a = useJson<QueryProfile | null>(urlA, null);
  const b = useJson<QueryProfile | null>(urlB, null);
  const [detail, setDetail] = useState<'A' | 'B'>('A');

  const missing = configs.filter((c) => !profileUrl(basePath, index, c, query));
  if (missing.length) {
    return (
      <div className="ld-card">
        <EmptyState title={`No profile of ${query} for ${missing.map((c) => shortId(c)).join(' and ')}`} icon={<Gauge className="w-5 h-5" />}>
          {missing.map((c) => profileEntry(index, c, query)?.error).filter(Boolean).join(', ') || 'Choose another configuration or query.'}
        </EmptyState>
      </div>
    );
  }
  const error = a.error || b.error;
  if (error) return <div className="ld-card"><ErrorState title="Could not load this query profile" detail={error} /></div>;
  if (a.loading || b.loading || !a.data || (urlB && !b.data)) return <Loading />;
  const docs = [a.data, b.data].filter((d): d is QueryProfile => d != null);
  if (docs.some((d) => d.format !== PROFILE_FORMAT))
    return <div className="ld-card"><ErrorState title="This page cannot show this version of a query profile" detail={docs.map((d) => String(d.format)).join(', ')} /></div>;

  const sides: Side[] = docs.map((profile, i) => ({
    tag: i ? 'B' : 'A',
    label: configs[i],
    profile,
    findings: profileEntry(index, configs[i], query)?.findings,
  }));
  const shown = sides.find((s) => s.tag === detail) || sides[0];
  const p = shown.profile;
  const link = (url: string | null, text: ReactNode) =>
    url && (
      <a href={url} target="_blank" rel="noreferrer" className={buttonClass('secondary', 'sm')}>
        <FileJson className="w-3.5 h-3.5" aria-hidden /> {text}
      </a>
    );
  return (
    <div className="space-y-4">
      <div className="ld-card p-3 flex flex-wrap items-center justify-between gap-3 text-xs">
        <ul className="space-y-1.5 min-w-0">
          {sides.map((s) => {
            const median = timed(s.label);
            const { statement, engine } = s.profile;
            return (
              <li key={s.tag} className="flex flex-wrap items-center gap-x-2 gap-y-1 text-muted">
                {sides.length > 1 && <SideTag tag={s.tag} />}
                <MonoId value={s.label} className="text-fg-2" />
                <Badge>
                  {engine.name} {engine.version}
                </Badge>
                <span>
                  one execution after the timed runs, {ms(s.profile.wall_ms)}
                  {median != null && <> (median of the timed runs {ms(median)})</>}
                </span>
                {statement.count > 1 && (
                  <span>
                    · statement {statement.index} of {statement.count}, the SELECT that took the longest
                  </span>
                )}
                {s.profile.cut.length > 0 && (
                  <Badge tone="warn" icon={<Scissors className="w-3 h-3" aria-hidden />} title={s.profile.cut.map((c) => `${c.what}: ${count(c.kept)} of ${count(c.total)}`).join(', ')}>
                    Cut to the most expensive parts
                  </Badge>
                )}
              </li>
            );
          })}
        </ul>
        <div className="flex gap-2">
          {link(urlA, sides.length > 1 ? 'JSON A' : 'JSON')}
          {link(urlB, 'JSON B')}
        </div>
      </div>

      <Findings sides={sides} />
      <div className="grid gap-4 xl:grid-cols-2 items-start">
        <Phases sides={sides} />
        <Work sides={sides} />
      </div>
      {sides.length === 2 && <OperatorChanges sides={sides as [Side, Side]} />}
      {sides.length === 2 && (
        <div className="flex flex-wrap items-center gap-2 pt-2 text-xs text-muted">
          <span className="font-medium">Details of</span>
          <SegmentedControl
            ariaLabel="Configuration shown below"
            value={detail}
            onChange={setDetail}
            options={sides.map((s) => ({ value: s.tag, label: `${s.tag}: ${shortId(s.label)}`, title: s.label }))}
          />
        </div>
      )}
      <div key={shown.tag} className="space-y-4">
        <Stages profile={p} />
        <Operators profile={p} />
        <Scans profile={p} />
        <Storage profile={p} />
        <Traffic profile={p} />
        <Timeline profile={p} />
        <PlanningSteps profile={p} />
        <Missing profile={p} />
      </div>
    </div>
  );
}

/** Where the time of one query went, for one configuration of a run or two side by side. */
export function QueryProfilePage() {
  const { runId = '', token = '', query = '' } = useParams();
  const [params, setParams] = useSearchParams();
  const basePath = token ? `/u/${encodeURIComponent(token)}` : `/runs/${encodeURIComponent(runId)}`;
  const { data: index, loading, error } = useProfileIndex(basePath);
  const { data: run, loading: runLoading, error: runError } = useJson<RawResult | null>(`${basePath}/result.json`, null);
  const { data: meta } = useJson<SiteMeta | null>('/data/meta.json', null);
  const navigate = useNavigate();
  usePageTitle(`${query} query profile`);
  useNoIndex(Boolean(token));

  const configs = Object.keys(index || {});
  const queriesOf = (c: string) => Object.keys(index?.[c]?.query_profiles?.queries || {}).filter((q) => profileUrl(basePath, index, c, q));
  const queries = [...new Set(configs.flatMap(queriesOf))].sort(byName);
  const withQuery = configs.filter((c) => profileUrl(basePath, index, c, query));
  const a = params.get('c') || withQuery[0] || '';
  const b = params.get('vs');
  const set = (patch: Record<string, string>) => {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(patch)) v ? next.set(k, v) : next.delete(k);
    setParams(next, { replace: true });
  };
  const chosen = b && b !== a ? [a, b] : [a];
  const benchmark = run?.benchmark?.name;
  const about = benchmark ? meta?.benchmarks?.[benchmark]?.queries?.[query]?.about : undefined;
  const timed = (config: string) => (run ? metricValue(indexQueries(run).get(config)?.get(query), 'wall') : null);

  return (
    <div className="space-y-5">
      <div className="space-y-3">
        <Link
          to={`${basePath}?q=${encodeURIComponent(query)}`}
          className="inline-flex items-center gap-1 text-xs font-medium text-muted hover:text-fg transition-colors"
        >
          <ArrowLeft className="w-3.5 h-3.5" aria-hidden /> {run?.name || 'Back to the run'}
        </Link>
        <PageHeader
          title={
            <span className="min-w-0 break-words">
              Query profile <span className="font-mono">{query}</span>
            </span>
          }
          description={about}
        />
        {queries.length > 0 && (
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <Select
              value={query}
              aria-label="Query"
              onChange={(e) => navigate(`${basePath}/queries/${encodeURIComponent(e.target.value)}?${params}`, { replace: true })}
            >
              {!queries.includes(query) && <option value={query}>{query}</option>}
              {queries.map((q) => (
                <option key={q}>{q}</option>
              ))}
            </Select>
            <Select value={a} aria-label="Configuration" onChange={(e) => set({ c: e.target.value, ...(e.target.value === b ? { vs: '' } : {}) })} className="min-w-0 max-w-full sm:max-w-[22rem]">
              {!configs.includes(a) && <option value={a}>{a || 'Choose a configuration'}</option>}
              {configs.map((c) => (
                <option key={c} value={c}>
                  {shortId(c)}
                </option>
              ))}
            </Select>
            {configs.length > 1 && (
              <>
                <span className="text-faint">against</span>
                <Select value={b || ''} aria-label="Second configuration" onChange={(e) => set({ vs: e.target.value })} className="min-w-0 max-w-full sm:max-w-[22rem]">
                  <option value="">nothing</option>
                  {configs.filter((c) => c !== a).map((c) => (
                    <option key={c} value={c}>
                      {shortId(c)}
                    </option>
                  ))}
                </Select>
              </>
            )}
          </div>
        )}
      </div>
      <SimulatedStorageNotice res={run} />
      {loading || (error && runLoading) ? (
        <Loading />
      ) : error && (runError || run?.has_profile) ? (
        <div className="ld-card">
          <ErrorState title={runError ? 'Could not load this run' : 'Could not load the query profiles of this run'} detail={error} />
        </div>
      ) : error || !index || !queries.length ? (
        <div className="ld-card">
          <EmptyState title="This run has no query profiles" icon={<Gauge className="w-5 h-5" />}>
            Profile mode records them, after the timed runs.
          </EmptyState>
        </div>
      ) : (
        <Profiles key={JSON.stringify([basePath, query, chosen])} basePath={basePath} index={index} query={query} configs={chosen} timed={timed} />
      )}
    </div>
  );
}
