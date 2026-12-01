import { useMemo, useState } from 'react';
import { Check, Copy, GitCompare } from 'lucide-react';
import { useJson } from '../utils';
import { copyText } from '../export';

export interface PlanSideRef {
  label: string;
  runId: string;
  basePath?: string; // defaults to `/runs/${encodeURIComponent(runId)}`; e.g. `/u/${token}` for unlisted runs
  configId: string;
  planHash?: string | null;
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
    return <div className="p-3 text-slate-400">Loading query plan…</div>;
  }
  if (!textA && !textB) {
    return (
      <div className="p-3 rounded-lg bg-slate-950 border border-slate-800 text-slate-400">
        Query plan text is not published for this query.
      </div>
    );
  }

  return (
    <div className="space-y-2.5 mt-2">
      <div className="flex flex-wrap items-center gap-2">
        {sides.length > 1 && (
          <>
            <select
              value={clampedA}
              onChange={(e) => setIdxA(Number(e.target.value))}
              className="px-2 py-1 rounded-md bg-slate-950 border border-slate-800 text-slate-200"
            >
              {sides.map((s, i) => (
                <option key={s.label + i} value={i}>
                  A: {s.label}
                </option>
              ))}
            </select>
            <span className="text-slate-500">vs</span>
            <select
              value={clampedB}
              onChange={(e) => setIdxB(Number(e.target.value))}
              className="px-2 py-1 rounded-md bg-slate-950 border border-slate-800 text-slate-200"
            >
              {sides.map((s, i) => (
                <option key={s.label + i} value={i}>
                  B: {s.label}
                </option>
              ))}
            </select>
            <div className="inline-flex rounded-md bg-slate-950 border border-slate-800 p-0.5">
              <button
                type="button"
                onClick={() => setView('diff')}
                className={`px-2 py-0.5 rounded font-semibold ${
                  view === 'diff' ? 'bg-sky-500/20 text-sky-200' : 'text-slate-400 hover:text-slate-200'
                }`}
              >
                Side-by-side
              </button>
              <button
                type="button"
                onClick={() => setView('raw')}
                className={`px-2 py-0.5 rounded font-semibold ${
                  view === 'raw' ? 'bg-sky-500/20 text-sky-200' : 'text-slate-400 hover:text-slate-200'
                }`}
              >
                Single
              </button>
            </div>
          </>
        )}
        {diff?.same && (
          <span className="px-2 py-0.5 rounded-full bg-teal-500/15 text-teal-300">Identical plan</span>
        )}
        {diff && !diff.same && (
          <span className="px-2 py-0.5 rounded-full bg-amber-500/15 text-amber-300">Plan differs</span>
        )}
        {(!textA || !textB) && sides.length > 1 && (
          <span className="px-2 py-0.5 rounded-full bg-slate-800 text-slate-400">
            Plan only available for {!textA ? sideB?.label : sideA?.label}
          </span>
        )}
        <button
          type="button"
          onClick={async () => {
            if (await copyText(textB || textA || '')) {
              setCopied(true);
              setTimeout(() => setCopied(false), 1800);
            }
          }}
          className="ml-auto inline-flex items-center gap-1 px-2 py-1 rounded-md bg-slate-900 border border-slate-700 text-slate-300 hover:text-white"
        >
          {copied ? <Check className="w-3 h-3 text-teal-300" /> : <Copy className="w-3 h-3" />}
          {copied ? 'Copied' : 'Copy plan'}
        </button>
      </div>

      {view === 'diff' && diff && sides.length > 1 ? (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-2.5">
          <div className="rounded-lg bg-slate-950 border border-slate-800 overflow-hidden">
            <div className="px-3 py-1.5 bg-slate-900/80 border-b border-slate-800 text-[11px] font-semibold text-slate-300 flex items-center justify-between">
              <span>{sideA?.label}</span>
              {sideA?.planHash && <code className="text-slate-500">{sideA.planHash.slice(0, 10)}</code>}
            </div>
            <pre className="p-2.5 text-[11px] leading-relaxed overflow-auto max-h-96 font-mono">
              {diff.left.map((row, i) => (
                <div key={i} className={row.removed ? 'bg-rose-500/20 text-rose-200 px-1 -mx-1' : 'text-slate-300'}>
                  {row.line || ' '}
                </div>
              ))}
            </pre>
          </div>
          <div className="rounded-lg bg-slate-950 border border-slate-800 overflow-hidden">
            <div className="px-3 py-1.5 bg-slate-900/80 border-b border-slate-800 text-[11px] font-semibold text-slate-300 flex items-center justify-between">
              <span>{sideB?.label}</span>
              {sideB?.planHash && <code className="text-slate-500">{sideB.planHash.slice(0, 10)}</code>}
            </div>
            <pre className="p-2.5 text-[11px] leading-relaxed overflow-auto max-h-96 font-mono">
              {diff.right.map((row, i) => (
                <div key={i} className={row.added ? 'bg-teal-500/20 text-teal-200 px-1 -mx-1' : 'text-slate-300'}>
                  {row.line || ' '}
                </div>
              ))}
            </pre>
          </div>
        </div>
      ) : (
        <pre className="p-3 rounded-lg bg-slate-950 border border-slate-800 text-[11px] text-slate-200 overflow-auto max-h-96 whitespace-pre font-mono">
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
      <summary className="cursor-pointer text-slate-300 hover:text-white select-none inline-flex items-center gap-1.5 font-medium">
        <GitCompare className="w-3.5 h-3.5 text-sky-400" />
        {planDiffers ? 'View Query Plan Diff' : 'View Query Plan'}
        {planDiffers && <span className="px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-300 text-[10px]">changed</span>}
      </summary>
      {expanded && <PlanViewer query={query} sides={sides} />}
    </details>
  );
}
