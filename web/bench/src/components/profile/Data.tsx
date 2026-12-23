import { useMemo } from 'react';
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { makeAxisTimeFormatter } from '../../utils';
import { isCut, ProfileExchange, ProfileScan, ProfileWorker, Pruning, QueryProfile, StorageRequests, sum } from '../../queryProfile';
import { useChartTheme } from '../../ui/chartTheme';
import { tableHeadClass } from '../../ui/controls';
import { bytes, BarValue, Column, count, DataTable, ms, pct, Section, Swatch, Value } from './parts';

/* ------------------------------------------------------------------ scans */

type ScanRow = ProfileScan & { id: string; stage: string; scheduled: number | null; rowsOut: number | null };

function Pruned({ p }: { p: Pruning }) {
  if (p.read == null) return <Value v={null} fmt={count} />;
  return (
    <>
      {count(p.read)}
      {p.total != null && <> of {count(p.total)}</>}
      {!!p.total && p.read < p.total && <div className="text-[11px] text-good">{pct(1 - p.read / p.total)} skipped</div>}
    </>
  );
}

export function Scans({ profile }: { profile: QueryProfile }) {
  const scans: ScanRow[] = (profile.operators || [])
    .filter((o) => o.scan)
    .map((o) => ({ ...o.scan!, id: o.id, stage: o.stage, scheduled: o.time.scheduled_ms, rowsOut: o.rows_out }))
    .sort((a, b) => (b.scheduled ?? 0) - (a.scheduled ?? 0));
  const { io } = profile;
  const io4: Array<[string, number | null, string]> = [
    ['Table data read', io.input_bytes, 'From storage or the cache, as in the files'],
    ['Delivered by the cache', io.cache_read_bytes, 'File system cache. Can include what it had just loaded for this read'],
    ['Loaded into the cache', io.cache_loaded_bytes, 'Can be more than was needed: caches load whole files or pages'],
    ['Came from storage', io.storage_bytes, 'For this statement'],
  ];
  if (!scans.length && !io.input_bytes) return null;
  const max = Math.max(...scans.map((s) => s.scheduled ?? 0), 0);
  const deletes = (s: ScanRow) => {
    const known = Object.values(s.delete_files).filter((v): v is number => v != null);
    return known.length ? known.reduce((a, b) => a + b, 0) : null;
  };
  const columns: Column<ScanRow>[] = [
    {
      label: 'Table',
      left: true,
      cell: (s) => (
        <span className="inline-block min-w-[6rem] font-mono text-fg break-words">
          {s.table || <span className="text-faint">not known</span>} <span className="text-[11px] text-faint whitespace-nowrap">stage {s.stage}</span>
        </span>
      ),
    },
    { label: 'Scheduled', value: (s) => s.scheduled, cell: (s) => <BarValue v={s.scheduled} max={max} fmt={ms} /> },
    { label: 'Files read', value: (s) => s.files.read, cell: (s) => <Pruned p={s.files} /> },
    { label: 'Manifests', title: 'Iceberg data manifests', value: (s) => s.manifests.read, cell: (s) => <Pruned p={s.manifests} /> },
    { label: 'Row groups', value: (s) => s.row_groups.read, cell: (s) => <Pruned p={s.row_groups} /> },
    { label: 'Data', value: (s) => s.io.input_bytes, cell: (s) => <Value v={s.io.input_bytes} fmt={bytes} /> },
    { label: 'Rows read', value: (s) => s.io.input_rows, cell: (s) => <Value v={s.io.input_rows} fmt={count} /> },
    {
      label: 'Rows returned',
      value: (s) => s.rowsOut,
      cell: (s) => (
        <>
          <Value v={s.rowsOut} fmt={count} />
          {!!s.io.input_rows && s.rowsOut != null && s.rowsOut < s.io.input_rows && (
            <div className="text-[11px] text-faint">{pct(s.rowsOut / s.io.input_rows)}</div>
          )}
        </>
      ),
    },
    { label: 'From cache', value: (s) => s.io.cache_read_bytes, cell: (s) => <Value v={s.io.cache_read_bytes} fmt={bytes} /> },
    { label: 'From storage', value: (s) => s.io.storage_bytes, cell: (s) => <Value v={s.io.storage_bytes} fmt={bytes} /> },
    { label: 'In read calls', title: 'Part of the scheduled time', value: (s) => s.io.read_ms, cell: (s) => <Value v={s.io.read_ms} fmt={ms} /> },
    { label: 'Listing files', title: 'Wall time, next to other work', value: (s) => s.planning_ms, cell: (s) => <Value v={s.planning_ms} fmt={ms} /> },
    { label: 'Delete files', title: 'Position and equality delete files and deletion vectors', value: deletes, cell: (s) => <Value v={deletes(s)} fmt={count} /> },
  ];
  return (
    <Section title="Table scans and cache" note="What the scans read, skipped and returned. Cache and storage overlap: do not add them up.">
      <dl className="grid grid-cols-2 lg:grid-cols-4 gap-2">
        {io4.map(([label, v, title]) => (
          <div key={label} className="min-w-0 rounded-lg border border-line bg-surface-2 px-3 py-2" title={title}>
            <dt className="text-[11px] text-muted">{label}</dt>
            <dd className={`mt-0.5 font-semibold ${v == null ? 'text-xs text-faint' : 'text-sm text-fg'}`}>{v == null ? 'not reported' : bytes(v)}</dd>
          </div>
        ))}
      </dl>
      {scans.length > 0 && <DataTable rows={scans} columns={columns} rowKey={(s) => s.id} what="scans" />}
    </Section>
  );
}

