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

type DocsTab = 'hosted' | 'mcp' | 'profiles' | 'onprem' | 'airgapped' | 'upgrade';
const TABS: DocsTab[] = ['hosted', 'mcp', 'profiles', 'onprem', 'airgapped', 'upgrade'];

/** The release the commands use (from package.json, set by vite.config.ts). */
declare const __LAKEDIVE_VERSION__: string;
const VERSION = __LAKEDIVE_VERSION__;
const REPO_DOCS = 'https://github.com/LakeDive/bench/blob/main/docs/';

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

/** Link to the full guide in the repository, at the end of a tab. */
function GuideLink({ file }: { file: string }) {
  return (
    <p className="text-[13px] text-muted flex flex-wrap items-center gap-1.5">
      Full guide in the repository:
      <a
        href={`${REPO_DOCS}${file}`}
        target="_blank"
        rel="noreferrer"
        className="inline-flex items-center gap-1 text-accent-text hover:underline font-medium break-all"
      >
        docs/{file} <ArrowRight className="w-3.5 h-3.5 shrink-0" />
      </a>
    </p>
  );
}

/* ------------------------------------------------------------------ page */

export function DocsPage() {
  usePageTitle('Docs');
  const [params, setParams] = useSearchParams();
  const rawTab = params.get('tab');
  const tab: DocsTab = TABS.includes(rawTab as DocsTab) ? (rawTab as DocsTab) : rawTab === 'airgap' ? 'airgapped' : 'hosted';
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
            Benchmark on <C>bench.lakedive.org</C>, connect AI agents via MCP, add profiles, or run LakeDive Bench
            inside your own network: on-prem, air-gapped, and upgrades.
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
            { value: 'profiles', label: 'Profiles', icon: <Layers className="w-3.5 h-3.5" /> },
            { value: 'onprem', label: 'On-prem', icon: <GitBranch className="w-3.5 h-3.5" /> },
            { value: 'airgapped', label: 'Air-gapped', icon: <ShieldCheck className="w-3.5 h-3.5" /> },
            { value: 'upgrade', label: 'Upgrade', icon: <ArrowRight className="w-3.5 h-3.5" /> },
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
                The same server runs in your network from the pre-built <C>mcp</C> image with <C>PROVIDER=gitlab</C>:
                people sign in with your GitLab and it opens issues in your project. On Kubernetes the Helm chart runs it
                next to the site (On-prem tab); on a single host:
              </>
            }
          >
            <CodeBlock
              label="Docker command"
              code={`docker run -p 8787:8787 \\
  -e PROVIDER=gitlab \\
  -e GITLAB_URL=https://gitlab.internal \\
  -e GITLAB_PROJECT=data/lakedive-onprem \\
  -e BENCH_SITE_URL=https://bench.internal.company.com \\
  -e OAUTH_CLIENT_ID=... -e OAUTH_CLIENT_SECRET=... -e TOKEN_SECRET=... \\
  registry.internal/lakedive/mcp:${VERSION}`}
            />
          </Card>
        </div>
      ) : tab === 'profiles' ? (
        <div className="space-y-4">
          <Card
            title="What a profile is"
            icon={<Layers />}
            description={
              <>
                A request can only pick names someone reviewed: small YAML files called profiles. Nobody types Trino
                properties, worker counts or memory into a request.
              </>
            }
          >
            <ToolList
              title="Kinds of profile"
              icon={<Database />}
              tools={[
                ['clusters/<name>.yaml', 'Where Trino runs (a cluster ldbench starts, or your existing one), memory, scale factors.'],
                ['presets.yaml', 'Warmups, measured runs and rounds per query: quick, standard, thorough.'],
                ['variants/<name>.yaml', 'Sets of Trino settings every target runs with, compared side by side.'],
                ['access/<name>.yaml', 'How Trino checks access: opa, opa-batched.'],
                ['load/<name>.yaml', 'Load tests: concurrent users and duration per level.'],
              ]}
            />
            <p className="text-[13px] text-muted leading-relaxed">
              Hosted: <C>src/ldbench/profiles/</C> in the repository, added by pull request. On-prem: <C>profiles/</C>{' '}
              in your own repository; the CI sets <C>LDBENCH_PROFILES_DIR</C> and ldbench adds your files to the
              built-in ones, so upgrades never conflict.
            </p>
          </Card>

          <Card title="Add your Trino cluster (on-prem)" icon={<GitBranch />}>
            <Steps
              steps={[
                {
                  title: (
                    <>
                      Create <C>profiles/clusters/&lt;name&gt;.yaml</C>
                    </>
                  ),
                  body: (
                    <>
                      <p>The file name and <C>name:</C> must match.</p>
                      <CodeBlock
                        label="profiles/clusters/prod-staging.yaml"
                        code={`name: prod-staging
title: Staging Trino cluster
status: available                  # requests can use it
runner: onprem-runner              # GitHub runner label; GitLab ignores it
cluster:
  type: external                   # your existing cluster
  url: https://trino-staging.internal:8443
  catalog: iceberg                 # a writable catalog
  user: ldbench
  password_env: TRINO_PASSWORD     # the CI variable with the password
resources: {}
scale_factors: {tpch: [1, 10, 100], tpcds: [1, 10, 100]}
max_targets: 1
load: {max_users: 32}              # optional: load tests up to 32 users`}
                      />
                    </>
                  ),
                },
                {
                  title: 'Add its name to the issue template',
                  body: (
                    <p>
                      Under <em>Cluster profile</em> in <C>.gitlab/issue_templates/benchmark.md</C>, so people can pick it.
                    </p>
                  ),
                },
                {
                  title: 'Check, commit and push',
                  body: (
                    <CodeBlock
                      label="Check the profiles"
                      code={`docker run --rm -v "$PWD":/work -w /work -e LDBENCH_PROFILES_DIR=/work/profiles \\
  registry.internal/lakedive/runner:${VERSION} profiles list
git add profiles && git commit -m "Add prod-staging profile" && git push`}
                    />
                  ),
                },
              ]}
            />
          </Card>

          <Card
            title="Several Trino users"
            icon={<Lock />}
            description={
              <>
                A profile runs as one user (<C>user</C> and <C>password_env</C>). For several users, add one profile per
                user, each with its own masked CI variable, for example <C>staging-etl</C> with{' '}
                <C>TRINO_ETL_PASSWORD</C> and <C>staging-bi</C> with <C>TRINO_BI_PASSWORD</C>. A request picks the user
                by picking the profile.
              </>
            }
          >
            <p className="text-[13px] text-muted leading-relaxed">
              The passwords are read by the CI job, not by Kubernetes. To take them from Vault, use GitLab's{' '}
              <C>secrets:</C> keyword with <C>file: false</C>. Replaying the cluster's own traffic needs one user that may
              impersonate others, not a password per user.
            </p>
            <CodeBlock
              label=".gitlab-ci.yml (your additions)"
              code={`issue-bot:
  id_tokens:
    LDBENCH_ID_TOKEN: {aud: lakedive-bench-progress}
    VAULT_ID_TOKEN: {aud: https://vault.internal}
  secrets:
    TRINO_ETL_PASSWORD:
      vault: trino/etl/password@kv
      file: false`}
            />
          </Card>

          <Card title="Add a settings variant" icon={<Terminal />}>
            <CodeBlock
              label="profiles/variants/dynamic-filtering.yaml"
              code={`title: Dynamic filtering on and off
description: Runs every target with its defaults and with dynamic filtering disabled.
variants:
  - name: default
  - name: no-dynamic-filtering
    session: {enable_dynamic_filtering: false}   # on an existing cluster only session: applies`}
            />
            <p className="text-[13px] text-muted leading-relaxed">
              Presets, access control and load tests work the same way: copy a built-in file and change it. For the
              hosted service, also add the name to the workflow, the issue form and the MCP server, run{' '}
              <C>ldbench profiles check</C>, and open a pull request.
            </p>
          </Card>
          <GuideLink file="profiles.md" />
        </div>
      ) : tab === 'onprem' ? (
        <div className="space-y-4">
          <Card
            title="What runs where"
            icon={<Layers />}
            description={
              <>
                People open a GitLab issue, a maintainer approves it, your GitLab Runner measures your Trino cluster, and
                the results appear on your own site and MCP server. You never fork or build anything. No internet? Do
                the Air-gapped tab first.
              </>
            }
          >
            <dl className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-px rounded-lg border border-line bg-line overflow-hidden">
              {(
                [
                  ['Issue bot', <><C>runner</C> image in a scheduled job: reads issues, runs approved ones</>],
                  ['Results', <>JSON files on the <C>results</C> branch of your project</>],
                  ['Site', <><C>bench-site</C> image on GitLab Pages or Kubernetes</>],
                  ['MCP server', <><C>mcp</C> image on Kubernetes, with GitLab sign-in</>],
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
            <p className="text-[13px] text-muted leading-relaxed">
              You need a Trino cluster with a user, a writable catalog and the built-in <C>tpch</C> and <C>tpcds</C>{' '}
              catalogs, a GitLab project and a GitLab Runner that reaches Trino and your registry.{' '}
              <C>registry.internal/lakedive</C> below is wherever your GitLab pulls the images from.
            </p>
          </Card>

          <Card title="Set up in five steps" icon={<GitBranch />}>
            <Steps
              steps={[
                {
                  title: 'Create your internal repository (one command)',
                  body: (
                    <>
                      <p>Writes your first cluster profile, the CI file and the issue template.</p>
                      <CodeBlock
                        label="init-onprem"
                        code={`mkdir lakedive-onprem && cd lakedive-onprem && git init -b main
docker run --rm -v "$PWD":/work -w /work registry.internal/lakedive/runner:${VERSION} init-onprem \\
  --provider gitlab --registry registry.internal/lakedive --version ${VERSION} \\
  --profile my-trino --host https://trino.internal:8443 --catalog iceberg --user ldbench
git add . && git commit -m "LakeDive Bench on-prem"
git remote add origin https://gitlab.internal/data/lakedive-onprem.git && git push -u origin main`}
                      />
                    </>
                  ),
                },
                {
                  title: 'Add the CI/CD variables (masked)',
                  body: (
                    <ToolList
                      title="Settings → CI/CD → Variables"
                      icon={<Lock />}
                      tools={[
                        ['GITLAB_TOKEN', 'Project access token, role Developer, scopes api and write_repository.'],
                        ['TRINO_PASSWORD', 'Password of the Trino user in your profile (one variable per user).'],
                        ['RESULTS_REPO_URL', 'https://oauth2:<token>@gitlab.internal/data/lakedive-onprem.git'],
                        ['BENCH_SITE_URL', 'https://bench.internal.company.com'],
                        ['LDBENCH_CA_BUNDLE', 'Optional: your internal CA bundle.'],
                        ['LDBENCH_PROGRESS_SERVER', 'Optional: your MCP server URL, for live progress.'],
                      ]}
                    />
                  ),
                },
                {
                  title: 'Add two pipeline schedules on main',
                  body: (
                    <ToolList
                      title="Build → Pipeline schedules"
                      icon={<Terminal />}
                      tools={[
                        ['*/2 * * * *', 'Issue bot. No variables.'],
                        ['*/15 * * * *', 'Site data. Variable LAKEDIVE_JOB = site.'],
                      ]}
                    />
                  ),
                },
                {
                  title: 'Try it',
                  body: (
                    <p>
                      Open an issue with the <C>benchmark</C> template; the bot comments within two minutes. A member
                      with Developer access adds <C>benchmark: approved</C> <Arrow /> the run starts, one query at a time{' '}
                      <Arrow /> the bot posts the summary. <C>benchmark: publish</C> also lists it on your site.
                    </p>
                  ),
                },
                {
                  title: 'Site and MCP server',
                  body: (
                    <>
                      <p>
                        <strong className="font-medium text-fg">GitLab Pages:</strong> nothing more, the site schedule
                        publishes it (Pages needs its own domain).{' '}
                        <strong className="font-medium text-fg">Kubernetes or OpenShift:</strong> keep the chart and your
                        values in your repository, and install:
                      </p>
                      <CodeBlock
                        label="Chart and install"
                        code={`VERSION=${VERSION}
mkdir -p charts && rm -rf charts/lakedive-bench
curl -fsSL https://github.com/LakeDive/bench/archive/refs/tags/$VERSION.tar.gz \\
  | tar xz --strip-components=3 -C charts "bench-\${VERSION#v}/deploy/helm/lakedive-bench"

helm upgrade --install lakedive-bench charts/lakedive-bench \\
  -n lakedive --create-namespace -f values-internal.yaml`}
                      />
                      <CodeBlock
                        label="values-internal.yaml"
                        code={`image:
  repository: registry.internal/lakedive/bench-site-data   # bench-site + your site data
  tag: latest
  pullPolicy: Always
ingress:
  enabled: true
  hosts:
    - host: bench.internal.company.com
      paths: [{path: /, pathType: Prefix}]
caBundle:
  openshiftInject: true            # Kubernetes: existingConfigMap: <your CA ConfigMap>
mcp:
  enabled: true
  image: {repository: registry.internal/lakedive/mcp, tag: ${VERSION}}
  provider: gitlab
  gitlabUrl: https://gitlab.internal
  gitlabProject: data/lakedive-onprem
  benchSiteUrl: https://bench.internal.company.com
  existingSecret: lakedive-mcp-secrets   # OAUTH_CLIENT_ID, OAUTH_CLIENT_SECRET, TOKEN_SECRET
  externalSecret:                        # optional: External Secrets Operator fills it
    enabled: true
    secretStoreRef: {kind: ClusterSecretStore, name: vault}
    dataFrom:
      - extract: {key: lakedive/mcp}`}
                      />
                      <p>
                        The MCP sign-in is a GitLab OAuth application with redirect URI{' '}
                        <C>https://bench.internal.company.com/callback</C> and scopes <C>api read_user</C>. The site image
                        with your data is two lines on top of <C>bench-site</C>, built in your CI; the full guide shows it.
                      </p>
                    </>
                  ),
                },
              ]}
            />
          </Card>
          <GuideLink file="onprem.md" />
        </div>
      ) : tab === 'airgapped' ? (
        <div className="space-y-4">
          <Card
            title="Move the images into a network without internet"
            icon={<ShieldCheck />}
            description={
              <>
                Pull and save outside, carry two files in, load and push them to your private registry. Then follow the
                On-prem tab with <C>--registry registry.internal/lakedive</C>. Nothing is built, and nothing reaches the
                internet at run time.
              </>
            }
          >
            <Steps
              steps={[
                {
                  title: 'Outside: pull and save',
                  body: (
                    <CodeBlock
                      label="On a machine with internet"
                      code={`VERSION=${VERSION}
for name in runner bench-site mcp; do
  docker pull ghcr.io/lakedive/$name:$VERSION
done
docker save -o lakedive-$VERSION-images.tar \\
  ghcr.io/lakedive/runner:$VERSION ghcr.io/lakedive/bench-site:$VERSION ghcr.io/lakedive/mcp:$VERSION
curl -fsSL -o lakedive-$VERSION-source.tar.gz \\
  https://github.com/LakeDive/bench/archive/refs/tags/$VERSION.tar.gz   # the Helm chart
sha256sum lakedive-$VERSION-* > lakedive-$VERSION.sha256`}
                    />
                  ),
                },
                {
                  title: 'Carry the files in and check them',
                  body: <CodeBlock label="Inside" code={`sha256sum -c lakedive-${VERSION}.sha256`} />,
                },
                {
                  title: 'Inside: load, tag and push to your registry',
                  body: (
                    <CodeBlock
                      label="Inside"
                      code={`VERSION=${VERSION}
REGISTRY=registry.internal/lakedive
docker load -i lakedive-$VERSION-images.tar
for name in runner bench-site mcp; do
  docker tag  ghcr.io/lakedive/$name:$VERSION $REGISTRY/$name:$VERSION
  docker push $REGISTRY/$name:$VERSION
done`}
                    />
                  ),
                },
                {
                  title: 'Inside: unpack the Helm chart (Kubernetes only)',
                  body: (
                    <CodeBlock
                      label="In your internal repository"
                      code={`mkdir -p charts && rm -rf charts/lakedive-bench
tar xzf lakedive-${VERSION}-source.tar.gz --strip-components=3 -C charts \\
  "bench-${VERSION.slice(1)}/deploy/helm/lakedive-bench"`}
                    />
                  ),
                },
              ]}
            />
            <p className="pt-3 border-t border-line text-[13px] text-muted leading-relaxed">
              Without internet, use TPC-H, TPC-DS, hierarchy or logistics (ClickBench downloads its data). Profiles that
              start their own Trino (<C>cluster.type: docker</C>) also need the Trino, SeaweedFS, Iceberg REST and OPA
              images; the guide lists them.
            </p>
          </Card>
          <GuideLink file="airgapped.md" />
        </div>
      ) : (
        <div className="space-y-4">
          <Card
            title="Upgrading an on-prem install"
            icon={<Cloud />}
            description={
              <>
                Two changes in your internal repository: the version line, and on Kubernetes the chart folder. Your
                profiles, values and CI variables stay as they are.
              </>
            }
          >
            <Steps
              steps={[
                {
                  title: 'Images: change the version',
                  body: (
                    <>
                      <CodeBlock label=".gitlab-ci.yml" code={`variables:\n  LAKEDIVE_VERSION: "v0.3.0"`} />
                      <p>
                        On Kubernetes also <C>mcp.image.tag</C> in <C>values-internal.yaml</C> and the <C>FROM</C> line
                        of your site image. Air-gapped: first move the new images in, as in the Air-gapped tab.
                      </p>
                    </>
                  ),
                },
                {
                  title: 'Chart (Kubernetes only): replace the folder',
                  body: (
                    <CodeBlock
                      label="With internet"
                      code={`VERSION=v0.3.0
rm -rf charts/lakedive-bench
curl -fsSL https://github.com/LakeDive/bench/archive/refs/tags/$VERSION.tar.gz \\
  | tar xz --strip-components=3 -C charts "bench-\${VERSION#v}/deploy/helm/lakedive-bench"
# air-gapped: tar xzf lakedive-$VERSION-source.tar.gz with the same arguments`}
                    />
                  ),
                },
                {
                  title: 'Commit, push and deploy',
                  body: (
                    <CodeBlock
                      label="Deploy"
                      code={`git add .gitlab-ci.yml values-internal.yaml charts
git commit -m "LakeDive v0.3.0" && git push
helm upgrade lakedive-bench charts/lakedive-bench -n lakedive -f values-internal.yaml`}
                    />
                  ),
                },
              ]}
            />
            <p className="pt-3 border-t border-line text-[13px] text-muted leading-relaxed">
              Going back is the same with the previous version. Results are plain files on the <C>results</C> branch,
              so an upgrade never touches them.
            </p>
          </Card>
          <GuideLink file="upgrade.md" />
        </div>
      )}
    </div>
  );
}
