# Contributing to LakeDive bench

Thanks for helping. LakeDive bench (`ldbench`) runs analytical benchmarks against Trino builds on Apache Iceberg
and publishes the results on [bench.lakedive.org](https://bench.lakedive.org). See the [README](README.md) for
what it does and [GOVERNANCE.md](GOVERNANCE.md) for the principles behind it.

## Ways to contribute

- **Benchmark a change.** You don't need to change this repository: open a
  [benchmark request](https://github.com/LakeDive/bench/issues/new?template=benchmark.yml) or a
  [JMH request](https://github.com/LakeDive/bench/issues/new?template=jmh.yml). Requests on the free GitHub runner
  start automatically. The [user guide](docs/how-to.md) explains every field.
- **Report a bug or ask for a feature** with the issue forms.
- **Propose a cluster profile, preset, variant or access control profile** (`src/ldbench/profiles/`). These are
  the only choices requests can make, so they are added by pull request and reviewed.
- **Add a benchmark, a query override or a feature** by pull request.

## Pull requests

`main` is protected. Every change, from anyone, goes through a pull request; nobody pushes to `main`.

1. Fork the repository (or branch, if you have write access) from an up-to-date `main`.
2. Set up and run the checks:

   ```bash
   uv sync --extra dev
   uv run ruff check src scripts tests
   uv run pytest -q
   uv run ldbench profiles check
   uv run python scripts/make_docs.py      # after benchmark changes; commit docs/benchmarks.md
   ```

   For query or benchmark changes also run `uv run ldbench check-sql -b <benchmark> -t latest` (also with
   `--engine duckdb` and `--engine datafusion`), and a real run as described in
   [AGENTS.md](AGENTS.md#running-locally-without-touching-shared-state).
3. Keep one topic per pull request and leave unrelated code alone.
4. Describe what changed, why, and how you verified it. Say what you did not test.
5. CI must pass (`lint` and all `sql-check` jobs). A maintainer reviews and merges with squash.

## Rules that keep results honest

- Canonical queries are never edited to make an engine pass; an engine that cannot run a query gets an override
  file with a `-- reason:` line.
- Requests only pick reviewed names. Nobody passes Trino properties, worker counts or shell text through a request.
- Untrusted input (workflow inputs, issue text, results from runs) never reaches a shell unvalidated; in
  workflows, pass inputs through `env:`, never `${{ inputs.* }}` in `run:`.
- Code from forks runs only in jobs with a read-only token and no secrets.
- Layouts or settings that are not a published setup say so (`basis:`, a comment on `overrides:`).

The details, the repository map and known pitfalls are in [AGENTS.md](AGENTS.md).

## Security

Report vulnerabilities privately to `security@lakedive.org`, not in a public issue.

## License

By contributing you agree that your contribution is licensed under the [Apache License 2.0](LICENSE).