/* ------------------------------------------------------------------ storage requests */

export function Storage({ profile }: { profile: QueryProfile }) {
  if (!profile.storage) return null; // "Not in this profile" says so
  const rows = [...profile.storage.requests].sort((a, b) => (b.bytes ?? 0) - (a.bytes ?? 0) || (b.count ?? 0) - (a.count ?? 0));
  const max = Math.max(...rows.map((r) => r.count ?? 0), 0);
  const flag = (v: number | null) => <span className={v ? 'text-warn font-medium' : ''}>{<Value v={v} fmt={count} />}</span>;
  const columns: Column<StorageRequests>[] = [
    { label: 'Purpose', left: true, cell: (r) => <span className="text-fg">{r.purpose.replace(/_/g, ' ')}</span> },
    { label: 'Operation', left: true, cell: (r) => <span className="font-mono text-[11px]">{r.op}</span> },
    { label: 'Requests', cell: (r) => <BarValue v={r.count} max={max} fmt={count} /> },
    { label: 'Bytes', cell: (r) => <Value v={r.bytes} fmt={bytes} /> },
    { label: 'Average', cell: (r) => <Value v={r.bytes != null && r.count ? r.bytes / r.count : null} fmt={bytes} /> },
    { label: 'Median time', cell: (r) => <Value v={r.ms.p50} fmt={ms} /> },
    { label: '95th percentile', cell: (r) => <Value v={r.ms.p95} fmt={ms} /> },
    { label: 'Repeated', title: 'Requests that repeated an earlier one that failed', cell: (r) => flag(r.retries) },
    { label: 'Throttled', title: 'Answers that told the engine to slow down (429, 503)', cell: (r) => flag(r.throttled) },
  ];
  return (
    <Section
      title="Requests to the object storage"
      note={
        profile.storage.source === 'engine'
          ? 'Counted by the engine in this execution.'
          : 'Counted by the storage proxy in another execution of the same query after the same warmups, so the numbers can differ from the bytes above.'
      }
    >
      {rows.length ? (
        <DataTable rows={rows} columns={columns} rowKey={(r, i) => `${r.op}-${r.purpose}-${i}`} what="kinds of requests" />
      ) : (
        <p className="text-xs text-muted">Counted, and there was none.</p>
      )}
    </Section>
  );
}

/* ------------------------------------------------------------------ traffic */

const MAX_WORKERS = 12;

interface Flow {
  from: string;
  to: string;
  wire: number | null;
  raw: number | null;
  rows: number | null;
}

