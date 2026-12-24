/** What the pages say about changed plans. Without plans (`ldbench compare --no-plans`) nobody knows, which is not
 *  "no change". The same rule as planChanges in mcp/src/index.ts and _plan_changes in report/__init__.py. */
type Entry = { plan_hash?: string | null; status?: string } | undefined;

/** null: a side has no plan. */
export const planChanged = (a: Entry, b: Entry): boolean | null =>
  a?.plan_hash && b?.plan_hash ? a.plan_hash !== b.plan_hash : null;

/** The number of changed plans; null when no pair has plans. With plans but nothing that ran on both sides (a
 *  configuration that did not start) it is 0. */
export function planChanges(pairs: Array<[Entry, Entry]>): number | null {
  const known = pairs.map(([a, b]) => planChanged(a, b)).filter((c) => c !== null);
  const missing = pairs.some(([a, b]) => a?.status === 'ok' && b?.status === 'ok')
    || !pairs.flat().some((e) => e?.plan_hash);
  return known.length || !pairs.length || !missing ? known.filter(Boolean).length : null;
}
