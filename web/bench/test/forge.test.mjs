// Where the site links for requests. Run with `npm test`.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { newRequestUrl, siteForge } from '../src/forge.ts';

test('a private site without a repository links nowhere, not to the public project', () => {
  assert.equal(siteForge({ repo: null, forge: null }), null);
});

test('every other site links to its own repository, or to the project', () => {
  const own = { provider: 'github', repo_url: 'https://github.com/acme/bench', new_issue: null, run_workflow: 'https://github.com/acme/bench/actions/workflows/benchmark.yml' };
  assert.equal(siteForge({ forge: own }), own);
  assert.equal(newRequestUrl(own), own.run_workflow);
  for (const index of [null, undefined, { repo: 'LakeDive/bench' }]) {
    assert.equal(siteForge(index).repo_url, 'https://github.com/LakeDive/bench');
  }
});
