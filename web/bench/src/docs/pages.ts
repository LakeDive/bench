import gettingStarted from '../../../../docs/getting-started.md?raw';
import aiAgents from '../../../../docs/ai-agents.md?raw';
import howTo from '../../../../docs/how-to.md?raw';
import install from '../../../../docs/install.md?raw';
import profiles from '../../../../docs/profiles.md?raw';
import upgrade from '../../../../docs/upgrade.md?raw';

/** One page of the docs site: a markdown file of the repository's docs/ folder. */
export interface DocPage {
  slug: string;
  file: string;
  label: string;
  source: string;
}

export interface DocGroup {
  title: string;
  pages: DocPage[];
}

export const DOC_GROUPS: DocGroup[] = [
  {
    title: 'Use bench.lakedive.org',
    pages: [
      { slug: 'getting-started', file: 'getting-started.md', label: 'Request a benchmark', source: gettingStarted },
      { slug: 'ai-agents', file: 'ai-agents.md', label: 'AI agents (MCP)', source: aiAgents },
      { slug: 'how-to', file: 'how-to.md', label: 'Every option', source: howTo },
    ],
  },
  {
    title: 'Run it in your network',
    pages: [
      { slug: 'install', file: 'install.md', label: 'Install', source: install },
      { slug: 'profiles', file: 'profiles.md', label: 'Add a profile', source: profiles },
      { slug: 'upgrade', file: 'upgrade.md', label: 'Upgrade', source: upgrade },
    ],
  },
];

export const DOC_PAGES: DocPage[] = DOC_GROUPS.flatMap((g) => g.pages);
export const DEFAULT_DOC = 'getting-started';

/** The page a docs file name opens, also for files that moved into another page. */
const MOVED: Record<string, string> = {
  'onprem.md': 'install',
  'airgapped.md': 'install',
  'onprem-airgapped.md': 'install',
};
export function pageOfFile(file: string): string | undefined {
  return DOC_PAGES.find((p) => p.file === file)?.slug ?? MOVED[file];
}

/** Old `/docs?tab=` links. */
export const LEGACY_TABS: Record<string, string> = {
  hosted: 'getting-started',
  mcp: 'ai-agents',
  profiles: 'profiles',
  onprem: 'install',
  airgapped: 'install',
  airgap: 'install',
  upgrade: 'upgrade',
};
