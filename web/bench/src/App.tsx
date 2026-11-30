import { BrowserRouter, Routes, Route } from 'react-router-dom';
import { Layout } from './components/Layout';
import { ReleasesPage } from './pages/ReleasesPage';
import { CommunityPage } from './pages/CommunityPage';
import { ComparePage } from './pages/ComparePage';
import { RunsPage } from './pages/RunsPage';
import { RunDetailPage } from './pages/RunDetailPage';
import { ExplorePage } from './pages/ExplorePage';
import { DocsPage } from './pages/DocsPage';

export function App() {
  return (
    <BrowserRouter>
      <Layout>
        <Routes>
          <Route path="/" element={<ReleasesPage />} />
          <Route path="/community" element={<CommunityPage />} />
          <Route path="/compare" element={<ComparePage />} />
          <Route path="/runs" element={<RunsPage />} />
          <Route path="/runs/:runId" element={<RunDetailPage />} />
          <Route path="/explore" element={<ExplorePage />} />
          <Route path="/docs" element={<DocsPage />} />
        </Routes>
      </Layout>
    </BrowserRouter>
  );
}
