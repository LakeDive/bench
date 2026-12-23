import { ProfileStage, QueryProfile } from '../../queryProfile';
import { bytes, BarValue, Column, count, DataTable, ms, Section, Value } from './parts';

/** Slowest task compared with the average. The list of tasks can be cut, but it keeps the slowest one. */
export function taskSkew(s: ProfileStage): number | null {
  const times = (s.task_list || []).map((t) => t.time.scheduled_ms);
  if (!s.tasks || s.tasks < 2 || !s.time.scheduled_ms || !times.length || times.some((t) => t == null)) return null;
  return Math.max(...(times as number[])) / (s.time.scheduled_ms / s.tasks);
}

function Tasks({ stage }: { stage: ProfileStage }) {
  const tasks = stage.task_list || [];
  const max = Math.max(...tasks.map((t) => t.time.scheduled_ms ?? 0), 0);
  type Task = (typeof tasks)[number];
  const columns: Column<Task>[] = [
    { label: 'Worker', left: true, cell: (t) => <span className="font-mono text-fg">{t.worker}</span> },
    { label: 'Scheduled', value: (t) => t.time.scheduled_ms, cell: (t) => <BarValue v={t.time.scheduled_ms} max={max} fmt={ms} /> },
    { label: 'CPU', value: (t) => t.time.cpu_ms, cell: (t) => <Value v={t.time.cpu_ms} fmt={ms} /> },
    { label: 'Blocked', value: (t) => t.time.blocked_ms, cell: (t) => <Value v={t.time.blocked_ms} fmt={ms} /> },
    { label: 'Rows in', value: (t) => t.rows_in, cell: (t) => <Value v={t.rows_in} fmt={count} /> },
    { label: 'Rows out', value: (t) => t.rows_out, cell: (t) => <Value v={t.rows_out} fmt={count} /> },
    { label: 'Table data', value: (t) => t.input_bytes, cell: (t) => <Value v={t.input_bytes} fmt={bytes} /> },
    { label: 'Received', value: (t) => t.exchange_bytes_in, cell: (t) => <Value v={t.exchange_bytes_in} fmt={bytes} /> },
    { label: 'Peak memory', value: (t) => t.peak_memory_bytes, cell: (t) => <Value v={t.peak_memory_bytes} fmt={bytes} /> },
  ];
  return <DataTable rows={tasks} columns={columns} rowKey={(t, i) => `${t.worker}-${i}`} what="tasks" />;
}

export function Stages({ profile }: { profile: QueryProfile }) {
  const stages = [...profile.stages].sort((a, b) => (b.time.scheduled_ms ?? 0) - (a.time.scheduled_ms ?? 0));
  if (!stages.length) return null;
  const max = stages[0].time.scheduled_ms ?? 0;
  const end = Math.max(profile.engine_ms ?? 0, ...stages.map((s) => s.end_ms ?? 0), 0.001);
  const timed = stages.some((s) => s.start_ms != null && s.end_ms != null);
  const columns: Column<ProfileStage>[] = [
    {
      label: 'Stage',
      left: true,
      cell: (s) => (
        <span className="whitespace-nowrap">
          <span className="font-mono font-medium text-fg">{s.id}</span>
          {s.inputs.length > 0 && (
            <span className="ml-1.5 text-faint" title={`Reads the output of stage ${s.inputs.join(', ')}`}>
              ← {s.inputs.slice(0, 4).join(', ')}
              {s.inputs.length > 4 && ' …'}
            </span>
          )}
        </span>
      ),
    },
    ...(timed
      ? [
          {
            label: `0 to ${ms(end)}`,
            title: 'When the stage ran, from when the engine accepted the statement. Stages overlap.',
            left: true,
            cell: (s: ProfileStage) => (
              <div className="relative h-3 mt-0.5 min-w-[6rem] sm:min-w-[14rem] rounded bg-raised" title={`${ms(s.start_ms)} to ${ms(s.end_ms)}`}>
                {s.start_ms != null && s.end_ms != null && (
                  <div
                    className="absolute inset-y-0 rounded bg-accent"
                    style={{
                      left: `${Math.min(99, (s.start_ms / end) * 100)}%`,
                      width: `${Math.max(0.75, (Math.max(0, s.end_ms - s.start_ms) / end) * 100)}%`,
                    }}
                  />
                )}
              </div>
            ),
          },
        ]
      : []),
    { label: 'Scheduled', value: (s) => s.time.scheduled_ms, cell: (s) => <BarValue v={s.time.scheduled_ms} max={max} fmt={ms} /> },
    { label: 'CPU', value: (s) => s.time.cpu_ms, cell: (s) => <Value v={s.time.cpu_ms} fmt={ms} /> },
    {
      label: 'Tasks',
      value: (s) => s.tasks,
      cell: (s) => (
        <>
          <Value v={s.tasks} fmt={count} />
          {!!s.failed_tasks && <span className="ml-1 text-bad">{count(s.failed_tasks)} failed</span>}
        </>
      ),
    },
    {
      label: 'Slowest task',
      title: 'Scheduled time of the slowest task compared with the average task',
      value: taskSkew,
      cell: (s) => {
        const skew = taskSkew(s);
        return skew == null ? <span className="text-faint">–</span> : <span className={skew >= 1.75 ? 'text-warn font-medium' : ''}>{skew.toFixed(1)}x avg</span>;
      },
    },
    { label: 'Rows in', value: (s) => s.rows_in, cell: (s) => <Value v={s.rows_in} fmt={count} /> },
    { label: 'Rows out', value: (s) => s.rows_out, cell: (s) => <Value v={s.rows_out} fmt={count} /> },
    { label: 'Sent', title: 'Bytes it produced, counted once', value: (s) => s.bytes_out, cell: (s) => <Value v={s.bytes_out} fmt={bytes} /> },
    { label: 'Peak memory', value: (s) => s.peak_memory_bytes, cell: (s) => <Value v={s.peak_memory_bytes} fmt={bytes} /> },
    { label: 'Spilled', value: (s) => s.spilled_bytes || null, cell: (s) => <Value v={s.spilled_bytes} fmt={bytes} /> },
  ];
  return (
    <Section title="Stages" note="Parts of the plan that run at the same time, the most expensive first. Open one to compare its tasks.">
      <DataTable
        rows={stages}
        columns={columns}
        rowKey={(s) => s.id}
        what="stages"
        detail={(s) => (s.task_list?.length ? <Tasks stage={s} /> : <span className="text-xs text-muted">Its tasks are not reported.</span>)}
      />
    </Section>
  );
}
