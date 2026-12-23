import { useMemo } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { ArrowRight, CheckCircle2, XCircle, Clock, GitPullRequest, GitBranch, ExternalLink, Plus } from 'lucide-react';
import { newRequestUrl, siteForge } from '../forge';
import { CommunityRun, SiteIndex } from '../types';
import { useJson } from '../utils';
import { usePageTitle } from '../export';
import { Badge, buttonClass, Checkbox, PageHeader, SearchInput, Select, Toolbar } from '../ui/controls';
import { Delta, DeltaBar } from '../ui/Delta';
import { EmptyState, ErrorState, Skeleton } from '../ui/states';

export function CommunityPage() {
  usePageTitle('Community PRs');
  const { data: items, loading, error } = useJson<CommunityRun[]>('/data/community.json', []);
  const { data: index } = useJson<SiteIndex | null>('/data/index.json', null);
  const forge = siteForge(index);
  const [params, setParams] = useSearchParams();

  const query = params.get('q') || '';
  const onlyPr = params.get('pr') === '1';
  const onlyCiPassed = params.get('ci') === '1';
  const onlyVerified = params.get('verified') !== '0';
  const onlyInteresting = params.get('notable') === '1';
  const groupByPr = params.get('group') !== '0';
  const bench = params.get('bench') || 'all';

  const set = (patch: Record<string, string | null>) => {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(patch)) {
      if (v === null || v === '' || v === 'all') next.delete(k);
      else next.set(k, v);
    }
    setParams(next, { replace: true });
  };
  const setQuery = (v: string) => set({ q: v || null });
  const setOnlyPr = (v: boolean) => set({ pr: v ? '1' : null });
  const setOnlyCiPassed = (v: boolean) => set({ ci: v ? '1' : null });
  const setOnlyVerified = (v: boolean) => set({ verified: v ? null : '0' });
  const setOnlyInteresting = (v: boolean) => set({ notable: v ? '1' : null });
  const setGroupByPr = (v: boolean) => set({ group: v ? null : '0' });
  const setBench = (v: string) => set({ bench: v });

  const benchmarks = useMemo(() => [...new Set(items.map((i) => i.benchmark))], [items]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return items.filter((item) => {
      if (onlyPr && !item.has_pr) return false;
      if (onlyCiPassed && !item.ci_passed) return false;
      if (onlyVerified && !item.verified) return false;
      if (onlyInteresting && !item.interesting) return false;
      if (bench !== 'all' && item.benchmark !== bench) return false;
      if (q) {
        const hay = [
          item.name,
          item.description,
          item.pr?.pull_request,
          item.pr?.pr_title,
          item.pr?.branch,
          item.pr?.pr_author,
          item.benchmark,
        ]
          .filter(Boolean)
          .join(' ')
          .toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [items, query, onlyPr, onlyCiPassed, onlyVerified, onlyInteresting, bench]);

  const grouped = useMemo(() => {
    if (!groupByPr) return filtered.map((item) => ({ primary: item, others: [] as CommunityRun[] }));
    const map = new Map<string, { primary: CommunityRun; others: CommunityRun[] }>();
    for (const item of filtered) {
      const key = item.pr?.pull_request || (item.pr?.repo && item.pr?.branch ? `${item.pr.repo}@${item.pr.branch}` : item.run_id);
      const existing = map.get(key);
      if (!existing) map.set(key, { primary: item, others: [] });
      else existing.others.push(item);
    }
    return [...map.values()];
  }, [filtered, groupByPr]);

  return (
    <div className="space-y-6">
      <PageHeader
        icon={<GitPullRequest />}
        title="Community improvements"
        description="Pull requests and community branches benchmarked against their merge base. Linked upstream PRs with passing tests and strong or interesting results are automatically ranked first."
        actions={forge && (
          <a
            href={newRequestUrl(forge)}
            target="_blank"
            rel="noreferrer"
            className={buttonClass('primary')}
          >
            <Plus className="w-3.5 h-3.5" strokeWidth={2.5} /> Benchmark a PR or branch
          </a>
        )}
      />

      {/* Filters */}
      <Toolbar>
        <SearchInput
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Search PR #, title, branch, author…"
          aria-label="Search community runs"
          className="flex-1 min-w-[220px]"
        />
        <Select value={bench} onChange={(e) => setBench(e.target.value)} aria-label="Benchmark">
          <option value="all">All benchmarks</option>
          {benchmarks.map((b) => (
            <option key={b} value={b}>
              {b}
            </option>
          ))}
        </Select>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-0 px-1">
          <Checkbox checked={onlyPr} onChange={setOnlyPr}>Has PR</Checkbox>
          <Checkbox checked={onlyCiPassed} onChange={setOnlyCiPassed}>Tests passed</Checkbox>
          <Checkbox checked={onlyVerified} onChange={setOnlyVerified}>Verified only</Checkbox>
          <Checkbox checked={onlyInteresting} onChange={setOnlyInteresting}><span title="Notable gains or plan changes">Notable changes</span></Checkbox>
          <Checkbox checked={groupByPr} onChange={setGroupByPr}>Group by PR</Checkbox>
        </div>
        <span className="text-xs text-faint ml-auto px-1 tabular-nums" aria-live="polite">
          {groupByPr ? `${grouped.length} PRs or branches · ${filtered.length} of ${items.length} runs` : `${filtered.length} of ${items.length} runs`}
        </span>
      </Toolbar>

      {/* Cards */}
      {loading ? (
        <div className="space-y-3" role="status" aria-label="Loading">
          {Array.from({ length: 4 }).map((_, i) => (
            <div key={i} className="ld-card p-5 grid gap-4 lg:grid-cols-[1fr_340px]">
              <div className="space-y-3">
                <Skeleton className="h-5 w-56" />
                <Skeleton className="h-4 w-2/3" />
                <Skeleton className="h-3 w-1/3" />
              </div>
              <Skeleton className="h-16 w-full" />
            </div>
          ))}
        </div>
      ) : error ? (
        <div className="ld-card">
          <ErrorState detail={error} />
        </div>
      ) : grouped.length === 0 ? (
        <div className="ld-card">
          <EmptyState title="No matching PR or branch runs yet" icon={<GitBranch className="w-5 h-5" />}>
            Generic release and manual runs live under{' '}
            <Link to="/runs" className="text-accent-text hover:underline">
              all runs
            </Link>
            . Publish a PR or branch benchmark to showcase it here.
          </EmptyState>
        </div>
      ) : (
        <ul className="space-y-3">
          {grouped.map(({ primary: item, others }) => {
            const ci = item.pr?.ci_status || 'unknown';
            const metrics: Array<{ label: string; ratio: number | null | undefined }> = [
              { label: 'Wall', ratio: item.geomean },
              { label: 'CPU', ratio: item.cpu_ratio },
              { label: 'I/O', ratio: item.input_ratio },
            ];

            return (
              <li key={item.run_id} className="ld-card p-4 sm:p-5 hover:border-line-strong transition-colors">
                <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_360px] lg:items-start">
                  <div className="min-w-0 space-y-2.5">
                    <div className="flex flex-wrap items-center gap-1.5">
                      {item.pr?.pull_request && item.pr.pr_url ? (
                        <a
                          href={item.pr.pr_url}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-1 h-5 px-1.5 rounded-md text-[11px] font-medium bg-accent/10 text-accent-text ring-1 ring-inset ring-accent/20 hover:bg-accent/20 transition-colors"
                        >
                          <GitPullRequest className="w-3 h-3" />
                          {item.pr.pull_request}
                          {item.pr.pr_state && <span className="opacity-75">· {item.pr.pr_state}</span>}
                          <ExternalLink className="w-3 h-3 opacity-70" />
                        </a>
                      ) : (
                        <Badge icon={<GitBranch className="w-3 h-3" />} className="max-w-full">
                          <span className="truncate">{item.pr?.branch || 'Branch'}</span>
                        </Badge>
                      )}
                      {ci === 'passed' && (
                        <Badge tone="good" icon={<CheckCircle2 className="w-3 h-3" />}>Upstream tests passed</Badge>
                      )}
                      {ci === 'failed' && <Badge tone="bad" icon={<XCircle className="w-3 h-3" />}>Upstream tests failed</Badge>}
                      {ci === 'pending' && <Badge tone="warn" icon={<Clock className="w-3 h-3" />}>CI pending</Badge>}
                      {item.verified ? (
                        <Badge tone="good" icon={<CheckCircle2 className="w-3 h-3" />}>Verified</Badge>
                      ) : (
                        <Badge tone="bad">{item.failed} failed</Badge>
                      )}
                    </div>

                    <Link
                      to={`/runs/${encodeURIComponent(item.run_id)}`}
                      className="block font-semibold text-[15px] leading-snug text-fg hover:text-accent-text transition-colors line-clamp-2"
                    >
                      {item.pr?.pr_title || item.name}
                    </Link>

                    {item.description && item.description !== (item.pr?.pr_title || item.name) && (
                      <p className="text-[13px] text-muted line-clamp-2 max-w-2xl">{item.description}</p>
                    )}

                    <div className="text-xs text-faint flex flex-wrap items-center gap-x-2 gap-y-1">
                      <span>
                        <Link
                          to={`/benchmarks/${encodeURIComponent(item.benchmark_id)}`}
                          className="text-fg-2 hover:text-accent-text transition-colors"
                          title="View benchmark overview & queries"
                        >
                          {item.benchmark}
                        </Link>{' '}
                        SF{item.scale_factor} ({item.layout})
                      </span>
                      {item.profile && <span>· {item.profile}</span>}
                      {item.pr?.pr_author && <span>· by @{item.pr.pr_author}</span>}
                      {item.started_at && <span>· {item.started_at.slice(0, 10)}</span>}
                    </div>
                  </div>

                  {/* Metrics + actions */}
                  <div className="space-y-3">
                    <dl className="space-y-1.5" aria-label="Change vs merge base">
                      {metrics.map((m) => (
                        <div key={m.label} className="grid grid-cols-[36px_1fr_72px] items-center gap-3">
                          <dt className="text-[11px] text-faint">{m.label}</dt>
                          <DeltaBar ratio={m.ratio} range={60} />
                          <dd className="text-right">
                            <Delta ratio={m.ratio} size="sm" arrow={false} />
                          </dd>
                        </div>
                      ))}
                    </dl>
                    <div className="flex items-center justify-end gap-1.5">
                      <Link
                        to={`/compare?a=${encodeURIComponent(item.run_id)}&b=${encodeURIComponent(item.run_id)}${
                          item.configs[0] ? `&ca=${encodeURIComponent(item.configs[0].id)}` : ''
                        }${item.configs[1] ? `&cb=${encodeURIComponent(item.configs[1].id)}` : ''}`}
                        className={buttonClass('secondary', 'sm')}
                      >
                        Side by side
                      </Link>
                      <Link to={`/runs/${encodeURIComponent(item.run_id)}`} className={buttonClass('secondary', 'sm')}>
                        Report <ArrowRight className="w-3.5 h-3.5" />
                      </Link>
                    </div>
                  </div>
                </div>
                {others.length > 0 && (
                  <div className="mt-4 pt-3 border-t border-line flex flex-wrap items-center gap-1.5 text-xs">
                    <span className="text-faint text-[11px] mr-1">Also benchmarked on</span>
                    {others.map((o) => (
                      <Link
                        key={o.run_id}
                        to={`/runs/${encodeURIComponent(o.run_id)}`}
                        className="inline-flex items-center gap-2 h-6 px-2 rounded-md bg-raised/60 ring-1 ring-inset ring-line hover:ring-line-strong text-fg-2 transition-colors"
                      >
                        <span>
                          {o.benchmark} SF{o.scale_factor}
                        </span>
                        <Delta ratio={o.geomean} size="xs" arrow={false} />
                      </Link>
                    ))}
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
