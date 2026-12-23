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
import { QueryProfilePage } from './pages/QueryProfilePage';
import { RequestPage } from './pages/RequestPage';
import { MyRunsPage } from './pages/MyRunsPage';
import { DocsPage } from './pages/DocsPage';
import { usePageTitle } from './export';
import { ThemeProvider } from './ui/theme';
import { buttonClass } from './ui/controls';

function NotFoundPage() {
  usePageTitle('Not Found');
  return (
    <div className="ld-card px-6 py-16 text-center">
      <div className="text-5xl font-semibold tracking-tight text-faint">404</div>
      <div className="mt-3 text-base font-semibold text-fg">Page not found</div>
      <p className="mt-1 text-sm text-muted max-w-md mx-auto">
        The benchmark page you requested does not exist or may have been moved.
      </p>
      <div className="mt-6 flex items-center justify-center gap-2">
        <Link to="/" className={buttonClass('primary')}>
          Back to releases
        </Link>
        <Link to="/runs" className={buttonClass('secondary')}>
          Browse runs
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
        <div role="alert" className="rounded-xl border border-bad/30 bg-bad/5 p-6 text-sm text-fg space-y-3">
          <div className="font-bold text-bad">Something went wrong rendering this view</div>
          <pre className="text-xs text-bad/80 whitespace-pre-wrap">{this.state.error.message}</pre>
          <button
            onClick={() => {
              this.setState({ error: null });
              window.location.reload();
            }}
            className="px-3 py-1.5 rounded-lg text-xs font-semibold bg-bad/20 border border-bad/40 hover:bg-bad/30"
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
    <ThemeProvider>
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
              <Route path="/runs/:runId/queries/:query" element={<QueryProfilePage />} />
              <Route path="/u/:token" element={<RunDetailPage />} />
              <Route path="/u/:token/queries/:query" element={<QueryProfilePage />} />
              <Route path="/my-runs" element={<MyRunsPage />} />
              <Route path="/explore" element={<ExplorePage />} />
              <Route path="/benchmarks" element={<BenchmarksPage />} />
              <Route path="/benchmarks/:benchmark" element={<BenchmarksPage />} />
              <Route path="/queries/:benchmark/:query" element={<QueryTimelinePage />} />
              <Route path="/request" element={<RequestPage />} />
              <Route path="/docs" element={<DocsPage />} />
              <Route path="/docs/:slug" element={<DocsPage />} />
              <Route path="*" element={<NotFoundPage />} />
            </Routes>
          </RoutedBoundary>
        </Layout>
      </AuthProvider>
    </BrowserRouter>
    </ThemeProvider>
  );
}
