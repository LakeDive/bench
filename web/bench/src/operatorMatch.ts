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
  /** How the join is distributed on each side, when that is known and differs. */
  distribution: [string, string] | null;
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
 *  leave out columns or join types, so there only what both report for a kind of operator is compared. The distribution of
 *  a join is never part of it: broadcast against partitioned is a change of one join, not another join. */
export function matchOperators(a: Profile, b: Profile): OperatorMatch | null {
  if (!a.operators || !b.operators) return null;
  const sides = [a.operators, b.operators];
  const common = (['scheduled_ms', 'cpu_ms'] as const).find((t) => sides.every((ops) => ops.some((o) => o.time[t] != null)));
  if (!common) return { time: null, groups: [] };

  const sameEngine = a.engine.name === b.engine.name;
  const parts: Array<(o: ProfileOperator) => string | null> = [
    (o) => o.scan?.table?.toLowerCase() ?? null,
    (o) => o.join?.type ?? null,
    (o) => (o.keys?.length ? o.keys.map((k) => column(k).toLowerCase()).sort().join(',') : null),
  ];
  const reported = parts.map((part) => {
    const kinds = sides.map((ops) => new Set(ops.filter((o) => part(o) != null).map((o) => o.kind)));
    return (kind: string) => sameEngine || kinds.every((k) => k.has(kind));
  });
  const keyOf = (o: ProfileOperator) =>
    JSON.stringify([o.kind, sameEngine ? o.name : null, ...parts.map((part, i) => (reported[i](o.kind) ? part(o) : null))]);

  const groups = new Map<string, { a: ProfileOperator[]; b: ProfileOperator[] }>();
  sides.forEach((ops, i) => {
    for (const o of ops) {
      const key = keyOf(o);
      if (!groups.has(key)) groups.set(key, { a: [], b: [] });
      groups.get(key)![i ? 'b' : 'a'].push(o);
    }
  });
  const distributions = (ops: ProfileOperator[]) => unique(ops.map((o) => o.join?.distribution)).sort().join(' + ');
  return {
    time: common,
    groups: [...groups]
      .map(([key, g]) => {
        const [ta, tb] = [total(g.a, common), total(g.b, common)];
        const [da, db] = [distributions(g.a), distributions(g.b)];
        return {
          key,
          ...g,
          name: unique([...g.a, ...g.b].map((o) => shortName(o.name))).join(' / '),
          about: about([...g.a, ...g.b]),
          ta,
          tb,
          diff: ta != null && tb != null ? tb - ta : null,
          distribution: da && db && da !== db ? ([da, db] as [string, string]) : null,
        };
      })
      .sort((x, y) => Math.abs(y.diff ?? 0) - Math.abs(x.diff ?? 0)),
  };
}
