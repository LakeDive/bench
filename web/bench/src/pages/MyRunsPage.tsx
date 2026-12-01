import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  Check,
  CheckCircle2,
  Clock,
  Copy,
  ExternalLink,
  EyeOff,
  Lock,
  LogIn,
  Sparkles,
  XCircle,
} from 'lucide-react';
import { useAuth } from '../auth';
import { copyText, usePageTitle } from '../export';

interface MyRequestItem {
  issue_number: number;
  title: string;
  state: string;
  status: string;
  labels: string[];
  created_at: string;
  updated_at: string;
  issue_url: string;
  has_result: boolean;
  unlisted_token?: string | null;
  unlisted_url?: string | null;
  published_run_id?: string | null;
  published_url?: string | null;
  workflow_url?: string | null;
}

const STATUS_BADGE: Record<string, { label: string; cls: string }> = {
  done_published: { label: 'Published', cls: 'bg-teal-500/15 text-teal-300 border-teal-400/25' },
  done_unpublished: { label: 'Unlisted Ready', cls: 'bg-sky-500/15 text-sky-300 border-sky-400/25' },
  running: { label: 'Running', cls: 'bg-amber-500/15 text-amber-300 border-amber-400/25' },
  approved_queued: { label: 'Approved / Queued', cls: 'bg-indigo-500/15 text-indigo-300 border-indigo-400/25' },
  pending_approval: { label: 'Pending Approval', cls: 'bg-slate-800 text-slate-300 border-slate-700' },
  invalid: { label: 'Needs Fix', cls: 'bg-rose-500/15 text-rose-300 border-rose-400/25' },
  failed: { label: 'Failed', cls: 'bg-rose-500/15 text-rose-300 border-rose-400/25' },
  closed: { label: 'Closed', cls: 'bg-slate-800 text-slate-400 border-slate-700' },
};

