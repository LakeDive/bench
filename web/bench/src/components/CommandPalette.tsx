import { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { BarChart3, BookOpen, Columns2, Database, GitPullRequest, History, List, Search, Sparkles } from 'lucide-react';
import { RunSummary, SiteMeta } from '../types';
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
  { id: 'p-releases', label: 'Releases Overview', sub: 'Official Trino version trends', to: '/', group: 'Pages', icon: BarChart3 },
  { id: 'p-benchmarks', label: 'Benchmarks & Query Catalog', sub: 'What every benchmark and query examines + SQL', to: '/benchmarks', group: 'Pages', icon: Database },
  { id: 'p-community', label: 'Community PRs & Branches', sub: 'Ranked upstream PR benchmarks', to: '/community', group: 'Pages', icon: GitPullRequest },
  { id: 'p-compare', label: 'Compare Configurations', sub: 'Side-by-side run comparison', to: '/compare', group: 'Pages', icon: Columns2 },
  { id: 'p-runs', label: 'All Published Runs', sub: 'Searchable run archive', to: '/runs', group: 'Pages', icon: List },
  { id: 'p-explore', label: 'Explore Queries', sub: 'Largest speedups, regressions & plan diffs', to: '/explore', group: 'Pages', icon: Search },
  { id: 'p-request', label: 'Request a Benchmark', sub: 'Interactive GitHub / CLI / MCP builder', to: '/request', group: 'Pages', icon: Sparkles },
  { id: 'p-docs', label: 'Documentation', sub: 'Hosted, MCP & On-Prem guides', to: '/docs', group: 'Pages', icon: BookOpen },
];

export function CommandPalette({ open, onClose }: { open: boolean; onClose: () => void }) {
  const navigate = useNavigate();
  const [term, setTerm] = useState('');
  const [active, setActive] = useState(0);

  // Lazy load runs & meta only once the palette is opened
  const { data: runs } = useJson<RunSummary[]>(open ? '/data/runs.json' : null, []);
  const { data: meta } = useJson<SiteMeta | null>(open ? '/data/meta.json' : null, null);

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
  }, [term, runs, meta]);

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
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, items, active, navigate, onClose]);

  if (!open) return null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Quick search"
      className="fixed inset-0 z-50 bg-slate-950/75 backdrop-blur-sm flex items-start justify-center pt-[12vh] px-4"
      onClick={onClose}
    >
      <div
        className="w-full max-w-xl rounded-2xl border border-slate-700 bg-slate-900 shadow-2xl overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center gap-2.5 px-4 py-3 border-b border-slate-800">
          <Search className="w-4 h-4 text-sky-400 shrink-0" />
          <input
            type="search"
            autoFocus
            value={term}
            onChange={(e) => setTerm(e.target.value)}
            placeholder="Jump to a page, run, PR #, or query (e.g. tpch q09, window)…"
            className="flex-1 bg-transparent text-sm text-white placeholder:text-slate-500 focus:outline-none"
          />
          <kbd className="px-1.5 py-0.5 rounded bg-slate-800 text-[10px] font-mono text-slate-400">ESC</kbd>
        </div>
        <div className="max-h-96 overflow-y-auto divide-y divide-slate-800/60">
          {items.length === 0 ? (
            <div className="p-8 text-center text-xs text-slate-500">No matches for &quot;{term}&quot;</div>
          ) : (
            items.map((it, i) => {
              const Icon = it.icon;
              return (
                <button
                  key={it.id}
                  id={`cp-item-${i}`}
                  type="button"
                  onMouseEnter={() => setActive(i)}
                  onClick={() => {
                    navigate(it.to);
                    onClose();
                  }}
                  className={`w-full px-4 py-2.5 text-left flex items-center gap-3 transition ${
                    i === active ? 'bg-sky-500/15 text-white' : 'text-slate-300 hover:bg-slate-800/60'
                  }`}
                >
                  <Icon className="w-4 h-4 text-sky-400 shrink-0" />
                  <div className="min-w-0 flex-1">
                    <div className="text-xs font-semibold truncate">{it.label}</div>
                    {it.sub && <div className="text-[11px] text-slate-500 truncate">{it.sub}</div>}
                  </div>
                  <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-800 text-slate-400 shrink-0">{it.group}</span>
                </button>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
}
