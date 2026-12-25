import { ReactNode, useEffect, useRef, useState } from 'react';
import { NavLink, Link, useLocation } from 'react-router-dom';
import { BarChart3, GitPullRequest, Columns2, List, Search, BookOpen, Database, LogIn, LogOut, Plus, User, Menu, X, ChevronRight } from 'lucide-react';
import { SealLogo } from './SealLogo';
import { CommandPalette } from './CommandPalette';
import { RequestLink } from './RequestLink';
import { useAuth } from '../auth';
import { siteForge } from '../forge';
import { SiteIndex } from '../types';
import { useJson } from '../utils';
import { ThemeToggle } from '../ui/theme';

const NAV = [
  { to: '/', label: 'Releases', icon: BarChart3, end: true, hint: 'Trends from release to release' },
  { to: '/benchmarks', label: 'Benchmarks', icon: Database, hint: 'Suites, tables and queries' },
  { to: '/community', label: 'Community', icon: GitPullRequest, hint: 'Pull request and branch runs' },
  { to: '/compare', label: 'Compare', icon: Columns2, hint: 'Two runs side by side' },
  { to: '/runs', label: 'Runs', icon: List, hint: 'Every published run' },
  { to: '/explore', label: 'Explore', icon: Search, hint: 'Biggest per-query changes' },
  { to: '/docs', label: 'Docs', icon: BookOpen, hint: 'How to run and read benchmarks' },
];

const isMac = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);

