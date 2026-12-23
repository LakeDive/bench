import type { ProfileOperator, QueryProfile } from './queryProfile';

/** Operators that do the same thing in two plans. Ids and positions mean nothing across plans. */
export interface OperatorGroup {
  key: string;
  name: string;
  /** Table, join type and the full column names, of both sides. */
  about: string;
  a: ProfileOperator[];
  b: ProfileOperator[];
  /** Time of each side: 0 when it has no such operator, null when it is not reported. */
  ta: number | null;
  tb: number | null;
  /** B minus A. */
  diff: number | null;
  /** How the joins are distributed on each side, when that is known and differs. */
  distribution: [string, string] | null;
  /** Something differs, even if the sums are the same. */
  changed: boolean;
  /** As many operators on both sides, of which some got slower and others faster, so that `diff` shows half of it or less. */
  cancels: boolean;
}

export interface OperatorMatch {
  /** The time that is compared; null: the two profiles have none in common, so there are no groups. */
  time: 'scheduled_ms' | 'cpu_ms' | null;
  groups: OperatorGroup[];
}

type Profile = Pick<QueryProfile, 'engine' | 'operators'>;

export const shortName = (name: string) => name.replace(/Operator$/, '');

/** Trino numbers the columns of a plan (`l_orderkey_6`), and other versions number them differently. A column whose own
 *  name ends in a number loses it, too: such columns are taken together, and their full names are shown. */
const column = (key: string) => key.replace(/_\d+$/, '');

/** Time that moved between two sets of operators, the fastest of one against the fastest of the other. */
function moved(a: ProfileOperator[], b: ProfileOperator[], time: 'scheduled_ms' | 'cpu_ms'): number {
  const [x, y] = [a, b].map((ops) => ops.map((o) => o.time[time] ?? 0).sort((p, q) => q - p));
  return Array.from({ length: Math.max(x.length, y.length) }, (_, i) => Math.abs((x[i] ?? 0) - (y[i] ?? 0))).reduce((s, v) => s + v, 0);
}

/** Without the operators that build the hash tables of a join, when they are taken together with it. */
export const withoutBuilds = (ops: ProfileOperator[]) =>
  ops.some((o) => o.kind === 'join') ? ops.filter((o) => o.kind !== 'join_build') : ops;

/** `broadcast`, or with several joins `2 broadcast + 1 partitioned`. Empty when a join does not say it. */
function distributions(ops: ProfileOperator[]): string {
  const all = withoutBuilds(ops).map((o) => o.join?.distribution);
  if (all.some((d) => !d)) return '';
  const kinds = unique(all).sort();
  return all.length === 1 ? kinds[0] : kinds.map((d) => `${all.filter((x) => x === d).length} ${d}`).join(' + ');
}

const unique = (values: Array<string | null | undefined>) => [...new Set(values.filter((v): v is string => !!v))];

function total(ops: ProfileOperator[], time: 'scheduled_ms' | 'cpu_ms'): number | null {
  let sum = 0;
  for (const o of ops) {
    const v = o.time[time];
    if (v == null) return null;
    sum += v;
  }
  return sum;
}

function about(ops: ProfileOperator[]): string {
  return [
    unique(ops.map((o) => o.scan?.table)).join(' / '),
    unique(ops.map((o) => o.join?.type)).join(' / '),
    unique(ops.map((o) => o.keys?.join(', '))).join(' / '),
  ]
    .filter(Boolean)
    .join(' · ');
}

/** The operators of two profiles, the largest difference in time first. Null when an engine does not report its operators:
 *  then nothing can be said about what is in its plan.
 *
 *  The same engine: same kind, name, table, join type and columns. Two engines call the same thing by other names, and can
 *  leave out columns or join types, so there only what both report for a kind of operator is compared. Operators of the kind
 *  `other` have nothing in common then. An engine without operators that build hash tables does it in its joins, so for the
 *  other engine both are taken together. The distribution of a join is never part of it: broadcast against partitioned is a
 *  change of one join, not another join. */
