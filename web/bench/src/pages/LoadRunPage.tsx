import { Link } from 'react-router-dom';
import { ArrowLeft, Columns2, EyeOff, FileJson, Gauge, History } from 'lucide-react';
import { isLoadKind, LoadAnalysis, RawResult, RunSummary } from '../types';
import { useJson } from '../utils';
import { usePageTitle } from '../export';
import { LoadView } from '../components/LoadView';
import { SimulatedStorageNotice } from '../components/SimulatedStorageNotice';
import { useLoadAnalyses } from './LoadComparePage';
import { Badge, buttonClass, PageHeader } from '../ui/controls';
import { ErrorState, SkeletonRows } from '../ui/states';

/** The run page of a load test or replay: the same place, links and actions as every other run. */
export function LoadRunPage({ res, basePath, unlisted }: { res: RawResult; basePath: string; unlisted: boolean }) {
  const { data: analysis, loading, error } = useJson<LoadAnalysis | null>(`${basePath}/load.json`, null);
  usePageTitle(`${res.name || res.run_id}${unlisted ? ' (Unlisted)' : ''}`);
  const kind = res.run_config?.kind;
  const ann = res.annotations || {};
  const req = res.run_config?.request;
  const raw = res as unknown as { replay?: LoadAnalysis['replay']; load?: LoadAnalysis['load'] };
  const workload = res.workload_id;
  // the other runs of the workload give this run the name, color and recorded limits it has on the compare page
  const { data: runs, loading: runsLoading } = useJson<RunSummary[]>(workload ? '/data/runs.json' : null, []);
  const peerPaths = runs
    .filter((r) => isLoadKind(r.kind) && r.workload_id === workload)
    .sort((a, b) => a.started_at.localeCompare(b.started_at))
    .slice(-12)
    .map((r) => `/runs/${encodeURIComponent(r.run_id)}`);
  const { sources: peerSources, loading: peersLoading } = useLoadAnalyses(peerPaths);
  const compareHref = workload
    ? `/compare?w=${encodeURIComponent(workload)}&a=${encodeURIComponent(unlisted ? `u:${basePath.split('/').pop()}` : res.run_id)}`
    : null;
  const duration = res.duration_seconds ? (res.duration_seconds < 120 ? `${Math.round(res.duration_seconds)} s` : `${Math.round(res.duration_seconds / 60)} min`) : null;
  // runs from before these settings existed sent the audit values
  const replayClient = (): string => {
    const source = (raw.replay?.source_from || 'audit') === 'audit';
    const tags = (raw.replay?.client_tags_from || 'audit') === 'audit';
    if (source && tags) return 'with their original source and client tags';
    if (!source && !tags) return "without their source and client tags (the client's default source, only the replay tag)";
    return source ? 'with their original source, without their client tags (only the replay tag)' : "with their original client tags, without their source (the client's default)";
  };
  const what =
    kind === 'replay'
      ? `Replays the ${raw.replay?.selected ?? '?'} queries that ran ${span(raw.replay?.from, raw.replay?.to)}, read from ${raw.replay?.table || 'the audit table'}, ${
          (raw.replay?.identity || 'impersonate') === 'impersonate' ? 'each as the user who ran it' : 'all as one user'
        }, ${replayClient()}.`
      : `${res.benchmark?.title} SF${res.benchmark?.scale_factor}, layout ${res.benchmark?.layout}: users ${(raw.load?.users || []).join(', ')}, ${Math.round(raw.load?.duration || 0)} s per level.`;

  return (
    <div className="space-y-5">
      <Link to="/runs" className="inline-flex items-center gap-1.5 text-xs text-muted hover:text-fg">
        <ArrowLeft className="w-3.5 h-3.5" /> All runs
      </Link>
      {unlisted && (
        <div className="ld-card p-3 text-xs text-fg-2 flex items-center gap-2">
          <EyeOff className="w-3.5 h-3.5" /> Unlisted run: only people with this link can see it.
        </div>
      )}
      <PageHeader
        icon={<Gauge />}
        title={res.name || res.run_id}
        description={
          <>
            {what}
          </>
        }
        actions={
          <>
            {compareHref && (
              <Link to={compareHref} className={buttonClass('secondary', 'sm')}>
                <Columns2 className="w-3.5 h-3.5" /> Runs of this workload
              </Link>
            )}
            <a href={`${basePath}/load.json`} className={buttonClass('ghost', 'sm')}>
              <FileJson className="w-3.5 h-3.5" /> load.json
            </a>
            <a href={`${basePath}/summary.md`} className={buttonClass('ghost', 'sm')}>
              <History className="w-3.5 h-3.5" /> summary.md
            </a>
          </>
        }
      >
        <div className="mt-2.5 flex flex-wrap items-center gap-1.5 text-[11px]">
          <Badge tone="accent">{kind}</Badge>
          {workload && <Badge title="Runs with the same workload id did the same work">{workload}</Badge>}
          {(ann.labels || []).map((l) => (
            <Badge key={l} tone="info">
              {l}
            </Badge>
          ))}
          <span className="text-muted">{res.machine?.display?.replace(/,\s*https?:\/\/\S+$/, '')}</span>
          <span className="text-faint">· {(res.started_at || '').replace('T', ' ').slice(0, 16)}</span>
          {duration && <span className="text-faint">· {duration}</span>}
          {req?.issue && req.repo && (
            <a className="text-accent-text hover:underline" href={`https://github.com/${req.repo}/issues/${req.issue}`}>
              · issue #{req.issue}
            </a>
          )}
        </div>
      </PageHeader>
      <SimulatedStorageNotice res={res} />
      {loading || (workload && (runsLoading || (peerPaths.length > 0 && peersLoading))) ? (
        <div className="ld-card">
          <SkeletonRows rows={6} cols={6} />
        </div>
      ) : error || !analysis ? (
        <ErrorState detail={error || 'load.json is missing'} />
      ) : (
        <LoadView sources={[{ analysis, basePath }]} peers={peerSources.length > 1 ? peerSources : undefined} />
      )}
    </div>
  );
}

/** "2026-12-13 19:02 to 19:03 UTC" from two ISO times (the date once when both fall on one day). */
function span(from?: string | null, to?: string | null): string {
  const f = (iso?: string | null) => (iso ? new Date(iso).toISOString().slice(0, 16).replace('T', ' ') : '?');
  const a = f(from), b = f(to);
  return a.slice(0, 10) === b.slice(0, 10) ? `${a} to ${b.slice(11)} UTC` : `${a} to ${b} UTC`;
}