export function Layout({ children }: { children: ReactNode }) {
  const [paletteOpen, setPaletteOpen] = useState(false);
  const { data: index } = useJson<SiteIndex | null>('/data/index.json', null);
  const { user, available, provider, loginUrl, logout } = useAuth();
  const forge = siteForge(index);
  const providerName = provider === 'gitlab' ? 'GitLab' : 'GitHub';
  const { pathname, hash } = useLocation();
  const [menuOpen, setMenuOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);
  const menuButtonRef = useRef<HTMLButtonElement>(null);
  // Section of the current page, so nested pages (a run, a query) still highlight their parent in the menu.
  const isActive = (to: string, end?: boolean) =>
    end ? pathname === to : pathname === to || pathname.startsWith(`${to}/`) || (to === '/benchmarks' && pathname.startsWith('/queries'));

  // Reset scroll to top on SPA route transitions (unless navigating to an in-page anchor).
  useEffect(() => {
    if (!hash) window.scrollTo(0, 0);
  }, [pathname, hash]);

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
    // Close when the viewport grows into the desktop layout, where the inline nav takes over.
    const desktop = window.matchMedia('(min-width: 1024px)');
    const onWide = () => desktop.matches && setMenuOpen(false);
    document.addEventListener('pointerdown', onDown);
    document.addEventListener('keydown', onKey);
    desktop.addEventListener('change', onWide);
    menuRef.current?.querySelector<HTMLElement>('a')?.focus({ preventScroll: true });
    // Keep the page behind the open menu from scrolling.
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.removeEventListener('pointerdown', onDown);
      document.removeEventListener('keydown', onKey);
      desktop.removeEventListener('change', onWide);
      document.body.style.overflow = prevOverflow;
    };
  }, [menuOpen]);

  return (
    <div className="min-h-screen flex flex-col bg-canvas text-fg relative">
      <div
        aria-hidden
        className="pointer-events-none fixed inset-x-0 top-0 h-80 -z-0 opacity-75"
        style={{ background: 'var(--ld-hero-glow)' }}
      />
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-[60] focus:px-3 focus:py-2 focus:rounded-lg focus:bg-accent focus:text-on-accent focus:text-sm"
      >
        Skip to content
      </a>
      <header className="sticky top-0 z-40 border-b border-line bg-canvas/85 backdrop-blur-xl backdrop-saturate-150">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 h-14 flex items-center justify-between gap-3">
          <div className="flex items-center gap-2 lg:gap-7 min-w-0">
            <Link to="/" className="flex items-center gap-2.5 shrink-0 rounded-lg group" aria-label="LakeDive Bench home">
              <SealLogo size={26} />
              <span className="flex items-baseline gap-1.5">
                <span className="font-semibold text-[15px] tracking-tight text-fg group-hover:text-accent-text transition-colors">LakeDive</span>
                <span className="hidden min-[360px]:inline text-[11px] font-semibold tracking-wide px-1.5 py-0.5 rounded-md bg-accent/10 text-accent-text ring-1 ring-inset ring-accent/20">Bench</span>
              </span>
            </Link>

            <nav className="hidden lg:flex items-center gap-1" aria-label="Primary">
              {NAV.map(({ to, label, end }) => {
                const active = isActive(to, end);
                return (
                  <NavLink
                    key={to}
                    to={to}
                    end={end}
                    aria-current={active ? 'page' : undefined}
                    className={`relative inline-flex items-center h-8 px-2.5 rounded-lg text-[13px] font-medium whitespace-nowrap transition-colors duration-150 ${
                      active ? 'text-fg bg-raised/90' : 'text-muted hover:text-fg hover:bg-raised/50'
                    }`}
                  >
                    {label}
                    {active && (
                      <span
                        aria-hidden
                        className="absolute inset-x-2.5 -bottom-[13px] h-[2px] rounded-full bg-accent"
                      />
                    )}
                  </NavLink>
                );
              })}
            </nav>
          </div>

          <div className="flex items-center gap-1.5 sm:gap-2 shrink-0">
            <button
              type="button"
              onClick={() => setPaletteOpen(true)}
              className="inline-flex items-center justify-center gap-2 w-9 h-9 sm:w-auto sm:h-8 sm:pl-2.5 sm:pr-1.5 lg:w-8 lg:px-0 xl:w-auto xl:pl-2.5 xl:pr-1.5 rounded-lg text-[13px] text-muted sm:text-faint bg-surface border border-line hover:border-line-strong hover:text-fg transition-colors"
              title={`Quick search (${isMac ? '⌘' : 'Ctrl+'}K)`}
              aria-label="Quick search"
            >
              <Search className="w-4 h-4 sm:w-3.5 sm:h-3.5 shrink-0" />
              <span className="hidden md:inline lg:hidden xl:inline pr-6">Search</span>
              <kbd className="hidden md:inline-flex lg:hidden xl:inline-flex items-center h-5 px-1.5 rounded border border-line bg-raised text-[10px] font-sans text-muted">
                {isMac ? '⌘K' : 'Ctrl K'}
              </kbd>
            </button>
            <div className="hidden md:block">
              <ThemeToggle />
            </div>
            {user ? (
              <div className="hidden sm:inline-flex items-center gap-1 shrink-0">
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
                  <span className="lg:hidden xl:inline">My runs</span>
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
                aria-label="Sign in"
                title={`Sign in with ${providerName} to view your unpublished runs`}
                className="hidden sm:inline-flex items-center gap-1.5 h-8 px-2.5 rounded-lg text-xs font-medium bg-surface border border-line hover:border-line-strong text-fg transition-colors shrink-0"
              >
                <LogIn className="w-3.5 h-3.5 text-muted" />
                <span className="lg:hidden xl:inline">Sign in</span>
              </a>
            ) : null}
            <RequestLink
              className="inline-flex items-center gap-1.5 h-9 sm:h-8 px-3 rounded-lg text-[13px] font-medium bg-accent text-on-accent hover:bg-accent-hover transition-colors shadow-[inset_0_1px_0_rgb(255_255_255/0.25)] whitespace-nowrap shrink-0"
              aria-label="Request a benchmark"
            >
              <Plus className="w-3.5 h-3.5 shrink-0" strokeWidth={2.5} />
              <span>Request</span>
            </RequestLink>
            <button
              ref={menuButtonRef}
              type="button"
              aria-expanded={menuOpen}
              aria-controls="mobile-nav"
              aria-label={menuOpen ? 'Close menu' : 'Open menu'}
              title={menuOpen ? 'Close menu' : 'Menu'}
              onClick={() => setMenuOpen((v) => !v)}
              className={`lg:hidden grid place-items-center w-9 h-9 rounded-lg border transition-colors ${
                menuOpen
                  ? 'bg-raised border-line-strong text-fg'
                  : 'bg-surface border-line text-fg-2 hover:text-fg hover:border-line-strong'
              }`}
            >
              {menuOpen ? <X className="w-[18px] h-[18px]" /> : <Menu className="w-[18px] h-[18px]" />}
            </button>
          </div>
        </div>

        {/* Tablet & mobile: full-height section menu below the header */}
        {menuOpen && (
          <div className="lg:hidden absolute inset-x-0 top-full h-[calc(100dvh-3.5rem)] bg-black/40 backdrop-blur-[2px] animate-fade-in">
            <div
              ref={menuRef}
              id="mobile-nav"
              className="max-h-full overflow-y-auto border-b border-line bg-canvas shadow-pop"
            >
              <nav aria-label="Primary" className="max-w-7xl mx-auto px-3 sm:px-6 pt-3 pb-2 md:pb-4 grid sm:grid-cols-2 gap-1">
                {NAV.map(({ to, label, hint, icon: Icon, end }) => {
                  const active = isActive(to, end);
                  return (
                    <NavLink
                      key={to}
                      to={to}
                      end={end}
                      aria-current={active ? 'page' : undefined}
                      className={`group flex items-center gap-3 min-h-14 px-3 py-2 rounded-xl transition-colors ${
                        active ? 'bg-raised' : 'hover:bg-raised/60'
                      }`}
                    >
                      <span
                        className={`grid place-items-center w-9 h-9 shrink-0 rounded-lg border ${
                          active ? 'bg-accent/10 border-accent/30 text-accent-text' : 'bg-surface border-line text-muted group-hover:text-fg'
                        }`}
                        aria-hidden
                      >
                        <Icon className="w-4 h-4" />
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className="block text-[15px] font-medium text-fg leading-5">{label}</span>
                        <span className="block text-xs text-muted leading-4 truncate">{hint}</span>
                      </span>
                      <ChevronRight className={`w-4 h-4 shrink-0 ${active ? 'text-accent-text' : 'text-faint'}`} aria-hidden />
                    </NavLink>
                  );
                })}
              </nav>
              <div className="md:hidden max-w-7xl mx-auto px-3 sm:px-6 pb-4">
                <div className="border-t border-line pt-3 px-3 flex flex-col gap-3">
                  {user ? (
                    <div className="sm:hidden flex items-center justify-between gap-3">
                      <Link to="/my-runs" className="inline-flex items-center gap-2 min-w-0 text-sm font-medium text-fg">
                        {user.avatar_url ? (
                          <img src={user.avatar_url} alt="" className="w-6 h-6 rounded-full" />
                        ) : (
                          <User className="w-4 h-4 text-accent-text" />
                        )}
                        <span className="truncate">My runs</span>
                        <span className="text-xs text-muted truncate">@{user.login}</span>
                      </Link>
                      <button
                        type="button"
                        onClick={() => logout()}
                        className="inline-flex items-center gap-1.5 h-9 px-3 rounded-lg text-[13px] font-medium bg-surface border border-line hover:border-line-strong text-fg-2 transition-colors"
                      >
                        <LogOut className="w-3.5 h-3.5" />
                        Sign out
                      </button>
                    </div>
                  ) : available ? (
                    <a
                      href={loginUrl(pathname === '/' ? '/my-runs' : pathname)}
                      className="sm:hidden inline-flex items-center justify-center gap-2 h-10 rounded-lg text-sm font-medium bg-surface border border-line hover:border-line-strong text-fg transition-colors"
                    >
                      <LogIn className="w-4 h-4 text-muted" />
                      Sign in with {providerName}
                    </a>
                  ) : null}
                  <div className="md:hidden flex items-center justify-between h-9">
                    <span className="text-sm text-muted">Theme</span>
                    <ThemeToggle />
                  </div>
                </div>
              </div>
            </div>
          </div>
        )}
      </header>

      <main id="main" className="relative z-10 flex-1 max-w-7xl w-full mx-auto px-4 sm:px-6 py-6 sm:py-8 animate-fade-in" key={pathname}>
        {children}
      </main>

      <footer className="relative z-10 border-t border-line mt-16 bg-surface/40">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 py-8 grid gap-6 md:grid-cols-[1fr_auto] text-xs text-muted">
          <div className="max-w-2xl space-y-3">
            <div className="flex items-center gap-2">
              <SealLogo size={18} />
              <span className="font-semibold text-fg">LakeDive</span>
              <span className="text-faint">Open-source analytical engine benchmarks</span>
            </div>
            <p className="leading-relaxed text-faint">
              Results derived from TPC-H, TPC-DS, ClickBench, and SSB are not comparable to audited published results.
              Timings are only directly comparable within the same machine class and profile.
            </p>
          </div>
          <div className="flex flex-col md:items-end gap-3">
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
              <a href="/data/index.json" target="_blank" rel="noreferrer" className="hover:text-fg transition-colors">JSON API</a>
              {forge && (
                <a href={forge.repo_url} target="_blank" rel="noreferrer" className="hover:text-fg transition-colors">{forge.provider === 'gitlab' ? 'GitLab' : 'GitHub'}</a>
              )}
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
