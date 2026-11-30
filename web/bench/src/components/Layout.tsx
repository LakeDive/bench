import { ReactNode } from 'react';
import { NavLink, Link } from 'react-router-dom';
import { BarChart3, GitPullRequest, Columns2, List, Search, BookOpen, ExternalLink, Sparkles } from 'lucide-react';
import { SealLogo } from './SealLogo';

const REPO = 'LakeDive/bench';

const NAV = [
  { to: '/', label: 'Releases', icon: BarChart3, end: true },
  { to: '/community', label: 'Community', icon: GitPullRequest },
  { to: '/compare', label: 'Compare', icon: Columns2 },
  { to: '/runs', label: 'Runs', icon: List },
  { to: '/explore', label: 'Explore', icon: Search },
  { to: '/docs', label: 'Docs', icon: BookOpen },
];

export function Layout({ children }: { children: ReactNode }) {
  return (
    <div className="min-h-screen flex flex-col bg-slate-950 text-slate-100">
      <header className="sticky top-0 z-40 border-b border-sky-400/15 bg-slate-950/85 backdrop-blur-xl">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 h-16 flex items-center justify-between gap-4">
          <div className="flex items-center gap-6 min-w-0">
            <Link to="/" className="flex items-center gap-2.5 group shrink-0">
              <SealLogo size={34} />
              <div className="leading-tight">
                <div className="flex items-center gap-1.5">
                  <span className="font-extrabold text-base tracking-tight text-white group-hover:text-sky-300 transition">
                    LakeDive
                  </span>
                  <span className="text-[11px] font-semibold px-1.5 py-0.5 rounded-md bg-sky-500/15 text-sky-300 border border-sky-400/20">
                    Bench
                  </span>
                </div>
              </div>
            </Link>

            <nav className="hidden md:flex items-center gap-1 shrink-0">
              {NAV.map(({ to, label, icon: Icon, end }) => (
                <NavLink
                  key={to}
                  to={to}
                  end={end}
                  className={({ isActive }) =>
                    `inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-sm font-medium whitespace-nowrap shrink-0 transition ${
                      isActive
                        ? 'bg-sky-500/20 text-sky-200 border border-sky-400/25'
                        : 'text-slate-300 hover:text-white hover:bg-white/5'
                    }`
                  }
                >
                  <Icon className="w-4 h-4 opacity-80 shrink-0" />
                  {label}
                </NavLink>
              ))}
            </nav>
          </div>

          <div className="flex items-center gap-2.5 shrink-0">
            <a
              href="https://lakedive.org"
              className="hidden sm:inline-flex items-center gap-1 text-xs font-medium text-slate-400 hover:text-sky-300 px-2.5 py-1.5 rounded-lg hover:bg-white/5 transition"
            >
              lakedive.org
              <ExternalLink className="w-3.5 h-3.5" />
            </a>
            <a
              href={`https://github.com/${REPO}/issues/new?template=benchmark.yml`}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs sm:text-sm font-bold bg-gradient-to-r from-sky-400 to-teal-300 text-slate-950 hover:brightness-110 transition shadow-lg shadow-sky-500/20"
            >
              <Sparkles className="w-3.5 h-3.5" />
              Request Benchmark
            </a>
          </div>
        </div>

        {/* Mobile nav */}
        <div className="md:hidden border-t border-slate-800/80 px-3 py-2 flex gap-1 overflow-x-auto">
          {NAV.map(({ to, label, end }) => (
            <NavLink
              key={to}
              to={to}
              end={end}
              className={({ isActive }) =>
                `px-3 py-1 rounded-md text-xs font-medium whitespace-nowrap ${
                  isActive ? 'bg-sky-500/20 text-sky-200' : 'text-slate-400'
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
          <div className="flex items-center gap-3 whitespace-nowrap">
            <a href="/data/index.json" target="_blank" rel="noreferrer" className="hover:text-sky-300">JSON API</a>
            <span>·</span>
            <a href={`https://github.com/${REPO}`} target="_blank" rel="noreferrer" className="hover:text-sky-300">GitHub</a>
            <span>·</span>
            <a href="https://lakedive.org" className="hover:text-sky-300">lakedive.org</a>
          </div>
        </div>
      </footer>
    </div>
  );
}
