import { useEffect, useMemo, useRef, useState } from 'react';
import { AlertTriangle, Check, ChevronDown, Search } from 'lucide-react';
import { RunSummary } from '../types';
import { Badge, fieldClass } from '../ui/controls';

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
        title={value ? runTitle(value) : undefined}
        onClick={() => (open ? close() : setOpen(true))}
        className={`${fieldClass} w-full ${value ? 'h-auto min-h-9 py-1.5' : 'h-9'} px-3 flex items-center justify-between gap-2 text-left ${open ? 'border-line-strong' : ''}`}
      >
        <span className="min-w-0 flex-1">
          {value ? (
            <>
              <span className="block truncate font-medium text-fg leading-5">{value.name}</span>
              <span className="block truncate text-[11px] text-faint leading-4">
                {value.benchmark} SF{value.scale_factor} ·{' '}
                <span className="tabular-nums">{(value.started_at || '').replace('T', ' ').slice(0, 16)}</span>
                {value.profile ? ` · ${value.profile}` : ''}
              </span>
            </>
          ) : (
            <span className="text-faint">Select run…</span>
          )}
        </span>
        <span className="flex items-center gap-1.5 shrink-0">
          {value && !value.verified && (
            <AlertTriangle className="w-3.5 h-3.5 text-warn" aria-label="Not verified" />
          )}
          <ChevronDown className={`w-3.5 h-3.5 text-faint transition-transform duration-150 ${open ? 'rotate-180' : ''}`} aria-hidden />
        </span>
      </button>

      {open && (
        <div className="absolute left-0 right-0 mt-1.5 z-50 rounded-xl border border-line-strong bg-surface shadow-pop overflow-hidden animate-fade-in">
          <div className="p-2 border-b border-line relative">
            <Search className="w-3.5 h-3.5 text-faint absolute left-4.5 top-1/2 -translate-y-1/2 pointer-events-none" aria-hidden />
            <input
              type="search"
              autoFocus
              aria-label="Search runs"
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
              className={`${fieldClass} w-full pl-8 pr-2.5`}
            />
          </div>
          <div role="listbox" aria-label={ariaLabel} className="max-h-72 overflow-y-auto p-1">
            {filtered.length === 0 ? (
              <div className="px-4 py-6 text-center text-xs text-muted">No matching runs</div>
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
                      className={`w-full px-2.5 py-2 rounded-lg text-left text-xs text-fg transition-colors duration-150 ${
                        idx === active ? 'bg-raised' : selected ? 'bg-accent/10' : 'hover:bg-raised/60'
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2 min-w-0">
                        <span className="flex items-center gap-1.5 min-w-0">
                          {selected && <Check className="w-3.5 h-3.5 text-accent-text shrink-0" aria-hidden />}
                          <span className="font-medium truncate">{runTitle(r)}</span>
                        </span>
                        {r.verified ? (
                          <Badge tone="good" className="shrink-0">Verified</Badge>
                        ) : (
                          <Badge tone="bad" className="shrink-0">
                            <span className="tabular-nums">{r.failed}</span> err
                          </Badge>
                        )}
                      </div>
                      <div className="text-[11px] text-faint flex items-center gap-1.5 mt-0.5 min-w-0 overflow-hidden whitespace-nowrap">
                        <span className="tabular-nums">{(r.started_at || '').replace('T', ' ').slice(0, 16)}</span>
                        <span aria-hidden>·</span>
                        <span className="truncate">{r.layout}</span>
                        {r.profile && (
                          <>
                            <span aria-hidden>·</span>
                            <span className="truncate">{r.profile}</span>
                          </>
                        )}
                        <span aria-hidden>·</span>
                        <span className="tabular-nums shrink-0">{r.configs.length} cfg</span>
                      </div>
                    </button>
                  );
                })}
                {totalMatches > filtered.length && (
                  <div className="px-3 py-2 text-center text-[11px] text-faint tabular-nums">
                    Showing {filtered.length} of {totalMatches} runs. Type to narrow results.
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