export function MyRunsPage() {
  usePageTitle('My Runs');
  const { user, loading: authLoading, available, provider, loginUrl } = useAuth();
  const providerName = provider === 'gitlab' ? 'GitLab' : 'GitHub';
  const [items, setItems] = useState<MyRequestItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copiedId, setCopiedId] = useState<number | null>(null);

  useEffect(() => {
    if (!user) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    fetch('/api/my-runs', { credentials: 'same-origin' })
      .then(async (res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.json();
      })
      .then((data: { requests?: MyRequestItem[] }) => {
        if (!cancelled) {
          setItems(data.requests || []);
          setLoading(false);
        }
      })
      .catch((e: unknown) => {
        if (!cancelled) {
          setError(e instanceof Error ? e.message : String(e));
          setLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [user]);

  if (authLoading) {
    return <div className="p-12 text-center text-slate-400">Checking authentication…</div>;
  }

  if (!user) {
    return (
      <div className="max-w-xl mx-auto rounded-2xl border border-slate-800 bg-slate-900/75 p-8 text-center space-y-4">
        <div className="w-12 h-12 rounded-2xl bg-sky-500/15 border border-sky-400/25 flex items-center justify-center mx-auto">
          <Lock className="w-6 h-6 text-sky-400" />
        </div>
        <h1 className="text-xl font-extrabold text-white">Sign in to view your unpublished runs</h1>
        <p className="text-sm text-slate-400 leading-relaxed">
          Sign in with your {providerName} account to see all benchmark requests you&apos;ve submitted — including{' '}
          <strong className="text-slate-200">unlisted interactive reports</strong> that are excluded from public feeds
          and search engines, and can be shared via their direct link.
        </p>
        {available ? (
          <div className="pt-2">
            <a
              href={loginUrl('/my-runs')}
              className="inline-flex items-center gap-2 px-5 py-2.5 rounded-xl text-sm font-bold bg-gradient-to-r from-sky-400 to-teal-300 text-slate-950 hover:brightness-110 transition shadow-lg shadow-sky-500/20"
            >
              <LogIn className="w-4 h-4" />
              Sign in with {providerName}
            </a>
          </div>
        ) : (
          <p className="text-xs text-amber-300/90 pt-2">
            Sign-in is not available on this static preview (requires the LakeDive auth API at <code>/api/auth/*</code>).
          </p>
        )}
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-extrabold text-white flex items-center gap-2.5">
            <EyeOff className="w-6 h-6 text-sky-400" />
            My Runs &amp; Requests
          </h1>
          <p className="text-sm text-slate-400 mt-1">
            Signed in as <span className="font-mono text-sky-300">@{user.login}</span>. Unlisted runs are excluded from
            public feeds and search engines; share any <code className="text-sky-300">/u/&lt;token&gt;</code> link to
            let reviewers inspect the full interactive report.
          </p>
        </div>
        <Link
          to="/request"
          className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg text-xs font-bold bg-sky-500 text-slate-950 hover:bg-sky-400 transition shrink-0"
        >
          <Sparkles className="w-3.5 h-3.5" /> New Benchmark Request
        </Link>
      </div>

      {error && (
        <div className="rounded-xl border border-rose-500/30 bg-rose-950/30 px-4 py-3 text-xs text-rose-200">
          Could not load your benchmark requests: {error}
        </div>
      )}

      {loading ? (
        <div className="space-y-3">
          {Array.from({ length: 3 }).map((_, i) => (
            <div key={i} className="rounded-xl border border-slate-800 bg-slate-900/75 p-5 animate-pulse space-y-3">
              <div className="h-4 w-40 rounded bg-slate-800" />
              <div className="h-5 w-2/3 rounded bg-slate-800" />
            </div>
          ))}
        </div>
      ) : items.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-slate-800 bg-slate-900/40 p-12 text-center space-y-3">
          <div className="text-base font-bold text-white">No benchmark requests found for @{user.login}</div>
          <p className="text-xs text-slate-400 max-w-md mx-auto">
            Submit a benchmark request via the builder or your MCP coding agent and it will appear here automatically.
          </p>
          <Link
            to="/request"
            className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg text-xs font-bold bg-sky-500 text-slate-950 hover:bg-sky-400"
          >
            <Sparkles className="w-3.5 h-3.5" /> Request a Benchmark
          </Link>
        </div>
      ) : (
        <div className="space-y-3">
          {items.map((item) => {
            const badge = STATUS_BADGE[item.status] || STATUS_BADGE.pending_approval;
            const reportPath = item.published_run_id
              ? `/runs/${encodeURIComponent(item.published_run_id)}`
              : item.unlisted_token
                ? `/u/${encodeURIComponent(item.unlisted_token)}`
                : null;
            const shareUrl = item.unlisted_token
              ? `${window.location.origin}/u/${encodeURIComponent(item.unlisted_token)}`
              : item.published_run_id
                ? `${window.location.origin}/runs/${encodeURIComponent(item.published_run_id)}`
                : null;

            return (
              <div
                key={item.issue_number}
                className="rounded-xl border border-slate-800 bg-slate-900/75 p-4 sm:p-5 hover:border-sky-500/35 transition"
              >
                <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
                  <div className="min-w-0 space-y-1.5">
                    <div className="flex flex-wrap items-center gap-2 text-xs">
                      <span className={`inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full border font-semibold ${badge.cls}`}>
                        {item.status.startsWith('done') ? (
                          <CheckCircle2 className="w-3 h-3" />
                        ) : item.status === 'failed' || item.status === 'invalid' ? (
                          <XCircle className="w-3 h-3" />
                        ) : (
                          <Clock className="w-3 h-3" />
                        )}
                        {badge.label}
                      </span>
                      <a
                        href={item.issue_url}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 font-mono text-slate-400 hover:text-sky-300"
                      >
                        Issue #{item.issue_number} <ExternalLink className="w-3 h-3" />
                      </a>
                      <span className="text-slate-500">·</span>
                      <span className="text-slate-500">{(item.created_at || '').slice(0, 10)}</span>
                    </div>

                    <div className="font-bold text-base text-white truncate">
                      {reportPath ? (
                        <Link to={reportPath} className="hover:text-sky-300 transition">
                          {item.title}
                        </Link>
                      ) : (
                        item.title
                      )}
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center gap-2 shrink-0">
                    {shareUrl && (
                      <button
                        type="button"
                        onClick={async () => {
                          if (await copyText(shareUrl)) {
                            setCopiedId(item.issue_number);
                            setTimeout(() => setCopiedId(null), 2000);
                          }
                        }}
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-slate-800 text-slate-200 hover:bg-slate-700 transition"
                      >
                        {copiedId === item.issue_number ? (
                          <Check className="w-3.5 h-3.5 text-teal-300" />
                        ) : (
                          <Copy className="w-3.5 h-3.5 text-sky-400" />
                        )}
                        {copiedId === item.issue_number ? 'Link Copied' : 'Copy Share Link'}
                      </button>
                    )}
                    {item.unlisted_token && (
                      <Link
                        to={`/compare?a=${encodeURIComponent(`u:${item.unlisted_token}`)}&b=${encodeURIComponent(`u:${item.unlisted_token}`)}`}
                        className="px-3 py-1.5 rounded-lg text-xs font-semibold bg-slate-800 text-slate-200 hover:bg-slate-700 transition"
                      >
                        Compare
                      </Link>
                    )}
                    {reportPath && (
                      <Link
                        to={reportPath}
                        className="px-3 py-1.5 rounded-lg text-xs font-bold bg-sky-500/20 text-sky-200 border border-sky-400/25 hover:bg-sky-500/30 transition"
                      >
                        Open Report →
                      </Link>
                    )}
                    {!reportPath && item.workflow_url && (
                      <a
                        href={item.workflow_url}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg text-xs font-semibold bg-slate-800 text-slate-200 hover:bg-slate-700"
                      >
                        Workflow <ExternalLink className="w-3 h-3" />
                      </a>
                    )}
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
