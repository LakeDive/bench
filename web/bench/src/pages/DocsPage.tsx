import { ReactNode, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import {
  ArrowRight,
  BookOpen,
  Bot,
  Check,
  Cloud,
  Copy,
  Database,
  GitBranch,
  Layers,
  Lock,
  ShieldCheck,
  Terminal,
} from 'lucide-react';
import { copyText, usePageTitle } from '../export';
import { PageHeader, SegmentedControl } from '../ui/controls';
import { Arrow } from '../ui/Arrow';

type DocsTab = 'hosted' | 'mcp' | 'onprem';

/* ------------------------------------------------------------------ local building blocks */

const inlineCode = 'font-mono text-[0.92em] px-1 py-px rounded bg-raised text-fg';

function C({ children }: { children: ReactNode }) {
  return <code className={inlineCode}>{children}</code>;
}

function CodeBlock({ code, label }: { code: string; label?: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="min-w-0 rounded-lg bg-surface-2 border border-line overflow-hidden">
      <div className="flex items-center justify-between gap-2 h-9 pl-3.5 pr-1.5 border-b border-line">
        <span className="text-xs text-muted truncate">{label ?? 'Code'}</span>
      <button
        type="button"
        onClick={async () => {
          if (await copyText(code)) {
            setCopied(true);
            setTimeout(() => setCopied(false), 1800);
          }
        }}
        aria-label={copied ? 'Copied' : `Copy ${label ?? 'code'}`}
        title={copied ? 'Copied' : 'Copy'}
        className={`inline-flex items-center justify-center gap-1 h-7 rounded-md border border-line bg-surface text-muted hover:text-fg hover:border-line-strong hover:bg-raised transition-colors duration-150 ${
          copied ? 'px-2 text-[11px] font-medium text-good hover:text-good' : 'w-7'
        }`}
      >
        {copied ? <Check className="w-3.5 h-3.5" aria-hidden /> : <Copy className="w-3.5 h-3.5" aria-hidden />}
        {copied && <span>Copied</span>}
      </button>
      </div>
      <pre className="p-3.5 font-mono text-[12.5px] leading-relaxed text-fg-2 overflow-x-auto whitespace-pre-wrap break-words sm:whitespace-pre">
        <code>{code}</code>
      </pre>
    </div>
  );
}

function Card({ title, icon, description, children, className = '' }: {
  title: ReactNode;
  icon?: ReactNode;
  description?: ReactNode;
  children?: ReactNode;
  className?: string;
}) {
  return (
    <section className={`ld-card p-4 sm:p-5 space-y-3 min-w-0 ${className}`}>
      <div className="space-y-1">
        <h2 className="text-[15px] font-semibold text-fg flex items-center gap-2">
          {icon && <span className="text-muted [&>svg]:w-4 [&>svg]:h-4 shrink-0">{icon}</span>}
          {title}
        </h2>
        {description && <p className="text-[13px] text-muted leading-relaxed">{description}</p>}
      </div>
      {children}
    </section>
  );
}

/** Vertical stepper for a real ordered procedure. */
function Steps({ steps }: { steps: Array<{ title: ReactNode; body: ReactNode }> }) {
  return (
    <ol className="relative">
      {steps.map((s, i) => {
        const last = i === steps.length - 1;
        return (
          <li key={i} className="relative flex gap-3.5 min-w-0">
            <div className="flex flex-col items-center shrink-0">
              <span
                className="grid place-items-center w-6 h-6 rounded-full bg-raised text-fg text-xs font-semibold tabular-nums ring-1 ring-inset ring-line-strong"
                aria-hidden
              >
                {i + 1}
              </span>
              {!last && <span className="w-px flex-1 bg-line-strong my-1" aria-hidden />}
            </div>
            <div className={`min-w-0 flex-1 pt-0.5 ${last ? '' : 'pb-6'}`}>
              <h3 className="text-sm font-semibold text-fg">
                <span className="sr-only">Step {i + 1}: </span>
                {s.title}
              </h3>
              <div className="mt-1 text-[13px] text-muted leading-relaxed space-y-3">{s.body}</div>
            </div>
          </li>
        );
      })}
    </ol>
  );
}

function ToolList({ title, icon, tools, note }: {
  title: string;
  icon: ReactNode;
  tools: Array<[string, string]>;
  note?: ReactNode;
}) {
  return (
    <div className="min-w-0">
      <div className="flex items-center gap-2 mb-2">
        <span className="text-muted [&>svg]:w-3.5 [&>svg]:h-3.5">{icon}</span>
        <h3 className="text-[13px] font-semibold text-fg">{title}</h3>
        {note}
      </div>
      <dl className="rounded-lg border border-line divide-y divide-line overflow-hidden">
        {tools.map(([tool, desc]) => (
          <div key={tool} className="grid grid-cols-1 sm:grid-cols-[minmax(0,15rem)_1fr] gap-x-4 gap-y-0.5 px-3 py-2.5 bg-surface-2">
            <dt className="font-mono text-[12px] text-fg break-all">{tool}</dt>
            <dd className="text-[13px] text-muted" style={{ fontVariantNumeric: 'normal' }}>
              {desc}
            </dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

/* ------------------------------------------------------------------ page */

export function DocsPage() {
  usePageTitle('Docs');
  const [params, setParams] = useSearchParams();
  const rawTab = params.get('tab');
  const tab: DocsTab = rawTab === 'mcp' || rawTab === 'onprem' ? rawTab : 'hosted';
  const setTab = (nextTab: DocsTab) => {
    const next = new URLSearchParams(params);
    if (nextTab === 'hosted') next.delete('tab');
    else next.set('tab', nextTab);
    setParams(next, { replace: true });
  };

  return (
    <div className="space-y-6 max-w-5xl">
      <PageHeader
        icon={<BookOpen />}
        title="Documentation"
        description={
          <>
            Everything you need to benchmark on <C>bench.lakedive.org</C>, connect AI agents via MCP, or deploy
            LakeDive Bench inside an on-prem or air-gapped network.
          </>
        }
      />

      <div className="ld-scroll-x -mx-4 px-4 sm:mx-0 sm:px-0">
        <SegmentedControl<DocsTab>
          ariaLabel="Documentation section"
          value={tab}
          onChange={setTab}
          options={[
            { value: 'hosted', label: 'Hosted', icon: <Cloud className="w-3.5 h-3.5" /> },
            { value: 'mcp', label: 'AI agents (MCP)', icon: <Bot className="w-3.5 h-3.5" /> },
            { value: 'onprem', label: 'On-prem and air-gapped', icon: <ShieldCheck className="w-3.5 h-3.5" /> },
          ]}
        />
      </div>

      {tab === 'hosted' ? (
        <div className="space-y-4">
          <Card title="How hosted benchmarking works">
            <Steps
              steps={[
                {
                  title: 'Open request',
                  body: <p>Fill the GitHub Issue form (or use our GitHub-SSO MCP tool at <C>bench.lakedive.org/mcp</C>).</p>,
                },
                {
                  title: 'Bot validates',
                  body: <p>Checks targets, benchmark, SF, profile, and posts the exact run plan to the issue.</p>,
                },
                {
                  title: 'Starts automatically',
                  body: (
                    <p>
                      On the free GitHub runners (<C>gh-standard</C>, <C>gh-distributed</C>) it starts on its own, a few
                      requests per person at a time. Only <C>colab-highmem</C> waits until a maintainer adds{' '}
                      <C>benchmark: approved</C>. Results are posted back to the issue.
                    </p>
                  ),
                },
                {
                  title: 'Opt-in publish',
                  body: (
                    <p>
                      Only runs with <C>benchmark: publish</C> (added by maintainers) appear on bench.lakedive.org.
                    </p>
                  ),
                },
              ]}
            />
          </Card>

          <Card title="Benchmark options reference">
            <div className="sm:overflow-x-auto sm:-mx-5 sm:px-5">
              <table className="w-full sm:min-w-[640px] text-left text-[13px] block sm:table">
                <thead className="hidden sm:table-header-group text-xs text-muted border-b border-line">
                  <tr>
                    <th scope="col" className="h-9 pr-4 font-medium">Option</th>
                    <th scope="col" className="h-9 pr-4 font-medium">Accepted values</th>
                    <th scope="col" className="h-9 font-medium">Guidance</th>
                  </tr>
                </thead>
                <tbody className="block sm:table-row-group divide-y divide-line align-top">
                  {(
                    [
                      [
                        'Targets',
                        '484, latest, pr:N, pr-base:N, github:owner/repo@ref, image:host/repo:tag',
                        <>Compare PRs against <C>pr-base:N</C>. Custom registry images work with zero build time.</>,
                      ],
                      [
                        'Benchmarks',
                        'tpch, tpcds, clickbench, hierarchy, logistics',
                        <>Standard analytical suites plus recursive planning (<C>hierarchy</C>) and OPA auth (<C>logistics</C>).</>,
                      ],
                      [
                        'Profiles',
                        'gh-standard, gh-distributed, colab-highmem',
                        <><C>gh-standard</C> runs SF1 and SF10 and starts automatically. <C>colab-highmem</C> (50 GB RAM) is for memory-intensive suites and needs approval.</>,
                      ],
                      [
                        'Repetitions',
                        'quick, standard, thorough',
                        <><C>quick</C> (1w/3r) for fast iteration; <C>standard</C> / <C>thorough</C> for publication.</>,
                      ],
                      [
                        'Queries / filter',
                        "all, quick, tag:window, q01,q06, -m 'avg\\s*\\('",
                        <>Target only the queries exercising your change.</>,
                      ],
                      [
                        'Publishing',
                        'Maintainer label: benchmark: publish',
                        <>
                          Opt-in only. Remove any published run anytime with the{' '}
                          <span className="whitespace-nowrap">
                            <C>unpublish</C> workflow
                          </span>{' '}
                          under Actions.
                        </>,
                      ],
                    ] as Array<[string, string, ReactNode]>
                  ).map(([opt, values, guide]) => (
                    <tr key={opt} className="block sm:table-row py-3 sm:py-0 first:pt-0 sm:first:pt-0">
                      <td className="block sm:table-cell sm:py-2.5 pr-4 font-medium text-fg whitespace-nowrap">{opt}</td>
                      <td className="block sm:table-cell pt-1 sm:py-2.5 pr-4 font-mono text-[12px] text-fg-2 sm:max-w-[18rem] break-words">{values}</td>
                      <td className="block sm:table-cell pt-1 sm:py-2.5 text-muted">{guide}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>

          <Card title="Run locally via CLI" icon={<Terminal />}>
            <CodeBlock
              label="CLI commands"
              code={`git clone https://github.com/LakeDive/bench.git && cd bench
uv sync
uv run ldbench stack up                              # SeaweedFS (S3) + Iceberg REST catalog
uv run ldbench dataset build -b tpch --sf 1          # generate + load once
uv run ldbench compare 483 484 -b tpch -q quick -n 3 # compare two releases locally`}
            />
          </Card>
        </div>
      ) : tab === 'mcp' ? (
        <div className="space-y-4">
          <Card
            title="LakeDive MCP server (GitHub and GitLab SSO)"
            icon={<Bot />}
            description={
              <>
                Connect your AI coding agent to <C>https://bench.lakedive.org/mcp</C> (or your own on-prem MCP
                container for GitLab). Every tool needs sign-in: the server follows the MCP authorization spec{' '}
                (<strong className="font-medium text-fg">OAuth 2.1 + PKCE</strong>, discovery and client registration), so
                your client opens the sign-in by itself and you sign in with your own GitHub/GitLab account. Your agent can explore every benchmark and query SQL,
                diagnose query plans and profiling data, inspect{' '}
                <strong className="font-medium text-fg">your own unpublished runs</strong> (strictly scoped to your
                account), and open new benchmark issues under your real identity.
              </>
            }
          >
            <div className="space-y-5 pt-1">
              <ToolList
                title="Benchmarks, queries and SQL catalog"
                icon={<Database />}
                tools={[
                  ['list_benchmarks', 'All suites, intros, layouts and 24 SQL tags.'],
                  ['get_benchmark_details', 'Tables, layouts, subsets, runs and filtered queries.'],
                  ['get_query_details', 'Explanation, tags, canonical SQL and release history.'],
                  ['search_queries_catalog', 'Search all 218 queries by tag, text, or SQL.'],
                ]}
              />
              <ToolList
                title="Published runs, comparisons and diagnostics"
                icon={<Layers />}
                tools={[
                  ['list_published_runs', 'Filter by benchmark, profile, layout, author, PR, search.'],
                  ['list_community_prs', 'Ranked Trino PR and branch performance benchmarks.'],
                  ['get_run_summary', 'Config totals, peak mem, config_diff and executed SQL.'],
                  ['compare_configs', 'Compare any 2 configs plus a per-SQL-tag geomean breakdown.'],
                  ['get_query_plan_diff', 'Fetch and diff Trino EXPLAIN plans for any query.'],
                  ['get_run_profiling', 'Flame graph URLs, top Trino operators and JMX deltas.'],
                  ['explore_query_changes', 'Find largest speedups, regressions and plan diffs.'],
                ]}
              />
              <ToolList
                title="Your unpublished runs and submissions"
                icon={<Lock />}
                note={<span className="text-xs text-faint">GitHub/GitLab SSO</span>}
                tools={[
                  ['list_my_benchmark_requests', 'List your own pending and unpublished runs only.'],
                  ['get_my_benchmark_request', 'Read your own unpublished summary.md and bot feedback.'],
                  ['open_benchmark_issue', 'Open a validated benchmark request under your account.'],
                ]}
              />
            </div>
          </Card>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <Card title="Claude Code">
              <CodeBlock
                label="Claude Code command"
                code={`claude mcp add --transport http lakedive \\
  https://bench.lakedive.org/mcp`}
              />
            </Card>

            <Card title={<span className="min-w-0">VS Code / GitHub Copilot <C>.vscode/mcp.json</C></span>}>
              <CodeBlock
                label="VS Code config"
                code={`{
  "servers": {
    "lakedive": {
      "type": "http",
      "url": "https://bench.lakedive.org/mcp"
    }
  }
}`}
              />
            </Card>

            <Card title={<span className="min-w-0">Cursor <C>.cursor/mcp.json</C></span>}>
              <CodeBlock
                label="Cursor config"
                code={`{
  "mcpServers": {
    "lakedive": {
      "url": "https://bench.lakedive.org/mcp"
    }
  }
}`}
              />
            </Card>

            <Card title={<span className="min-w-0">OpenAI Codex CLI <C>~/.codex/config.toml</C></span>}>
              <CodeBlock
                label="Codex config"
                code={`[mcp_servers.lakedive]
url = "https://bench.lakedive.org/mcp"`}
              />
            </Card>
          </div>

          <Card
            title="Running the MCP server on-prem with GitLab SSO"
            icon={<ShieldCheck />}
            description={
              <>
                The same MCP server runs inside your private network on Node 22 / Docker (<C>mcp/Dockerfile</C>) with{' '}
                <C>PROVIDER=gitlab</C>, authenticating users against your internal GitLab OAuth Application and opening
                issues directly in your internal GitLab project.
              </>
            }
          >
            <CodeBlock
              label="Docker commands"
              code={`docker build -t registry.internal/lakedive/mcp:latest mcp/
docker run -p 8787:8787 \\
  -e PROVIDER=gitlab \\
  -e GITLAB_URL=https://gitlab.internal \\
  -e GITLAB_PROJECT=data/lakedive-bench \\
  -e BENCH_SITE_URL=https://bench.internal.company.com \\
  -e OAUTH_CLIENT_ID=... -e OAUTH_CLIENT_SECRET=... -e TOKEN_SECRET=... \\
  registry.internal/lakedive/mcp:latest`}
            />
          </Card>
        </div>
      ) : (
        <div className="space-y-4">
          <Card
            title="On-prem and air-gapped architecture"
            icon={<Layers />}
            description={
              <>
                Runs 100% inside your private network against any existing Trino cluster and writable catalog (Iceberg,
                Delta, Hive, Hudi). Zero internet access and zero S3 required for TPC-H / TPC-DS.
              </>
            }
          >
            <dl className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-px rounded-lg border border-line bg-line overflow-hidden">
              {(
                [
                  ['Internal registry', <><C>lakedive/runner</C> + <C>lakedive/bench-site</C> + your Trino images</>],
                  ['GitLab / self-hosted runner', <>Auto-discovers Trino topology and runs 1 query at a time (Basic Auth)</>],
                  ['Internal Git repo', <>Stores pure JSON in the <C>results</C> branch (GitLab or GitHub)</>],
                  ['On-prem Bench UI', <>Served via GitLab Pages (SSO) or our Helm chart (~20 MB Nginx)</>],
                ] as Array<[string, ReactNode]>
              ).map(([title, desc]) => (
                <div key={title} className="bg-surface-2 p-3.5 min-w-0">
                  <dt className="text-[13px] font-medium text-fg">{title}</dt>
                  <dd className="text-[13px] text-muted mt-1 leading-relaxed" style={{ fontVariantNumeric: 'normal' }}>
                    {desc}
                  </dd>
                </div>
              ))}
            </dl>
          </Card>

          <Card title="Set up in three steps" icon={<GitBranch />}>
            <Steps
              steps={[
                {
                  title: 'Pull (or mirror) pre-built images: no build needed',
                  body: (
                    <>
                      <p>
                        All LakeDive images are pre-built on GHCR (with Python, <C>lakedive-bench</C> / <C>ldbench</C>,
                        and <C>tpcgen-cli</C> baked in). For air-gapped networks, just mirror them once to your
                        internal registry:
                      </p>
                      <CodeBlock
                        label="Mirror commands"
                        code={`for img in runner bench-site mcp; do
  docker pull ghcr.io/lakedive/$img:latest
  docker tag  ghcr.io/lakedive/$img:latest registry.internal/lakedive/$img:latest
  docker push registry.internal/lakedive/$img:latest
done`}
                      />
                    </>
                  ),
                },
                {
                  title: 'Auto-init your private GitLab or GitHub repo (1 command)',
                  body: (
                    <>
                      <p>
                        Never fork <C>LakeDive/bench</C>. Run <C>init-onprem</C> to scaffold your cluster profile, CI
                        workflow, and issue template automatically for GitLab or GitHub:
                      </p>
                      <CodeBlock
                        label="Init command"
                        code={`docker run --rm -v "$PWD":/work -w /work ghcr.io/lakedive/runner:latest init-onprem \\
  --provider gitlab \\   # or: --provider github
  --profile my-trino --host https://trino.internal:8443 --catalog my_iceberg --user bench`}
                      />
                      <p className="text-fg-2">
                        Push to your internal repo and set CI secrets (<C>TRINO_PASSWORD</C>, <C>GITLAB_TOKEN</C>).
                        Users just open an issue <Arrow /> maintainer adds <C>benchmark: approved</C> <Arrow />{' '}
                        auto-discovers Trino and runs 1 query at a time. Upgrading later is a 1-line image tag bump.
                      </p>
                    </>
                  ),
                },
                {
                  title: 'Deploy UI + MCP together on Kubernetes (1 Helm command)',
                  body: (
                    <>
                      <p>
                        One Helm release deploys both the Bench UI (<C>https://bench.internal.company.com</C>) and the
                        GitLab/GitHub-SSO MCP server (<C>https://bench.internal.company.com/mcp</C>) sharing the same
                        Ingress and OpenShift/K8s CA bundle:
                      </p>
                      <CodeBlock
                        label="Helm command"
                        code={`helm upgrade --install lakedive-bench deploy/helm/lakedive-bench \\
  --namespace lakedive --create-namespace \\
  --set image.repository=registry.internal/lakedive/bench-site \\
  --set ingress.enabled=true --set ingress.hosts[0].host=bench.internal.company.com \\
  --set mcp.enabled=true --set mcp.image.repository=registry.internal/lakedive/mcp \\
  --set caBundle.openshiftInject=true   # OpenShift auto CA (or caBundle.existingConfigMap=<name> on K8s)`}
                      />
                    </>
                  ),
                },
              ]}
            />
            <div className="pt-3 border-t border-line text-[13px] text-muted flex flex-wrap items-center gap-1.5">
              Full guide in the repo:
              <a
                href="https://github.com/LakeDive/bench/blob/main/docs/onprem-airgapped.md"
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 text-accent-text hover:underline font-medium break-all"
              >
                docs/onprem-airgapped.md <ArrowRight className="w-3.5 h-3.5 shrink-0" />
              </a>
            </div>
          </Card>
        </div>
      )}
    </div>
  );
}
