import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  ArrowRight,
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
import { RequestLink } from '../components/RequestLink';
import { useAuth } from '../auth';
import { copyText, usePageTitle } from '../export';
import { Badge, Button, PageHeader, buttonClass } from '../ui/controls';
import { EmptyState, ErrorState, Skeleton, SkeletonRows } from '../ui/states';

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

type BadgeTone = 'neutral' | 'accent' | 'good' | 'bad' | 'warn' | 'info';

const STATUS_BADGE: Record<string, { label: string; tone: BadgeTone }> = {
  done_published: { label: 'Published', tone: 'good' },
  done_unpublished: { label: 'Unlisted ready', tone: 'accent' },
  running: { label: 'Running', tone: 'warn' },
  approved_queued: { label: 'Approved / queued', tone: 'info' },
  pending_approval: { label: 'Pending approval', tone: 'neutral' },
  invalid: { label: 'Needs fix', tone: 'bad' },
  failed: { label: 'Failed', tone: 'bad' },
  closed: { label: 'Closed', tone: 'neutral' },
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
    return (
      <div className="space-y-6" role="status" aria-label="Checking authentication">
        <div className="space-y-2">
          <Skeleton className="h-7 w-56" />
          <Skeleton className="h-4 w-80 max-w-full" />
        </div>
        <div className="ld-card">
          <SkeletonRows rows={3} cols={4} />
        </div>
      </div>
    );
  }

  if (!user) {
    return (
      <div className="ld-card max-w-xl mx-auto">
        <EmptyState
          icon={<Lock className="w-5 h-5" />}
          title="Sign in to view your unpublished runs"
          action={
            available ? (
              <a href={loginUrl('/my-runs')} className={buttonClass('primary', 'md')}>
                <LogIn className="w-3.5 h-3.5" />
                Sign in with {providerName}
              </a>
            ) : (
              <p className="text-xs text-warn max-w-sm">
                Sign-in is not available on this static preview (requires the LakeDive auth API at{' '}
                <code className="font-mono">/api/auth/*</code>).
              </p>
            )
          }
        >
          <p className="leading-relaxed">
            Sign in with your {providerName} account to see all benchmark requests you&apos;ve submitted, including{' '}
            <strong className="font-medium text-fg">unlisted interactive reports</strong> that are excluded from public
            feeds and search engines, and can be shared via their direct link.
          </p>
        </EmptyState>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        icon={<EyeOff />}
        title="My runs and requests"
        description={
          <>
            Signed in as <span className="font-mono text-fg">@{user.login}</span>. Unlisted runs are excluded from public
            feeds and search engines; share any <code className="font-mono text-fg">/u/&lt;token&gt;</code> link to let
            reviewers inspect the full interactive report.
          </>
        }
        actions={
          <RequestLink className={buttonClass('primary', 'md')}>
            <Sparkles className="w-3.5 h-3.5" /> New benchmark request
          </RequestLink>
        }
      />

      <div className="ld-card overflow-hidden">
        <div className="flex items-center justify-between gap-3 px-4 py-3 border-b border-line">
          <h2 className="text-sm font-semibold text-fg">Benchmark requests</h2>
          {!loading && !error && <span className="text-xs text-faint tabular-nums">{items.length} total</span>}
        </div>
        {error ? (
          <ErrorState title="Could not load your benchmark requests" detail={error} />
        ) : loading ? (
          <SkeletonRows rows={3} cols={4} />
        ) : items.length === 0 ? (
          <EmptyState
            title={`No benchmark requests found for @${user.login}`}
            action={
              <RequestLink className={buttonClass('secondary', 'md')}>
                <Sparkles className="w-3.5 h-3.5" /> Request a benchmark
              </RequestLink>
            }
          >
            Submit a benchmark request via the builder or your MCP coding agent and it will appear here automatically.
          </EmptyState>
        ) : (
          <ul className="divide-y divide-line">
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
              const isCopied = copiedId === item.issue_number;

              return (
                <li
                  key={item.issue_number}
                  className="px-4 py-3.5 flex flex-col lg:flex-row lg:items-center justify-between gap-3 hover:bg-raised/40 transition-colors"
                >
                  <div className="min-w-0 space-y-1.5">
                    <div className="text-sm font-medium text-fg truncate">
                      {reportPath ? (
                        <Link to={reportPath} className="hover:text-accent-text transition-colors">
                          {item.title}
                        </Link>
                      ) : (
                        item.title
                      )}
                    </div>
                    <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
                      <Badge
                        tone={badge.tone}
                        icon={
                          item.status.startsWith('done') ? (
                            <CheckCircle2 className="w-3 h-3" />
                          ) : item.status === 'failed' || item.status === 'invalid' ? (
                            <XCircle className="w-3 h-3" />
                          ) : (
                            <Clock className="w-3 h-3" />
                          )
                        }
                      >
                        {badge.label}
                      </Badge>
                      <a
                        href={item.issue_url}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 text-muted hover:text-accent-text tabular-nums"
                      >
                        Issue #{item.issue_number} <ExternalLink className="w-3 h-3" />
                      </a>
                      <span className="text-faint" aria-hidden>
                        ·
                      </span>
                      <time className="text-faint tabular-nums" dateTime={item.created_at}>
                        {(item.created_at || '').slice(0, 10)}
                      </time>
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                    {shareUrl && (
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={async () => {
                          if (await copyText(shareUrl)) {
                            setCopiedId(item.issue_number);
                            setTimeout(() => setCopiedId(null), 2000);
                          }
                        }}
                        className={isCopied ? 'text-good hover:text-good' : ''}
                      >
                        {isCopied ? <Check className="w-3.5 h-3.5" /> : <Copy className="w-3.5 h-3.5" />}
                        {isCopied ? 'Link copied' : 'Copy share link'}
                      </Button>
                    )}
                    {item.unlisted_token && (
                      <Link
                        to={`/compare?a=${encodeURIComponent(`u:${item.unlisted_token}`)}&b=${encodeURIComponent(`u:${item.unlisted_token}`)}`}
                        className={buttonClass('ghost', 'sm')}
                      >
                        Compare
                      </Link>
                    )}
                    {reportPath && (
                      <Link to={reportPath} className={buttonClass('secondary', 'sm')}>
                        Open report <ArrowRight className="w-3.5 h-3.5" />
                      </Link>
                    )}
                    {!reportPath && item.workflow_url && (
                      <a
                        href={item.workflow_url}
                        target="_blank"
                        rel="noreferrer"
                        className={buttonClass('secondary', 'sm')}
                      >
                        Workflow <ExternalLink className="w-3 h-3" />
                      </a>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </div>
  );
}
