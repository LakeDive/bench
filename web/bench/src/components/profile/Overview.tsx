import { useState } from 'react';
import { ChevronDown, ChevronRight, Lightbulb } from 'lucide-react';
import { changeRatio } from '../../metrics';
import { Finding, networkBytes, Phase, PHASES, QueryProfile } from '../../queryProfile';
import { useChartTheme } from '../../ui/chartTheme';
import { Badge, tableHeadClass } from '../../ui/controls';
import { Delta } from '../../ui/Delta';
import { bytes, count, ms, pct, Section, SideTag, SplitBar, Swatch, Value } from './parts';

export interface Side {
  tag: 'A' | 'B';
  label: string;
  profile: QueryProfile;
  findings?: Finding[] | null;
}

/* ------------------------------------------------------------------ findings */

const TIME_OF: Record<string, string> = { wall: 'of wall time', scheduled: 'of scheduled time', blocked: 'of the lifetime of its stage' };

/** Unit of a field by its name, e.g. `phases_ms.running`, `planning.steps[Prune].ms`, `storage.requests[GET data].ms.p50`. */
const formatOf = (field: string) => (/(^phases_ms\.\w+|[._]ms|\.ms\.p\d+)$/.test(field) ? ms : /bytes$/.test(field) ? bytes : count);

function FindingRow({ f }: { f: Finding }) {
  const [open, setOpen] = useState(false);
  const Icon = open ? ChevronDown : ChevronRight;
  return (
    <li className="py-2.5 first:pt-0 last:pb-0">
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className="group flex items-start gap-2 w-full text-left">
        <Icon className="w-3.5 h-3.5 mt-0.5 shrink-0 text-faint group-hover:text-fg" aria-hidden />
        <span className="flex-1 min-w-0 text-[13px] text-fg-2 leading-relaxed break-words">
          {f.text}{' '}
          {f.time && (
            <Badge tone={f.time.kind === 'wall' ? 'accent' : 'neutral'} className="align-middle">
              {pct(f.time.share)} {TIME_OF[f.time.kind] || ''}
              {f.time.what && `: ${f.time.what}`}
            </Badge>
          )}
        </span>
      </button>
      {open && (
        <dl className="mt-2 ml-5 grid grid-cols-[minmax(0,1fr)_auto] gap-x-4 gap-y-1 text-[11px] max-w-xl">
          {Object.entries(f.numbers).map(([field, v]) => (
            <div key={field} className="contents">
              <dt className="font-mono text-muted break-all">{field}</dt>
              <dd className="text-right tabular-nums text-fg">{formatOf(field)(v)}</dd>
            </div>
          ))}
        </dl>
      )}
    </li>
  );
}

export function Findings({ sides }: { sides: Side[] }) {
  return (
    <Section
      title="What stands out"
      note="Simple rules over the numbers of this one execution, in general most time first. They overlap, so their times do not add up, and they name no cause the profile does not show."
    >
      <div className={`grid gap-5 ${sides.length > 1 ? 'lg:grid-cols-2' : ''}`}>
        {sides.map((s) => (
          <div key={s.tag} className="min-w-0">
            {sides.length > 1 && (
              <div className="flex items-center gap-2 mb-2.5 min-w-0">
                <SideTag tag={s.tag} />
                <span className="font-mono text-xs text-muted truncate">{s.label}</span>
              </div>
            )}
            {Array.isArray(s.findings) && s.findings.length > 0 ? (
              <ul className="divide-y divide-line">
                {s.findings.map((f, i) => (
                  <FindingRow key={i} f={f} />
                ))}
              </ul>
            ) : (
              <p className="text-xs text-muted flex items-center gap-2">
                <Lightbulb className="w-3.5 h-3.5 text-faint" aria-hidden />
                {Array.isArray(s.findings) ? 'No rule found anything. That does not mean that all is well.' : 'Findings are not available for this profile.'}
              </p>
            )}
          </div>
        ))}
      </div>
    </Section>
  );
}

/* ------------------------------------------------------------------ comparison table */

interface Row {
  label: string;
  title?: string;
  color?: string;
  value: (p: QueryProfile) => number | null | undefined;
  fmt: (v: number | null | undefined) => string;
  /** Part of the whole, for a table that adds up. */
  share?: boolean;
  strong?: boolean;
}