function flows(exchanges: ProfileExchange[]): Flow[] {
  const groups = new Map<string, ProfileExchange[]>();
  for (const e of exchanges) {
    const key = JSON.stringify([e.from_stages, e.to_stage]);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key)!.push(e);
  }
  return [...groups.values()]
    .map((g) => ({
      from: g[0].from_stages.slice(0, 8).join(', ') + (g[0].from_stages.length > 8 ? ' …' : ''),
      to: g[0].to_stage,
      wire: sum(g.map((e) => e.wire_bytes)),
      raw: sum(g.map((e) => e.raw_bytes)),
      rows: sum(g.map((e) => e.rows)),
    }))
    .sort((a, b) => (b.wire ?? 0) - (a.wire ?? 0));
}

/** Who sent how much to whom. Engines that count only at the receiver leave the sender open. */
function WorkerMap({ exchanges, workers }: { exchanges: ProfileExchange[]; workers: ProfileWorker[] }) {
  const cells = useMemo(() => {
    const out = new Map<string, number | null>(); // null: something was sent, but not all of it was counted
    for (const e of exchanges) {
      const key = `${e.from_worker ?? '?'}>${e.to_worker ?? '?'}`;
      const before = out.has(key) ? out.get(key)! : 0;
      out.set(key, before == null || e.wire_bytes == null ? null : before + e.wire_bytes);
    }
    return out;
  }, [exchanges]);
  const busiest = [...workers].sort((a, b) => (b.exchange_bytes_in ?? 0) - (a.exchange_bytes_in ?? 0)).slice(0, MAX_WORKERS);
  const ids = workers.filter((w) => busiest.includes(w)).map((w) => w.id);
  const has = (test: (e: ProfileExchange) => boolean) => exchanges.some(test);
  const from = [...ids.filter((id) => has((e) => e.from_worker === id)), ...(has((e) => e.from_worker == null) ? ['?'] : [])];
  const to = [...ids.filter((id) => has((e) => e.to_worker === id)), ...(has((e) => e.to_worker == null) ? ['?'] : [])];
  const max = Math.max(...[...cells.values()].map((v) => v ?? 0), 1);
  if (workers.length < 2 || !cells.size) return null;
  return (
    <div className="space-y-2 min-w-0">
      <h3 className="text-[13px] font-semibold text-fg">
        Between workers <span className="font-normal text-muted">rows send, columns receive</span>
      </h3>
      <div className="overflow-x-auto rounded-lg border border-line">
        <table className="w-full text-xs">
          <thead className={tableHeadClass}>
            <tr>
              <th scope="col" className="px-3 h-8 text-left font-medium text-muted">From</th>
              {to.map((t) => (
                <th key={t} scope="col" className="px-3 h-8 text-right font-mono font-medium text-muted">
                  {t === '?' ? 'not known' : t}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {from.map((f) => (
              <tr key={f}>
                <th scope="row" className="px-3 py-2 text-left font-mono font-medium text-fg-2 whitespace-nowrap">
                  {f === '?' ? <span className="font-sans text-muted">sender not known</span> : f}
                </th>
                {to.map((t) => {
                  const v = cells.get(`${f}>${t}`);
                  return (
                    <td
                      key={t}
                      className="px-3 py-2 text-right text-fg whitespace-nowrap"
                      title={f === t && f !== '?' ? 'Stayed on the same machine' : undefined}
                      style={v ? { backgroundColor: `color-mix(in oklab, var(--ld-accent) ${Math.round(6 + 34 * (v / max))}%, transparent)` } : undefined}
                    >
                      {v === undefined ? '' : <Value v={v} fmt={bytes} />}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {workers.length > MAX_WORKERS && (
        <p className="text-[11px] text-muted">
          The {MAX_WORKERS} workers that received the most, of {count(workers.length)}.
        </p>
      )}
    </div>
  );
}

export function Traffic({ profile }: { profile: QueryProfile }) {
  const exchanges = profile.exchanges || [];
  const workers = profile.workers || [];
  const between = useMemo(() => flows(exchanges), [exchanges]);
  if (!exchanges.length && !workers.length) return null;
  const maxWire = Math.max(...between.map((f) => f.wire ?? 0), 0);
  const maxWork = Math.max(...workers.map((w) => w.time.scheduled_ms ?? 0), 0);
  const stageColumns: Column<Flow>[] = [
    { label: 'From stage', left: true, cell: (f) => <span className="font-mono text-fg">{f.from}</span> },
    { label: 'To stage', left: true, cell: (f) => <span className="font-mono text-fg">{f.to}</span> },
    { label: 'Received', title: 'Serialized and possibly compressed', value: (f) => f.wire, cell: (f) => <BarValue v={f.wire} max={maxWire} fmt={bytes} /> },
    { label: 'In memory', title: 'The same data in the memory of the receiver', value: (f) => f.raw, cell: (f) => <Value v={f.raw} fmt={bytes} /> },
    { label: 'Rows', title: 'Data sent to every worker counts for each of them', value: (f) => f.rows, cell: (f) => <Value v={f.rows} fmt={count} /> },
  ];
  const workerColumns: Column<ProfileWorker>[] = [
    { label: 'Worker', left: true, cell: (w) => <span className="font-mono text-fg">{w.id}</span> },
    { label: 'Scheduled', value: (w) => w.time.scheduled_ms, cell: (w) => <BarValue v={w.time.scheduled_ms} max={maxWork} fmt={ms} /> },
    { label: 'CPU', value: (w) => w.time.cpu_ms, cell: (w) => <Value v={w.time.cpu_ms} fmt={ms} /> },
    { label: 'Tasks', value: (w) => w.tasks, cell: (w) => <Value v={w.tasks} fmt={count} /> },
    { label: 'Table data', value: (w) => w.input_bytes, cell: (w) => <Value v={w.input_bytes} fmt={bytes} /> },
    { label: 'Received', title: 'From other tasks, also its own', value: (w) => w.exchange_bytes_in, cell: (w) => <Value v={w.exchange_bytes_in} fmt={bytes} /> },
  ];
  const heading = 'text-[13px] font-semibold text-fg';
  return (
    <Section title="Workers and traffic" note={`Names of workers are made up in every profile: w1 of another profile need not be the same machine.${
        isCut(profile, 'exchanges', 'stages') ? ' Some exchanges are missing because of their size, so their sums are too low.' : ''
      }`}>
      <div className="grid gap-4 xl:grid-cols-2">
        {workers.length > 0 && (
          <div className="space-y-2 min-w-0">
            <h3 className={heading}>Work per worker</h3>
            <DataTable rows={[...workers].sort((a, b) => (b.time.scheduled_ms ?? 0) - (a.time.scheduled_ms ?? 0))} columns={workerColumns} rowKey={(w) => w.id} what="workers" />
          </div>
        )}
        {between.length > 0 && (
          <div className="space-y-2 min-w-0">
            <h3 className={heading}>Between stages</h3>
            <DataTable rows={between} columns={stageColumns} rowKey={(f, i) => `${f.from}-${f.to}-${i}`} what="exchanges" />
          </div>
        )}
        <WorkerMap exchanges={exchanges} workers={workers} />
      </div>
    </Section>
  );
}

/* ------------------------------------------------------------------ timeline */

const MIN_BUCKETS = 3;

export function Timeline({ profile }: { profile: QueryProfile }) {
  const theme = useChartTheme();
  const line = profile.timeline;
  const { data, stages, max } = useMemo(() => {
    const series = (line?.series || []).filter((s) => s.cpu_ms);
    const total = (values: number[]) => values.reduce((a, b) => a + b, 0);
    const ranked = [...series].sort((a, b) => total(b.cpu_ms!) - total(a.cpu_ms!));
    const top = ranked.length > 4 ? ranked.slice(0, 3) : ranked;
    const rest = ranked.slice(top.length);
    const stages = [...top.map((s) => `Stage ${s.stage}`), ...(rest.length ? [`${rest.length} other stages`] : [])];
    const data = Array.from({ length: line?.buckets ?? 0 }, (_, i) => {
      const parts = [...top.map((s) => s.cpu_ms![i]), ...(rest.length ? [rest.reduce((t, s) => t + s.cpu_ms![i], 0)] : [])];
      return { at: line!.start_ms + i * line!.bucket_ms, ...Object.fromEntries(parts.map((v, k) => [`s${k}`, v])), total: total(parts) };
    });
    return { data, stages, max: Math.max(...data.map((d) => d.total), 0) };
  }, [line]);
  if (!line || !stages.length) return null;
  const step = ms(line.bucket_ms);
  if (line.buckets < MIN_BUCKETS)
    return (
      <Section title="CPU time over time">
        <p className="text-xs text-muted">
          The engine records this in steps of {step}, which is too coarse for a statement that took {ms(profile.wall_ms)}.
        </p>
      </Section>
    );
  const colors = [...theme.series.slice(0, 3), stages.length > 3 && stages[3].endsWith('other stages') ? theme.axis : theme.series[3]];
  const at = makeAxisTimeFormatter(Math.abs(line.start_ms) + line.bucket_ms * line.buckets);
  return (
    <Section title="CPU time over time" note={`Over all workers, in steps of ${step}, from when the engine accepted the statement.`}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-muted">
        {stages.map((s, i) => (
          <span key={s} className="inline-flex items-center gap-1.5">
            <Swatch color={colors[i]} />
            {s}
          </span>
        ))}
      </div>
      <div className="h-52">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={data} margin={{ top: 4, right: 8, bottom: 0, left: 0 }} barCategoryGap={1}>
            <CartesianGrid stroke={theme.grid} vertical={false} />
            <XAxis dataKey="at" tickFormatter={at} tick={theme.tick} stroke={theme.grid} minTickGap={32} />
            <YAxis tickFormatter={makeAxisTimeFormatter(max)} tick={theme.tick} stroke={theme.grid} width={48} />
            <Tooltip
              cursor={{ fill: theme.grid }}
              contentStyle={theme.tooltip}
              labelStyle={theme.tooltipLabel}
              itemStyle={theme.tooltipItem}
              labelFormatter={(v: number) => `${ms(v)} to ${ms(v + line.bucket_ms)}`}
              formatter={(v: number, _name: string, item: { dataKey?: string | number }) => [ms(v), stages[Number(String(item.dataKey).slice(1))]]}
            />
            {stages.map((s, i) => (
              <Bar key={s} dataKey={`s${i}`} stackId="cpu" fill={colors[i]} isAnimationActive={false} />
            ))}
          </BarChart>
        </ResponsiveContainer>
      </div>
    </Section>
  );
}

/* ------------------------------------------------------------------ planning */

export function PlanningSteps({ profile }: { profile: QueryProfile }) {
  const steps = profile.planning.steps || [];
  if (!steps.length) return null;
  const max = Math.max(...steps.map((s) => s.ms ?? 0), 0);
  type Step = (typeof steps)[number];
  const columns: Column<Step>[] = [
    { label: 'Step', left: true, cell: (s) => <span className="inline-block min-w-[9rem] text-fg break-all">{s.name}</span> },
    { label: 'Wall time', value: (s) => s.ms, cell: (s) => <BarValue v={s.ms} max={max} fmt={ms} /> },
    { label: 'Calls', value: (s) => s.calls, cell: (s) => <Value v={s.calls} fmt={count} /> },
  ];
  return (
    <Section
      title="Planning steps"
      note={
        <>
          The slowest steps the engine names, over all calls. Steps can contain each other: do not add them up.
          {profile.planning.cpu_ms != null && <> Planning used {ms(profile.planning.cpu_ms)} of CPU time.</>}
        </>
      }
    >
      <DataTable rows={steps} columns={columns} rowKey={(s, i) => `${s.name}-${i}`} what="steps" />
    </Section>
  );
}

/* ------------------------------------------------------------------ what is missing */

export function Missing({ profile }: { profile: QueryProfile }) {
  const { cut, not_reported: missing } = profile;
  return (
    <Section
      title="Not in this profile"
      note={
        <>
          {profile.engine.name || 'The engine'} does not report the fields below, which is not the same as zero. A dash in a table means the
          same for one row.
        </>
      }
    >
      {cut.length > 0 && (
        <p className="text-xs text-fg-2">
          Cut because of the size: {cut.map((c) => `${c.what} (${count(c.kept)} of ${count(c.total)} kept)`).join(', ')}. The most expensive
          ones were kept, and totals were made before.
        </p>
      )}
      {missing.length ? (
        <ul className="flex flex-wrap gap-1.5">
          {missing.map((f) => (
            <li key={f} className="h-6 px-2 inline-flex items-center rounded-md border border-line bg-surface-2 font-mono text-[11px] text-muted break-all">
              {f}
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-xs text-muted">Every field is reported.</p>
      )}
    </Section>
  );
}
