import { ReactNode, useEffect, useRef, useState } from 'react';
import { NavLink, Link, useLocation } from 'react-router-dom';
import {
  ArrowUp,
  BarChart3,
  BookOpen,
  Columns2,
  Database,
  ExternalLink,
  GitPullRequest,
  List,
  LogIn,
  LogOut,
  Menu,
  Plus,
  Search,
  User,
  X,
} from 'lucide-react';
import { SealLogo } from './SealLogo';
import { CommandPalette } from './CommandPalette';
import { useAuth } from '../auth';
import { SiteIndex } from '../types';
import { useJson } from '../utils';
import { ThemeToggle } from '../ui/theme';

const REPO = 'LakeDive/bench';

const NAV = [
  { to: '/', label: 'Releases', hint: 'Trino performance across versions', icon: BarChart3, end: true },
  { to: '/benchmarks', label: 'Benchmarks', hint: 'Suites, tables and query SQL', icon: Database },
  { to: '/community', label: 'Community', hint: 'Pull requests and branches', icon: GitPullRequest },
  { to: '/compare', label: 'Compare', hint: 'Any two configurations side by side', icon: Columns2 },
  { to: '/runs', label: 'Runs', hint: 'Every published run', icon: List },
  { to: '/explore', label: 'Explore', hint: 'Biggest per-query changes', icon: Search },
  { to: '/docs', label: 'Docs', hint: 'How it works, MCP, on-prem', icon: BookOpen },
];

const isMac = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);

const iconButton =
  'grid place-items-center w-9 h-9 lg:w-8 lg:h-8 rounded-lg text-muted bg-surface border border-line hover:border-line-strong hover:text-fg transition-colors';

/** Scroll to the top on page changes; in-page anchors (#trend-…) keep the browser's own scrolling. */
function useScrollToTopOnNavigate(pathname: string, hash: string) {
  const first = useRef(true);
  useEffect(() => {
    if (first.current) {
      first.current = false;
      return;
    }
    if (!hash) window.scrollTo({ top: 0, left: 0, behavior: 'instant' as ScrollBehavior });
  }, [pathname]); // eslint-disable-line react-hooks/exhaustive-deps
}

function BackToTop() {
  const [show, setShow] = useState(false);
  useEffect(() => {
    const on = () => setShow(window.scrollY > window.innerHeight * 1.5);
    on();
    window.addEventListener('scroll', on, { passive: true });
    return () => window.removeEventListener('scroll', on);
  }, []);
  return (
    <button
      type="button"
      onClick={() => window.scrollTo({ top: 0, behavior: 'smooth' })}
      aria-label="Back to top"
      title="Back to top"
      tabIndex={show ? 0 : -1}
      aria-hidden={!show}
      className={`fixed z-30 right-4 bottom-[max(1rem,env(safe-area-inset-bottom))] grid place-items-center w-11 h-11 rounded-full bg-surface text-fg-2 border border-line-strong shadow-pop hover:text-fg transition-all duration-200 ${
        show ? 'opacity-100 translate-y-0' : 'opacity-0 translate-y-2 pointer-events-none'
      }`}
    >
      <ArrowUp className="w-4 h-4" />
    </button>
  );
}

