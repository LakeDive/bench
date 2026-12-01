import { useEffect, useMemo, useRef, useState } from 'react';
import { ChevronDown, Search } from 'lucide-react';
import { RunSummary } from '../types';

const runTitle = (r: RunSummary) => `${r.benchmark} SF${r.scale_factor} · ${r.name}`;

export function RunCombobox({
  runs,
  value,
  onChange,
  ariaLabel,
}: {
  runs: RunSummary[];
  value?: RunSummary;
  onChange: (runId: string) => void;
  ariaLabel: string;
}) {
  const [open, setOpen] = useState(false);
  const [term, setTerm] = useState('');
  const [active, setActive] = useState(0);
  const ref = useRef<HTMLDivElement>(null);

  const close = () => {
    setOpen(false);
    setTerm('');
    setActive(0);
  };

  useEffect(() => {
    if (!open) return;
    const onDoc = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) close();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') close();
    };
    document.addEventListener('mousedown', onDoc);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDoc);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  const { filtered, totalMatches } = useMemo(() => {
    const q = term.trim().toLowerCase();
    const matched = q
      ? runs.filter((r) =>
          `${r.name} ${r.benchmark} ${r.benchmark_id} sf${r.scale_factor} ${r.layout} ${r.profile || ''} ${r.run_id} ${r.started_at || ''}`
            .toLowerCase()
            .includes(q),
        )
      : runs;
    return { filtered: matched.slice(0, 60), totalMatches: matched.length };
  }, [runs, term]);

  return (
    <div ref={ref} className="relative flex-1 min-w-0">
      <button
        type="button"
        aria-label={ariaLabel}
        aria-expanded={open}
        aria-haspopup="listbox"
        onClick={() => (open ? close() : setOpen(true))}
        className="w-full px-3 py-2 rounded-lg bg-slate-950 border border-slate-800 hover:border-slate-600 text-xs text-slate-100 flex items-center justify-between gap-2 text-left"
      >
        <span className="truncate">
          {value ? (
            <>
              <span className="font-semibold text-white">{runTitle(value)}</span>
              <span className="text-slate-500 ml-1.5">
                {(value.started_at || '').replace('T', ' ').slice(0, 16)}
                {value.profile ? ` · ${value.profile}` : ''}
                {value.verified ? '' : ' · ⚠'}
              </span>
            </>
          ) : (
            <span className="text-slate-500">Select run…</span>
          )}
        </span>
        <ChevronDown className="w-3.5 h-3.5 text-slate-400 shrink-0" />
      </button>

      {open && (
        <div className="absolute left-0 right-0 mt-1 z-50 rounded-xl border border-slate-700 bg-slate-950 shadow-2xl overflow-hidden">
          <div className="p-2 border-b border-slate-800 relative">
            <Search className="w-3.5 h-3.5 text-slate-500 absolute left-4 top-1/2 -translate-y-1/2" />
            <input
              type="search"
              autoFocus
              value={term}
              onChange={(e) => {
                setTerm(e.target.value);
                setActive(0);
              }}
              onKeyDown={(e) => {
                if (e.key === 'ArrowDown') {
                  e.preventDefault();
                  setActive((a) => (filtered.length ? (a + 1) % filtered.length : 0));
                } else if (e.key === 'ArrowUp') {
                  e.preventDefault();
                  setActive((a) => (filtered.length ? (a - 1 + filtered.length) % filtered.length : 0));
                } else if (e.key === 'Enter' && filtered[active]) {
                  e.preventDefault();
                  onChange(filtered[active].run_id);
                  close();
                }
              }}
              placeholder="Search benchmark, SF, version, PR, profile…"
              className="w-full pl-7 pr-2 py-1.5 rounded-md bg-slate-900 border border-slate-800 text-xs text-slate-100 focus:outline-none focus:border-sky-500"
            />
          </div>
          <div role="listbox" className="max-h-72 overflow-y-auto divide-y divide-slate-800/60">
            {filtered.length === 0 ? (
              <div className="p-4 text-center text-xs text-slate-500">No matching runs</div>
            ) : (
              <>
                {filtered.map((r, idx) => {
                  const selected = r.run_id === value?.run_id;
                  return (
                    <button
                      key={r.run_id}
                      role="option"
                      aria-selected={selected}
                      type="button"
                      onMouseEnter={() => setActive(idx)}
                      onClick={() => {
                        onChange(r.run_id);
                        close();
                      }}
                      className={`w-full px-3 py-2 text-left text-xs transition ${
                        selected
                          ? 'bg-sky-500/20 text-white'
                          : idx === active
                            ? 'bg-slate-800/80 text-white'
                            : 'hover:bg-slate-900 text-slate-200'
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-semibold truncate">{runTitle(r)}</span>
                        {r.verified ? (
                          <span className="text-[10px] px-1.5 py-0.5 rounded bg-teal-500/15 text-teal-300 shrink-0">✓</span>
                        ) : (
                          <span className="text-[10px] px-1.5 py-0.5 rounded bg-rose-500/15 text-rose-300 shrink-0">
                            {r.failed} err
                          </span>
                        )}
                      </div>
                      <div className="text-[10px] text-slate-500 flex items-center gap-2 mt-0.5">
                        <span>{(r.started_at || '').replace('T', ' ').slice(0, 16)}</span>
                        <span>·</span>
                        <span>{r.layout}</span>
                        {r.profile && (
                          <>
                            <span>·</span>
                            <span>{r.profile}</span>
                          </>
                        )}
                        <span>·</span>
                        <span>{r.configs.length} cfg</span>
                      </div>
                    </button>
                  );
                })}
                {totalMatches > filtered.length && (
                  <div className="px-3 py-1.5 text-center text-[10px] text-slate-500">
                    Showing {filtered.length} of {totalMatches} runs — type to narrow results
                  </div>
                )}
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
