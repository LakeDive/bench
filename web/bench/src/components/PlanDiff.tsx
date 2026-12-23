import { useMemo, useState } from 'react';
import { Check, Copy, GitCompare } from 'lucide-react';
import { useJson } from '../utils';
import { copyText } from '../export';
import { Badge, Button, MonoId, SegmentedControl, Select } from '../ui/controls';
import { Skeleton } from '../ui/states';

export interface PlanSideRef {
  label: string;
  runId: string;
  basePath?: string; // defaults to `/runs/${encodeURIComponent(runId)}`; e.g. `/u/${token}` for unlisted runs
  configId: string;
  planHash?: string | null;
  hasProfile?: boolean; // the run was profiled, so it can have query profiles
}

/** Compute LCS-based line diff so duplicate & reordered Trino plan lines highlight accurately. */
function diffPlanLines(a: string, b: string) {
  const la = a.split('\n');
  const lb = b.split('\n');
  if (a === b) {
    return {
      same: true,
      left: la.map((line) => ({ line, removed: false })),
      right: lb.map((line) => ({ line, added: false })),
    };
  }
  const n = la.length;
  const m = lb.length;
  // Cap DP table for huge recursive plans (>1500 lines) with prefix/suffix trimming
  let start = 0;
  while (start < n && start < m && la[start] === lb[start]) start++;
  let endA = n - 1;
  let endB = m - 1;
  while (endA >= start && endB >= start && la[endA] === lb[endB]) {
    endA--;
    endB--;
  }
  const midA = la.slice(start, endA + 1);
  const midB = lb.slice(start, endB + 1);
  const na = midA.length;
  const nb = midB.length;

  const removedMid = new Array<boolean>(na).fill(true);
  const addedMid = new Array<boolean>(nb).fill(true);

  if (na > 0 && nb > 0 && na * nb <= 2_000_000) {
    const dp = new Int32Array((na + 1) * (nb + 1));
    const stride = nb + 1;
    for (let i = na - 1; i >= 0; i--) {
      for (let j = nb - 1; j >= 0; j--) {
        dp[i * stride + j] =
          midA[i] === midB[j]
            ? 1 + dp[(i + 1) * stride + (j + 1)]
            : Math.max(dp[(i + 1) * stride + j], dp[i * stride + (j + 1)]);
      }
    }
    let i = 0;
    let j = 0;
    while (i < na && j < nb) {
      if (midA[i] === midB[j]) {
        removedMid[i] = false;
        addedMid[j] = false;
        i++;
        j++;
      } else if (dp[(i + 1) * stride + j] >= dp[i * stride + (j + 1)]) {
        i++;
      } else {
        j++;
      }
    }
  } else {
    // Fallback for extraordinarily huge plans: multiset frequency diff
    const countB = new Map<string, number>();
    for (const ln of midB) countB.set(ln, (countB.get(ln) || 0) + 1);
    for (let i = 0; i < na; i++) {
      const c = countB.get(midA[i]) || 0;
      if (c > 0) {
        removedMid[i] = false;
        countB.set(midA[i], c - 1);
      }
    }
    const countA = new Map<string, number>();
    for (const ln of midA) countA.set(ln, (countA.get(ln) || 0) + 1);
    for (let j = 0; j < nb; j++) {
      const c = countA.get(midB[j]) || 0;
      if (c > 0) {
        addedMid[j] = false;
        countA.set(midB[j], c - 1);
      }
    }
  }

  return {
    same: false,
    left: la.map((line, idx) => ({
      line,
      removed: idx >= start && idx <= endA ? removedMid[idx - start] : false,
    })),
    right: lb.map((line, idx) => ({
      line,
      added: idx >= start && idx <= endB ? addedMid[idx - start] : false,
    })),
  };
}

