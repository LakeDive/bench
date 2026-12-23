import { useMemo, useState } from 'react';
import { ProfileOperator, QueryProfile, sum } from '../../queryProfile';
import { SegmentedControl } from '../../ui/controls';
import { Side } from './Overview';
import { bytes, BarValue, Column, count, DataTable, ms, pct, Section, SideTag, Value } from './parts';

interface Row {
  op: ProfileOperator;
  depth: number;
}

const shortName = (name: string) => name.replace(/Operator$/, '');
const cost = (o: ProfileOperator) => o.time.scheduled_ms ?? o.time.cpu_ms ?? 0;

/** What an operator works on: its table, how it joins, its columns. */
function subject(o: ProfileOperator): string {
  return [
    o.scan?.table,
    o.join && [o.join.type, o.join.distribution].filter(Boolean).join(', '),
    o.keys?.length ? o.keys.join(', ') : null,
    o.from_stages?.length ? `from stage ${o.from_stages.slice(0, 6).join(', ')}${o.from_stages.length > 6 ? ' …' : ''}` : null,
  ]
    .filter(Boolean)
    .join(' · ');
}

/** Every operator below the one that takes its output, the most expensive input first; stage by stage. */
export function operatorTree(profile: QueryProfile): Row[] {
  const ops = profile.operators || [];
  const inputs = new Map<string, ProfileOperator[]>();
  const tops = new Map<string, ProfileOperator[]>(); // a stage can have several, e.g. for the two results of a full join
  const ids = new Set(ops.map((o) => o.id));
  for (const o of ops) {
    const [map, key] = o.parent == null || !ids.has(o.parent) ? [tops, o.stage] : [inputs, o.parent];
    if (!map.has(key)) map.set(key, []);
    map.get(key)!.push(o);
  }
  const byCost = (list: ProfileOperator[] = []) => [...list].sort((a, b) => cost(a) - cost(b)); // the stack turns it around
  const rows: Row[] = [];
  for (const stage of profile.stages) {
    const todo: Row[] = byCost(tops.get(stage.id)).map((op) => ({ op, depth: 0 }));
    while (todo.length) {
      const row = todo.pop()!;
      rows.push(row);
      todo.push(...byCost(inputs.get(row.op.id)).map((op) => ({ op, depth: row.depth + 1 })));
    }
  }
  return rows;
}

function Name({ op, depth }: Row) {
  const about = subject(op);
  return (
    <div className="min-w-[9rem] max-w-[11rem] sm:min-w-[13rem] sm:max-w-[26rem]" style={{ paddingLeft: Math.min(depth, 14) * 12 }}>
      <div className="flex items-baseline gap-1.5">
        <span className="font-medium text-fg break-all" title={op.name}>
          {shortName(op.name)}
        </span>
        <span className="font-mono text-[11px] text-faint whitespace-nowrap" title={`Operator ${op.id} in stage ${op.stage}`}>
          stage {op.stage}
        </span>
      </div>
      {about && (
        <div className="text-[11px] text-muted truncate" title={about}>
          {about}
        </div>
      )}
    </div>
  );
}

export function Operators({ profile }: { profile: QueryProfile }) {
  const [view, setView] = useState<'cost' | 'tree'>('cost');
  const ops = profile.operators;
  const rows = useMemo(() => {
    if (view === 'tree') return operatorTree(profile);
    return [...(profile.operators || [])].sort((a, b) => cost(b) - cost(a)).map((op) => ({ op, depth: 0 }));
  }, [profile, view]);
  if (!ops?.length) return null;
  const whole = profile.time.scheduled_ms;
  const max = Math.max(...ops.map((o) => o.time.scheduled_ms ?? 0));
  const columns: Column<Row>[] = [
    { label: 'Operator', left: true, cell: (r) => <Name {...r} /> },
    {
      label: 'Scheduled',
      title: 'Time on a thread, summed over parallel units, with its share of the statement',
      value: (r) => r.op.time.scheduled_ms,
      cell: ({ op }) => (
        <>
          <BarValue v={op.time.scheduled_ms} max={max} fmt={ms} />
          <span className="ml-2 inline-block w-9 text-faint">{whole && op.time.scheduled_ms != null ? pct(op.time.scheduled_ms / whole) : ''}</span>
        </>
      ),
    },
    { label: 'CPU', value: (r) => r.op.time.cpu_ms, cell: ({ op }) => <Value v={op.time.cpu_ms} fmt={ms} /> },
    {
      label: 'Blocked',
      title: 'Waiting without a thread. Operators can wait at the same moment: never add these up',
      value: (r) => r.op.time.blocked_ms,
      cell: ({ op }) => (
        <>
          <Value v={op.time.blocked_ms} fmt={ms} />
          {op.time.blocked_on && <div className="text-[11px] text-faint">on {op.time.blocked_on.replace(/_/g, ' ')}</div>}
        </>
      ),
    },
    { label: 'Rows in', value: (r) => r.op.rows_in, cell: ({ op }) => <Value v={op.rows_in} fmt={count} /> },
    {
      label: 'Rows out',
      title: 'With the rows the optimizer expected of the plan node, where it has an estimate',
      value: (r) => r.op.rows_out,
      cell: ({ op }) => (
        <>
          <Value v={op.rows_out} fmt={count} />
          {op.estimated_rows_out != null && <div className="text-[11px] text-faint">expected {count(op.estimated_rows_out)}</div>}
        </>
      ),
    },
    {
      label: 'Median / slowest task',
      title: 'Scheduled time per task',
      value: (r) => ((r.op.time.tasks?.count ?? 0) > 1 ? 1 : null),
      cell: ({ op }) =>
        op.time.tasks && op.time.tasks.count > 1 ? (
          <span title={`${count(op.time.tasks.count)} tasks, the slowest on ${op.time.tasks.max_worker}`}>
            {ms(op.time.tasks.median_ms)} / {ms(op.time.tasks.max_ms)}
          </span>
        ) : (
          <span className="text-faint" title="It ran as one task, or the tasks are not reported">
            –
          </span>
        ),
    },
    {
      label: 'Peak memory',
      title: 'Largest peak of one unit',
      value: (r) => r.op.peak_memory_bytes,
      cell: ({ op }) => <Value v={op.peak_memory_bytes} fmt={bytes} />,
    },
    { label: 'Spilled', value: (r) => r.op.spilled_bytes || null, cell: ({ op }) => <Value v={op.spilled_bytes} fmt={bytes} /> },
  ];
  return (
    <Section
      title="Operators"
      note={
        view === 'tree'
          ? 'Stage by stage; every operator is below the one that takes its output.'
          : 'The most expensive first. Times are summed over parallel units.'
      }
      actions={
        <SegmentedControl
          ariaLabel="Order of the operators"
          size="sm"
          value={view}
          onChange={setView}
          options={[
            { value: 'cost', label: 'Most expensive' },
            { value: 'tree', label: 'Tree' },
          ]}
        />
      }
    >
      <DataTable key={view} rows={rows} columns={columns} rowKey={(r) => r.op.id} what="operators" />
    </Section>
  );
}

