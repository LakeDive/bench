import { Link } from 'react-router-dom';
import { Columns2, Gauge } from 'lucide-react';
import { profileEntry, profilePage, profileUrl, useProfileIndex } from '../../queryProfile';
import { buttonClass, shortId } from '../../ui/controls';
import { PlanSideRef } from '../PlanDiff';

const pathOf = (s: PlanSideRef) => s.basePath || `/runs/${encodeURIComponent(s.runId)}`;

/** The profiles of one query in one run, with what stands out most. The list of files loads when a query is opened. */
function RunLinks({ query, basePath, sides }: { query: string; basePath: string; sides: PlanSideRef[] }) {
  const { data: index } = useProfileIndex(basePath);
  const ready = sides.filter((s) => profileUrl(basePath, index, s.configId, query));
  if (!ready.length) return null;
  return (
    <div className="rounded-lg border border-line bg-surface-2 p-3 space-y-2">
      <h4 className="text-xs font-semibold text-fg">
        Query profile <span className="font-normal text-muted">where the time of one execution went</span>
      </h4>
      {ready.map((s) => {
        const top = profileEntry(index, s.configId, query)?.findings?.[0]?.text;
        return (
          <div key={s.configId} className="flex flex-col sm:flex-row sm:items-center gap-x-3 gap-y-1.5 min-w-0">
            <Link to={profilePage(basePath, query, s.configId)} className={buttonClass('secondary', 'sm', 'shrink-0 self-start')} title={s.label}>
              <Gauge className="w-3.5 h-3.5 text-accent-text" aria-hidden /> {shortId(s.label)}
            </Link>
            {top && <span className="text-muted min-w-0 line-clamp-2">{top}</span>}
          </div>
        );
      })}
      {ready.length > 1 && (
        <Link
          to={profilePage(basePath, query, ready[0].configId, ready[1].configId)}
          className="inline-flex items-center gap-1.5 font-medium text-accent-text hover:underline"
        >
          <Columns2 className="w-3.5 h-3.5" aria-hidden />
          {ready.length > 2 ? 'The first two side by side' : 'Side by side'}
        </Link>
      )}
    </div>
  );
}

export function QueryProfileLinks({ query, sides }: { query: string; sides: PlanSideRef[] }) {
  const profiled = sides.filter((s) => s.hasProfile);
  const runs = [...new Set(profiled.map(pathOf))];
  return (
    <>
      {runs.map((basePath) => (
        <RunLinks key={basePath} query={query} basePath={basePath} sides={profiled.filter((s) => pathOf(s) === basePath)} />
      ))}
    </>
  );
}
