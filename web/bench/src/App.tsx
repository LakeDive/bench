import { Component, ReactNode } from 'react';
import { BrowserRouter, Routes, Route } from 'react-router-dom';
import { Layout } from './components/Layout';
import { ReleasesPage } from './pages/ReleasesPage';
import { CommunityPage } from './pages/CommunityPage';
import { ComparePage } from './pages/ComparePage';
import { RunsPage } from './pages/RunsPage';
import { RunDetailPage } from './pages/RunDetailPage';
import { ExplorePage } from './pages/ExplorePage';
import { DocsPage } from './pages/DocsPage';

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

export function App() {
  return (
    <BrowserRouter>
      <Layout>
        <ErrorBoundary>
          <Routes>
            <Route path="/" element={<ReleasesPage />} />
            <Route path="/community" element={<CommunityPage />} />
            <Route path="/compare" element={<ComparePage />} />
            <Route path="/runs" element={<RunsPage />} />
            <Route path="/runs/:runId" element={<RunDetailPage />} />
            <Route path="/explore" element={<ExplorePage />} />
            <Route path="/docs" element={<DocsPage />} />
          </Routes>
        </ErrorBoundary>
      </Layout>
    </BrowserRouter>
  );
}