function SideTable({ sides, rows, head }: { sides: Side[]; rows: Row[]; head: string }) {
  const [a, b] = sides;
  return (
    <div className="overflow-x-auto rounded-lg border border-line">
      <table className="w-full text-left text-xs">
        <thead className={tableHeadClass}>
          <tr>
            <th scope="col" className="px-3 h-8 font-medium text-muted">{head}</th>
            {sides.map((s) => (
              <th key={s.tag} scope="col" className="px-3 h-8 font-medium text-muted text-right">
                {b ? <SideTag tag={s.tag} /> : 'Value'}
              </th>
            ))}
            {b && <th scope="col" className="px-3 h-8 font-medium text-muted text-right">Change</th>}
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {rows
            .filter((r) => sides.some((s) => r.value(s.profile) != null) || r.share)
            .map((r) => (
              <tr key={r.label} className={r.strong ? 'font-semibold' : ''}>
                <td className={`px-3 py-1.5 ${r.strong ? 'text-fg' : 'text-muted'}`} title={r.title}>
                  <span className="inline-flex items-center gap-2">
                    {r.color && <Swatch color={r.color} />}
                    {r.label}
                  </span>
                </td>
                {sides.map((s) => {
                  const v = r.value(s.profile);
                  return (
                    <td key={s.tag} className="px-3 py-1.5 text-right text-fg whitespace-nowrap">
                      {v == null && r.share ? <span className="text-faint">not reported</span> : <Value v={v} fmt={r.fmt} />}
                      {r.share && v != null && s.profile.wall_ms > 0 && (
                        <span className="ml-2 inline-block w-9 text-faint font-normal">{pct(v / s.profile.wall_ms)}</span>
                      )}
                    </td>
                  );
                })}
                {b && (
                  <td className="px-3 py-1.5 text-right">
                    <Delta ratio={changeRatio(r.value(a.profile) ?? null, r.value(b.profile) ?? null)} size="xs" neutralBand={0.05} />
                  </td>
                )}
              </tr>
            ))}
        </tbody>
      </table>
    </div>
  );
}

/* ------------------------------------------------------------------ phases */

const PHASE_LABEL: Record<Phase, [string, string]> = {
  queued: ['Queued', 'Accepted, but neither analyzed nor planned yet: waiting in a queue, for a slot or for workers'],
  analysis: ['Analysis', 'Parsing and resolving names and types'],
  planning: ['Planning', 'Making and optimizing the plan'],
  starting: ['Starting', 'Scheduling the first tasks'],
  running: ['Running', 'Tasks run. Rows can already go to the client'],
  result: ['Sending the result', 'The client fetches rows after the work was done'],
  finishing: ['Finishing', 'After the last task, e.g. committing a write'],
  client: ['Outside the engine', 'Wall time of the client minus wall time of the engine: before it accepted the statement and after it was done'],
  unaccounted: ['Unaccounted', 'Wall time minus all other phases; holds the phases the engine does not report'],
};

const hatch = (color: string) => `repeating-linear-gradient(135deg, ${color} 0 2px, transparent 2px 5px)`;

export function Phases({ sides }: { sides: Side[] }) {
  const { series, axis, muted } = useChartTheme();
  const colors: Record<Phase, string> = {
    queued: axis,
    analysis: series[3],
    planning: series[1],
    starting: `color-mix(in oklab, ${series[0]} 45%, transparent)`,
    running: series[0],
    result: series[2],
    finishing: `color-mix(in oklab, ${series[2]} 45%, transparent)`,
    client: `color-mix(in oklab, ${axis} 40%, transparent)`,
    unaccounted: hatch(muted),
  };
  const phases = PHASES.filter((p) => sides.some((s) => s.profile.phases_ms[p] !== undefined));
  const longest = Math.max(...sides.map((s) => PHASES.reduce((t, p) => t + Math.max(0, s.profile.phases_ms[p] ?? 0), 0)), 0.001);
  return (
    <Section title="Where the wall time went" note="Phases follow each other and add up to the wall time the client measured.">
      <div className="space-y-1.5">
        {sides.map((s) => (
          <div key={s.tag} className="flex items-center gap-2.5">
            {sides.length > 1 && <SideTag tag={s.tag} />}
            <SplitBar
              whole={longest}
              fmt={ms}
              segments={phases.map((p) => ({ label: PHASE_LABEL[p][0], value: s.profile.phases_ms[p] ?? 0, color: colors[p] }))}
            />
            <span className="w-16 text-right tabular-nums text-xs font-medium text-fg-2 shrink-0">{ms(s.profile.wall_ms)}</span>
          </div>
        ))}
      </div>
      <SideTable
        head="Phase"
        sides={sides}
        rows={[
          ...phases.map((p) => ({
            label: PHASE_LABEL[p][0],
            title: PHASE_LABEL[p][1],
            color: colors[p],
            value: (d: QueryProfile) => d.phases_ms[p],
            fmt: ms,
            share: true,
          })),
          { label: 'Wall time', value: (d: QueryProfile) => d.wall_ms, fmt: ms, share: true, strong: true },
        ]}
      />
    </Section>
  );
}