/* ------------------------------------------------------------------ two profiles */

interface Group {
  key: string;
  name: string;
  about: string;
  a: ProfileOperator[];
  b: ProfileOperator[];
}

/** Operators of two plans side by side: those that do the same thing to the same columns together. Plans differ, so ids
 *  mean nothing. Scheduled and CPU time add up over operators, blocked time does not. */
export function OperatorChanges({ sides }: { sides: [Side, Side] }) {
  const rows = useMemo(() => {
    const groups = new Map<string, Group>();
    sides.forEach((s, i) => {
      for (const o of s.profile.operators || []) {
        const about = subject({ ...o, from_stages: null });
        const key = `${o.kind}|${o.name}|${about}`;
        const g = groups.get(key) || { key, name: shortName(o.name), about, a: [], b: [] };
        (i ? g.b : g.a).push(o);
        groups.set(key, g);
      }
    });
    const scheduled = (ops: ProfileOperator[]) => (ops.length ? sum(ops.map((o) => o.time.scheduled_ms)) : 0);
    return [...groups.values()]
      .map((g) => ({ ...g, ta: scheduled(g.a), tb: scheduled(g.b) }))
      .map((g) => ({ ...g, diff: g.ta != null && g.tb != null ? g.tb - g.ta : null }))
      .filter((g) => g.diff !== 0)
      .sort((x, y) => Math.abs(y.diff ?? 0) - Math.abs(x.diff ?? 0));
  }, [sides]);
  if (!rows.some((r) => r.diff != null)) return null;
  type R = (typeof rows)[number];
  const max = Math.max(...rows.map((r) => Math.abs(r.diff ?? 0)));
  const side = (ops: (r: R) => ProfileOperator[], time: (r: R) => number | null) => (r: R) =>
    ops(r).length ? <Value v={time(r)} fmt={ms} /> : <span className="text-faint">not in the plan</span>;
  const rowsOf = (ops: ProfileOperator[]) => sum(ops.map((o) => o.rows_out));
  const cut = sides.some((s) => s.profile.cut.some((c) => c.what === 'operators' || c.what === 'stages'));
  const columns: Column<R>[] = [
    {
      label: 'Operator',
      left: true,
      cell: (r) => (
        <div className="min-w-[9rem] max-w-[11rem] sm:min-w-[12rem] sm:max-w-[26rem]">
          <span className="font-medium text-fg break-all">{r.name}</span>
          {r.a.length > 1 || r.b.length > 1 ? <span className="ml-1.5 text-faint">{`${r.a.length} / ${r.b.length}`}</span> : null}
          {r.about && (
            <div className="text-[11px] text-muted truncate" title={r.about}>
              {r.about}
            </div>
          )}
        </div>
      ),
    },
    { label: 'Scheduled A', cell: side((r) => r.a, (r) => r.ta) },
    { label: 'Scheduled B', cell: side((r) => r.b, (r) => r.tb) },
    {
      label: 'B minus A',
      cell: (r) =>
        r.diff == null ? (
          <Value v={null} fmt={ms} />
        ) : (
          <span className="inline-flex items-center justify-end gap-2">
            <span className="relative w-20 h-1.5 rounded-full bg-raised-2 overflow-hidden" aria-hidden>
              <span
                className={`absolute inset-y-0 ${r.diff > 0 ? 'left-1/2 bg-bad' : 'right-1/2 bg-good'}`}
                style={{ width: `${(Math.abs(r.diff) / max) * 50}%` }}
              />
            </span>
            <span className="min-w-[4rem] text-fg">{`${r.diff > 0 ? '+' : ''}${ms(r.diff)}`}</span>
          </span>
        ),
    },
    { label: 'Rows out A', value: (r) => rowsOf(r.a), cell: (r) => <Value v={rowsOf(r.a)} fmt={count} /> },
    { label: 'Rows out B', value: (r) => rowsOf(r.b), cell: (r) => <Value v={rowsOf(r.b)} fmt={count} /> },
  ];
  return (
    <Section
      title="Operators, the largest difference first"
      note={
        <>
          <SideTag tag="A" /> against <SideTag tag="B" />, scheduled time. Operators of the same kind on the same table and columns are
          taken together. One execution each: small differences are noise.
          {cut && ' Some operators are missing in these profiles because of their size.'}
        </>
      }
    >
      <DataTable rows={rows} columns={columns} rowKey={(r) => r.key} what="operators" />
    </Section>
  );
}
