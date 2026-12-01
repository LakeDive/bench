import { useMemo } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import {
  CheckCircle2,
  XCircle,
  Clock,
  GitPullRequest,
  GitBranch,
  ExternalLink,
  Search,
  Sparkles,
} from 'lucide-react';
import { CommunityRun } from '../types';
import { fmtDelta, useJson } from '../utils';
import { usePageTitle } from '../export';

export function CommunityPage() {
  usePageTitle('Community PRs');
  const { data: items, loading } = useJson<CommunityRun[]>('/data/community.json', []);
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
      <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-extrabold text-white flex items-center gap-2.5">
            <GitPullRequest className="w-6 h-6 text-sky-400" />
            Community Improvements
          </h1>
          <p className="text-sm text-slate-400 mt-1 max-w-2xl">
            Pull requests and community branches benchmarked against their merge base. Linked upstream PRs with passing
            tests and strong or interesting results are automatically ranked first.
          </p>
        </div>
        <a
          href="https://github.com/LakeDive/bench/issues/new?template=benchmark.yml"
          target="_blank"
          rel="noreferrer"
          className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg text-xs font-bold bg-sky-500 text-slate-950 hover:bg-sky-400 transition shrink-0"
        >
          <Sparkles className="w-3.5 h-3.5" /> Benchmark a PR / Branch
        </a>
      </div>

      {/* Filters */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4 flex flex-wrap items-center gap-3">
        <div className="relative flex-1 min-w-[220px]">
          <Search className="w-4 h-4 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search PR #, title, branch, author…"
            className="w-full pl-9 pr-3 py-1.5 rounded-lg bg-slate-950 border border-slate-800 text-sm text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-sky-500"
          />
        </div>

        <select
          value={bench}
          onChange={(e) => setBench(e.target.value)}
          className="px-3 py-1.5 rounded-lg bg-slate-950 border border-slate-800 text-xs font-medium text-slate-200"
        >
          <option value="all">All benchmarks</option>
          {benchmarks.map((b) => (
            <option key={b} value={b}>
              {b}
            </option>
          ))}
        </select>

        <label className="inline-flex items-center gap-1.5 text-xs text-slate-300 cursor-pointer">
          <input type="checkbox" checked={onlyPr} onChange={(e) => setOnlyPr(e.target.checked)} className="accent-sky-400" />
          Has PR
        </label>
        <label className="inline-flex items-center gap-1.5 text-xs text-slate-300 cursor-pointer">
          <input
            type="checkbox"
            checked={onlyCiPassed}
            onChange={(e) => setOnlyCiPassed(e.target.checked)}
            className="accent-emerald-400"
          />
          Tests passed
        </label>
        <label className="inline-flex items-center gap-1.5 text-xs text-slate-300 cursor-pointer">
          <input
            type="checkbox"
            checked={onlyVerified}
            onChange={(e) => setOnlyVerified(e.target.checked)}
            className="accent-teal-400"
          />
          Verified only
        </label>
        <label className="inline-flex items-center gap-1.5 text-xs text-slate-300 cursor-pointer">
          <input
            type="checkbox"
            checked={onlyInteresting}
            onChange={(e) => setOnlyInteresting(e.target.checked)}
            className="accent-amber-400"
          />
          Notable gains / plan diffs
        </label>
        <label className="inline-flex items-center gap-1.5 text-xs text-slate-300 cursor-pointer">
          <input
            type="checkbox"
            checked={groupByPr}
            onChange={(e) => setGroupByPr(e.target.checked)}
            className="accent-sky-400"
          />
          Group by PR
        </label>

        <span className="text-xs text-slate-500 ml-auto">
          {grouped.length} {groupByPr ? 'PRs/branches' : 'runs'} ({filtered.length} of {items.length})
        </span>
      </div>

      {/* Cards */}
      {loading ? (
        <div className="space-y-3">
          {Array.from({ length: 4 }).map((_, i) => (
            <div key={i} className="rounded-xl border border-slate-800 bg-slate-900/75 p-5 animate-pulse space-y-3">
              <div className="h-4 w-48 rounded bg-slate-800" />
              <div className="h-5 w-2/3 rounded bg-slate-800" />
              <div className="h-3 w-1/3 rounded bg-slate-800/70" />
            </div>
          ))}
        </div>
      ) : grouped.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-slate-800 bg-slate-900/40 p-12 text-center space-y-2">
          <div className="text-base font-bold text-white">No matching PR or branch runs yet</div>
          <p className="text-xs text-slate-400">
            Generic release/manual runs live under <Link to="/runs" className="text-sky-400 hover:underline">All Runs</Link>.
            Publish a PR or branch benchmark to showcase it here.
          </p>
        </div>
      ) : (
        <div className="space-y-3">
          {grouped.map(({ primary: item, others }) => {
            const wall = fmtDelta(item.geomean);
            const cpu = fmtDelta(item.cpu_ratio);
            const io = fmtDelta(item.input_ratio);
            const ci = item.pr?.ci_status || 'unknown';

            return (
              <div
                key={item.run_id}
                className="rounded-xl border border-slate-800 bg-slate-900/75 p-4 sm:p-5 hover:border-sky-500/35 transition"
              >
                <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
                  <div className="min-w-0 space-y-2">
                    <div className="flex flex-wrap items-center gap-2">
                      {item.pr?.pull_request && item.pr.pr_url ? (
                        <a
                          href={item.pr.pr_url}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-1 text-xs font-bold px-2.5 py-0.5 rounded-full bg-sky-500/15 text-sky-300 border border-sky-400/25 hover:bg-sky-500/25 transition"
                        >
                          <GitPullRequest className="w-3.5 h-3.5" />
                          {item.pr.pull_request}
                          {item.pr.pr_state && <span className="opacity-75">· {item.pr.pr_state}</span>}
                          <ExternalLink className="w-3 h-3" />
                        </a>
                      ) : (
                        <span className="inline-flex items-center gap-1 text-xs font-medium px-2.5 py-0.5 rounded-full bg-slate-800 text-slate-300">
                          <GitBranch className="w-3.5 h-3.5" />
                          {item.pr?.branch || 'Branch'}
                        </span>
                      )}

                      {ci === 'passed' && (
                        <span className="inline-flex items-center gap-1 text-xs font-semibold px-2.5 py-0.5 rounded-full bg-emerald-500/15 text-emerald-300 border border-emerald-400/20">
                          <CheckCircle2 className="w-3.5 h-3.5" /> Upstream Tests Passed
                        </span>
                      )}
                      {ci === 'failed' && (
                        <span className="inline-flex items-center gap-1 text-xs font-semibold px-2.5 py-0.5 rounded-full bg-rose-500/15 text-rose-300 border border-rose-400/20">
                          <XCircle className="w-3.5 h-3.5" /> Upstream Tests Failed
                        </span>
                      )}
                      {ci === 'pending' && (
                        <span className="inline-flex items-center gap-1 text-xs font-semibold px-2.5 py-0.5 rounded-full bg-amber-500/15 text-amber-300">
                          <Clock className="w-3.5 h-3.5" /> CI Pending
                        </span>
                      )}

                      {item.verified ? (
                        <span className="inline-flex items-center gap-1 text-xs font-semibold px-2.5 py-0.5 rounded-full bg-teal-500/15 text-teal-300 border border-teal-400/20">
                          ✓ Verified
                        </span>
                      ) : (
                        <span className="text-xs font-semibold px-2.5 py-0.5 rounded-full bg-rose-500/15 text-rose-300">
                          {item.failed} failed
                        </span>
                      )}
                    </div>

                    <Link
                      to={`/runs/${encodeURIComponent(item.run_id)}`}
                      className="block font-bold text-base text-white hover:text-sky-300 transition truncate"
                    >
                      {item.pr?.pr_title || item.name}
                    </Link>

                    {item.description && (
                      <p className="text-xs text-slate-300 line-clamp-2 max-w-2xl">{item.description}</p>
                    )}

                    <div className="text-xs text-slate-400 flex flex-wrap items-center gap-x-3 gap-y-1">
                      <span>
                        <Link
                          to={`/benchmarks/${encodeURIComponent(item.benchmark_id)}`}
                          className="text-slate-300 hover:text-sky-300 transition"
                          title="View benchmark overview & queries"
                        >
                          {item.benchmark}
                        </Link>{' '}
                        SF{item.scale_factor} ({item.layout})
                      </span>
                      {item.profile && (
                        <>
                          <span>·</span>
                          <span>{item.profile}</span>
                        </>
                      )}
                      {item.pr?.pr_author && (
                        <>
                          <span>·</span>
                          <span>by @{item.pr.pr_author}</span>
                        </>
                      )}
                      {item.started_at && (
                        <>
                          <span>·</span>
                          <span>{item.started_at.slice(0, 10)}</span>
                        </>
                      )}
                    </div>
                  </div>

                  {/* Metrics + Actions */}
                  <div className="flex flex-wrap items-center gap-4 shrink-0">
                    <div className="grid grid-cols-3 gap-3 text-right">
                      <div>
                        <div
                          className={`text-base font-extrabold ${
                            wall.tone === 'good' ? 'text-teal-300' : wall.tone === 'bad' ? 'text-rose-400' : 'text-slate-300'
                          }`}
                        >
                          {wall.text}
                        </div>
                        <div className="text-[10px] uppercase tracking-wider text-slate-500">Wall</div>
                      </div>
                      <div>
                        <div
                          className={`text-base font-bold ${
                            cpu.tone === 'good' ? 'text-teal-300' : cpu.tone === 'bad' ? 'text-rose-400' : 'text-slate-300'
                          }`}
                        >
                          {cpu.text}
                        </div>
                        <div className="text-[10px] uppercase tracking-wider text-slate-500">CPU</div>
                      </div>
                      <div>
                        <div
                          className={`text-base font-bold ${
                            io.tone === 'good' ? 'text-teal-300' : io.tone === 'bad' ? 'text-rose-400' : 'text-slate-300'
                          }`}
                        >
                          {io.text}
                        </div>
                        <div className="text-[10px] uppercase tracking-wider text-slate-500">I/O</div>
                      </div>
                    </div>

                    <div className="flex items-center gap-2">
                      <Link
                        to={`/compare?a=${encodeURIComponent(item.run_id)}&b=${encodeURIComponent(item.run_id)}${
                          item.configs[0] ? `&ca=${encodeURIComponent(item.configs[0].id)}` : ''
                        }${item.configs[1] ? `&cb=${encodeURIComponent(item.configs[1].id)}` : ''}`}
                        className="px-3 py-1.5 rounded-lg text-xs font-semibold bg-slate-800 text-slate-200 hover:bg-slate-700 transition"
                      >
                        Side-by-Side
                      </Link>
                      <Link
                        to={`/runs/${encodeURIComponent(item.run_id)}`}
                        className="px-3 py-1.5 rounded-lg text-xs font-semibold bg-sky-500/20 text-sky-200 border border-sky-400/25 hover:bg-sky-500/30 transition"
                      >
                        Report →
                      </Link>
                    </div>
                  </div>
                </div>
                {others.length > 0 && (
                  <div className="mt-3 pt-3 border-t border-slate-800/80 flex flex-wrap items-center gap-2 text-xs">
                    <span className="text-slate-500 text-[11px]">Also benchmarked on:</span>
                    {others.map((o) => {
                      const od = fmtDelta(o.geomean);
                      return (
                        <Link
                          key={o.run_id}
                          to={`/runs/${encodeURIComponent(o.run_id)}`}
                          className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-slate-950/80 border border-slate-800 hover:border-sky-500/40 text-slate-300 transition"
                        >
                          <span>
                            {o.benchmark} SF{o.scale_factor}
                          </span>
                          <span
                            className={`font-mono font-bold ${
                              od.tone === 'good' ? 'text-teal-300' : od.tone === 'bad' ? 'text-rose-400' : 'text-slate-400'
                            }`}
                          >
                            {od.text}
                          </span>
                        </Link>
                      );
                    })}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