/* ------------------------------------------------------------------ work */

const TOTALS: Row[] = [
  { label: 'Scheduled time', title: 'On a thread, summed over all parallel units', value: (p) => p.time.scheduled_ms, fmt: ms },
  { label: 'CPU time', title: 'Part of the scheduled time', value: (p) => p.time.cpu_ms, fmt: ms },
  { label: 'Blocked time', title: 'Not on a thread: waiting for data, memory or another operator', value: (p) => p.time.blocked_ms, fmt: ms },
  { label: 'Parallel units', title: 'What the engine schedules on a thread: a driver, a task, a thread', value: (p) => p.time.units, fmt: count },
  { label: 'Peak memory', title: 'What the operators asked for, over all workers at one moment', value: (p) => p.memory.peak_user_bytes, fmt: bytes },
  { label: 'Peak memory with buffers', value: (p) => p.memory.peak_total_bytes, fmt: bytes },
  { label: 'Spilled to disk', value: (p) => p.spilled_bytes, fmt: bytes },
  { label: 'Table data read', title: 'From storage or the file system cache, as in the files', value: (p) => p.io.input_bytes, fmt: bytes },
  { label: 'Received between tasks', value: networkBytes, fmt: bytes },
  { label: 'Table data written', value: (p) => p.io.written_bytes || null, fmt: bytes },
  { label: 'Rows returned', value: (p) => p.rows_out, fmt: count },
];

export function Work({ sides }: { sides: Side[] }) {
  const { series, axis, muted } = useChartTheme();
  const parts: Array<[string, string, (t: QueryProfile['time']) => number]> = [
    ['CPU', series[0], (t) => t.cpu_ms ?? 0],
    ['Scheduled, not CPU', series[1], (t) => (t.scheduled_ms ?? 0) - (t.cpu_ms ?? 0)],
    ['Blocked', `color-mix(in oklab, ${axis} 40%, transparent)`, (t) => t.blocked_ms ?? 0],
    ['Queued', axis, (t) => t.queued_ms ?? 0],
    ['Unaccounted', hatch(muted), (t) => t.unaccounted_ms ?? 0],
  ];
  const known = sides.filter((s) => (s.profile.time.total_ms ?? 0) > 0 && s.profile.time.cpu_ms != null);
  const longest = Math.max(...known.map((s) => s.profile.time.total_ms!));
  return (
    <Section
      title="Work of all tasks"
      note="Time summed over everything that ran in parallel. It can be far more than the wall time and must not be compared with it."
    >
      {known.length > 0 && (
        <div className="space-y-2">
          {known.map((s) => (
            <div key={s.tag} className="flex items-center gap-2.5">
              {sides.length > 1 && <SideTag tag={s.tag} />}
              <SplitBar
                whole={longest}
                fmt={ms}
                segments={parts.map(([label, color, value]) => ({ label, color, value: value(s.profile.time) }))}
              />
              <span className="w-16 text-right tabular-nums text-xs font-medium text-fg-2 shrink-0" title="Lifetime of all units">
                {ms(s.profile.time.total_ms)}
              </span>
            </div>
          ))}
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-muted">
            {parts.map(([label, color]) => (
              <span key={label} className="inline-flex items-center gap-1.5">
                <Swatch color={color} />
                {label}
              </span>
            ))}
          </div>
        </div>
      )}
      <SideTable head="Total" sides={sides} rows={TOTALS} />
    </Section>
  );
}
