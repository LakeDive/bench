import { useMemo, useState } from 'react';
import { matchOperators, OperatorGroup, shortName, withoutBuilds } from '../../operatorMatch';
import { isCut, ProfileOperator, QueryProfile, sum } from '../../queryProfile';
import { SegmentedControl } from '../../ui/controls';
import { Side } from './Overview';
import { bytes, BarValue, Column, count, DataTable, ms, pct, Section, SideTag, Value } from './parts';

interface Row {
  op: ProfileOperator;
  depth: number;
}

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

const CHANGES = 'Operators, the largest difference first';

/** Operators of two plans side by side. Scheduled and CPU time add up over operators, blocked time does not. */
export function OperatorChanges({ sides }: { sides: [Side, Side] }) {
  const [a, b] = sides.map((s) => s.profile);
  const match = useMemo(() => matchOperators(a, b), [a, b]);
  if (!match?.time) {
    const silent = sides.filter((s) => !s.profile.operators);
    return (
      <Section title={CHANGES}>
        <p className="text-xs text-muted">
          {silent.length
            ? `${silent.map((s) => `${s.profile.engine.name || 'The engine'} (${s.tag})`).join(' and ')} does not report its operators, so they cannot be compared.`
            : 'The two profiles report no time of their operators in common, so they cannot be compared.'}
        </p>
      </Section>
    );
  }
  const rows = match.groups.filter((g) => g.changed);
  if (!rows.length) return null;
  const label = match.time === 'cpu_ms' ? 'CPU' : 'Scheduled';
  const sameEngine = a.engine.name === b.engine.name;
  const max = Math.max(...rows.map((r) => Math.abs(r.diff ?? 0)), 0.001);
  const cut = (p: QueryProfile) => isCut(p, 'operators', 'stages');
  const side = (p: QueryProfile, of: (g: OperatorGroup) => ProfileOperator[], time: (g: OperatorGroup) => number | null) => (g: OperatorGroup) =>
    of(g).length ? (
      <Value v={time(g)} fmt={ms} />
    ) : (
      <span className="text-faint">{cut(p) ? 'not in the profile' : sameEngine ? 'not in the plan' : 'no match'}</span>
    );
  // A join can be taken together with the operators that build its hash tables: their rows are not rows of the join.
  const rowsOf = (ops: ProfileOperator[]) => sum(withoutBuilds(ops).map((o) => o.rows_out));
  const columns: Column<OperatorGroup>[] = [
    {
      label: 'Operator',
      left: true,
      cell: (g) => (
        <div className="min-w-[9rem] max-w-[11rem] sm:min-w-[12rem] sm:max-w-[26rem]">
          <span className="font-medium text-fg break-all">{g.name}</span>
          {g.a.length > 1 || g.b.length > 1 ? (
            <span className="ml-1.5 text-faint" title="Operators taken together in A and B">{`${g.a.length} / ${g.b.length}`}</span>
          ) : null}
          {g.about && (
            <div className="text-[11px] text-muted truncate" title={g.about}>
              {g.about}
            </div>
          )}
          {g.distribution && <div className="text-[11px] text-warn">{g.distribution.join(' → ')}</div>}
          {g.cancels && <div className="text-[11px] text-warn">some took more time and some less, so the sum hides it</div>}
        </div>
      ),
    },
    { label: `${label} A`, cell: side(a, (g) => g.a, (g) => g.ta) },
    { label: `${label} B`, cell: side(b, (g) => g.b, (g) => g.tb) },
    {
      label: 'B minus A',
      cell: ({ diff }) =>
        diff == null ? (
          <Value v={null} fmt={ms} />
        ) : (
          <span className="inline-flex items-center justify-end gap-2">
            <span className="relative w-20 h-1.5 rounded-full bg-raised-2 overflow-hidden" aria-hidden>
              <span
                className={`absolute inset-y-0 ${diff > 0 ? 'left-1/2 bg-bad' : 'right-1/2 bg-good'}`}
                style={{ width: `${(Math.abs(diff) / max) * 50}%` }}
              />
            </span>
            <span className="min-w-[4rem] text-fg">{`${diff > 0 ? '+' : ''}${ms(diff)}`}</span>
          </span>
        ),
    },
    { label: 'Rows out A', value: (g) => rowsOf(g.a), cell: (g) => <Value v={rowsOf(g.a)} fmt={count} /> },
    { label: 'Rows out B', value: (g) => rowsOf(g.b), cell: (g) => <Value v={rowsOf(g.b)} fmt={count} /> },
  ];
  return (
    <Section
      title={CHANGES}
      note={
        <>
          <SideTag tag="A" /> against <SideTag tag="B" />, {label === 'CPU' ? 'CPU time' : 'scheduled time'}. Operators of the same kind on
          the same table and columns are taken together; numbers that engines append to column names do not count. One execution each:
          small differences are noise.
          {(cut(a) || cut(b)) && ' Some operators are missing in these profiles because of their size.'}
          {!sameEngine && ' The engines differ, so operators are matched by what they do, not by name.'}
        </>
      }
    >
      <DataTable rows={rows} columns={columns} rowKey={(g) => g.key} what="operators" />
    </Section>
  );
}
