import { ReactNode, useEffect, useRef, useState } from 'react';
import { NavLink, Link, useLocation } from 'react-router-dom';
import { BarChart3, GitPullRequest, Columns2, List, Search, BookOpen, Database, LogIn, LogOut, Plus, User, ChevronDown } from 'lucide-react';
import { SealLogo } from './SealLogo';
import { CommandPalette } from './CommandPalette';
import { useAuth } from '../auth';
import { SiteIndex } from '../types';
import { useJson } from '../utils';
import { ThemeToggle } from '../ui/theme';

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

const isMac = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);

export function Layout({ children }: { children: ReactNode }) {
  const [paletteOpen, setPaletteOpen] = useState(false);
  const { data: index } = useJson<SiteIndex | null>('/data/index.json', null);
  const { user, available, provider, loginUrl, logout } = useAuth();
  const { pathname } = useLocation();
  const [menuOpen, setMenuOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);
  const menuButtonRef = useRef<HTMLButtonElement>(null);
  const current =
    NAV.find((n) => (n.end ? pathname === n.to : pathname === n.to || pathname.startsWith(`${n.to}/`))) ??
    (pathname.startsWith('/queries')
      ? NAV[1]
      : pathname === '/request'
        ? { ...NAV[0], label: 'Request' }
        : pathname === '/my-runs'
          ? { ...NAV[4], label: 'My runs' }
          : null);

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

  // Mobile section menu: close on navigation, Escape, or a click outside.
  useEffect(() => setMenuOpen(false), [pathname]);
  useEffect(() => {
    if (!menuOpen) return;
    const onDown = (e: PointerEvent) => {
      if (!menuRef.current?.contains(e.target as Node) && !menuButtonRef.current?.contains(e.target as Node)) setMenuOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setMenuOpen(false);
        menuButtonRef.current?.focus();
      }
    };
    document.addEventListener('pointerdown', onDown);
    document.addEventListener('keydown', onKey);
    menuRef.current?.querySelector<HTMLElement>('a')?.focus();
    return () => {
      document.removeEventListener('pointerdown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [menuOpen]);

  return (
    <div className="min-h-screen flex flex-col bg-canvas text-fg">
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-[60] focus:px-3 focus:py-2 focus:rounded-lg focus:bg-accent focus:text-on-accent focus:text-sm"
      >
        Skip to content
      </a>
      <header className="sticky top-0 z-40 border-b border-line bg-canvas/80 backdrop-blur-xl backdrop-saturate-150">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 h-14 flex items-center justify-between gap-3">
          <div className="flex items-center gap-2 lg:gap-6 min-w-0">
            <Link to="/" className="flex items-center gap-2.5 shrink-0 rounded-lg" aria-label="LakeDive Bench home">
              <SealLogo size={26} />
              <span className="flex items-baseline gap-1.5">
                <span className="font-semibold text-[15px] tracking-tight text-fg">LakeDive</span>
                <span className="hidden min-[400px]:inline lg:inline text-[15px] font-medium text-faint">Bench</span>
              </span>
            </Link>

            <button
              ref={menuButtonRef}
              type="button"
              aria-expanded={menuOpen}
              aria-controls="mobile-nav"
              onClick={() => setMenuOpen((v) => !v)}
              className="lg:hidden inline-flex items-center gap-1 h-8 pl-2 pr-1.5 rounded-lg text-[13px] font-medium text-fg-2 hover:text-fg hover:bg-raised transition-colors min-w-0"
            >
              <span className="text-line-strong mr-1" aria-hidden>/</span>
              <span className="truncate">{current?.label ?? 'Menu'}</span>
              <ChevronDown className={`w-3.5 h-3.5 text-faint transition-transform duration-150 ${menuOpen ? 'rotate-180' : ''}`} />
            </button>

            <nav className="hidden lg:flex items-center gap-0.5" aria-label="Primary">
              {NAV.map(({ to, label, end }) => (
                <NavLink
                  key={to}
                  to={to}
                  end={end}
                  className={({ isActive }) =>
                    `relative inline-flex items-center h-8 px-2.5 rounded-md text-[13px] font-medium whitespace-nowrap transition-colors duration-150 ${
                      isActive ? 'text-fg bg-raised' : 'text-muted hover:text-fg hover:bg-raised/60'
                    }`
                  }
                >
                  {label}
                </NavLink>
              ))}
            </nav>
          </div>

          <div className="flex items-center gap-1.5 sm:gap-2 shrink-0">
            <button
              type="button"
              onClick={() => setPaletteOpen(true)}
              className="inline-flex items-center gap-2 h-8 pl-2.5 pr-1.5 rounded-lg text-[13px] text-faint bg-surface border border-line hover:border-line-strong hover:text-fg transition-colors"
              title={`Quick search (${isMac ? '⌘' : 'Ctrl+'}K)`}
              aria-label="Quick search"
            >
              <Search className="w-3.5 h-3.5 shrink-0" />
              <span className="hidden md:inline pr-6">Search</span>
              <kbd className="hidden md:inline-flex items-center h-5 px-1.5 rounded border border-line bg-raised text-[10px] font-sans text-muted">
                {isMac ? '⌘K' : 'Ctrl K'}
              </kbd>
            </button>
            <div className="hidden sm:block">
              <ThemeToggle />
            </div>
            {user ? (
              <div className="inline-flex items-center gap-1 shrink-0">
                <Link
                  to="/my-runs"
                  title={`Signed in as @${user.login}. View your unpublished runs`}
                  className="inline-flex items-center gap-1.5 h-8 px-2 rounded-lg text-xs font-medium bg-surface border border-line hover:border-line-strong text-fg transition-colors"
                >
                  {user.avatar_url ? (
                    <img src={user.avatar_url} alt="" className="w-4 h-4 rounded-full" />
                  ) : (
                    <User className="w-3.5 h-3.5 text-accent-text" />
                  )}
                  <span className="hidden xl:inline">My runs</span>
                </Link>
                <button
                  type="button"
                  onClick={() => logout()}
                  title="Sign out"
                  aria-label="Sign out"
                  className="grid place-items-center w-8 h-8 rounded-lg text-muted hover:text-fg bg-surface border border-line hover:border-line-strong transition-colors"
                >
                  <LogOut className="w-3.5 h-3.5" />
                </button>
              </div>
            ) : available ? (
              <a
                href={loginUrl(pathname === '/' ? '/my-runs' : pathname)}
                title={`Sign in with ${provider === 'gitlab' ? 'GitLab' : 'GitHub'} to view your unpublished runs`}
                aria-label="Sign in"
                className="inline-flex items-center gap-1.5 h-8 px-2 sm:px-2.5 rounded-lg text-xs font-medium bg-surface border border-line hover:border-line-strong text-fg transition-colors shrink-0"
              >
                <LogIn className="w-3.5 h-3.5 text-muted" />
                <span className="hidden xl:inline">Sign in</span>
              </a>
            ) : null}
            <Link
              to="/request"
              className="inline-flex items-center gap-1.5 h-8 px-2.5 sm:px-3 rounded-lg text-[13px] font-medium bg-accent text-on-accent hover:bg-accent-hover transition-colors shadow-[inset_0_1px_0_rgb(255_255_255/0.25)] whitespace-nowrap shrink-0"
              aria-label="Request a benchmark"
            >
              <Plus className="w-3.5 h-3.5 shrink-0" strokeWidth={2.5} />
              <span>Request</span>
            </Link>
          </div>
        </div>

        {/* Tablet & mobile: section menu */}
        {menuOpen && (
          <div ref={menuRef} id="mobile-nav" className="lg:hidden border-t border-line bg-canvas/95 backdrop-blur-xl animate-fade-in">
            <nav aria-label="Primary" className="max-w-7xl mx-auto px-3 py-2 grid grid-cols-2 sm:grid-cols-4 gap-1">
              {NAV.map(({ to, label, icon: Icon, end }) => (
                <NavLink
                  key={to}
                  to={to}
                  end={end}
                  className={({ isActive }) =>
                    `flex items-center gap-2.5 h-11 px-3 rounded-lg text-sm font-medium transition-colors ${
                      isActive ? 'bg-raised text-fg' : 'text-fg-2 hover:bg-raised/60 hover:text-fg'
                    }`
                  }
                >
                  <Icon className="w-4 h-4 text-muted" />
                  {label}
                </NavLink>
              ))}
              <div className="flex items-center justify-between h-11 px-3 sm:hidden col-span-2 border-t border-line mt-1 pt-1">
                <span className="text-xs text-muted">Theme</span>
                <ThemeToggle />
              </div>
            </nav>
          </div>
        )}
      </header>

      <main id="main" className="flex-1 max-w-7xl w-full mx-auto px-4 sm:px-6 py-6 sm:py-10 animate-fade-in" key={pathname}>
        {children}
      </main>

      <footer className="border-t border-line mt-16">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 py-8 grid gap-6 md:grid-cols-[1fr_auto] text-xs text-muted">
          <div className="max-w-2xl space-y-3">
            <div className="flex items-center gap-2">
              <SealLogo size={18} />
              <span className="font-semibold text-fg">LakeDive</span>
              <span className="text-faint">Open-source analytical engine benchmarks</span>
            </div>
            <p className="leading-relaxed text-faint">
              Results derived from TPC-H, TPC-DS, and ClickBench are not comparable to audited published results.
              Timings are only directly comparable within the same machine class and profile.
            </p>
          </div>
          <div className="flex flex-col md:items-end gap-3">
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
              <a href="/data/index.json" target="_blank" rel="noreferrer" className="hover:text-fg transition-colors">JSON API</a>
              <a href={`https://github.com/${REPO}`} target="_blank" rel="noreferrer" className="hover:text-fg transition-colors">GitHub</a>
              <a href="https://lakedive.org" className="hover:text-fg transition-colors">lakedive.org</a>
              <div className="sm:hidden">
                <ThemeToggle />
              </div>
            </div>
            {index?.generated_at && (
              <span className="inline-flex items-center gap-1.5 text-faint" title={`Index built at ${index.generated_at}`}>
                <span className="w-1.5 h-1.5 rounded-full bg-good" aria-hidden />
                Updated {index.generated_at.replace('T', ' ').slice(0, 16)} UTC
              </span>
            )}
          </div>
        </div>
      </footer>
      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} />
    </div>
  );
}