export function Layout({ children }: { children: ReactNode }) {
  const [paletteOpen, setPaletteOpen] = useState(false);
  const { data: index } = useJson<SiteIndex | null>('/data/index.json', null);
  const { user, available, provider, loginUrl, logout } = useAuth();
  const { pathname, hash } = useLocation();
  const [menuOpen, setMenuOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);
  const menuButtonRef = useRef<HTMLButtonElement>(null);
  const providerName = provider === 'gitlab' ? 'GitLab' : 'GitHub';

  useScrollToTopOnNavigate(pathname, hash);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setMenuOpen(false);
        setPaletteOpen((v) => !v);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  // Mobile menu: close on navigation, Escape, or a tap on the backdrop; keep focus inside while open.
  useEffect(() => setMenuOpen(false), [pathname]);
  useEffect(() => {
    if (!menuOpen) return;
    const panel = menuRef.current;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setMenuOpen(false);
        menuButtonRef.current?.focus();
        return;
      }
      if (e.key !== 'Tab' || !panel) return;
      const items = [...panel.querySelectorAll<HTMLElement>('a[href], button:not([disabled]):not([tabindex="-1"])')];
      if (!items.length) return;
      const firstEl = items[0];
      const lastEl = items[items.length - 1];
      if (e.shiftKey && document.activeElement === firstEl) {
        e.preventDefault();
        lastEl.focus();
      } else if (!e.shiftKey && document.activeElement === lastEl) {
        e.preventDefault();
        firstEl.focus();
      }
    };
    // Close if the viewport grows to the desktop layout while the menu is open.
    const mq = window.matchMedia('(min-width: 1024px)');
    const onMq = () => mq.matches && setMenuOpen(false);
    document.addEventListener('keydown', onKey);
    mq.addEventListener('change', onMq);
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    panel?.querySelector<HTMLElement>('[aria-current="page"], a')?.focus({ preventScroll: true });
    return () => {
      document.removeEventListener('keydown', onKey);
      mq.removeEventListener('change', onMq);
      document.body.style.overflow = prevOverflow;
    };
  }, [menuOpen]);

  const closeMenu = () => setMenuOpen(false);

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
          <div className="flex items-center gap-6 min-w-0">
            <Link to="/" className="flex items-center gap-2.5 shrink-0 rounded-lg" aria-label="LakeDive Bench home">
              <SealLogo size={26} />
              <span className="flex items-baseline gap-1.5">
                <span className="font-semibold text-[15px] tracking-tight text-fg">LakeDive</span>
                <span className="hidden min-[360px]:inline text-[15px] font-medium text-faint">Bench</span>
              </span>
            </Link>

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
              // Full search field when there is room (tablet without the inline nav, and wide desktop);
              // an icon button on phones and between lg and xl where the inline nav needs the space.
              className="inline-flex items-center justify-center gap-2 w-9 h-9 lg:w-8 lg:h-8 md:w-auto md:justify-start md:pl-2.5 md:pr-1.5 lg:px-0 lg:justify-center xl:w-auto xl:justify-start xl:pl-2.5 xl:pr-1.5 rounded-lg text-[13px] text-muted md:text-faint bg-surface border border-line hover:border-line-strong hover:text-fg transition-colors"
              title={`Quick search (${isMac ? '⌘' : 'Ctrl+'}K)`}
              aria-label="Quick search"
            >
              <Search className="w-4 h-4 lg:w-3.5 lg:h-3.5 shrink-0" />
              <span className="hidden md:inline lg:hidden xl:inline pr-6">Search</span>
              <kbd className="hidden md:inline-flex lg:hidden xl:inline-flex items-center h-5 px-1.5 rounded border border-line bg-raised text-[10px] font-sans text-muted">
                {isMac ? '⌘K' : 'Ctrl K'}
              </kbd>
            </button>
            <div className="hidden lg:block">
              <ThemeToggle />
            </div>
            {/* Account controls live in the menu below the lg breakpoint. */}
            {user ? (
              <div className="hidden lg:inline-flex items-center gap-1 shrink-0">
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
                <button type="button" onClick={() => logout()} title="Sign out" aria-label="Sign out" className={iconButton}>
                  <LogOut className="w-3.5 h-3.5" />
                </button>
              </div>
            ) : available ? (
              <a
                href={loginUrl(pathname === '/' ? '/my-runs' : pathname)}
                title={`Sign in with ${providerName} to view your unpublished runs`}
                aria-label="Sign in"
                className="hidden lg:inline-flex items-center gap-1.5 h-8 px-2 xl:px-2.5 rounded-lg text-xs font-medium bg-surface border border-line hover:border-line-strong text-fg transition-colors shrink-0"
              >
                <LogIn className="w-3.5 h-3.5 text-muted" />
                <span className="hidden xl:inline">Sign in</span>
              </a>
            ) : null}
            <Link
              to="/request"
              className="inline-flex items-center gap-1.5 h-9 lg:h-8 px-3 rounded-lg text-[13px] font-medium bg-accent text-on-accent hover:bg-accent-hover transition-colors shadow-[inset_0_1px_0_rgb(255_255_255/0.25)] whitespace-nowrap shrink-0"
              aria-label="Request a benchmark"
            >
              <Plus className="w-3.5 h-3.5 shrink-0" strokeWidth={2.5} />
              <span>Request</span>
            </Link>
            <button
              ref={menuButtonRef}
              type="button"
              aria-expanded={menuOpen}
              aria-controls="mobile-nav"
              aria-label={menuOpen ? 'Close menu' : 'Open menu'}
              onClick={() => setMenuOpen((v) => !v)}
              className={`lg:hidden ${iconButton} ${menuOpen ? 'text-fg border-line-strong bg-raised' : 'text-fg-2'}`}
            >
              {menuOpen ? <X className="w-[18px] h-[18px]" /> : <Menu className="w-[18px] h-[18px]" />}
            </button>
          </div>
        </div>
      </header>

      {/* Tablet & mobile menu: a sheet below the header with a dimmed backdrop. */}
      {menuOpen && (
        <div className="lg:hidden fixed inset-x-0 top-14 bottom-0 z-40" role="presentation">
          <div className="absolute inset-0 bg-black/40 backdrop-blur-[2px] animate-fade-in" onClick={closeMenu} aria-hidden />
          <div
            ref={menuRef}
            id="mobile-nav"
            role="dialog"
            aria-modal="true"
            aria-label="Site menu"
            className="relative max-h-full overflow-y-auto overscroll-contain border-b border-line bg-canvas shadow-pop animate-fade-in"
          >
            <div className="max-w-7xl mx-auto px-3 sm:px-6 pt-3 pb-[max(1rem,env(safe-area-inset-bottom))] space-y-3">
              <nav aria-label="Primary" className="grid grid-cols-1 sm:grid-cols-2 gap-1">
                {NAV.map(({ to, label, hint, icon: Icon, end }) => (
                  <NavLink
                    key={to}
                    to={to}
                    end={end}
                    onClick={closeMenu}
                    className={({ isActive }) =>
                      `group flex items-center gap-3 min-h-[52px] px-3 py-2 rounded-xl transition-colors ${
                        isActive ? 'bg-accent/10 ring-1 ring-inset ring-accent/25' : 'hover:bg-raised active:bg-raised'
                      }`
                    }
                  >
                    {({ isActive }) => (
                      <>
                        <span
                          className={`grid place-items-center w-9 h-9 rounded-lg shrink-0 ring-1 ring-inset ${
                            isActive ? 'bg-accent text-on-accent ring-transparent' : 'bg-surface text-muted ring-line group-hover:text-fg'
                          }`}
                        >
                          <Icon className="w-4 h-4" />
                        </span>
                        <span className="min-w-0">
                          <span className={`block text-[15px] font-medium ${isActive ? 'text-accent-text' : 'text-fg'}`}>{label}</span>
                          <span className="block text-xs text-muted truncate">{hint}</span>
                        </span>
                      </>
                    )}
                  </NavLink>
                ))}
              </nav>

              <div className="ld-card divide-y divide-line">
                {user ? (
                  <div className="flex items-center justify-between gap-3 px-3 py-2.5">
                    <Link to="/my-runs" onClick={closeMenu} className="flex items-center gap-2.5 min-w-0 text-sm font-medium text-fg">
                      {user.avatar_url ? (
                        <img src={user.avatar_url} alt="" className="w-7 h-7 rounded-full" />
                      ) : (
                        <span className="grid place-items-center w-7 h-7 rounded-full bg-raised">
                          <User className="w-3.5 h-3.5 text-accent-text" />
                        </span>
                      )}
                      <span className="min-w-0">
                        <span className="block">My runs</span>
                        <span className="block text-xs font-normal text-muted truncate">@{user.login}</span>
                      </span>
                    </Link>
                    <button
                      type="button"
                      onClick={() => {
                        closeMenu();
                        logout();
                      }}
                      className="inline-flex items-center gap-1.5 h-9 px-3 rounded-lg text-[13px] font-medium text-fg-2 border border-line hover:border-line-strong hover:text-fg"
                    >
                      <LogOut className="w-3.5 h-3.5" />
                      Sign out
                    </button>
                  </div>
                ) : available ? (
                  <a
                    href={loginUrl(pathname === '/' ? '/my-runs' : pathname)}
                    className="flex items-center justify-between gap-3 px-3 py-3 text-sm"
                  >
                    <span className="flex items-center gap-2.5 font-medium text-fg">
                      <LogIn className="w-4 h-4 text-muted" />
                      Sign in with {providerName}
                    </span>
                    <span className="text-xs text-muted">See your unpublished runs</span>
                  </a>
                ) : null}
                <div className="flex items-center justify-between gap-3 px-3 py-2.5">
                  <span className="text-sm text-fg-2">Theme</span>
                  <ThemeToggle />
                </div>
                <div className="flex items-center gap-4 px-3 py-3 text-[13px] text-muted">
                  <a href={`https://github.com/${REPO}`} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 hover:text-fg">
                    GitHub <ExternalLink className="w-3 h-3" />
                  </a>
                  <a href="/data/index.json" target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 hover:text-fg">
                    JSON API <ExternalLink className="w-3 h-3" />
                  </a>
                  <a href="https://lakedive.org" className="hover:text-fg">
                    lakedive.org
                  </a>
                </div>
              </div>
            </div>
          </div>
        </div>
      )}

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
              <a href="/data/index.json" target="_blank" rel="noreferrer" className="py-1 hover:text-fg transition-colors">JSON API</a>
              <a href={`https://github.com/${REPO}`} target="_blank" rel="noreferrer" className="py-1 hover:text-fg transition-colors">GitHub</a>
              <a href="https://lakedive.org" className="py-1 hover:text-fg transition-colors">lakedive.org</a>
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
      <BackToTop />
      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} />
    </div>
  );
}