export function matchOperators(a: Profile, b: Profile): OperatorMatch | null {
  if (!a.operators || !b.operators) return null;
  const sides = [a.operators, b.operators];
  const common = (['scheduled_ms', 'cpu_ms'] as const).find((t) => sides.every((ops) => ops.some((o) => o.time[t] != null)));
  if (!common) return { time: null, groups: [] };

  const sameEngine = a.engine.name === b.engine.name;
  const builds = sides.every((ops) => ops.some((o) => o.kind === 'join_build'));
  const kindOf = (o: ProfileOperator) => (!sameEngine && !builds && o.kind === 'join_build' ? 'join' : o.kind);
  const parts: Array<(o: ProfileOperator) => string | null> = [
    (o) => o.scan?.table?.toLowerCase() ?? null,
    (o) => o.join?.type ?? null,
    (o) => (o.keys?.length ? o.keys.map((k) => column(k).toLowerCase()).sort().join(',') : null),
  ];
  const reported = parts.map((part) => {
    const kinds = sides.map((ops) => new Set(ops.filter((o) => part(o) != null).map((o) => o.kind)));
    return (kind: string) => sameEngine || kinds.every((k) => k.has(kind));
  });
  const keyOf = (o: ProfileOperator, side: number) => {
    const kind = kindOf(o);
    const alone = !sameEngine && kind === 'other';
    return JSON.stringify([kind, sameEngine || alone ? o.name : null, alone ? side : null, ...parts.map((part, i) => (reported[i](kind) ? part(o) : null))]);
  };

  const groups = new Map<string, { a: ProfileOperator[]; b: ProfileOperator[] }>();
  sides.forEach((ops, i) => {
    for (const o of ops) {
      const key = keyOf(o, i);
      if (!groups.has(key)) groups.set(key, { a: [], b: [] });
      groups.get(key)![i ? 'b' : 'a'].push(o);
    }
  });
  // `parts[0]` is null for all but scans. Another version can read the same table with another operator: the only scans of it without a counterpart are a pair.
  if (sameEngine) {
    const left = [...groups].filter(([, g]) => !g.a.length !== !g.b.length);
    for (const table of unique(left.map(([, g]) => parts[0]([...g.a, ...g.b][0])))) {
      const of = left.filter(([, g]) => parts[0]([...g.a, ...g.b][0]) === table);
      const [onlyA, onlyB] = [of.filter(([, g]) => g.a.length), of.filter(([, g]) => g.b.length)];
      if (onlyA.length !== 1 || onlyB.length !== 1) continue;
      onlyA[0][1].b = onlyB[0][1].b;
      groups.delete(onlyB[0][0]);
    }
  }
  return {
    time: common,
    groups: [...groups]
      .map(([key, g]) => {
        const [ta, tb] = [total(g.a, common), total(g.b, common)];
        const [da, db] = [distributions(g.a), distributions(g.b)];
        const diff = ta != null && tb != null ? tb - ta : null;
        const distribution = da && db && da !== db ? ([da, db] as [string, string]) : null;
        const content = (ops: ProfileOperator[]) =>
          JSON.stringify(ops.map((o) => [sameEngine ? o.name : null, o.time[common], da && db ? o.join?.distribution : null].join()).sort());
        const changed = diff == null || content(g.a) !== content(g.b);
        return {
          key,
          ...g,
          name: unique([...g.a, ...g.b].map((o) => shortName(o.name))).join(' / '),
          about: about([...g.a, ...g.b]),
          ta,
          tb,
          diff,
          distribution,
          changed,
          cancels: changed && diff != null && g.a.length > 1 && g.a.length === g.b.length && 2 * Math.abs(diff) <= moved(g.a, g.b, common),
        };
      })
      .sort((x, y) => Math.abs(y.diff ?? 0) - Math.abs(x.diff ?? 0)),
  };
}
