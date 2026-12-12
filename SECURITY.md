# Security policy

## Reporting a vulnerability

Please report security problems privately, not in a public issue or pull request.

Use GitHub's private vulnerability reporting: open the repository's **Security** tab and choose
**Report a vulnerability**. Only the maintainers see the report.

Include what you found, how to reproduce it, and what an attacker could do with it. We will work out a fix and a
disclosure date with you.

## Scope

In scope:

- The `ldbench` package, its CLI and the GitHub and GitLab automation in this repository, in particular anything
  that lets a benchmark request run code or reach secrets it should not (see principle 4 in
  [GOVERNANCE.md](GOVERNANCE.md)).
- The LakeDive MCP server in `mcp/`.
- The results site at https://bench.lakedive.org.

Out of scope: vulnerabilities in Trino, Iceberg or other upstream projects. Report those to their own projects.

## Supported versions

LakeDive Bench has no releases yet. Fixes go to `main`.
