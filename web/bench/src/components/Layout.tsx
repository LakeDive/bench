import { ReactNode, useEffect, useState } from 'react';
import { NavLink, Link, useLocation } from 'react-router-dom';
import { BarChart3, GitPullRequest, Columns2, List, Search, BookOpen, Database, LogIn, LogOut, Sparkles, User } from 'lucide-react';
import { SealLogo } from './SealLogo';
import { CommandPalette } from './CommandPalette';
import { useAuth } from '../auth';
import { SiteIndex } from '../types';
import { useJson } from '../utils';

const REPO = 'LakeDive/bench';

const NAV = [
  { to: '/', label: 'Releases', icon: BarChart3, end: true },
  { to: '/benchmarks', label: 'Benchmarks', icon: Database },
  { to: '/community', label: 'Community', icon: GitPullRequest },
  { to: '/compare', label: 'Compare', icon: Columns2 },
  { to: '/runs', label: 'Runs', icon: List },
  { to: '/explore', label: 'Explore', icon: Search },
  { to: '/docs', label: 'Docs', icon: BookOpen },
];

export function Layout({ children }: { children: ReactNode }) {
  const [paletteOpen, setPaletteOpen] = useState(false);
  const { data: index } = useJson<SiteIndex | null>('/data/index.json', null);
  const { user, available, provider, loginUrl, logout } = useAuth();
  const { pathname } = useLocation();

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setPaletteOpen((v) => !v);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);
  return (
    <div className="min-h-screen flex flex-col bg-slate-950 text-slate-100">
      <header className="sticky top-0 z-40 border-b border-sky-400/15 bg-slate-950/85 backdrop-blur-xl">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 h-16 flex items-center justify-between gap-3">
          <div className="flex items-center gap-4 shrink-0">
            <Link to="/" className="flex items-center gap-2 group shrink-0">
              <SealLogo size={32} />
              <div className="leading-tight">
                <div className="flex items-center gap-1.5">
                  <span className="font-extrabold text-sm sm:text-base tracking-tight text-white group-hover:text-sky-300 transition">
                    LakeDive
                  </span>
                  <span className="text-[10px] sm:text-[11px] font-semibold px-1.5 py-0.5 rounded-md bg-sky-500/15 text-sky-300 border border-sky-400/20">
                    Bench
                  </span>
                </div>
              </div>
            </Link>

            <nav className="hidden lg:flex items-center gap-0.5">
              {NAV.map(({ to, label, icon: Icon, end }) => (
                <NavLink
                  key={to}
                  to={to}
                  end={end}
                  className={({ isActive }) =>
                    `inline-flex items-center gap-1.5 px-2 xl:px-2.5 py-1.5 rounded-lg text-[13px] font-medium whitespace-nowrap shrink-0 transition ${
                      isActive
                        ? 'bg-sky-500/20 text-sky-200 border border-sky-400/25'
                        : 'text-slate-300 hover:text-white hover:bg-white/5'
                    }`
                  }
                >
                  <Icon className="w-3.5 h-3.5 opacity-80 shrink-0" />
                  {label}
                </NavLink>
              ))}
            </nav>
          </div>

          <div className="flex items-center gap-1.5 sm:gap-2 shrink-0">
            <button
              type="button"
              onClick={() => setPaletteOpen(true)}
              className="inline-flex items-center gap-1.5 px-2 py-1.5 rounded-lg text-xs text-slate-400 hover:text-white bg-slate-900/90 border border-slate-800 hover:border-sky-500/40 transition shrink-0"
              title="Quick search (⌘K / Ctrl+K)"
              aria-label="Quick search"
            >
              <Search className="w-3.5 h-3.5 shrink-0" />
              <kbd className="hidden xl:inline px-1 py-0.5 rounded bg-slate-800 text-[10px] font-mono text-slate-400">⌘K</kbd>
            </button>
            {user ? (
              <div className="inline-flex items-center gap-1 shrink-0">
                <Link
                  to="/my-runs"
                  title={`Signed in as @${user.login} — view your unpublished runs`}
                  className="inline-flex items-center gap-1.5 px-2 py-1.5 rounded-lg text-xs font-semibold bg-slate-900 border border-slate-800 hover:border-sky-500/40 text-slate-200 transition"
                >
                  {user.avatar_url ? (
                    <img src={user.avatar_url} alt={user.login} className="w-4 h-4 rounded-full" />
                  ) : (
                    <User className="w-3.5 h-3.5 text-sky-400" />
                  )}
                  <span className="hidden xl:inline">My Runs</span>
                </Link>
                <button
                  type="button"
                  onClick={() => logout()}
                  title="Sign out"
                  aria-label="Sign out"
                  className="p-1.5 rounded-lg text-slate-400 hover:text-white bg-slate-900 border border-slate-800 hover:border-slate-600 transition"
                >
                  <LogOut className="w-3.5 h-3.5" />
                </button>
              </div>
            ) : available ? (
              <a
                href={loginUrl(pathname === '/' ? '/my-runs' : pathname)}
                title={`Sign in with ${provider === 'gitlab' ? 'GitLab' : 'GitHub'} to view your unpublished runs`}
                className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs font-semibold bg-slate-900 border border-slate-800 hover:border-sky-500/40 text-slate-200 transition shrink-0"
              >
                <LogIn className="w-3.5 h-3.5 text-sky-400" />
                <span className="hidden xl:inline">Sign in</span>
              </a>
            ) : null}
            <Link
              to="/request"
              className="inline-flex items-center gap-1.5 px-3 py-1.5 sm:py-2 rounded-lg text-xs font-bold bg-gradient-to-r from-sky-400 to-teal-300 text-slate-950 hover:brightness-110 transition shadow-lg shadow-sky-500/20 whitespace-nowrap shrink-0"
            >
              <Sparkles className="w-3.5 h-3.5 shrink-0" />
              <span className="hidden sm:inline">Request</span>
            </Link>
          </div>
        </div>

        {/* Tablet & Mobile nav */}
        <div className="lg:hidden border-t border-slate-800/80 px-3 py-2 flex flex-wrap gap-1">
          {NAV.map(({ to, label, end }) => (
            <NavLink
              key={to}
              to={to}
              end={end}
              className={({ isActive }) =>
                `px-2.5 py-1 rounded-md text-xs font-medium whitespace-nowrap ${
                  isActive ? 'bg-sky-500/20 text-sky-200' : 'text-slate-400 hover:text-slate-200'
                }`
              }
            >
              {label}
            </NavLink>
          ))}
        </div>
      </header>

      <main className="flex-1 max-w-7xl w-full mx-auto px-4 sm:px-6 py-8">{children}</main>

      <footer className="border-t border-slate-800/80 bg-slate-950/60 mt-12">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 py-6 flex flex-col sm:flex-row justify-between gap-4 text-xs text-slate-400">
          <div className="max-w-2xl">
            <span className="font-semibold text-slate-200">LakeDive</span> · Open-source analytical engine benchmarks.
            Results derived from TPC-H, TPC-DS, and ClickBench are not comparable to audited published results.
            Timings are only directly comparable within the same machine class and profile.
          </div>
          <div className="flex flex-wrap items-center gap-3 whitespace-nowrap">
            {index?.generated_at && (
              <>
                <span className="text-slate-500" title={`Index built at ${index.generated_at}`}>
                  Updated {index.generated_at.replace('T', ' ').slice(0, 16)} UTC
                </span>
                <span>·</span>
              </>
            )}
            <a href="/data/index.json" target="_blank" rel="noreferrer" className="hover:text-sky-300">JSON API</a>
            <span>·</span>
            <a href={`https://github.com/${REPO}`} target="_blank" rel="noreferrer" className="hover:text-sky-300">GitHub</a>
            <span>·</span>
            <a href="https://lakedive.org" className="hover:text-sky-300">lakedive.org</a>
          </div>
        </div>
      </footer>
      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} />
    </div>
  );
}
