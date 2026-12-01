import { Component, ReactNode } from 'react';
import { BrowserRouter, Link, Routes, Route, useLocation } from 'react-router-dom';
import { AuthProvider } from './auth';
import { Layout } from './components/Layout';
import { ReleasesPage } from './pages/ReleasesPage';
import { CommunityPage } from './pages/CommunityPage';
import { ComparePage } from './pages/ComparePage';
import { RunsPage } from './pages/RunsPage';
import { RunDetailPage } from './pages/RunDetailPage';
import { ExplorePage } from './pages/ExplorePage';
import { BenchmarksPage } from './pages/BenchmarksPage';
import { QueryTimelinePage } from './pages/QueryTimelinePage';
import { RequestPage } from './pages/RequestPage';
import { MyRunsPage } from './pages/MyRunsPage';
import { DocsPage } from './pages/DocsPage';
import { usePageTitle } from './export';

function NotFoundPage() {
  usePageTitle('Not Found');
  return (
    <div className="rounded-2xl border border-slate-800 bg-slate-900/60 p-12 text-center space-y-3">
      <div className="text-4xl font-extrabold text-sky-400 font-mono">404</div>
      <div className="text-lg font-bold text-white">Page not found</div>
      <p className="text-sm text-slate-400 max-w-md mx-auto">
        The benchmark page you requested does not exist or may have been moved.
      </p>
      <div className="pt-2 flex items-center justify-center gap-3">
        <Link to="/" className="px-4 py-2 rounded-lg text-xs font-bold bg-sky-500 text-slate-950 hover:bg-sky-400">
          Back to Releases
        </Link>
        <Link to="/runs" className="px-4 py-2 rounded-lg text-xs font-semibold bg-slate-800 text-slate-200 hover:bg-slate-700">
          Browse Runs
        </Link>
      </div>
    </div>
  );
}

class ErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state: { error: Error | null } = { error: null };
  static getDerivedStateFromError(error: Error) {
    return { error };
  }
  render() {
    if (this.state.error) {
      return (
        <div className="rounded-xl border border-rose-500/30 bg-rose-950/30 p-6 text-sm text-rose-200 space-y-2">
          <div className="font-bold text-rose-300">Something went wrong rendering this view</div>
          <pre className="text-xs text-rose-300/80 whitespace-pre-wrap">{this.state.error.message}</pre>
          <button
            onClick={() => {
              this.setState({ error: null });
              window.location.reload();
            }}
            className="px-3 py-1.5 rounded-lg text-xs font-semibold bg-rose-500/20 border border-rose-500/40 hover:bg-rose-500/30"
          >
            Reload
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}

function RoutedBoundary({ children }: { children: ReactNode }) {
  // A new key per path clears a previous render error when the user navigates elsewhere.
  const { pathname } = useLocation();
  return <ErrorBoundary key={pathname}>{children}</ErrorBoundary>;
}

export function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <Layout>
          <RoutedBoundary>
            <Routes>
              <Route path="/" element={<ReleasesPage />} />
              <Route path="/community" element={<CommunityPage />} />
              <Route path="/compare" element={<ComparePage />} />
              <Route path="/runs" element={<RunsPage />} />
              <Route path="/runs/:runId" element={<RunDetailPage />} />
              <Route path="/u/:token" element={<RunDetailPage />} />
              <Route path="/my-runs" element={<MyRunsPage />} />
              <Route path="/explore" element={<ExplorePage />} />
              <Route path="/benchmarks" element={<BenchmarksPage />} />
              <Route path="/benchmarks/:benchmark" element={<BenchmarksPage />} />
              <Route path="/queries/:benchmark/:query" element={<QueryTimelinePage />} />
              <Route path="/request" element={<RequestPage />} />
              <Route path="/docs" element={<DocsPage />} />
              <Route path="*" element={<NotFoundPage />} />
            </Routes>
          </RoutedBoundary>
        </Layout>
      </AuthProvider>
    </BrowserRouter>
  );
}