function PlanViewer({
  query,
  sides,
}: {
  query: string;
  sides: PlanSideRef[];
}) {
  const safeQ = encodeURIComponent(query.replace(/[^A-Za-z0-9._-]+/g, '_').replace(/^\.+|\.+$/g, '') || 'unknown');
  const [idxA, setIdxA] = useState(0);
  const [idxB, setIdxB] = useState(sides.length > 1 ? 1 : 0);
  const [view, setView] = useState<'diff' | 'raw'>(sides.length > 1 ? 'diff' : 'raw');
  const [copied, setCopied] = useState(false);

  const clampedA = Math.min(idxA, Math.max(0, sides.length - 1));
  const clampedB = Math.min(idxB, Math.max(0, sides.length - 1));
  const sideA = sides[clampedA];
  const sideB = sides[clampedB];

  const pathA = sideA ? sideA.basePath || `/runs/${encodeURIComponent(sideA.runId)}` : null;
  const pathB = sideB ? sideB.basePath || `/runs/${encodeURIComponent(sideB.runId)}` : null;
  const urlA = pathA ? `${pathA}/plans/${safeQ}.json` : null;
  const urlB = pathB && pathB !== pathA ? `${pathB}/plans/${safeQ}.json` : null;

  const { data: plansA, loading: loadA } = useJson<Record<string, string> | null>(urlA, null);
  const { data: plansB, loading: loadB } = useJson<Record<string, string> | null>(urlB, null);

  const textA = sideA ? plansA?.[sideA.configId] ?? null : null;
  const textB = sideB ? (urlB ? plansB?.[sideB.configId] : plansA?.[sideB.configId]) ?? null : null;

  const diff = useMemo(() => {
    if (!textA || !textB) return null;
    return diffPlanLines(textA, textB);
  }, [textA, textB]);

  if (loadA || loadB) {
    return (
      <div className="mt-3 space-y-2" role="status" aria-label="Loading query plan">
        <Skeleton className="h-7 w-72 max-w-full" />
        <Skeleton className="h-40 w-full" />
      </div>
    );
  }
  if (!textA && !textB) {
    return (
      <div className="mt-3 px-3 py-2.5 rounded-lg bg-surface-2 border border-line text-xs text-muted">
        Query plan text is not published for this query.
      </div>
    );
  }

  return (
    <div className="space-y-2.5 mt-3">
      <div className="flex flex-wrap items-center gap-2">
        {sides.length > 1 && (
          <>
            <Select
              value={clampedA}
              onChange={(e) => setIdxA(Number(e.target.value))}
              aria-label="Plan side A"
              className="min-w-0 max-w-full sm:max-w-[16rem]"
            >
              {sides.map((s, i) => (
                <option key={s.label + i} value={i}>
                  A: {s.label}
                </option>
              ))}
            </Select>
            <span className="text-xs text-faint">vs</span>
            <Select
              value={clampedB}
              onChange={(e) => setIdxB(Number(e.target.value))}
              aria-label="Plan side B"
              className="min-w-0 max-w-full sm:max-w-[16rem]"
            >
              {sides.map((s, i) => (
                <option key={s.label + i} value={i}>
                  B: {s.label}
                </option>
              ))}
            </Select>
            <SegmentedControl
              ariaLabel="Plan view"
              size="sm"
              value={view}
              onChange={setView}
              options={[
                { value: 'diff', label: 'Side by side' },
                { value: 'raw', label: 'Single' },
              ]}
            />
          </>
        )}
        {diff?.same && <Badge tone="good">Identical plan</Badge>}
        {diff && !diff.same && <Badge tone="warn">Plan differs</Badge>}
        {(!textA || !textB) && sides.length > 1 && (
          <Badge className="max-w-full truncate">Plan only available for {!textA ? sideB?.label : sideA?.label}</Badge>
        )}
        <Button
          variant="secondary"
          size="sm"
          className="ml-auto"
          onClick={async () => {
            if (await copyText(textB || textA || '')) {
              setCopied(true);
              setTimeout(() => setCopied(false), 1800);
            }
          }}
        >
          {copied ? <Check className="w-3.5 h-3.5 text-good" aria-hidden /> : <Copy className="w-3.5 h-3.5" aria-hidden />}
          {copied ? 'Copied' : 'Copy plan'}
        </Button>
      </div>

      {view === 'diff' && diff && sides.length > 1 ? (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-2.5">
          {[
            { side: sideA, rows: diff.left.map((r) => ({ line: r.line, mark: r.removed })), markClass: 'bg-bad/15 text-bad' },
            { side: sideB, rows: diff.right.map((r) => ({ line: r.line, mark: r.added })), markClass: 'bg-good/15 text-good' },
          ].map(({ side, rows, markClass }, k) => (
            <div key={k} className="min-w-0 rounded-lg bg-surface-2 border border-line overflow-hidden">
              <div className="px-3 h-8 bg-raised/60 border-b border-line text-xs font-medium text-fg-2 flex items-center justify-between gap-2">
                <span className="truncate min-w-0" title={side?.label}>
                  {side?.label}
                </span>
                {side?.planHash && <MonoId value={side.planHash} className="text-[11px] text-faint shrink-0" />}
              </div>
              <pre className="p-2.5 text-[11px] leading-relaxed overflow-auto max-h-96 font-mono">
                {rows.map((row, i) => (
                  <div key={i} className={row.mark ? `${markClass} px-1 -mx-1 rounded-sm` : 'text-fg-2'}>
                    {row.line || ' '}
                  </div>
                ))}
              </pre>
            </div>
          ))}
        </div>
      ) : (
        <pre className="p-3 rounded-lg bg-surface-2 border border-line text-[11px] leading-relaxed text-fg overflow-auto max-h-96 whitespace-pre font-mono">
          {textB || textA}
        </pre>
      )}
    </div>
  );
}

/** Lazy-loaded query plan viewer / diff; only fetches JSON once expanded. */
export function PlanDiff({
  query,
  sides,
  planDiffers,
}: {
  query: string;
  sides: PlanSideRef[];
  planDiffers: boolean;
}) {
  const [expanded, setExpanded] = useState(false);

  return (
    <details
      open={expanded}
      onToggle={(e) => setExpanded((e.currentTarget as HTMLDetailsElement).open)}
    >
      <summary className="cursor-pointer text-[13px] text-fg-2 hover:text-fg select-none inline-flex items-center gap-1.5 font-medium transition-colors">
        <GitCompare className="w-3.5 h-3.5 text-accent-text" aria-hidden />
        {planDiffers ? 'View query plan diff' : 'View query plan'}
        {planDiffers && <Badge tone="warn">Changed</Badge>}
      </summary>
      {expanded && <PlanViewer query={query} sides={sides} />}
    </details>
  );
}
