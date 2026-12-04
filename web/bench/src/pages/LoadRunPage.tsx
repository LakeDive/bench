import { Link } from 'react-router-dom';
import { ArrowLeft, Columns2, EyeOff, FileJson, Gauge, History } from 'lucide-react';
import { LoadAnalysis, RawResult } from '../types';
import { useJson } from '../utils';
import { usePageTitle } from '../export';
import { LoadView } from '../components/LoadView';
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
  const compareHref = workload
    ? `/compare?w=${encodeURIComponent(workload)}&a=${encodeURIComponent(unlisted ? `u:${basePath.split('/').pop()}` : res.run_id)}`
    : null;
  const duration = res.duration_seconds ? `${Math.round(res.duration_seconds / 60)} min` : null;
  const what =
    kind === 'replay'
      ? `Replay of ${raw.replay?.table || 'the audit table'} from ${raw.replay?.from || '?'} to ${raw.replay?.to || '?'}: ${raw.replay?.selected ?? '?'} queries, identity ${raw.replay?.identity || 'impersonate'}.`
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
            {what} {ann.notes && <span className="block mt-1 text-fg-2">{ann.notes}</span>}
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
          <span className="text-muted">{res.machine?.display}</span>
          <span className="text-faint">· {(res.started_at || '').replace('T', ' ').slice(0, 16)}</span>
          {duration && <span className="text-faint">· {duration}</span>}
          {req?.issue && req.repo && (
            <a className="text-accent-text hover:underline" href={`https://github.com/${req.repo}/issues/${req.issue}`}>
              · issue #{req.issue}
            </a>
          )}
        </div>
      </PageHeader>
      {loading ? (
        <div className="ld-card">
          <SkeletonRows rows={6} cols={6} />
        </div>
      ) : error || !analysis ? (
        <ErrorState detail={error || 'load.json is missing'} />
      ) : (
        <LoadView sources={[{ analysis, basePath }]} />
      )}
    </div>
  );
}
