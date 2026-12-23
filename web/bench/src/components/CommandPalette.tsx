import { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { BarChart3, BookOpen, Columns2, CornerDownLeft, Database, GitPullRequest, History, List, Search, Sparkles } from 'lucide-react';
import { siteForge } from '../forge';
import { RunSummary, SiteIndex, SiteMeta } from '../types';
import { useJson } from '../utils';

interface PaletteItem {
  id: string;
  label: string;
  sub?: string;
  to: string;
  group: 'Pages' | 'Benchmarks' | 'Runs' | 'Queries';
  icon: typeof Search;
}

const STATIC_PAGES: PaletteItem[] = [
  { id: 'p-releases', label: 'Releases overview', sub: 'Official Trino version trends', to: '/', group: 'Pages', icon: BarChart3 },
  { id: 'p-benchmarks', label: 'Benchmarks and query catalog', sub: 'What every benchmark and query examines, with SQL', to: '/benchmarks', group: 'Pages', icon: Database },
  { id: 'p-community', label: 'Community PRs and branches', sub: 'Ranked upstream PR benchmarks', to: '/community', group: 'Pages', icon: GitPullRequest },
  { id: 'p-compare', label: 'Compare configurations', sub: 'Side-by-side run comparison', to: '/compare', group: 'Pages', icon: Columns2 },
  { id: 'p-runs', label: 'All published runs', sub: 'Searchable run archive', to: '/runs', group: 'Pages', icon: List },
  { id: 'p-explore', label: 'Explore queries', sub: 'Largest speedups, regressions and plan diffs', to: '/explore', group: 'Pages', icon: Search },
  { id: 'p-request', label: 'Request a benchmark', sub: 'Interactive GitHub / CLI / MCP builder', to: '/request', group: 'Pages', icon: Sparkles },
  { id: 'p-docs', label: 'Documentation', sub: 'Request a benchmark, AI agents, install in your network', to: '/docs', group: 'Pages', icon: BookOpen },
];

export function CommandPalette({ open, onClose }: { open: boolean; onClose: () => void }) {
  const navigate = useNavigate();
  const [term, setTerm] = useState('');
  const [active, setActive] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);

  // Focus the search input on open and return focus to whatever opened the palette on close.
  useEffect(() => {
    if (!open) return;
    const prev = document.activeElement as HTMLElement | null;
    inputRef.current?.focus();
    return () => prev?.focus?.();
  }, [open]);

  // Lazy load runs & meta only once the palette is opened
  const { data: runs } = useJson<RunSummary[]>(open ? '/data/runs.json' : null, []);
  const { data: meta } = useJson<SiteMeta | null>(open ? '/data/meta.json' : null, null);
  const { data: index } = useJson<SiteIndex | null>(open ? '/data/index.json' : null, null);

  useEffect(() => {
    if (!open) {
      setTerm('');
      setActive(0);
    }
  }, [open]);

  const items = useMemo<PaletteItem[]>(() => {
    const q = term.trim().toLowerCase();
    const out: PaletteItem[] = [];

    for (const p of STATIC_PAGES) {
      if (p.to === '/request' && !siteForge(index)) continue;
      if (!q || `${p.label} ${p.sub || ''}`.toLowerCase().includes(q)) out.push(p);
    }

    if (meta?.benchmarks) {
      for (const [bname, b] of Object.entries(meta.benchmarks)) {
        const hay = `${bname} ${b.title} ${b.short || ''}`.toLowerCase();
        if (!q || hay.includes(q)) {
          out.push({
            id: `b-${bname}`,
            label: b.title,
            sub: b.short || `${Object.keys(b.queries || {}).length} queries`,
            to: `/benchmarks/${encodeURIComponent(bname)}`,
            group: 'Benchmarks',
            icon: Database,
          });
        }
      }
    }

    let runMatches = 0;
    for (const r of runs) {
      if (runMatches >= 8) break;
      const hay = `${r.name} ${r.run_id} ${r.benchmark} sf${r.scale_factor} ${r.pr?.pull_request || ''} ${r.pr?.pr_title || ''} ${r.profile || ''}`.toLowerCase();
      if (!q || hay.includes(q)) {
        out.push({
          id: `r-${r.run_id}`,
          label: r.pr?.pr_title || r.name,
          sub: `${r.benchmark} SF${r.scale_factor} · ${(r.started_at || '').slice(0, 10)}${r.pr?.pull_request ? ` · PR ${r.pr.pull_request}` : ''}`,
          to: `/runs/${encodeURIComponent(r.run_id)}`,
          group: 'Runs',
          icon: r.pr?.pull_request ? GitPullRequest : List,
        });
        runMatches++;
      }
    }

    if (q && meta?.benchmarks) {
      let qMatches = 0;
      for (const [bname, b] of Object.entries(meta.benchmarks)) {
        for (const [qid, qinfo] of Object.entries(b.queries || {})) {
          if (qMatches >= 8) break;
          const hay = `${bname} ${b.title} ${qid} ${qinfo.about || ''} ${(qinfo.tags || []).join(' ')}`.toLowerCase();
          if (hay.includes(q)) {
            out.push({
              id: `q-${bname}-${qid}`,
              label: `${bname} · ${qid}`,
              sub: qinfo.about || (qinfo.tags || []).slice(0, 4).join(', '),
              to: `/queries/${encodeURIComponent(bname)}/${encodeURIComponent(qid)}`,
              group: 'Queries',
              icon: History,
            });
            qMatches++;
          }
        }
      }
    }

    return out;
  }, [term, runs, meta, index]);

  useEffect(() => {
    setActive((a) => (items.length === 0 ? 0 : Math.min(a, items.length - 1)));
  }, [items.length]);

  useEffect(() => {
    if (!open) return;
    document.getElementById(`cp-item-${active}`)?.scrollIntoView({ block: 'nearest' });
  }, [open, active]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
      } else if (e.key === 'ArrowDown') {
        e.preventDefault();
        setActive((a) => (items.length ? (a + 1) % items.length : 0));
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        setActive((a) => (items.length ? (a - 1 + items.length) % items.length : 0));
      } else if (e.key === 'Enter' && items[active]) {
        e.preventDefault();
        navigate(items[active].to);
        onClose();
      } else if (e.key === 'Tab') {
        // Keep focus inside the dialog: the search input is its only tab stop.
        e.preventDefault();
        inputRef.current?.focus();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, items, active, navigate, onClose]);

  if (!open) return null;

  const activeId = items[active] ? `cp-item-${active}` : undefined;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Quick search"
      className="fixed inset-0 z-50 bg-canvas/70 backdrop-blur-sm flex items-start justify-center pt-[10vh] sm:pt-[12vh] px-3 sm:px-4 animate-fade-in"
      onClick={onClose}
    >
      <div
        className="w-full max-w-xl rounded-xl border border-line-strong bg-surface shadow-pop overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center gap-2.5 px-4 h-12 border-b border-line">
          <Search className="w-4 h-4 text-faint shrink-0" aria-hidden />
          <input
            ref={inputRef}
            type="search"
            value={term}
            onChange={(e) => setTerm(e.target.value)}
            placeholder="Jump to a page, run, PR #, or query (e.g. tpch q09, window)…"
            aria-label="Search pages, runs and queries"
            role="combobox"
            aria-expanded={items.length > 0}
            aria-controls="cp-results"
            aria-activedescendant={activeId}
            aria-autocomplete="list"
            className="flex-1 min-w-0 bg-transparent text-[15px] text-fg placeholder:text-faint focus:outline-none focus-visible:outline-none"
          />
          <kbd className="hidden sm:inline-flex items-center h-5 px-1.5 rounded border border-line bg-raised text-[10px] font-sans font-medium text-muted shrink-0">
            Esc
          </kbd>
        </div>
        <div id="cp-results" role="listbox" aria-label="Results" className="max-h-[min(24rem,60vh)] overflow-y-auto p-1.5">
          {items.length === 0 ? (
            <div className="px-4 py-10 text-center text-sm text-muted">
              No matches for <span className="text-fg font-medium break-all">&quot;{term}&quot;</span>
            </div>
          ) : (
            items.map((it, i) => {
              const Icon = it.icon;
              const isActive = i === active;
              const showGroup = i === 0 || items[i - 1].group !== it.group;
              return (
                <div key={it.id}>
                  {showGroup && (
                    <div className={`px-2.5 pb-1 text-[11px] font-medium text-faint ${i === 0 ? 'pt-1' : 'pt-3'}`} aria-hidden>
                      {it.group}
                    </div>
                  )}
                  <button
                    id={`cp-item-${i}`}
                    type="button"
                    role="option"
                    aria-selected={isActive}
                    tabIndex={-1}
                    onMouseEnter={() => setActive(i)}
                    onClick={() => {
                      navigate(it.to);
                      onClose();
                    }}
                    className={`w-full px-2.5 py-2 rounded-lg text-left flex items-center gap-3 transition-colors duration-150 ${
                      isActive ? 'bg-raised text-fg' : 'text-fg-2'
                    }`}
                  >
                    <span
                      className={`grid place-items-center w-7 h-7 rounded-md ring-1 ring-inset ring-line shrink-0 ${
                        isActive ? 'bg-surface text-accent-text' : 'bg-surface-2 text-muted'
                      }`}
                    >
                      <Icon className="w-3.5 h-3.5" aria-hidden />
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="block text-[13px] font-medium truncate">{it.label}</span>
                      {it.sub && <span className="block text-xs text-faint truncate">{it.sub}</span>}
                    </span>
                    {isActive && <CornerDownLeft className="w-3.5 h-3.5 text-faint shrink-0" aria-hidden />}
                  </button>
                </div>
              );
            })
          )}
        </div>
        <div className="hidden sm:flex items-center gap-4 px-4 h-9 border-t border-line bg-surface-2 text-[11px] text-faint">
          <span className="inline-flex items-center gap-1.5">
            <kbd className="inline-flex items-center h-4.5 px-1 rounded border border-line bg-raised font-sans text-muted">↑</kbd>
            <kbd className="inline-flex items-center h-4.5 px-1 rounded border border-line bg-raised font-sans text-muted">↓</kbd>
            Navigate
          </span>
          <span className="inline-flex items-center gap-1.5">
            <kbd className="inline-flex items-center h-4.5 px-1 rounded border border-line bg-raised font-sans text-muted">Enter</kbd>
            Open
          </span>
          <span className="inline-flex items-center gap-1.5">
            <kbd className="inline-flex items-center h-4.5 px-1 rounded border border-line bg-raised font-sans text-muted">Esc</kbd>
            Close
          </span>
        </div>
      </div>
    </div>
  );
}
