import type { Forge, SiteIndex } from './types';

/** The repository this site belongs to: LakeDive/bench on bench.lakedive.org, the install's own one elsewhere. null for
 * a private site without one: it shows results, links to no repository and offers no requests.
 * Links to the project itself (docs, source) do not come from here. */
export function siteForge(index: SiteIndex | null | undefined): Forge | null {
  const f = index?.forge;
  if (f === null) return null;
  if (f?.repo_url) return f;
  return { provider: f?.provider || 'github', repo_url: `https://github.com/${index?.repo || 'LakeDive/bench'}` };
}

/** Where a new run is requested: a new issue, or the workflow page of an install without an issue bot. */
export function newRequestUrl(f: Forge): string {
  if (f.run_workflow) return f.run_workflow;
  if (f.new_issue) return f.new_issue;
  return f.provider === 'gitlab'
    ? `${f.repo_url}/-/issues/new?issuable_template=benchmark`
    : `${f.repo_url}/issues/new?template=benchmark.yml`;
}

export function issueUrl(f: Forge, issue: number | string): string {
  return f.provider === 'gitlab' ? `${f.repo_url}/-/issues/${issue}` : `${f.repo_url}/issues/${issue}`;
}
