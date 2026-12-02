import { ReactNode } from 'react';
import { AlertTriangle, Inbox, RotateCw } from 'lucide-react';

export function Skeleton({ className = '', style }: { className?: string; style?: React.CSSProperties }) {
  return <div className={`ld-skeleton ${className}`} style={style} aria-hidden />;
}

/** Placeholder rows that mirror a table's shape while data loads. */
export function SkeletonRows({ rows = 8, cols = 5 }: { rows?: number; cols?: number }) {
  return (
    <div className="divide-y divide-line" role="status" aria-label="Loading">
      {Array.from({ length: rows }).map((_, r) => (
        <div key={r} className="flex items-center gap-4 px-4 py-3.5">
          {Array.from({ length: cols }).map((__, c) => (
            <Skeleton
              key={c}
              className="h-3.5"
              style={{ width: c === 1 ? '34%' : `${8 + ((r * 7 + c * 13) % 10)}%`, opacity: 1 - r * 0.07 }}
            />
          ))}
        </div>
      ))}
    </div>
  );
}

export function EmptyState({
  title,
  children,
  icon,
  action,
  className = '',
}: {
  title: string;
  children?: ReactNode;
  icon?: ReactNode;
  action?: ReactNode;
  className?: string;
}) {
  return (
    <div className={`flex flex-col items-center justify-center text-center px-6 py-14 ${className}`}>
      <div className="grid place-items-center w-10 h-10 rounded-xl bg-raised text-muted ring-1 ring-inset ring-line mb-4">
        {icon ?? <Inbox className="w-5 h-5" />}
      </div>
      <div className="text-sm font-semibold text-fg">{title}</div>
      {children && <div className="text-sm text-muted mt-1 max-w-md">{children}</div>}
      {action && <div className="mt-5">{action}</div>}
    </div>
  );
}

export function ErrorState({
  title = 'Could not load this data',
  detail,
  onRetry,
  className = '',
}: {
  title?: string;
  detail?: string | null;
  onRetry?: () => void;
  className?: string;
}) {
  return (
    <div role="alert" className={`flex flex-col items-center justify-center text-center px-6 py-12 ${className}`}>
      <div className="grid place-items-center w-10 h-10 rounded-xl bg-bad/10 text-bad ring-1 ring-inset ring-bad/25 mb-4">
        <AlertTriangle className="w-5 h-5" />
      </div>
      <div className="text-sm font-semibold text-fg">{title}</div>
      {detail && <div className="text-xs text-muted mt-1 font-mono">{detail}</div>}
      <button
        type="button"
        onClick={onRetry ?? (() => window.location.reload())}
        className="mt-5 inline-flex items-center gap-1.5 h-8 px-3 rounded-lg text-xs font-medium bg-raised text-fg ring-1 ring-inset ring-line hover:bg-raised-2 transition-colors"
      >
        <RotateCw className="w-3.5 h-3.5" /> Try again
      </button>
    </div>
  );
}
