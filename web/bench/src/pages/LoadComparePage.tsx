import { useEffect, useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { Columns2 } from 'lucide-react';
import { isLoadKind, LoadAnalysis, RunSummary } from '../types';
import { useJson } from '../utils';
import { usePageTitle } from '../export';
import { LoadSource, LoadView } from '../components/LoadView';
import { Badge, Checkbox, PageHeader, Select, shortId } from '../ui/controls';
import { EmptyState, ErrorState, SkeletonRows } from '../ui/states';

export function useLoadAnalyses(paths: string[]): { sources: LoadSource[]; loading: boolean; error: string | null } {
  const key = paths.join('|');
  const [state, setState] = useState<{ key: string; sources: LoadSource[]; error: string | null }>({ key: '', sources: [], error: null });
  useEffect(() => {
    let cancelled = false;
    Promise.all(
      paths.map((p) =>
        fetch(`${p}/load.json`).then((r) => {
          if (!r.ok) throw new Error(`${p}/load.json: HTTP ${r.status}`);
          return r.json() as Promise<LoadAnalysis>;
        }),
      ),
    )
      .then((xs) => !cancelled && setState({ key, sources: xs.map((analysis, i) => ({ analysis, basePath: paths[i] })), error: null }))
      .catch((e: unknown) => !cancelled && setState({ key, sources: [], error: e instanceof Error ? e.message : String(e) }));
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  return { sources: state.key === key ? state.sources : [], loading: state.key !== key, error: state.key === key ? state.error : null };
}

/** Load tests and replays of the same workload side by side: choose the workload and the runs (all by default),
 * optionally only runs with a label. Unlisted runs join with `a=u:<token>`. */
export function LoadComparePage() {
  const { data: runs, loading: runsLoading } = useJson<RunSummary[]>('/data/runs.json', []);
  const [params, setParams] = useSearchParams();
  const loadRuns = useMemo(() => runs.filter((r) => isLoadKind(r.kind)), [runs]);
  const rawA = params.get('a') || '';
  const unlisted = rawA.startsWith('u:') ? rawA.slice(2) : null;
  const fromA = loadRuns.find((r) => r.run_id === rawA);
  const { data: unlistedRes } = useJson<{ workload_id?: string } | null>(unlisted ? `/u/${encodeURIComponent(unlisted)}/result.json` : null, null);
  const workload = params.get('w') || fromA?.workload_id || unlistedRes?.workload_id || loadRuns[0]?.workload_id || '';
  const label = params.get('label') || '';
  const workloads = useMemo(() => {
    const m = new Map<string, RunSummary[]>();
    for (const r of loadRuns) if (r.workload_id) m.set(r.workload_id, [...(m.get(r.workload_id) || []), r]);
    return [...m.entries()].sort((a, b) => (b[1][0]?.started_at || '').localeCompare(a[1][0]?.started_at || ''));
  }, [loadRuns]);
  // `*replay` / `*load`: every run of that kind, e.g. replays of different windows (hours) or filters
  const anyKind = workload.startsWith('*') ? workload.slice(1) : null;
  const inWorkload = (r: RunSummary) => (anyKind ? r.kind === anyKind : r.workload_id === workload);
  const candidates = useMemo(
    () => loadRuns.filter((r) => inWorkload(r) && (!label || (r.labels || []).includes(label))).sort((a, b) => a.started_at.localeCompare(b.started_at)),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [loadRuns, workload, label],
  );
  const picked = params.get('runs');
  const selected = picked ? candidates.filter((r) => picked.split(',').includes(r.run_id)) : anyKind ? candidates.slice(-2) : candidates;
  const paths = [...selected.map((r) => `/runs/${encodeURIComponent(r.run_id)}`), ...(unlisted ? [`/u/${encodeURIComponent(unlisted)}`] : [])];
  // every run of the workload (up to 12) is read too: a run keeps its name, color and recorded limits whichever
  // runs are ticked, and has them on its own page as well
  const peerRuns = anyKind ? [] : candidates.slice(-12);
  const all = [...new Set([...paths, ...peerRuns.map((r) => `/runs/${encodeURIComponent(r.run_id)}`)])];
  const { sources: loaded, loading, error } = useLoadAnalyses(all);
  const sources = loaded.filter((s) => paths.includes(s.basePath));
  const peers = loaded.filter((s) => !s.basePath.startsWith('/u/'));
  const labels = [...new Set(loadRuns.filter(inWorkload).flatMap((r) => r.labels || []))].sort();
  usePageTitle(`Compare load runs ${workload}`);

  const set = (patch: Record<string, string | null>) => {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(patch)) {
      if (v === null || v === '') next.delete(k);
      else next.set(k, v);
    }
    setParams(next, { replace: true });
  };
  const toggle = (id: string) => {
    const cur = new Set(selected.map((r) => r.run_id));
    if (cur.has(id)) cur.delete(id);
    else cur.add(id);
    set({ runs: [...cur].join(',') || null });
  };

  return (
    <div className="space-y-5">
      <PageHeader
        icon={<Columns2 />}
        title="Compare load tests and replays"
        description="Runs of the same workload side by side, told apart by their key=value attributes (e.g. cache=on). Replays open next to the window they replayed, as it originally ran."
      />
      <div className="ld-card p-3 space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          <Select aria-label="Workload" value={workload} onChange={(e) => set({ w: e.target.value, runs: null, label: null })}>
            {workloads.map(([w, rs]) => (
              <option key={w} value={w}>
                {w} · {[...new Set([rs[0]?.kind, rs[0]?.benchmark].filter(Boolean).map((x) => String(x).toLowerCase()))].join(' · ')} · {rs.length} run{rs.length === 1 ? '' : 's'}
              </option>
            ))}
            <option value="*replay">every replay (different windows or filters)</option>
            <option value="*load">every load test</option>
            {workload && !anyKind && !workloads.some(([w]) => w === workload) && <option value={workload}>{workload}</option>}
          </Select>
          <Select aria-label="Label" value={label} onChange={(e) => set({ label: e.target.value || null, runs: null })}>
            <option value="">All labels</option>
            {labels.map((l) => (
              <option key={l} value={l}>
                {l}
              </option>
            ))}
          </Select>
          {unlisted && <Badge tone="warn">+ unlisted run</Badge>}
        </div>
        <div className="flex flex-wrap gap-x-4 gap-y-1.5">
          {candidates.map((r) => (
            <Checkbox key={r.run_id} checked={selected.some((x) => x.run_id === r.run_id)} onChange={() => toggle(r.run_id)}>
              <Link to={`/runs/${encodeURIComponent(r.run_id)}`} className="hover:text-accent-text">
                {(r.started_at || '').replace('T', ' ').slice(0, 16)} {shortId(r.name, 40)}
              </Link>
              {(r.labels || []).map((l) => (
                <Badge key={l} tone="info" className="ml-1">
                  {l}
                </Badge>
              ))}
            </Checkbox>
          ))}
        </div>
      </div>
      {runsLoading || loading ? (
        <div className="ld-card">
          <SkeletonRows rows={6} cols={6} />
        </div>
      ) : error ? (
        <ErrorState detail={error} />
      ) : sources.length === 0 ? (
        <EmptyState title="No load tests or replays selected">Pick a workload and at least one run above.</EmptyState>
      ) : (
        <LoadView sources={sources} peers={peers} />
      )}
    </div>
  );
}
