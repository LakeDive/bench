import { AlertTriangle } from 'lucide-react';
import { RawResult } from '../types';

/** Says that a run's storage was slowed down on purpose; nothing for every other run. */
export function SimulatedStorageNotice({ res, label }: { res?: Pick<RawResult, 'settings'> | null; label?: string }) {
  const s = res?.settings?.storage;
  if (!s?.simulated) return null;
  return (
    <div role="note" className="ld-card px-4 py-3 flex items-start gap-2.5 text-xs text-muted">
      <AlertTriangle className="w-4 h-4 shrink-0 text-warn mt-px" aria-hidden />
      <span className="min-w-0">
        <span className="font-medium text-warn">
          {label ? `${label}: ` : ''}Simulated storage ({s.delay}):
        </span>{' '}
        a proxy delayed every S3 response (first byte {s.first_byte_ms?.['50'] ?? '?'} ms at the median, {s.bandwidth_mib_s} MiB/s per
        request
        {/^https:\/\//.test(s.source) && (
          <>
            ,{' '}
            <a className="text-accent-text hover:underline" href={s.source} target="_blank" rel="noreferrer">
              source of the numbers
            </a>
          </>
        )}
        ). Do not compare these timings with runs that have no simulated delay.
      </span>
    </div>
  );
}
