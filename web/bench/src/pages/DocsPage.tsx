import { useSearchParams } from 'react-router-dom';
import { BookOpen, Cloud, ShieldCheck, Terminal, GitBranch, Layers, ArrowRight, Bot } from 'lucide-react';
import { usePageTitle } from '../export';

export function DocsPage() {
  usePageTitle('Docs');
  const [params, setParams] = useSearchParams();
  const rawTab = params.get('tab');
  const tab: 'hosted' | 'mcp' | 'onprem' = rawTab === 'mcp' || rawTab === 'onprem' ? rawTab : 'hosted';
  const setTab = (nextTab: 'hosted' | 'mcp' | 'onprem') => {
    const next = new URLSearchParams(params);
    if (nextTab === 'hosted') next.delete('tab');
    else next.set('tab', nextTab);
    setParams(next, { replace: true });
  };

  return (
    <div className="space-y-8 max-w-5xl">
      <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-extrabold text-white flex items-center gap-2.5">
            <BookOpen className="w-6 h-6 text-sky-400" />
            Documentation
          </h1>
          <p className="text-sm text-slate-400 mt-1">
            Everything you need to benchmark on <code className="text-sky-300">bench.lakedive.org</code>, connect AI
            agents via MCP, or deploy LakeDive Bench inside an on-prem / air-gapped network.
          </p>
        </div>

        <div className="inline-flex flex-wrap rounded-xl bg-slate-900 border border-slate-800 p-1 shrink-0 gap-1">
          <button
            onClick={() => setTab('hosted')}
            className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-bold whitespace-nowrap transition ${
              tab === 'hosted' ? 'bg-sky-500 text-slate-950' : 'text-slate-300 hover:text-white'
            }`}
          >
            <Cloud className="w-3.5 h-3.5" /> Hosted
          </button>
          <button
            onClick={() => setTab('mcp')}
            className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-bold whitespace-nowrap transition ${
              tab === 'mcp' ? 'bg-violet-400 text-slate-950' : 'text-slate-300 hover:text-white'
            }`}
          >
            <Bot className="w-3.5 h-3.5" /> AI Agents (MCP)
          </button>
          <button
            onClick={() => setTab('onprem')}
            className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-bold whitespace-nowrap transition ${
              tab === 'onprem' ? 'bg-teal-400 text-slate-950' : 'text-slate-300 hover:text-white'
            }`}
          >
            <ShieldCheck className="w-3.5 h-3.5" /> On-Prem &amp; Air-Gapped
          </button>
        </div>
      </div>

      {tab === 'hosted' ? (
        <div className="space-y-6">
          {/* Hosted flow */}
          <section className="rounded-2xl border border-slate-800 bg-slate-900/70 p-5 space-y-4">
            <h2 className="text-base font-bold text-white">How Hosted Benchmarking Works</h2>
            <div className="grid grid-cols-1 md:grid-cols-4 gap-3 text-xs">
              {[
                { step: '1. Open Request', desc: 'Fill the GitHub Issue form (or use our GitHub-SSO MCP tool at bench.lakedive.org/mcp).' },
                { step: '2. Bot Validates', desc: 'Checks targets, benchmark, SF, profile, and posts exact run plan to the issue.' },
                { step: '3. Maintainer Approves', desc: 'Adding `benchmark: approved` runs the benchmark and posts results back to the issue.' },
                { step: '4. Opt-In Publish', desc: 'Only runs with `benchmark: publish` (added by maintainers) appear on bench.lakedive.org.' },
              ].map((s) => (
                <div key={s.step} className="rounded-xl bg-slate-950/80 border border-slate-800 p-3.5">
                  <div className="font-bold text-sky-300 mb-1">{s.step}</div>
                  <div className="text-slate-400 leading-relaxed">{s.desc}</div>
                </div>
              ))}
            </div>
          </section>

          {/* Options reference */}
          <section className="rounded-2xl border border-slate-800 bg-slate-900/70 p-5 space-y-3">
            <h2 className="text-base font-bold text-white">Benchmark Options Reference</h2>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="text-slate-400 border-b border-slate-800">
                  <tr>
                    <th className="py-2 pr-4">Option</th>
                    <th className="py-2 pr-4">Accepted Values</th>
                    <th className="py-2">Guidance</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70 text-slate-300">
                  <tr>
                    <td className="py-2.5 pr-4 font-semibold text-white">Targets</td>
                    <td className="py-2.5 pr-4 font-mono text-sky-300">484, latest, pr:N, pr-base:N, github:owner/repo@ref, image:host/repo:tag</td>
                    <td className="py-2.5 text-slate-400">Compare PRs against <code>pr-base:N</code>. Custom registry images work with zero build time.</td>
                  </tr>
                  <tr>
                    <td className="py-2.5 pr-4 font-semibold text-white">Benchmarks</td>
                    <td className="py-2.5 pr-4 font-mono text-sky-300">tpch, tpcds, clickbench, hierarchy, logistics</td>
                    <td className="py-2.5 text-slate-400">Standard analytical suites plus recursive planning (<code>hierarchy</code>) and OPA auth (<code>logistics</code>).</td>
                  </tr>
                  <tr>
                    <td className="py-2.5 pr-4 font-semibold text-white">Profiles</td>
                    <td className="py-2.5 pr-4 font-mono text-sky-300">gh-standard, gh-distributed, colab-highmem</td>
                    <td className="py-2.5 text-slate-400">Use <code>colab-highmem</code> (50 GB RAM) for SF10 and memory-intensive suites.</td>
                  </tr>
                  <tr>
                    <td className="py-2.5 pr-4 font-semibold text-white">Repetitions</td>
                    <td className="py-2.5 pr-4 font-mono text-sky-300">quick, standard, thorough</td>
                    <td className="py-2.5 text-slate-400"><code>quick</code> (1w/3r) for fast iteration; <code>standard</code> / <code>thorough</code> for publication.</td>
                  </tr>
                  <tr>
                    <td className="py-2.5 pr-4 font-semibold text-white">Queries / Filter</td>
                    <td className="py-2.5 pr-4 font-mono text-sky-300">all, quick, tag:window, q01,q06, -m &apos;avg\s*\(&apos;</td>
                    <td className="py-2.5 text-slate-400">Target only the queries exercising your change.</td>
                  </tr>
                  <tr>
                    <td className="py-2.5 pr-4 font-semibold text-white">Publishing</td>
                    <td className="py-2.5 pr-4 font-mono text-sky-300">Maintainer label: benchmark: publish</td>
                    <td className="py-2.5 text-slate-400">Opt-in only. Remove any published run anytime via Actions → <code>unpublish</code>.</td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>

          {/* Local CLI */}
          <section className="rounded-2xl border border-slate-800 bg-slate-900/70 p-5 space-y-3">
            <h2 className="text-base font-bold text-white flex items-center gap-2">
              <Terminal className="w-4 h-4 text-sky-400" /> Run Locally via CLI
            </h2>
            <pre className="p-4 rounded-xl bg-slate-950 border border-slate-800 text-xs text-slate-200 overflow-x-auto">{`git clone https://github.com/LakeDive/bench.git && cd bench
uv sync
uv run ldbench stack up                              # SeaweedFS (S3) + Iceberg REST catalog
uv run ldbench dataset build -b tpch --sf 1          # generate + load once
uv run ldbench compare 483 484 -b tpch -q quick -n 3 # compare two releases locally`}</pre>
          </section>
        </div>
      ) : tab === 'mcp' ? (
        <div className="space-y-6">
          <section className="rounded-2xl border border-violet-500/25 bg-slate-900/75 p-5 space-y-3">
            <h2 className="text-base font-bold text-white flex items-center gap-2">
              <Bot className="w-4 h-4 text-violet-300" /> LakeDive MCP Server (GitHub &amp; GitLab SSO)
            </h2>
            <p className="text-xs text-slate-300 leading-relaxed">
              Connect your AI coding agent to <code className="text-violet-300">https://bench.lakedive.org/mcp</code> (or
              your own on-prem MCP container for GitLab). It uses standard <b>OAuth 2.0 + PKCE</b> so you sign in with
              your own GitHub/GitLab account — your agent can explore every benchmark &amp; query SQL, diagnose query plans
              and profiling data, inspect <b>your own unpublished runs</b> (strictly scoped to your account), and open new
              benchmark issues under your real identity.
            </p>
            <div className="space-y-3 pt-1 text-xs">
              <div>
                <div className="text-[11px] font-bold uppercase tracking-wider text-sky-400 mb-1.5">
                  1. Benchmarks, Queries &amp; SQL Catalog
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2">
                  {[
                    ['list_benchmarks', 'All suites, intros, layouts & 24 SQL tags.'],
                    ['get_benchmark_details', 'Tables, layouts, subsets, runs & filtered queries.'],
                    ['get_query_details', 'Explanation, tags, canonical SQL & release history.'],
                    ['search_queries_catalog', 'Search all 218 queries by tag, text, or SQL.'],
                  ].map(([tool, desc]) => (
                    <div key={tool} className="rounded-xl bg-slate-950 border border-slate-800 p-2.5">
                      <div className="font-mono font-bold text-sky-300">{tool}</div>
                      <div className="text-slate-400 mt-0.5">{desc}</div>
                    </div>
                  ))}
                </div>
              </div>

              <div>
                <div className="text-[11px] font-bold uppercase tracking-wider text-teal-400 mb-1.5">
                  2. Published Runs, Comparisons &amp; Diagnostics
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2">
                  {[
                    ['list_published_runs', 'Filter by benchmark, profile, layout, author, PR, search.'],
                    ['list_community_prs', 'Ranked Trino PR & branch performance benchmarks.'],
                    ['get_run_summary', 'Config totals, peak mem, config_diff & executed SQL.'],
                    ['compare_configs', 'Compare any 2 configs + per-SQL-tag geomean breakdown.'],
                    ['get_query_plan_diff', 'Fetch & diff Trino EXPLAIN plans for any query.'],
                    ['get_run_profiling', 'Flame graph URLs, top Trino operators & JMX deltas.'],
                    ['explore_query_changes', 'Find largest speedups, regressions & plan diffs.'],
                  ].map(([tool, desc]) => (
                    <div key={tool} className="rounded-xl bg-slate-950 border border-slate-800 p-2.5">
                      <div className="font-mono font-bold text-teal-300">{tool}</div>
                      <div className="text-slate-400 mt-0.5">{desc}</div>
                    </div>
                  ))}
                </div>
              </div>

              <div>
                <div className="text-[11px] font-bold uppercase tracking-wider text-violet-400 mb-1.5">
                  3. Your Unpublished Runs &amp; Submissions (GitHub/GitLab SSO)
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                  {[
                    ['list_my_benchmark_requests', 'List your own pending & unpublished runs only.'],
                    ['get_my_benchmark_request', 'Read your own unpublished summary.md & bot feedback.'],
                    ['open_benchmark_issue', 'Open a validated benchmark request under your account.'],
                  ].map(([tool, desc]) => (
                    <div key={tool} className="rounded-xl bg-slate-950 border border-violet-500/20 p-2.5">
                      <div className="font-mono font-bold text-violet-300">{tool}</div>
                      <div className="text-slate-400 mt-0.5">{desc}</div>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          </section>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <section className="rounded-2xl border border-slate-800 bg-slate-900/70 p-5 space-y-2.5">
              <h3 className="text-sm font-bold text-white">Claude Code</h3>
              <pre className="p-3.5 rounded-xl bg-slate-950 border border-slate-800 text-xs text-slate-200 overflow-x-auto">{`claude mcp add --transport http lakedive \\
  https://bench.lakedive.org/mcp`}</pre>
            </section>

            <section className="rounded-2xl border border-slate-800 bg-slate-900/70 p-5 space-y-2.5">
              <h3 className="text-sm font-bold text-white">VS Code / GitHub Copilot (<code className="text-sky-300">.vscode/mcp.json</code>)</h3>
              <pre className="p-3.5 rounded-xl bg-slate-950 border border-slate-800 text-xs text-slate-200 overflow-x-auto">{`{
  "servers": {
    "lakedive": {
      "type": "http",
      "url": "https://bench.lakedive.org/mcp"
    }
  }
}`}</pre>
            </section>

            <section className="rounded-2xl border border-slate-800 bg-slate-900/70 p-5 space-y-2.5">
              <h3 className="text-sm font-bold text-white">Cursor (<code className="text-sky-300">.cursor/mcp.json</code>)</h3>
              <pre className="p-3.5 rounded-xl bg-slate-950 border border-slate-800 text-xs text-slate-200 overflow-x-auto">{`{
  "mcpServers": {
    "lakedive": {
      "url": "https://bench.lakedive.org/mcp"
    }
  }
}`}</pre>
            </section>

            <section className="rounded-2xl border border-slate-800 bg-slate-900/70 p-5 space-y-2.5">
              <h3 className="text-sm font-bold text-white">OpenAI Codex CLI (<code className="text-sky-300">~/.codex/config.toml</code>)</h3>
              <pre className="p-3.5 rounded-xl bg-slate-950 border border-slate-800 text-xs text-slate-200 overflow-x-auto">{`[mcp_servers.lakedive]
url = "https://bench.lakedive.org/mcp"`}</pre>
            </section>
          </div>

          <section className="rounded-2xl border border-teal-500/25 bg-slate-900/70 p-5 space-y-3">
            <h2 className="text-base font-bold text-white">Running the MCP Server On-Prem with GitLab SSO</h2>
            <p className="text-xs text-slate-400">
              The same MCP server runs inside your private network on Node 22 / Docker (`mcp/Dockerfile`) with{' '}
              <code>PROVIDER=gitlab</code>, authenticating users against your internal GitLab OAuth Application and
              opening issues directly in your internal GitLab project.
            </p>
            <pre className="p-4 rounded-xl bg-slate-950 border border-slate-800 text-xs text-slate-200 overflow-x-auto">{`docker build -t registry.internal/lakedive/mcp:latest mcp/
docker run -p 8787:8787 \\
  -e PROVIDER=gitlab \\
  -e GITLAB_URL=https://gitlab.internal \\
  -e GITLAB_PROJECT=data/lakedive-bench \\
  -e BENCH_SITE_URL=https://bench.internal.company.com \\
  -e OAUTH_CLIENT_ID=... -e OAUTH_CLIENT_SECRET=... -e TOKEN_SECRET=... \\
  registry.internal/lakedive/mcp:latest`}</pre>
          </section>
        </div>
      ) : (
        <div className="space-y-6">
          {/* Air-gapped architecture diagram */}
          <section className="rounded-2xl border border-teal-500/25 bg-slate-900/75 p-5 space-y-4">
            <h2 className="text-base font-bold text-white flex items-center gap-2">
              <Layers className="w-4 h-4 text-teal-300" /> On-Prem &amp; Air-Gapped Architecture
            </h2>
            <p className="text-xs text-slate-400">
              Runs 100% inside your private network against any existing Trino cluster &amp; writable catalog (Iceberg,
              Delta, Hive, Hudi). Zero internet access and zero S3 required for TPC-H / TPC-DS.
            </p>
            <div className="grid grid-cols-1 md:grid-cols-4 gap-3 items-center text-xs">
              <div className="rounded-xl bg-slate-950 border border-slate-800 p-3.5">
                <div className="font-bold text-sky-300">1. Internal Registry</div>
                <div className="text-slate-400 mt-1"><code>lakedive/runner</code> + <code>lakedive/bench-site</code> + your Trino images</div>
              </div>
              <div className="rounded-xl bg-slate-950 border border-slate-800 p-3.5">
                <div className="font-bold text-teal-300">2. GitLab / Self-Hosted Runner</div>
                <div className="text-slate-400 mt-1">Auto-discovers Trino topology &amp; runs 1 query at a time (Basic Auth)</div>
              </div>
              <div className="rounded-xl bg-slate-950 border border-slate-800 p-3.5">
                <div className="font-bold text-amber-300">3. Internal Git Repo</div>
                <div className="text-slate-400 mt-1">Stores pure JSON in <code>results</code> branch (GitLab or GitHub)</div>
              </div>
              <div className="rounded-xl bg-slate-950 border border-slate-800 p-3.5">
                <div className="font-bold text-purple-300">4. On-Prem Bench UI</div>
                <div className="text-slate-400 mt-1">Served via <b>GitLab Pages</b> (SSO) or our <b>Helm Chart</b> (~20 MB Nginx)</div>
              </div>
            </div>
          </section>

          {/* Step 1: Mirror pre-built images */}
          <section className="rounded-2xl border border-slate-800 bg-slate-900/70 p-5 space-y-3">
            <h2 className="text-base font-bold text-white">1. Pull (or Mirror) Pre-Built Images — No Build Needed</h2>
            <p className="text-xs text-slate-400">
              All LakeDive images are pre-built on GHCR (with Python, <code>lakedive-bench</code> / <code>ldbench</code>, and <code>tpcgen-cli</code>{' '}
              baked in). For air-gapped networks, just mirror them once to your internal registry:
            </p>
            <pre className="p-4 rounded-xl bg-slate-950 border border-slate-800 text-xs text-slate-200 overflow-x-auto">{`for img in runner bench-site mcp; do
  docker pull ghcr.io/lakedive/$img:latest
  docker tag  ghcr.io/lakedive/$img:latest registry.internal/lakedive/$img:latest
  docker push registry.internal/lakedive/$img:latest
done`}</pre>
          </section>

          {/* Step 2: Auto-init GitLab or GitHub repo */}
          <section className="rounded-2xl border border-slate-800 bg-slate-900/70 p-5 space-y-3">
            <h2 className="text-base font-bold text-white">2. Auto-Init Your Private GitLab or GitHub Repo (1 Command)</h2>
            <p className="text-xs text-slate-400">
              Never fork <code>LakeDive/bench</code>. Run <code>init-onprem</code> to scaffold your cluster profile, CI
              workflow, and issue template automatically for <b>GitLab</b> or <b>GitHub</b>:
            </p>
            <pre className="p-4 rounded-xl bg-slate-950 border border-slate-800 text-xs text-slate-200 overflow-x-auto">{`docker run --rm -v "$PWD":/work -w /work ghcr.io/lakedive/runner:latest init-onprem \\
  --provider gitlab \\   # or: --provider github
  --profile my-trino --host https://trino.internal:8443 --catalog my_iceberg --user bench`}</pre>
            <p className="text-xs text-slate-300">
              Push to your internal repo and set CI secrets (<code>TRINO_PASSWORD</code>, <code>GITLAB_TOKEN</code>).
              Users just open an issue → maintainer adds <code>benchmark: approved</code> → auto-discovers Trino &amp;
              runs <b>1 query at a time</b>. Upgrading later is a <b>1-line image tag bump</b>.
            </p>
          </section>

          {/* Step 3: Deploy UI + MCP via Helm */}
          <section className="rounded-2xl border border-slate-800 bg-slate-900/70 p-5 space-y-3">
            <h2 className="text-base font-bold text-white flex items-center gap-2">
              <GitBranch className="w-4 h-4 text-teal-300" /> 3. Deploy UI + MCP Together on Kubernetes (1 Helm Command)
            </h2>
            <p className="text-xs text-slate-400">
              One Helm release deploys <b>both</b> the Bench UI (<code>https://bench.internal.company.com</code>) and
              the GitLab/GitHub-SSO MCP server (<code>https://bench.internal.company.com/mcp</code>) sharing the same
              Ingress and OpenShift/K8s CA bundle:
            </p>
            <pre className="p-4 rounded-xl bg-slate-950 border border-slate-800 text-xs text-slate-200 overflow-x-auto">{`helm upgrade --install lakedive-bench deploy/helm/lakedive-bench \\
  --namespace lakedive --create-namespace \\
  --set image.repository=registry.internal/lakedive/bench-site \\
  --set ingress.enabled=true --set ingress.hosts[0].host=bench.internal.company.com \\
  --set mcp.enabled=true --set mcp.image.repository=registry.internal/lakedive/mcp \\
  --set caBundle.openshiftInject=true   # OpenShift auto CA (or caBundle.existingConfigMap=<name> on K8s)`}</pre>
            <div className="pt-1 text-xs text-slate-400 flex items-center gap-1.5">
              Full guide in the repo:
              <a
                href="https://github.com/LakeDive/bench/blob/main/docs/onprem-airgapped.md"
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 text-sky-400 hover:underline font-medium"
              >
                docs/onprem-airgapped.md <ArrowRight className="w-3 h-3" />
              </a>
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
