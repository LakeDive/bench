"""ldbench command line."""

from __future__ import annotations

import json
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import click
import yaml

from . import (
    __version__,
    benchmarks,
    command_cluster,
    dataset,
    login,
    profiles,
    report,
    runconfig,
    site,
    stack,
    util,
)
from . import prepare as prepare_mod
from .engines import get as get_engine
from .engines.base import PULLED_SPEC
from .engines.trino import target as trino_target


@click.group()
@click.option("-v", "--verbose", is_flag=True, help="Debug logging.")
def main(verbose: bool) -> None:
    """Benchmark query engines on shared Iceberg tables with TPC-H / TPC-DS derived workloads."""
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")


# ---------------------------------------------------------------- stack
@main.group("stack")
def stack_cmd() -> None:
    """Shared storage + Iceberg REST catalog."""


@stack_cmd.command("up")
def stack_up() -> None:
    stack.up()


@stack_cmd.command("down")
def stack_down() -> None:
    stack.down()


@stack_cmd.command("export")
@click.argument("path", type=click.Path(path_type=Path))
def stack_export(path: Path) -> None:
    """Save all built datasets (storage + catalog state) to a tar file."""
    stack.export_state(path)


@stack_cmd.command("import")
@click.argument("path", type=click.Path(exists=True, path_type=Path))
def stack_import(path: Path) -> None:
    """Restore datasets saved with `stack export`."""
    stack.import_state(path)


# ---------------------------------------------------------------- datasets
@main.group("dataset")
def dataset_cmd() -> None:
    """Build benchmark datasets once into the shared Iceberg catalog."""


@dataset_cmd.command("build")
@click.option("--benchmark", "-b", default="tpch", show_default=True)
@click.option("--sf", default="1", show_default=True, help="Scale factor.")
@click.option("--layout", "-l", default=None, help="Validated layout (default: the benchmark's default).")
@click.option("--loader", default=dataset.DEFAULT_LOADER, show_default=True, help="Trino target that writes the tables.")
@click.option("--loader-memory", default="10g", show_default=True)
@click.option("--force", is_flag=True, help="Rebuild even if the dataset exists.")
@click.option("--keep-raw", is_flag=True, help="Keep the generated Parquet files.")
@click.option("--cluster", "cluster_file", type=click.Path(exists=True), default=None,
              help="YAML with a cluster section of type command: the loader runs there (default: docker here).")
@click.option("--offline", is_flag=True,
              help="Forbid downloads (or set LDBENCH_OFFLINE=1); stop if a required image or tool is missing.")
def dataset_build(benchmark, sf, layout, loader, loader_memory, force, keep_raw, cluster_file, offline) -> None:
    cluster = None
    if cluster_file:
        cluster = yaml.safe_load(Path(cluster_file).read_text())
        cluster = cluster.get("cluster", cluster)
        if cluster.get("type") not in ("command", "kubernetes"):
            raise click.UsageError("--cluster takes a cluster of type command or kubernetes")
    try:
        dataset.check_loader_memory({"memory": loader_memory}, cluster)
    except ValueError as e:
        raise click.ClickException(str(e)) from e
    with util.offline_mode(True if offline else util.is_offline()):
        if cluster and cluster["type"] == "kubernetes":
            from . import kube

            kube.prepare(cluster)
        with command_cluster.guard([cluster]):
            try:
                m = dataset.build(benchmark, sf, layout, loader=loader, force=force, keep_raw=keep_raw,
                                  resources={"memory": loader_memory}, cluster=cluster)
            except (ValueError, util.OfflineError) as e:
                raise click.ClickException(str(e)) from e
    if command_cluster.failed():
        raise TeardownFailed(f"{m['id']} is built")
    click.echo(f"{m['id']}: {sum(t['rows'] for t in m['tables'].values()):,} rows")


@dataset_cmd.command("list")
def dataset_list() -> None:
    for m in dataset.list_manifests():
        size = sum(t["data_bytes"] or 0 for t in m["tables"].values()) / 1e6
        click.echo(f"{m['id']:40s} {m['benchmark']} SF{m['scale_factor']} layout={m['layout']['name']} "
                   f"{size:.0f} MB loader=Trino {m['loader']['version']} built {m['built_at']}")


@main.group("benchmarks")
def benchmarks_cmd() -> None:
    """Built-in benchmarks and benchmark plugins installed next to ldbench."""


@benchmarks_cmd.command("list")
def benchmarks_list() -> None:
    """Every benchmark, where it comes from, its dataset and queries (loads the installed plugins)."""
    for b in benchmarks.listing():
        detail = b["error"] or (
            f"{b['queries']} queries, scale factors {', '.join(b['scale_factors'])}"
            + (f", dataset {b['dataset']}" if b.get("dataset") else "")
            + f"  ({b['title']})"
        )
        click.echo(f"{b['name']:15s} {b['origin']:30s} {detail}")


@main.command("layouts")
@click.option("--benchmark", "-b", default=None)
def layouts(benchmark) -> None:
    """Show the validated table layouts and their sources."""
    for name in [benchmark] if benchmark else benchmarks.available():
        b = benchmarks.load(name)
        click.echo(f"{b.title}  (scale factors: {', '.join(b.scale_factors())})")
        for lay in b.layouts.values():
            default = " (default)" if lay.name == b.default_layout else ""
            click.echo(f"  {lay.name}{default}  validated={lay.validated}  analyze={lay.analyze}")
            for t, tl in lay.tables.items():
                click.echo(f"      {t}: {tl.as_dict()}")
            for s in lay.sources:
                click.echo(f"      source: {s['name']} <{s['url']}>")


# ---------------------------------------------------------------- images (private registries, air-gapped)
def _needed_images(trino: str) -> list[tuple[str, str]]:
    """(source on the internet, reference ldbench uses with the current settings) of every image a run can need."""
    from . import dataset, stack, storageproxy
    from .engines.trino import OPA_IMAGE
    from .engines.trino import target as tgt

    out = [("chrislusf/seaweedfs:4.55", stack.SEAWEEDFS_IMAGE),
           ("apache/iceberg-rest-fixture:1.10.1", stack.REST_CATALOG_IMAGE),
           ("openpolicyagent/opa:1.5.1", OPA_IMAGE),
           (storageproxy.TAG, storageproxy.IMAGE)]
    releases = [x.strip() for x in trino.split(",") if x.strip()]
    if dataset.DEFAULT_LOADER not in releases:
        releases.append(dataset.DEFAULT_LOADER)   # writes every dataset
    for n in releases:
        out.append((f"trinodb/trino:{n}", f"{tgt.OFFICIAL_IMAGE}:{n}"))
    return out


@main.group("images")
def images_cmd() -> None:
    """Images a run pulls, for private registries and air-gapped networks (LDBENCH_IMAGE_REGISTRY)."""


@images_cmd.command("list")
@click.option("--trino", default="", help="Trino releases to include, e.g. 483,484 (the dataset loader always is).")
def images_list(trino) -> None:
    """Every image ldbench can pull (stack, OPA, storage proxy, Trino releases) and the reference it uses with the current
    LDBENCH_IMAGE_REGISTRY / LDBENCH_*_IMAGE settings. The LakeDive image itself is not listed (docs/install.md)."""
    for source, used in _needed_images(trino):
        click.echo(f"{source:45s} -> {used}")


@images_cmd.command("mirror")
@click.option("--to", "prefix", required=True, help="Registry prefix, e.g. registry.internal/mirror.")
@click.option("--trino", required=True, help="Trino releases to copy, e.g. 483,484.")
@click.option("--dry-run", is_flag=True, help="Print the docker commands instead of running them.")
def images_mirror(prefix, trino, dry_run) -> None:
    """Copy the images a run needs into a private registry under PREFIX with docker (pull, tag, push), on a machine
    that reaches both; afterwards set LDBENCH_IMAGE_REGISTRY=PREFIX where ldbench runs. Log in first
    (docker login <registry>)."""
    from .util import run

    prefix = prefix.rstrip("/")
    for source, _ in _needed_images(trino):
        dest = f"{prefix}/{source}"
        for cmd in (["docker", "pull", "-q", source], ["docker", "tag", source, dest], ["docker", "push", "-q", dest]):
            if dry_run:
                click.echo(" ".join(cmd))
            else:
                run(cmd, capture=True)
        if not dry_run:
            click.echo(f"{source} -> {dest}")


# ---------------------------------------------------------------- engines
@main.group("engines")
def engines_cmd() -> None:
    """Built-in engines and the engine plugins installed next to ldbench."""


@engines_cmd.command("list")
def engines_list() -> None:
    """Every engine, where it comes from and what it supports (loads the installed plugins)."""
    from .engines import listing

    for e in listing():
        click.echo(f"{e['name']:15s} {e['origin']:30s} " + (
            e["error"] or f"SQL dialect {e['sql_dialect']}; supports {', '.join(e['capabilities']) or 'the basics'}"))


@engines_cmd.command("check")
@click.argument("name")
@click.option("--target", "-t", default="latest", show_default=True, help="Target to start, in the engine's own form.")
@click.option("--memory", default="4g", show_default=True, help="Engine memory limit.")
@click.option("--timeout", "statement_timeout_s", type=float, default=None,
              help="Time limit in seconds for each statement (default: 60).")
@click.option("--cluster", "cluster_file", type=click.Path(exists=True), default=None,
              help="YAML with a cluster section (default: the engine's own default cluster).")
def engines_check(name, target, memory, statement_timeout_s, cluster_file) -> None:
    """Test an engine: start it, run a query, check the returned types, a failing query, cancel and stop.

    Needs the storage stack (started if necessary), but no dataset. Exits with 1 when a check fails."""
    from .engines import conformance

    if statement_timeout_s is not None and (not math.isfinite(statement_timeout_s) or statement_timeout_s <= 0):
        raise click.UsageError("--timeout must be a finite positive number")
    cluster = yaml.safe_load(Path(cluster_file).read_text()) if cluster_file else None
    cluster = cluster.get("cluster", cluster) if cluster else {}
    try:
        engine = get_engine(name)
        runconfig.check_cluster(engine, cluster)
    except ValueError as e:
        raise click.ClickException(str(e)) from e
    if cluster.get("type") == "kubernetes":   # it brings its own stack
        _prepare_kubernetes([cluster])
    elif cluster.get("type") != "external":
        stack.ensure_up()
    with command_cluster.guard([cluster]):
        ok = conformance.check(
            engine, target, cluster or None, {"memory": memory},
            report=lambda what, error: click.echo(
                f"{'ok ' if error is None else 'ERR'} {what}{'' if error is None else ': ' + stack.mask_secrets(error)}"),
            statement_timeout_s=statement_timeout_s,
        )
    if command_cluster.failed():
        raise TeardownFailed("the engine is checked")
    sys.exit(0 if ok else 1)


# ---------------------------------------------------------------- targets
@main.group("targets")
def targets_cmd() -> None:
    """Engine targets.

    \b
    Trino target forms:
      484 | release:484 | latest          official image trinodb/trino:<n>
      image:<ref>                        any image (e.g. a fork's published image)
      tarball:<url-or-path>              trino-server tarball on top of an official image
      github:<owner>/<repo>@<ref>        fork + branch / tag / commit (built if needed)
      git:<clone-url>@<ref>              any git remote
      https://github.com/<o>/<r>/tree/<ref>
      pr:<n> | pr:<owner>/<repo>#<n>     pull request head commit
      pr-base:<n>                        merge base of that pull request
    """


@targets_cmd.command("resolve")
@click.argument("specs", nargs=-1, required=True)
@click.option("--engine", default="trino", show_default=True)
def targets_resolve(specs, engine) -> None:
    for s in specs:
        t = get_engine(engine).resolve(s)
        click.echo(json.dumps(t.__dict__, indent=2))


@targets_cmd.command("releases")
@click.option("--every", default=10, show_default=True, help="Step between versions.")
@click.option("--from", "from_", type=int, default=None, help="Oldest version (default: oldest supported).")
@click.option("--to", default="latest", show_default=True, help="Newest version.")
def targets_releases(every, from_, to) -> None:
    """List release versions for a sweep, newest first."""
    click.echo(" ".join(map(str, sweep_versions(every, from_, to))))


def sweep_versions(every: int, from_: int | None, to: str) -> list[int]:
    from .engines.trino.config import load_profiles

    tags = trino_target.release_tags()
    newest = tags[-1] if to == "latest" else int(to)
    oldest = max(from_ or 0, load_profiles()["min_version"])
    wanted = list(range(newest, oldest - 1, -every))
    return [v for v in wanted if v in tags]


@main.command("queries")
@click.option("--benchmark", "-b", default="tpch", show_default=True, help="A benchmark, or `all`.")
@click.option("--sf", default=None, help="Scale factor (default: the benchmark's smallest).")
@click.option("--queries", "-q", "selection", default="all", show_default=True,
              help="Ids, subsets and tags, e.g. quick or tag:window,tag:recursive.")
@click.option("--tag", "-t", "tag_list", multiple=True, help="Only queries with this tag (repeatable: any of them).")
@click.option("--match", "-m", default=None, help="Regex searched in the canonical SQL.")
@click.option("--access-control", default="opa", show_default=True,
              help="List queries runnable with this access control (none: without).")
@click.option("--engine", default="trino", show_default=True, help="Show the SQL and overrides of this engine.")
@click.option("--show", is_flag=True, help="Print the SQL that would run.")
def queries_cmd(benchmark, sf, selection, tag_list, match, access_control, engine, show) -> None:
    """List the queries a selection would run with their tags, e.g. `ldbench queries -b all -t window` or
    `ldbench queries -b tpcds -m 'avg\\s*\\('`."""
    from . import tags

    names = benchmarks.available() if benchmark == "all" else [benchmark]
    if tag_list:
        selection = ",".join(f"tag:{t}" for t in tag_list)
    for name in names:
        bench = benchmarks.load(name)
        scale = benchmarks.format_sf(sf) if sf else bench.scale_factors()[0]
        try:
            selected = runconfig.select_queries(bench, scale, selection, match, runconfig.access_control_mode(
                access_control))
        except ValueError as e:
            if benchmark != "all":
                raise click.ClickException(str(e)) from e
            continue
        for qid in selected:
            prefix = f"{name:11s} " if benchmark == "all" else ""
            try:
                q = bench.query(qid, scale, engine)
            except ValueError as e:
                if isinstance(e, benchmarks.TranslationError):   # one query of an engine with another dialect
                    click.echo(f"{prefix}{qid:20s} {' '.join(tags.query_tags(name, qid))}  [{e}]")
                    continue
                raise click.ClickException(str(e)) from e
            click.echo(f"{prefix}{qid:20s} {' '.join(tags.query_tags(name, qid))}"
                       f"{'  [override: ' + q.override['reason'] + ']' if q.override else ''}")
            if show:
                click.echo(q.sql)


@main.command("tags")
def tags_cmd() -> None:
    """The query tags and how many queries of each benchmark have them."""
    from . import tags

    names = benchmarks.available()
    click.echo(f"{'tag':15s} " + " ".join(f"{n:>10s}" for n in names) + "  meaning")
    for tag, meaning in tags.TAGS.items():
        counts = [len(tags.tagged(n, tag)) for n in names]
        click.echo(f"{tag:15s} " + " ".join(f"{c:>10d}" for c in counts) + f"  {meaning}")


@main.command("check-sql")
@click.option("--benchmark", "-b", default="tpch", show_default=True)
@click.option("--target", "-t", default="latest", show_default=True)
@click.option("--engine", default="trino", show_default=True, help="An engine with the capability explain.")
@click.option("--access-control", default="none", show_default=True,
              help="Access control profile (profiles/access/), e.g. opa; also plans the queries that need it.")
def check_sql(benchmark, target, engine, access_control) -> None:
    """Plan every query on empty tables (no data, no execution) to find needed overrides. Trino creates the
    tables, also for another engine. Queries that an override calls not supported are listed (`-`) and are no
    error."""
    from . import sqlcheck

    try:
        results = sqlcheck.check(benchmark, target, engine, access_control=access_control)
    except ValueError as e:
        raise click.ClickException(str(e)) from e
    for r in results:
        mark = {"ok": "ok ", "not supported": "-  "}.get(r["status"], "ERR")
        click.echo(f"{mark} {r['query']}{' (override)' if r['override'] else ''} {r.get('error', '')}")
    sys.exit(1 if any(r["status"] == "error" for r in results) else 0)


# ---------------------------------------------------------------- running
def _finish(result_path: Path) -> None:
    from .util import read_json

    run_dir = result_path.parent
    report.write_report([result_path], run_dir / "report.html", run_dir / "summary.md")
    from .report import loadreport

    if loadreport.is_load(read_json(result_path)):
        loadreport.export([result_path], run_dir)   # load.json + CSV files for agents and notebooks
    summary = (run_dir / "summary.md").read_text()
    click.echo(summary)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(summary + "\n")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"run_dir={run_dir}\nrun_id={run_dir.name}\n")
    click.echo(f"report: {run_dir / 'report.html'}")


@contextmanager
def _cancellable(pool):
    """Leaving a pool waits for its threads: when the run is cancelled, first end a dataset build on Kubernetes, or one
    that waits for another build."""
    dataset.cancelled.clear()
    try:
        yield
    except (KeyboardInterrupt, SystemExit):
        from . import kube

        pool.shutdown(wait=False, cancel_futures=True)
        dataset.cancelled.set()
        kube.interrupt_all()
        raise


class TeardownFailed(click.ClickException):
    """The work is done and written, but servers of a command cluster may still run: a CI job must not be green."""
    exit_code = 80

    def __init__(self, done: str, run_dir: Path | None = None):
        super().__init__(f"{done}, but the cluster teardown failed: servers may still be running (see the log)")
        self.run_dir = run_dir


def _read_config(file: Path) -> dict:
    d = yaml.safe_load(file.read_text())
    if not isinstance(d, dict):
        raise click.ClickException(f"{file} is not a run config: it has no settings")
    return d


def _execute(cfg_dict: dict, output: Path, build_dataset: bool, offline: bool = False) -> Path:
    """Run a run config (benchmark, load or replay, on any cluster type); returns its result.json."""
    with util.offline_mode(True if offline else util.is_offline()):
        path = _run(cfg_dict, output, build_dataset)
    if command_cluster.failed():
        raise TeardownFailed(f"the results are in {path.parent}", path.parent)
    return path


def _run(cfg_dict: dict, output: Path, build_dataset: bool) -> Path:
    is_replay = bool(cfg_dict.get("replay"))
    try:
        if is_replay:
            from . import replay

            cfg_dict = replay._config_dict(cfg_dict)
        cfg = runconfig.from_dict(cfg_dict)
        if cfg_dict.get("load"):   # check the load section before anything is pulled or built
            from . import load as load_mod

            load_mod.job_lists(cfg)
        sections = [cfg.cluster or {"type": "docker"}, *(t.cluster for t in cfg.targets if t.cluster)]
        for cl in sections:
            command_cluster.check(cl)
        if util.is_offline() and not is_replay:
            prepare_mod.preflight_offline(cfg, build_dataset=build_dataset)
        if is_replay:
            with command_cluster.guard(sections):
                return _replay(cfg_dict, output)
    except (ValueError, util.OfflineError) as e:   # a config or offline problem: a message, not a traceback
        raise click.ClickException(str(e)) from e
    kinds = {cl.get("type", "docker") for cl in sections}
    if "kubernetes" in kinds:   # its stack must be known before datasets are looked up
        if kinds - {"kubernetes"}:
            raise click.ClickException("a run with a kubernetes cluster cannot also run targets on "
                                       f"{', '.join(sorted(kinds - {'kubernetes'}))} clusters: they share one stack")
        _prepare_kubernetes(sections)
    with command_cluster.guard(sections):
        try:
            return _measure(cfg, cfg_dict, output, build_dataset)
        except (ValueError, util.OfflineError) as e:
            raise click.ClickException(str(e)) from e


def _prepare_kubernetes(sections: list[dict]) -> None:
    from . import kube

    try:
        for cl in sections:   # refuses clusters that cannot share a run, before anything is deployed
            kube.get(cl)
        for cl in sections:
            kube.prepare(cl)
    except ValueError as e:
        raise click.ClickException(str(e)) from e


def _replay(cfg_dict: dict, output: Path) -> Path:
    from . import progress, replay

    progress.get().phase("measuring", "replay")
    path = replay.run_replay(cfg_dict, output)
    _finish(path)
    progress.get().finish()
    return path


def _measure(cfg, cfg_dict: dict, output: Path, build_dataset: bool) -> Path:
    # Preparation (pulling or building every target, building datasets) runs in parallel; it
    # finishes before the first measurement, so it cannot affect the results.
    # Source builds need most of the CPU and memory, so they run alone and one at a time;
    # image pulls overlap with the dataset build.
    from concurrent.futures import ThreadPoolExecutor

    from . import progress, runner

    began = time.monotonic()
    progress.get().phase("preparing", "targets and datasets")

    def is_pull(t) -> bool:
        return bool(PULLED_SPEC.fullmatch(t.source.strip()))

    for t in cfg.targets:
        if not is_pull(t):
            get_engine(t.engine).resolve(t.source)
    with ThreadPoolExecutor(max_workers=len(cfg.targets) + 1) as pool, _cancellable(pool):
        jobs = [pool.submit(get_engine(t.engine).resolve, t.source) for t in cfg.targets if is_pull(t)]
        if build_dataset and (cfg.cluster or {}).get("type") != "external":   # existing clusters: runner.prepare
            loaders = {key: t.source for key in cfg.layouts if (t := cfg.dataset_loader(key))}
            on = {"cluster": cfg.cluster} if (cfg.cluster or {}).get("type") in ("command", "kubernetes") else {}
            if command_cluster.can_load(cfg.cluster, cfg.resources):
                on["resources"] = cfg.resources
            jobs.append(pool.submit(dataset.build_many, cfg.benchmark, cfg.scale_factor, cfg.layouts, loaders, **on))
        for j in jobs:
            j.result()
    if cfg_dict.get("load"):
        from . import load

        try:
            path = load.run_load(cfg_dict, output, began)
        except ValueError as e:
            raise click.ClickException(str(e)) from e
    else:
        path = runner.run_benchmark(cfg, output, began)
    progress.get().phase("reporting")
    _finish(path)
    progress.get().finish()
    return path


_run_options = [
    click.option("--output", "-o", type=click.Path(path_type=Path), default=Path("results"), show_default=True),
    click.option("--queries", "-q", default=None, help="Comma-separated subset, e.g. q01,q06."),
    click.option("--match", "-m", default=None,
                 help="Only queries whose canonical SQL matches this regex, e.g. 'avg\\s*\\('."),
    click.option("--warmup", type=int, default=None),
    click.option("--repetitions", "-n", type=int, default=None),
    click.option("--rounds", type=int, default=None),
    click.option("--reverse-rounds", is_flag=True, default=None,
                 help="Reverse the configuration order in every second round (A, B then B, A)."),
    click.option("--build-dataset", is_flag=True, help="Build the dataset first if it is missing."),
    click.option("--offline", is_flag=True,
                 help="Forbid downloads (or set LDBENCH_OFFLINE=1); stop before starting any engine if anything "
                      "is missing or has a changed hash."),
]


def run_options(f):
    for opt in reversed(_run_options):
        f = opt(f)
    return f


def _apply(d: dict, queries, warmup, repetitions, rounds, match=None, reverse_rounds=None) -> dict:
    for k, v in (("queries", queries), ("warmup", warmup), ("repetitions", repetitions), ("rounds", rounds),
                 ("match", match), ("reverse_rounds", reverse_rounds)):
        if v is not None:
            d[k] = v
    return d


@main.command("prepare")
@click.argument("config", type=click.Path(exists=True, path_type=Path))
@click.option("--list", "list_only", is_flag=True,
              help="Show every package, extension, image and tool needed (version, size, source) without downloading "
                   "or building.")
@click.option("--from-dir", type=click.Path(exists=True, file_okay=False, path_type=Path), default=None,
              help="Install packages, extensions and tools strictly from this local folder without touching PyPI.")
@click.option("--no-tools", is_flag=True, help="Skip benchmark generator tools (e.g. tpcgen-cli).")
@click.option("--offline", is_flag=True, help="Forbid network downloads while preparing or listing.")
def prepare_cmd(config, list_only, from_dir, no_tools, offline) -> None:
    """Prepare a run config's engines, packages, images and generator tools ahead of time."""
    d = _read_config(config)
    with util.offline_mode(True if offline else util.is_offline()):
        try:
            cfg = runconfig.from_dict(d)
            if list_only:
                click.echo(prepare_mod.format_table(
                    prepare_mod.list_artifacts(cfg, from_dir=from_dir, include_tools=not no_tools)))
                return
            summary = prepare_mod.prepare_run(cfg, from_dir=from_dir, include_tools=not no_tools)
        except (ValueError, util.OfflineError) as e:
            raise click.ClickException(str(e)) from e
    click.echo(f"prepared {len(summary['targets'])} target(s), {len(summary['images'])} image(s), "
               f"{len(summary['tools'])} tool(s) (package cache: {summary['packages_dir']})")


@main.command("run")
@click.argument("config", type=click.Path(exists=True, path_type=Path))
@run_options
def run_cmd(config, output, queries, match, warmup, repetitions, rounds, reverse_rounds, build_dataset,
            offline) -> None:
    """Run a benchmark described by a YAML run config (see configs/)."""
    d = _apply(_read_config(config), queries, warmup, repetitions, rounds, match, reverse_rounds)
    _execute(d, output, build_dataset, **({"offline": True} if offline else {}))


def _compare_dict(targets, benchmark, sf, layout, memory, cpus, variants, name, kind, workers=0,
                  cluster_file=None, engine=None) -> dict:
    cluster = yaml.safe_load(Path(cluster_file).read_text()) if cluster_file else {"type": "docker"}
    cluster = cluster.get("cluster", cluster)
    if workers:
        cluster["workers"] = workers
    d: dict = {"name": name, "kind": kind, "benchmark": benchmark, "scale_factor": sf, "layout": layout,
               "cluster": cluster,
               "resources": {k: v for k, v in (("memory", memory), ("cpus", cpus)) if v},
               "targets": [{"name": f"t{i}-{t.split('@')[-1].split(':')[-1].split('/')[-1]}"[:40], "source": t}
                           for i, t in enumerate(targets)]}
    if engine:
        d["engine"] = engine
    if variants:
        extra = yaml.safe_load(Path(variants).read_text())
        d["variants"] = extra["variants"] if isinstance(extra, dict) else extra
    return d


def _one_engine(ctx, param, names: tuple[str, ...]) -> str | None:
    """The engine of every target. Targets of different engines need more settings than fit on a command line."""
    if len(set(names)) > 1 or any("," in n for n in names):
        raise click.BadParameter("one engine for every target; to compare different engines, write a run config with "
                                 "an `engine` per target and use `ldbench run` (docs/how-to.md, configs/)")
    if names:
        try:
            get_engine(names[0])
        except ValueError as e:
            raise click.BadParameter(str(e)) from e
    return names[0] if names else None


_engine_option = click.option("--engine", multiple=True, callback=_one_engine, metavar="NAME",
                              help="Engine of every target (default: trino), see `ldbench engines list`. Different "
                                   "engines in one run need a run config.")

_compare_options = [
    click.option("--benchmark", "-b", default="tpch", show_default=True),
    click.option("--sf", default="1", show_default=True),
    click.option("--layout", "-l", default=None),
    click.option("--memory", default="10g", show_default=True, help="Engine container memory limit."),
    click.option("--cpus", default=None, help="Engine container CPU limit."),
    click.option("--workers", type=int, default=0, show_default=True,
                 help="Worker nodes besides the coordinator (docker cluster on this host)."),
    click.option("--cluster", "cluster_file", type=click.Path(exists=True), default=None,
                 help="YAML with a cluster section (type: docker | command | external)."),
    click.option("--variants", type=click.Path(exists=True), default=None,
                 help="YAML file with a list of variants (config/catalog/session overrides)."),
    click.option("--name", default=None),
    click.option("--access-control", default="none", show_default=True,
                 help="Access control profile (profiles/access/: opa, opa-batched, rules); runs the queries that need it."),
]

# compare and sweep only: a load test runs many queries at a time
_storage_options = [
    click.option("--storage-requests", is_flag=True,
                 help="Also count S3 requests per query, in a separate untimed pass behind the storage proxy."),
    click.option("--storage-delay", default=None,
                 help="Simulate a slower object store in the whole run: a delay profile (profiles/storage/), e.g. "
                      "s3-standard. The result is marked as simulated."),
]


def _apply_compare_options(d: dict, kw: dict) -> dict:
    d["access_control"] = kw["access_control"]
    for key in ("storage_requests", "storage_delay"):   # only when asked for: run configs without them stay the same
        if kw[key]:
            d[key] = kw[key]
    return d


@main.command("compare")
@click.argument("targets", nargs=-1, required=True)
@click.option("--kind", default="manual", show_default=True, help="Recorded run kind: manual, pr, release, sweep.")
@click.option("--no-plans", is_flag=True, help="Do not capture query plans (one EXPLAIN per query): a bit "
                                               "shorter, but changed plans are not found.")
@click.option("--plans-timing", type=click.Choice(["after", "before"]), default=None,
              help="When to capture query plans: after the last timed execution (default) or before the first.")
@run_options
def compare_cmd(targets, kind, no_plans, plans_timing, output, queries, match, warmup, repetitions, rounds,
                reverse_rounds, build_dataset, offline, **kw) -> None:
    """Compare targets, e.g. `ldbench compare 483 github:me/trino@my-branch`. The first is the baseline."""
    d = _compare_dict(targets, kw["benchmark"], kw["sf"], kw["layout"], kw["memory"], kw["cpus"],
                      kw["variants"], kw["name"] or " vs ".join(targets), kind, kw["workers"], kw["cluster_file"],
                      kw["engine"])
    _apply_compare_options(d, kw)
    if no_plans:
        d["capture_plans"] = False
    if plans_timing:
        d["plans_timing"] = plans_timing
    _execute(_apply(d, queries, warmup, repetitions, rounds, match, reverse_rounds), output, build_dataset,
             **({"offline": True} if offline else {}))


for _opt in reversed([_engine_option, *_compare_options, *_storage_options]):
    compare_cmd = _opt(compare_cmd)


@main.command("sweep")
@click.option("--every", default=10, show_default=True, help="Step between release versions.")
@click.option("--from", "from_", type=int, default=None, help="Oldest version.")
@click.option("--to", default="latest", show_default=True, help="Newest version.")
@run_options
def sweep_cmd(every, from_, to, output, queries, match, warmup, repetitions, rounds, reverse_rounds, build_dataset,
              offline, **kw) -> None:
    """Run many releases (newest, newest-10, ...) in ONE run on one machine so they are comparable."""
    with util.offline_mode(True if offline else util.is_offline()):
        try:
            versions = sweep_versions(every, from_, to)
        except (ValueError, util.OfflineError) as e:
            raise click.ClickException(str(e)) from e
    click.echo(f"sweeping Trino releases: {' '.join(map(str, versions))}")
    d = _compare_dict([str(v) for v in sorted(versions)], kw["benchmark"], kw["sf"], kw["layout"], kw["memory"],
                      kw["cpus"], kw["variants"], kw["name"] or f"Trino releases every {every}: "
                      f"{min(versions)}..{max(versions)}", "sweep", kw["workers"], kw["cluster_file"])
    for t, v in zip(d["targets"], sorted(versions)):
        t["name"] = f"trino-{v}"
    _apply_compare_options(d, kw)
    _execute(_apply(d, queries, warmup, repetitions, rounds, match, reverse_rounds), output, build_dataset,
             **({"offline": True} if offline else {}))


for _opt in reversed(_compare_options + _storage_options):
    sweep_cmd = _opt(sweep_cmd)


# ---------------------------------------------------------------- load and replay
_annotation_options = [
    click.option("--notes", default=None, help="What this run tests or changed (stored with the run)."),
    click.option("--label", "labels", multiple=True, help="Label of the run (repeatable), e.g. rg-v2."),
    click.option("--attr", "attrs", multiple=True,
                 help="Attribute of the run as key=value (repeatable), e.g. cache=on: compared side by side by key."),
    click.option("--resource-groups-file", default=None, type=click.Path(exists=True),
                 help="Resource group configuration of the cluster (file stored with the run)."),
    click.option("--catalog-config", multiple=True, type=click.Path(exists=True),
                 help="Catalog properties file(s) of the cluster (secret-looking keys are masked)."),
    click.option("--config-properties", default=None, type=click.Path(exists=True),
                 help="config.properties of the cluster (secret-looking keys are masked)."),
    click.option("--caching", default=None, help="Caching of the cluster, e.g. 'alluxio fs cache 200GB/worker'."),
    click.option("--resource-groups-db", default=None,
                 help="catalog.schema of the database-backed resource group manager's tables (read and stored)."),
    click.option("--telemetry-interval", default="5s", show_default=True, help="Cluster sampling interval."),
]


def annotation_options(f):
    for opt in reversed(_annotation_options):
        f = opt(f)
    return f


def _annotations(kw: dict, name: str | None = None) -> dict:
    a = {"name": name, "notes": kw.pop("notes", None),
         "labels": [*(kw.pop("labels", ()) or []), *_attr_labels(kw.pop("attrs", ()))],
         "resource_groups": kw.pop("resource_groups_file", None),
         "catalog_config": list(kw.pop("catalog_config", ()) or []) or None,
         "config_properties": kw.pop("config_properties", None), "caching": kw.pop("caching", None),
         "resource_groups_db": kw.pop("resource_groups_db", None)}
    from . import attributes

    return attributes.annotate({k: v for k, v in a.items() if v})


def _attr_labels(attrs) -> list[str]:
    from . import attributes

    out = []
    for a in attrs or ():
        if not attributes.ATTRIBUTE.match(a):
            raise click.BadParameter(f"{a!r}: give key=value ({attributes.PATTERN_TEXT})", param_hint="--attr")
        out.append(a)
    return out


@main.command("load")
@click.argument("targets", nargs=-1, required=True)
@click.option("--users", default="1,4,8", show_default=True, help="Concurrent users per level, e.g. 1,4,16,32.")
@click.option("--duration", default="2m", show_default=True, help="Measured time per level.")
@click.option("--ramp", default="10s", show_default=True, help="Users start spread over this time per level.")
@click.option("--think-time", default="0s", show_default=True, help="Pause of a user between queries.")
@click.option("--mix", default=None,
              help="Weighted query selectors: tags, subsets or ids joined with +, e.g. "
                   "'tag:point-lookup=80,q01+q06=20'.")
@click.option("--seed", type=int, default=1, show_default=True, help="Seed of the users' query sequences.")
@click.option("--output", "-o", type=click.Path(path_type=Path), default=Path("results"), show_default=True)
@click.option("--queries", "-q", default=None, help="Selection: all, a subset (quick), tag:x, ids.")
@click.option("--match", "-m", default=None, help="Only queries whose canonical SQL matches this regex.")
@click.option("--warmup", type=int, default=1, show_default=True, help="Sequential passes before the levels.")
@click.option("--distinct-users", default="one", show_default=True,
              help="User names for virtual users: 'one' (shared login), 'per-user' (one per virtual user), or a count N.")
@click.option("--max-failure-share", type=float, default=0.05, show_default=True,
              help="Refused/failed share above which a level's latency is marked not comparable.")
@click.option("--stop-early", is_flag=True, default=False,
              help="Stop a level and skip higher user levels when nearly every statement is refused or fails.")
@click.option("--stop-early-share", type=float, default=0.9, show_default=True,
              help="Refused/failed share that triggers --stop-early.")
@click.option("--rounds", type=int, default=None, help="Repeat everything, alternating configurations.")
@click.option("--reverse-rounds", is_flag=True, default=None,
              help="Reverse the configuration order in every second round (A, B then B, A).")
@click.option("--timeout", default="10m", show_default=True, help="Per-query limit.")
@click.option("--build-dataset", is_flag=True, help="Build the dataset first if it is missing.")
@click.option("--offline", is_flag=True,
              help="Forbid downloads (or set LDBENCH_OFFLINE=1); stop before starting any engine if anything "
                   "is missing or has a changed hash.")
@annotation_options
def load_cmd(targets, users, duration, ramp, think_time, mix, seed, output, queries, match, warmup,
             distinct_users, max_failure_share, stop_early, stop_early_share, rounds,
             reverse_rounds, timeout, build_dataset, offline, **kw) -> None:
    """Concurrent users running benchmark queries, one level of users after the other, on a fresh cluster per
    target x variant, e.g. `ldbench load 484 -b tpcds --users 1,4,16 --duration 5m`. The engine needs the capability
    concurrent_sessions (`ldbench engines list`)."""
    ann = _annotations(kw, kw.get("name"))
    interval = kw.pop("telemetry_interval")
    d = _compare_dict(targets, kw["benchmark"], kw["sf"], kw["layout"], kw["memory"], kw["cpus"], kw["variants"],
                      kw["name"] or f"load {' vs '.join(targets)}", "load", kw["workers"], kw["cluster_file"],
                      kw["engine"])
    d["access_control"] = kw["access_control"]
    d["timeout"] = timeout
    d["telemetry"] = {"interval": interval}
    d["annotations"] = ann
    weights = {}
    for part in (mix or "").split(","):
        if part.strip():
            sel, _, w = part.rpartition("=")
            weights[sel.strip()] = float(w)
    d["load"] = {"users": users, "duration": duration, "ramp": ramp, "think_time": think_time, "mix": weights,
                 "seed": seed, "warmup": warmup, "distinct_users": distinct_users,
                 "max_failure_share": max_failure_share, "stop_early": stop_early,
                 "stop_early_share": stop_early_share}
    _execute(_apply(d, queries, None, None, rounds, match, reverse_rounds), output, build_dataset,
             **({"offline": True} if offline else {}))


for _opt in reversed([_engine_option, *_compare_options]):
    load_cmd = _opt(load_cmd)


@main.group("replay")
def replay_cmd() -> None:
    """Replay a window (at most 1 hour) of real read queries from a cluster's audit table: the same request as a
    `Replay` issue or the site's request page, run from this machine."""


_replay_options = [
    click.option("--profile", default=None,
                 help="Cluster profile of an existing cluster whose `replay:` section lists the audit table."),
    click.option("--config", "config_file", type=click.Path(exists=True, path_type=Path), default=None,
                 help="Instead of --profile: a run config with `cluster` and `replay:` sections (as `ldbench run`)."),
    click.option("--table", default=None, help="Audit table, catalog.schema.table."),
    click.option("--from", "from_", default=None, help="Window start, e.g. 2026-11-29T10:00:00Z."),
    click.option("--to", default=None, help="Window end (at most 1 hour after --from)."),
    click.option("--filter", "filters", multiple=True,
                 help="Filters as on the request form, e.g. 'sources=superset,tableau; !users=svc; min_wall_time=1s' "
                      "(repeatable; ^regex or re:regex allowed)."),
    click.option("--speed", default="1", show_default=True, help="Levels of speed, e.g. 1,1.5,2 (>= 1)."),
    click.option("--multiplier", default="1", show_default=True, help="Levels of copies of every query, e.g. 1,2."),
    click.option("--identity", type=click.Choice(["impersonate", "single-user"]), default="impersonate",
                 show_default=True),
    click.option("--source-from", type=click.Choice(["audit", "ignore"]), default="audit", show_default=True,
                 help="Send each query's original source (audit) or the client's default (ignore)."),
    click.option("--client-tags-from", type=click.Choice(["audit", "ignore"]), default="audit", show_default=True,
                 help="Send each query's original client tags (audit) or only the replay tag (ignore)."),
]


def replay_options(f):
    for opt in reversed(_replay_options):
        f = opt(f)
    return f


def _replay_dict(kw: dict, description: str | None = None, labels=(), resource_groups: str | None = None,
                 caching: str | None = None, name: str | None = None) -> dict:
    """The run config of a replay: from a cluster profile through the same request validation as a hosted request
    (`--profile`), or from a run config file (`--config`)."""
    from . import replay
    from . import request as rq

    filters = "; ".join(kw.get("filters") or ())
    if kw.get("profile"):
        req = rq.validate(rq.Request(
            targets=["external"], profile=kw["profile"], replay_table=kw.get("table"), replay_from=kw.get("from_"),
            replay_to=kw.get("to"), replay_filters=filters or None, replay_speed=kw.get("speed") or "1",
            replay_multiplier=kw.get("multiplier") or "1", replay_identity=kw.get("identity") or "impersonate",
            replay_source_from=kw.get("source_from") or "audit", replay_client_tags_from=kw.get("client_tags_from") or "audit",
            description=description, title=name, run_labels=list(labels or []),
            resource_groups_config=Path(resource_groups).read_text() if resource_groups else None, caching=caching,
            kind="manual"))
        if req.errors:
            raise click.ClickException("; ".join(req.errors))
        return rq.to_run_config(req)
    if not kw.get("config_file"):
        raise click.UsageError("give --profile (a cluster profile that can replay) or --config")
    d = _read_config(kw["config_file"])
    rp = d.setdefault("replay", {})
    src = rp.setdefault("source", {})
    if kw.get("table"):
        src["table"] = kw["table"]
    for key, val in (("from", kw.get("from_")), ("to", kw.get("to"))):
        if val:
            rp[key] = val
    if filters:
        base = rp.get("filters") or {}
        rp["filters"] = {**(replay.parse_filters(base) if isinstance(base, str) else base),
                         **replay.parse_filters(filters)}
    rp.setdefault("speed", kw.get("speed") or "1")
    rp.setdefault("multiplier", kw.get("multiplier") or "1")
    rp.setdefault("identity", kw.get("identity") or "impersonate")
    rp.setdefault("source_from", kw.get("source_from") or "audit")
    rp.setdefault("client_tags_from", kw.get("client_tags_from") or "audit")
    ann = {k: v for k, v in (("notes", description), ("labels", list(labels or [])),
                             ("resource_groups", resource_groups), ("caching", caching)) if v}
    if ann:
        from . import attributes

        d["annotations"] = attributes.annotate({**(d.get("annotations") or {}), **ann})
    if name:
        d["name"] = name
    return d


@replay_cmd.command("plan")
@replay_options
@click.option("--json-out", type=click.Path(path_type=Path), default=None, help="Write the plan as JSON.")
def replay_plan(json_out, **kw) -> None:
    """Dry run: what a replay of the window would run (counts, filters, read-only check, original concurrency,
    costly SQL groups). Runs nothing."""
    from . import replay

    try:
        p = replay.plan(_replay_dict(kw))
    except ValueError as e:
        raise click.ClickException(str(e)) from e
    click.echo(replay.plan_markdown(p))
    if json_out:
        json_out.write_text(json.dumps(p, indent=2, default=str))


@replay_cmd.command("run")
@replay_options
@click.option("--name", default=None, help="Title of the run.")
@click.option("--notes", default=None, help="What this run tests or changed (stored with the run).")
@click.option("--label", "labels", multiple=True, help="Label of the run (repeatable), e.g. rg-v2.")
@click.option("--attr", "attrs", multiple=True,
              help="Attribute of the run as key=value (repeatable), e.g. --attr cache=on --attr worker_memory=16GB: "
                   "runs are compared side by side by key.")
@click.option("--resource-groups-file", default=None, type=click.Path(exists=True),
              help="Resource group configuration of the cluster (stored with the run).")
@click.option("--caching", default=None, help="Caching of the cluster, e.g. 'alluxio fs cache 200GB/worker'.")
@click.option("--output", "-o", type=click.Path(path_type=Path), default=Path("results"), show_default=True)
def replay_run(name, notes, labels, attrs, resource_groups_file, caching, output, **kw) -> None:
    """Replay the window at its original arrival times (open loop) and compare with the original executions.
    Run it again with another window (--from / --to), speeds or multipliers, or after changing the cluster, and
    describe each run with --notes and --attr key=value to compare them side by side."""
    labels = [*labels, *_attr_labels(attrs)]
    _execute(_replay_dict(kw, notes, labels, resource_groups_file, caching, name), output, False)


@main.group("runs")
def runs_cmd() -> None:
    """Result files of earlier runs."""


@runs_cmd.command("export")
@click.argument("runs", nargs=-1, type=click.Path(exists=True, path_type=Path))
@click.option("--out", type=click.Path(file_okay=False, path_type=Path), default=None,
              help="Directory (default: the run directory of a single run).")
@click.option("--workload", default=None, help="Every run of this load / replay workload.")
@click.option("--results-dir", type=click.Path(file_okay=False, path_type=Path), default=Path("results"),
              show_default=True)
def runs_export(runs, out, workload, results_dir) -> None:
    """Write load.json (everything the report shows, as JSON) and events / telemetry / resource_groups /
    sql_groups CSV files of load and replay runs, for agents, notebooks and spreadsheets."""
    from .report import loadreport
    from .util import result_file

    paths = [p if p.is_file() else result_file(p) or p / "result.json" for p in runs]
    if workload:
        paths += loadreport.same_workload(results_dir, workload)
    if not paths:
        raise click.UsageError("give run directories or --workload")
    if out is None:
        if len(paths) > 1:
            raise click.UsageError("several runs: give --out")
        out = paths[0].parent
    for f in loadreport.export(paths, out):
        click.echo(f"wrote {f}")


@runs_cmd.command("annotate")
@click.argument("run", type=click.Path(exists=True, path_type=Path))
@click.option("--notes", default=None, help="Replace the notes.")
@click.option("--add-notes", default=None, help="Append to the notes.")
@click.option("--label", "labels", multiple=True, help="Add a label (repeatable).")
@click.option("--remove-label", "removed", multiple=True, help="Remove a label (repeatable).")
@click.option("--attr", "attrs", multiple=True, help="Set an attribute key=value (repeatable), e.g. cache=on.")
@click.option("--remove-attr", "removed_attrs", multiple=True, help="Remove the attribute with this key (repeatable).")
@click.option("--name", default=None, help="Display name of the run in reports.")
def runs_annotate(run, notes, add_notes, labels, removed, attrs, removed_attrs, name) -> None:
    """Edit the notes, labels and key=value attributes of a run (a run directory or its result.json) and render its
    report again."""
    from . import attributes
    from .util import read_json, result_file, write_json, write_json_gz

    path = run if run.is_file() else result_file(run) or run / "result.json"
    r = read_json(path)
    a = r.setdefault("annotations", {})
    if notes is not None:
        a["notes"] = notes
    if add_notes:
        a["notes"] = (a.get("notes", "") + "\n" + add_notes).strip()
    if name:
        a["name"] = name
    a["labels"] = [x for x in dict.fromkeys([*(a.get("labels") or []), *labels]) if x not in removed]
    # key=value labels are attributes; --attr sets one, --remove-attr drops one
    moved = attributes.annotate({**a, "labels": [*a["labels"], *_attr_labels(attrs)]})
    moved["attributes"] = {k: v for k, v in (moved.get("attributes") or {}).items() if k not in removed_attrs}
    a.clear()
    a.update({k: v for k, v in moved.items() if v or k == "labels"})
    a.setdefault("labels", [])
    a["edited_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    (write_json_gz if path.suffix == ".gz" else write_json)(path, r)
    _finish(path)
    click.echo(f"{path}: labels {a['labels']}, attributes {a.get('attributes', {})}, notes {a.get('notes', '')!r}")


def login_options(f):
    for opt in (
        click.option("--token-file", type=click.Path(path_type=Path), default=None,
                     help="File with a bearer token (JWT), read again for every request so it can be renewed."),
        click.option("--token-env", default=None,
                     help="Environment variable holding a bearer token (JWT), instead of a password."),
        click.option("--password-env", default=None, show_default="TRINO_PASSWORD",
                     help="Environment variable holding Basic Auth password (if set)."),
    ):
        f = opt(f)
    return f


def _login(url: str, password_env: str | None, token_env: str | None, token_file: Path | None) -> dict:
    """The login keys of a cluster section."""
    if token_env is None and token_file is None:
        out = {"password_env": "TRINO_PASSWORD" if password_env is None else password_env}
    else:
        # abspath, not resolve(): a renewed Kubernetes token file is a symlink that moves
        out = {"password_env": password_env, **({"token_env": token_env} if token_env is not None else {}),
               **({"token_file": os.path.abspath(token_file)} if token_file is not None else {})}
    try:
        login.check({"type": "external", "url": url, **out}, "login")
    except login.LoginError as e:
        raise click.UsageError(str(e)) from None
    return out


@main.command("discover")
@click.option("--host", required=True, help="Remote Trino coordinator URL, e.g. https://trino.internal:8443.")
@click.option("--catalog", required=True, help="Target writable Trino catalog (Iceberg, Delta, Hive, etc.).")
@click.option("--user", default="ldbench", show_default=True)
@login_options
@click.option("--insecure", is_flag=True, default=False, help="Skip TLS certificate verification.")
def discover_cmd(host, catalog, user, password_env, token_env, token_file, insecure) -> None:
    """Auto-discover a remote Trino cluster's version, nodes, workers, connector, and hardware."""
    from . import external
    from .engines.trino import external_access

    try:
        acc = external_access({"url": host, "user": user, "insecure": insecure,
                               **_login(host, password_env, token_env, token_file)})
    except login.LoginError as e:
        raise click.ClickException(str(e)) from None
    info = external.discover_cluster(host, catalog, acc.user, acc.password, verify=acc.verify, token=acc.token)
    click.echo(json.dumps(info, indent=2))


@main.command("external")
@click.option("--host", required=True, help="Remote Trino coordinator URL, e.g. https://trino.internal:8443.")
@click.option("--catalog", required=True, help="Target writable Trino catalog (Iceberg, Delta, Hive, etc.).")
@click.option("--schema", default=None, help="Target schema (default: lakedive_<bench>_sf<sf>_<layout>).")
@click.option("--user", default="ldbench", show_default=True)
@login_options
@click.option("--insecure", is_flag=True, default=False, help="Skip TLS certificate verification.")
@click.option("--benchmark", "-b", default="tpch", show_default=True)
@click.option("--sf", default="1", show_default=True)
@click.option("--layout", "-l", default=None)
@click.option("--queries", "-q", default="all", show_default=True)
@click.option("--match", "-m", default=None, help="Regex filter over canonical SQL.")
@click.option("--warmup", type=int, default=1, show_default=True)
@click.option("--repetitions", "-n", type=int, default=3, show_default=True)
@click.option("--variants", type=click.Path(exists=True), default=None,
              help="YAML file of session variants to compare on this cluster.")
@click.option("--no-load", is_flag=True, default=False, help="Reuse existing tables in <catalog>.<schema>.")
@click.option("--staging-uri", default=None, help="S3/MinIO prefix for hosted-identical Parquet staging (e.g. s3://bucket/lakedive).")
@click.option("--staging-catalog", default=None, help="Trino Hive/raw catalog used to CTAS from --staging-uri into --catalog.")
@click.option("--name", default=None, help="Optional run name.")
@click.option("--description", default=None, help="Short description of what is being tested.")
@click.option("--output", "-o", type=click.Path(path_type=Path), default=Path("results"), show_default=True)
@click.option("--results-repo", default=None, help="Remote GitHub or GitLab repo URL to push results to.")
@click.option("--publish", is_flag=True, default=False, help="Opt-in: push result.json to --results-repo (results branch).")
def external_cmd(host, catalog, schema, user, password_env, token_env, token_file, insecure, benchmark, sf, layout,
                 queries, match, warmup, repetitions, variants, no_load, staging_uri, staging_catalog, name, description,
                 output, results_repo, publish) -> None:
    """Benchmark an existing remote/on-prem Trino cluster with auto-discovery and optional Git publish."""
    from . import external

    vlist = None
    if variants:
        extra = yaml.safe_load(Path(variants).read_text())
        vlist = extra["variants"] if isinstance(extra, dict) else extra
        try:
            runconfig.check_variants(vlist)
        except ValueError as e:
            raise click.ClickException(str(e)) from None
    keys = _login(host, password_env, token_env, token_file)
    try:
        result_path = external.run_external(
            host=host, catalog=catalog, benchmark_name=benchmark, sf=sf, layout=layout, schema=schema,
            user=user, **keys, insecure=insecure, queries_spec=queries, match=match,
            warmup=warmup, repetitions=repetitions, variants=vlist, no_load=no_load,
            staging_uri=staging_uri, staging_catalog=staging_catalog, name=name, description=description, output=output,
        )
    except login.LoginError as e:
        raise click.ClickException(str(e)) from None
    _finish(result_path)
    if publish and results_repo:
        from .publishing import push_results

        push_results(result_path.parent, results_repo, unlisted=False)


def gitlab_ci_template(image: str, image_registry: str | None = None) -> str:
    """The on-prem .gitlab-ci.yml (src/ldbench/templates/gitlab-ci.yml; the repository's .gitlab-ci.yml is a copy)."""
    text = (Path(__file__).parent / "templates" / "gitlab-ci.yml").read_text().replace("__LAKEDIVE_IMAGE__", image)
    if image_registry:
        text = text.replace("\nvariables:\n", f'\nvariables:\n  LDBENCH_IMAGE_REGISTRY: "{image_registry}"\n')
    return text


@main.command("init-onprem")
@click.option("--provider", type=click.Choice(["gitlab", "github"]), required=True,
              help="Git platform for your private on-prem repo.")
@click.option("--profile", default="my-trino", show_default=True, help="Cluster profile name.")
@click.option("--host", default=None, help="Internal Trino coordinator URL, e.g. https://trino.internal:8443 (an "
              "existing cluster).")
@click.option("--kubernetes-namespace", default=None,
              help="Instead of --host: ldbench deploys Trino into this namespace (deploy/kubernetes/access/grant.sh).")
@click.option("--aws", is_flag=True, help="Instead of --host: temporary Trino servers on AWS for every run "
              "(deploy/aws-ec2-k3s, GitHub only; never run on AWS yet).")
@click.option("--image-registry", default=None,
              help="Private registry prefix with the mirrored images (ldbench images mirror), e.g. "
                   "registry.internal/mirror.")
@click.option("--catalog", default="iceberg", show_default=True, help="Target writable Trino catalog.")
@click.option("--user", default="ldbench", show_default=True, help="Trino user name.")
@click.option("--login", "login_method", type=click.Choice(["password", "token"]), default="password", show_default=True,
              help="The profile reads the secret TRINO_PASSWORD or TRINO_TOKEN (a bearer token).")
@click.option("--registry", default="ghcr.io/lakedive", show_default=True,
              help="Where the LakeDive image is (your registry in an air-gapped network).")
@click.option("--version", "version", default=f"v{__version__}", show_default=True,
              help="LakeDive release (image tag) to run.")
@click.option("--image", default=None, help="Full image, e.g. registry.internal/lakedive/bench:v0.3.0 "
              "(instead of --registry and --version).")
@click.option("--out", type=click.Path(path_type=Path), default=Path("."), show_default=True,
              help="Directory to initialize.")
def init_onprem(provider, profile, host, kubernetes_namespace, aws, image_registry, catalog, user, login_method, registry,
                version, image, out: Path) -> None:
    """Write the on-prem repository files into a directory, for GitHub or by hand (`setup` does it for GitLab)."""
    from . import private_site

    if bool(host) + bool(kubernetes_namespace) + aws != 1:
        raise click.UsageError("give one of --host (an existing Trino), --kubernetes-namespace (ldbench deploys Trino) "
                               "and --aws (temporary servers)")
    if aws and provider != "github":
        raise click.UsageError("--aws needs --provider github")
    image = image or f"{registry}/bench:{version}"
    try:
        github_files = private_site.workflows(image, profile, kubernetes=bool(kubernetes_namespace),
                                              image_registry=image_registry, aws=aws) if provider == "github" else {}
        aws_files = private_site.aws_files() if aws else {}
    except private_site.InstallError as e:
        raise click.ClickException(str(e)) from None
    out.mkdir(parents=True, exist_ok=True)
    prof_dir = out / "profiles" / "clusters"
    prof_dir.mkdir(parents=True, exist_ok=True)
    baseline = "external"
    if aws:
        template = aws_files.pop(f"{private_site.AWS_DIR}/profile.yaml").read_text()
        text = re.sub(r"\A(#.*\n)+", "# Temporary servers on AWS. Set `status: available` when deploy/aws-ec2-k3s/README.md "
                      "is done; until then no\n# request can pick this profile. The limits are in benchmark.yml.\n", template)
        text = re.sub(r"(?m)^name: .*$", f"name: {profile}", text)
        text = re.sub(r"(?m)^runner: .*$", "runner: ubuntu-24.04   # waits; ldbench runs on the load generator", text)
        (prof_dir / f"{profile}.yaml").write_text(text)
        for path, source in aws_files.items():
            (out / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(source, out / path)
    elif kubernetes_namespace:
        baseline = "latest"
        (prof_dir / f"{profile}.yaml").write_text(
            f"name: {profile}\n"
            f"title: On-prem Kubernetes ({kubernetes_namespace})\n"
            "description: Trino deployed per configuration into a namespace with the ldbench service account.\n"
            "status: available\n"
            "runner: onprem-runner\n"
            "cluster:\n"
            "  type: kubernetes\n"
            "  workers: 2\n"
            f"  namespace: {kubernetes_namespace}\n"
            "  kubeconfig_env: LDBENCH_KUBECONFIG   # CI secret / file variable: the kubeconfig of grant.sh\n"
            "  access: port-forward                 # service: when the CI runner runs in the same cluster\n"
            "  stack: {mode: namespace, storage: 200Gi}\n"
            "  image_pull_secrets: [regcred]        # grant.sh --registry-auth\n"
            "  # pod_security_context: none         # OpenShift\n"
            "  loader: {workers: 0}\n"
            "resources: {memory: 16g, cpus: 4}\n"
            "scale_factors: {tpch: [1, 10], tpcds: [1, 10], logistics: [1]}\n"
            "max_targets: 3\n"
            "access_control: [opa, opa-batched]\n"
            "load: {max_users: 16}\n"
        )
    else:
        (prof_dir / f"{profile}.yaml").write_text(
            f"name: {profile}\n"
            f"title: On-prem Trino ({profile})\n"
            f"status: available\n"
            f"runner: onprem-runner\n"
            f"cluster:\n"
            f"  type: external\n"
            f"  url: {host}\n"
            f"  catalog: {catalog}\n"
            f"  user: {user}\n"
            f"  {login_method}_env: TRINO_{login_method.upper()}\n"
            f"resources: {{}}\n"
            f"scale_factors: {{tpch: [1, 10, 100], tpcds: [1, 10, 100]}}\n"
            f"max_targets: 1\n"
            f"load: {{max_users: 32}}\n"
            f"# replay: {{tables: [lake.audit.trino_events], format: lakedive-events, identity: [impersonate, single-user]}}\n"
        )
    if provider == "gitlab":
        (out / ".gitlab" / "issue_templates").mkdir(parents=True, exist_ok=True)
        (out / ".gitlab" / "issue_templates" / "benchmark.md").write_text(
            "### What are you testing?\n\n<!-- Short description -->\n\n"
            f"### Baseline\n\n{baseline}\n\n### Change\n\n_No response_\n\n### Benchmark\n\ntpch\n\n"
            f"### Scale factor\n\n10\n\n### Cluster profile\n\n{profile}\n\n"
            "### Repetitions\n\nstandard\n\n### Queries\n\nall\n\n/label ~benchmark\n"
        )
        (out / ".gitlab-ci.yml").write_text(gitlab_ci_template(image, image_registry))
    else:
        for path, text in github_files.items():
            (out / path).parent.mkdir(parents=True, exist_ok=True)
            (out / path).write_text(text)
    click.echo(f"Initialized on-prem {provider} repo in {out.resolve()} (profile: {profile}, image: {image})")
    if provider == "github":
        click.echo("Next: commit the files to a private repository, and set the secrets and variables listed at the top "
                   "of .github/workflows/site.yml and benchmark.yml.")


@main.command("publish-github")
@click.argument("artifact", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--run-id", required=True, help="Run to publish: a folder of ARTIFACT.")
def publish_github_cmd(artifact: Path, run_id: str) -> None:
    """Push a run of a private GitHub install to its repository's results branch (used by its workflow; reads
    GITHUB_REPOSITORY and GITHUB_TOKEN)."""
    from . import private_site

    try:
        run_dir = private_site.publish(artifact, run_id)
    except (RuntimeError, OSError, ValueError, subprocess.CalledProcessError) as e:
        raise click.ClickException(str(e)) from None
    click.echo(f"published {run_dir.name}")


@main.command("private-request")
@click.option("--out", type=click.Path(path_type=Path), default=Path("request"), show_default=True)
def private_request_cmd(out: Path) -> None:
    """Check a run request that somebody opened as an issue of a private GitHub install (used by its workflow; reads
    GITHUB_EVENT_PATH, GITHUB_REPOSITORY and GITHUB_TOKEN). Only a person who may start workflows there gets one."""
    from . import private_site

    out.mkdir(parents=True, exist_ok=True)
    try:
        event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
        api = private_site.GitHub(os.environ)
        refusal = private_site.may_start(event, api)
        if refusal:
            _gh_output(status="refused")
            click.echo(f"not started: {refusal}")
            private_site.comment(event, api, f"### This request does not start\n\n{refusal}")
            return
        req = private_site.issue_request(event)
    except (private_site.InstallError, KeyError, OSError, ValueError) as e:
        raise click.ClickException(f"the request cannot be checked: {e}") from None
    try:
        _finish_request(req, out, starts="at once: the author may start workflows in this repository")
    finally:
        text = (out / "request.md").read_text() if (out / "request.md").exists() else "The check failed."
        head = "### This request cannot run" if req.errors else "### Benchmark request"
        tail = "\nOpen a new request with the problems fixed." if req.errors else ""
        private_site.comment(event, api, f"{head}\n\n{text}{tail}")


@main.command("private-cloud")
@click.argument("request_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
def private_cloud_cmd(request_file: Path) -> None:
    """Decide whether temporary servers may be started for a request, and print their run id and lifetime (used by the
    workflow of a private GitHub install; limits: LDBENCH_CLOUD_MAX_WORKERS and LDBENCH_CLOUD_MAX_HOURS)."""
    from . import private_site
    from . import request as rq

    try:
        run = private_site.cloud_run(rq.load(request_file), os.environ)
    except (private_site.InstallError, ValueError, TypeError) as e:
        raise click.ClickException(str(e)) from None
    _gh_output(**run)
    click.echo(f"servers of run {run['run_id']} live for at most {run['minutes']} minutes")


@main.command("private-site")
@click.option("--out", type=click.Path(path_type=Path), required=True, help="Folder to write (new or empty).")
@click.option("--results", "results_dir", type=click.Path(exists=True, file_okay=False, path_type=Path), default=None,
              help="Checkout of the results branch [default: clone it from GITHUB_REPOSITORY].")
@click.option("--site-dir", type=click.Path(file_okay=False, path_type=Path), default=None,
              help="Built web/bench [default: the one in the image].")
def private_site_cmd(out: Path, results_dir: Path | None, site_dir: Path | None) -> None:
    """Build the login-protected site of a private GitHub install for `wrangler deploy`. Settings come from the
    environment: CLOUDFLARE_ACCOUNT_ID, LAKEDIVE_SITE_NAME, LAKEDIVE_SITE_DOMAIN, LAKEDIVE_ACCESS_TEAM and
    LAKEDIVE_ACCESS_AUD (docs/install.md)."""
    from . import private_site

    try:
        count = private_site.build(out, os.environ, results_dir, site_dir)
    except private_site.InstallError as e:
        raise click.ClickException(str(e)) from None
    click.echo(f"{count} files ready in {out}")


@main.command("publish-private-site")
@click.argument("run_dirs", nargs=-1, metavar="[RUN_DIR]...",
                type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--results-repo", default=None, metavar="URL|FOLDER",
              help="Where the results are kept: a private repository (its `results` branch) or a folder. Required.")
@click.option("--results-repo-is-private", "said_private", is_flag=True,
              help="Needed for a repository that is not on github.com or gitlab.com, where ldbench can ask.")
@click.option("--site-dir", type=click.Path(exists=True, file_okay=False, path_type=Path), default=None,
              help="Web app built before, from the same version [default: build it from this checkout].")
@click.option("--mcp", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None,
              help="MCP server built before (index.js), from the same version [default: build it from this checkout].")
@click.option("--replace-site", is_flag=True,
              help="Replace what is deployed even if it shows other results, or runs that the results no longer have. "
                   "Also needed without a terminal, unless Cloudflare says that the site's Worker has the address.")
@click.option("--dry-run", is_flag=True, help="Build and scan everything, but push, deploy and check nothing.")
@click.option("--offline", is_flag=True,
              help="Use pre-installed node_modules without running npm ci (only with --dry-run and a local folder).")
@click.option("--forbid-words", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None,
              envvar="LDBENCH_FORBID_WORDS",
              help="File with extra words that must not appear in the built site (one per line, # comments ignored).")
@click.option("--check-only", is_flag=True, help="Only check that the site refuses without a login.")
def publish_private_site_cmd(run_dirs, results_repo, said_private, site_dir, mcp, replace_site, dry_run,
                             offline, forbid_words, check_only) -> None:
    """Add runs to private results and publish them as a login-protected site from this computer, without GitHub
    Actions. Without RUN_DIR it publishes the results as they are.

    Settings come from the environment: CLOUDFLARE_ACCOUNT_ID, LAKEDIVE_SITE_NAME, LAKEDIVE_SITE_DOMAIN,
    LAKEDIVE_ACCESS_TEAM and LAKEDIVE_ACCESS_AUD; CLOUDFLARE_API_TOKEN is needed to check the Cloudflare Access rule
    before deploying (GITHUB_TOKEN and GITLAB_TOKEN are optional).
    Guide: docs/install.md, "Without GitHub Actions".

    Exit codes: 0 published and closed to everybody without a login, 1 stopped or failed (the message says OPEN if the
    site answered without a login), 2 wrong command line, 3 deployed but not verified.
    """
    from . import private_publish

    if check_only and (run_dirs or results_repo or dry_run or replace_site or offline or forbid_words):
        raise click.UsageError("--check-only takes no runs and no other options")
    if offline and not dry_run:
        raise click.UsageError("--offline only works with --dry-run")
    if not check_only and not results_repo:
        raise click.UsageError("--results-repo is required: a private repository or a folder")
    try:
        code = private_publish.check_only(os.environ) if check_only else private_publish.publish(
            run_dirs, results_repo, said_private=said_private, site_dir=site_dir, mcp=mcp, replace_site=replace_site,
            dry_run=dry_run, forbid_words=forbid_words, offline=offline)
    except (RuntimeError, OSError, ValueError, subprocess.CalledProcessError) as e:
        raise click.ClickException(str(e)) from None
    if code == 0 and not dry_run:
        click.echo(f"https://{os.environ['LAKEDIVE_SITE_DOMAIN'].strip()} refuses everybody without a login")
    sys.exit(code)


@main.command("setup")
@click.option("--gitlab-url", envvar="GITLAB_URL", required=True, help="GitLab base URL, e.g. https://gitlab.internal.")
@click.option("--project", envvar="GITLAB_PROJECT", required=True,
              help="Project path, e.g. data/lakedive-bench (created if it does not exist).")
@click.option("--token", envvar="GITLAB_TOKEN", required=True,
              help="GitLab token: role Maintainer, scope api (a group access token can also create the project).")
@click.option("--image", envvar="LAKEDIVE_IMAGE", default=None, help="Image the CI jobs run [default: this release].")
@click.option("--site-url", envvar="BENCH_SITE_URL", default=None, help="Where people open the site.")
@click.option("--trino-url", envvar="TRINO_URL", default=None, help="Trino URL for the first cluster profile.")
@click.option("--trino-catalog", envvar="TRINO_CATALOG", default="iceberg", show_default=True)
@click.option("--trino-user", envvar="TRINO_USER", default="ldbench", show_default=True)
@click.option("--trino-password", envvar="TRINO_PASSWORD", default=None,
              help="Optional: set as the TRINO_PASSWORD CI/CD variable (else add it in GitLab).")
@click.option("--trino-login", envvar="TRINO_LOGIN", type=click.Choice(["password", "token"]), default="password",
              show_default=True, help="The first cluster profile reads the CI/CD variable TRINO_PASSWORD or TRINO_TOKEN "
              "(a bearer token, which you add in GitLab).")
@click.option("--profile", envvar="LAKEDIVE_PROFILE", default="trino", show_default=True,
              help="Name of the first cluster profile.")
@click.option("--pages", is_flag=True, envvar="LAKEDIVE_PAGES",
              help="No server: publish the site with GitLab Pages (adds the site schedule).")
def setup_cmd(gitlab_url, project, token, image, site_url, trino_url, trino_catalog, trino_user, trino_password,
              trino_login, profile, pages) -> None:
    """Prepare a GitLab project for the issue bot. Safe to run again: adds only what is missing, never changes
    your files, and updates the image variable (that is the whole upgrade)."""
    from . import onprem

    done = onprem.setup_gitlab(
        gitlab_url, project, token, image=image or onprem.default_image(), site_url=site_url, trino_url=trino_url,
        trino_catalog=trino_catalog, trino_user=trino_user, profile=profile, trino_password=trino_password or None,
        progress=not pages, pages=pages, trino_login=trino_login)
    for item in done["created"]:
        click.echo(f"  + {item}")
    for item in done["kept"]:
        click.echo(f"  = {item} (exists, unchanged)")
    click.echo(f"Ready: {done['project_url']}")
    for item in done["todo"]:
        click.echo(f"Next: {item}")


@main.command("serve")
@click.option("--port", envvar="PORT", default=8080, show_default=True)
@click.option("--refresh", envvar="LAKEDIVE_REFRESH_SECONDS", default=300, show_default=True,
              help="Seconds between refreshes of the site's data from the results branch.")
def serve_cmd(port: int, refresh: int) -> None:
    """Serve the site and the MCP server on one port, with the data of the GitLab project's results branch."""
    from . import onprem

    url, project, token = (os.environ.get(k) for k in ("GITLAB_URL", "GITLAB_PROJECT", "GITLAB_TOKEN"))
    repo = os.environ.get("RESULTS_REPO_URL") or (
        onprem.results_repo_url(url, project, token) if url and project and token else None)
    if not repo:
        click.echo("No GITLAB_URL, GITLAB_PROJECT and GITLAB_TOKEN: serving the site without data.", err=True)
    onprem.serve(port, onprem.APP / "site", Path(os.environ.get("DATA_DIR", "/tmp/lakedive-data")), refresh, repo,
                 project)


@main.command("chart")
def chart_cmd() -> None:
    """Print the Helm chart of this release as a .tgz: `docker run --rm <image> chart > lakedive-bench.tgz`."""
    from . import onprem

    sys.stdout.buffer.write(onprem.chart_tgz())


@main.command("compose")
def compose_cmd() -> None:
    """Print the Docker Compose file of this release: `docker run --rm <image> compose > compose.yaml`."""
    from . import onprem

    click.echo(onprem.compose_file(), nl=False)


@main.group("gitlab-issue")
def gitlab_issue_cmd() -> None:
    """Issue-driven benchmark bot for on-prem GitLab (mirrors GitHub issue-benchmark.yml)."""


@gitlab_issue_cmd.command("poll")
@click.option("--gitlab-url", envvar="GITLAB_URL", required=True, help="GitLab base URL, e.g. https://gitlab.internal.")
@click.option("--project-id", envvar="GITLAB_PROJECT_ID", required=True, help="GitLab numeric project ID or path.")
@click.option("--token", envvar="GITLAB_TOKEN", required=True, help="GitLab project/bot access token.")
@click.option("--results-repo", envvar="RESULTS_REPO_URL", default=None, help="Remote Git URL for published results.")
@click.option("--site-url", envvar="BENCH_SITE_URL", default=None, help="On-prem LakeDive Bench UI URL.")
@click.option("--output", "-o", type=click.Path(path_type=Path), default=Path("results"), show_default=True)
@click.option("--insecure", is_flag=True, default=False)
def gitlab_issue_poll(gitlab_url, project_id, token, results_repo, site_url, output, insecure) -> None:
    """Poll open `benchmark` issues in GitLab, validate forms, and run `benchmark: approved` ones."""
    from . import external, gitlab_bot

    gl = gitlab_bot.GitLabClient(gitlab_url, project_id, token, verify=external.resolve_verify(insecure))
    for issue in gl.list_open_benchmark_issues():
        gitlab_bot.handle_issue(gl, issue, output, results_repo=results_repo, site_url=site_url)


@main.command("jmh")
@click.argument("baseline")
@click.argument("change")
@click.option("--module", "-m", required=True, help="Maven artifactId of the module with the benchmark, e.g. trino-main.")
@click.option("--benchmark", "-b", required=True, help="JMH include regex, e.g. BenchmarkBlockSerDe.deserialize.")
@click.option("--param", "-p", "params", multiple=True, help="JMH parameter, e.g. -p type=BIGINT,VARCHAR (repeatable).")
@click.option("--warmup", default=5, show_default=True, help="Warmup iterations per fork.")
@click.option("--iterations", "-i", default=8, show_default=True, help="Measurement iterations per fork.")
@click.option("--rounds", default=2, show_default=True, help="Forks per build, alternating between the builds.")
@click.option("--iteration-time", default="1s", show_default=True)
@click.option("--cpus", default=None, help="CPU limit of the JMH container.")
@click.option("--benchmark-source", type=click.Choice(["change", "own"]), default="change", show_default=True,
              help="change: both builds run the change's benchmark classes (PRs often add or fix them); own: each its own.")
@click.option("--name", default=None)
@click.option("--output", "-o", type=click.Path(path_type=Path), default=Path("results"), show_default=True)
def jmh_cmd(baseline, change, module, benchmark, params, warmup, iterations, rounds, iteration_time, cpus,
            benchmark_source, name, output) -> None:
    """Compare a JMH benchmark of Trino's test sources between two builds on this machine, e.g.
    `ldbench jmh 484 pr:31502 -m trino-spi -b BenchmarkFloatingPointToDecimal`."""
    from . import jmh

    req = jmh.JmhRequest(baseline, change, module, benchmark, list(params), warmup, iterations, rounds,
                         iteration_time, cpus, name, benchmark_source)
    result = jmh.compare(req, output)
    summary = (result.parent / "summary.md").read_text()
    click.echo(summary)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(summary + "\n")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"run_dir={result.parent}\nrun_id={result.parent.name}\n")


# ---------------------------------------------------------------- reports & site
@main.group("jmh-request")
def jmh_request_cmd() -> None:
    """Validated JMH requests (issue form, workflow form): how shared JMH runs are started."""


def _finish_jmh_request(req, errors: list[str], out: Path) -> None:
    from . import jmh

    out.mkdir(parents=True, exist_ok=True)
    (out / "jmh.json").write_text(req.to_json())
    comment = jmh.describe(req, errors)
    (out / "jmh.md").write_text(comment + "\n")
    # JMH always runs on the free GitHub runner, so every valid request may start without a maintainer
    _gh_output(status="invalid" if errors else "valid", request=req.to_json(),
               auto_approve="false" if errors else "true", untrusted="true" if req.auto_approved else "false")
    click.echo(comment)
    if errors:
        sys.exit(2)


@jmh_request_cmd.command("from-issue")
@click.option("--out", type=click.Path(path_type=Path), default=Path("request"), show_default=True)
def jmh_request_from_issue(out: Path) -> None:
    """Parse the JMH issue form from ISSUE_BODY / ISSUE_NUMBER / ISSUE_AUTHOR."""
    from . import jmh

    e = os.environ
    req, errors = jmh.parse_issue(e.get("ISSUE_BODY", ""), int(e.get("ISSUE_NUMBER") or 0) or None,
                                  e.get("ISSUE_AUTHOR"))
    _finish_jmh_request(req, errors, out)


@jmh_request_cmd.command("from-inputs")
@click.option("--out", type=click.Path(path_type=Path), default=Path("request"), show_default=True)
def jmh_request_from_inputs(out: Path) -> None:
    """Build a JMH request from the jmh workflow form (BASELINE, CHANGE, MODULE, BENCH, PARAMS, WARMUP, ITERATIONS,
    ROUNDS, SOURCE environment variables)."""
    from . import jmh

    e = os.environ
    errors: list[str] = []
    ints = {}
    for key, var, default in (("warmup", "WARMUP", 5), ("iterations", "ITERATIONS", 8), ("rounds", "ROUNDS", 3)):
        try:
            ints[key] = int(e.get(var) or default)
        except ValueError:
            errors.append(f"{key} must be a whole number")
            ints[key] = default
    req = jmh.JmhRequest(e.get("BASELINE", ""), e.get("CHANGE", ""), e.get("MODULE", ""), e.get("BENCH", ""),
                         (e.get("PARAMS") or "").split(), **ints, benchmark_source=e.get("SOURCE") or "change",
                         requested_by=e.get("GITHUB_ACTOR"))
    _finish_jmh_request(req, errors + req.errors(), out)


@jmh_request_cmd.command("from-json")
@click.option("--out", type=click.Path(path_type=Path), default=Path("request"), show_default=True)
def jmh_request_from_json(out: Path) -> None:
    """Validate a JMH request passed as JSON in REQ_JSON (issue-jmh.yml calling jmh.yml)."""
    from . import jmh

    d = json.loads(os.environ["REQ_JSON"])
    try:
        req = jmh.JmhRequest(**{k: v for k, v in d.items() if k in jmh.JmhRequest.__dataclass_fields__})
        errors = req.errors()
    except (TypeError, ValueError) as ex:
        raise click.ClickException(f"malformed JMH request: {ex}") from ex
    _finish_jmh_request(req, errors, out)


@jmh_request_cmd.command("run")
@click.argument("request_file", type=click.Path(exists=True, path_type=Path))
@click.option("--output", "-o", type=click.Path(path_type=Path), default=Path("results"), show_default=True)
def jmh_request_run(request_file: Path, output: Path) -> None:
    """Run a validated JMH request (writes results/<run>/result.json and summary.md)."""
    from . import jmh

    req = jmh.load(request_file)
    result = jmh.compare(req, output)
    summary = (result.parent / "summary.md").read_text()
    click.echo(summary)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(summary + "\n")
    _gh_output(run_dir=result.parent, run_id=result.parent.name)


@main.command("report")
@click.argument("results", nargs=-1, type=click.Path(exists=True, path_type=Path))
@click.option("--html", "out_html", type=click.Path(path_type=Path), default=Path("report.html"), show_default=True)
@click.option("--markdown", "out_md", type=click.Path(path_type=Path), default=None)
@click.option("--baseline", default=None, help="Configuration id to compare against (default: first).")
@click.option("--workload", default=None, help="Every load or replay run of this workload id, side by side.")
@click.option("--same-as", type=click.Path(exists=True, path_type=Path), default=None,
              help="Every run of the same workload as this run (directory or result.json).")
@click.option("--results-dir", type=click.Path(file_okay=False, path_type=Path), default=Path("results"),
              show_default=True, help="Where --workload / --same-as look for result files.")
@click.option("--label", "labels", multiple=True, help="With --workload / --same-as: only runs with these labels.")
def report_cmd(results, out_html, out_md, baseline, workload, same_as, results_dir, labels) -> None:
    """Render one result file, or several merged for comparison; or every run of a load / replay workload."""
    from .util import result_file

    # a run directory stands for its result.json.gz (published runs) or result.json
    paths = [result_file(p) or p / "result.json" if p.is_dir() else p for p in results]
    if workload or same_as:
        from .report import loadreport

        paths += [p for p in loadreport.same_workload(results_dir, workload, same_as, labels) if p not in paths]
        click.echo(f"{len(paths)} runs of the workload")
    if not paths:
        raise click.UsageError("no result files (give files, --workload or --same-as)")
    report.write_report(paths, out_html, out_md, baseline)
    if out_md:
        click.echo(out_md.read_text())
    click.echo(f"wrote {out_html}" + (f" and {out_md}" if out_md else ""))


def _gate_options(f):
    from . import gate

    for c in reversed(gate.CHECKS):
        name = "slowdown" if c.key == "wall" else f"{c.key.replace('_', '-')}-increase"
        f = click.option(f"--min-{name}", f"min_{c.key}", default=None,
                         help=f"Smaller absolute changes in {c.label} never fail.  [default: {c.fmt(c.min_change)}]")(f)
        f = click.option(f"--max-{name}", f"max_{c.key}", default=None,
                         help=f"Allowed increase in {c.label}.  [default: {c.max_increase:.0%}]")(f)
    return f


@main.command("gate")
@click.argument("results", nargs=-1, required=True, type=click.Path(path_type=Path))
@click.option("--baseline", default=None,
              help="Target the others are compared with, in the same variant and layout (default: the first), or a "
                   "configuration id to compare everything with, e.g. for variants of one target.")
@_gate_options
@click.option("--confirm", is_flag=True,
              help="Run the slower queries again on this machine and fail only on what is slower again.")
@click.option("--markdown", "out_md", type=click.Path(path_type=Path), default=None,
              help="Also write a pull request comment.")
@click.option("--json", "out_json", type=click.Path(path_type=Path), default=None, help="Also write every check as JSON.")
@click.pass_context
def gate_cmd(ctx, results, baseline, confirm, out_md, out_json, **kw) -> None:
    """Fail when a run got slower or wrong: exit 0 pass, 1 regression, 2 can't tell.

    RESULTS is the result.json (or run directory) of one benchmark run with the baseline and the change.
    """
    from . import gate
    from .util import log, write_json

    try:
        if len(results) != 1:
            raise gate.GateError("the baseline and the change must come from the same run; to look at runs of different "
                                 "days side by side use `ldbench report`")
        limits = {c.key: kw[f"max_{c.key}"] for c in gate.CHECKS}
        minimums = {c.key: kw[f"min_{c.key}"] for c in gate.CHECKS}
        checks = gate.checks_with(limits, minimums)
        result = gate.load_result(results[0])
        verdict = gate.evaluate(result, baseline, checks, required=[k for k, v in limits.items() if v is not None])
        if confirm:
            run_dir = results[0] if results[0].is_dir() else results[0].parent
            verdict = gate.confirm(result, verdict, checks, run_dir / "confirm")
        click.echo(gate.text(verdict, checks), nl=False)
        if out_md:
            out_md.parent.mkdir(parents=True, exist_ok=True)
            out_md.write_text(gate.markdown(verdict, checks))
        if out_json:
            write_json(out_json, verdict)
    except (Exception, KeyboardInterrupt) as e:  # noqa: BLE001 - exit 1 means "regression", nothing else may use it
        log.debug("gate failed", exc_info=True)
        click.echo(f"gate: can't tell: {gate.clean(e) or type(e).__name__}", err=True)
        ctx.exit(gate.UNKNOWN)
    ctx.exit(verdict["exit_code"])


@main.command("publish")
@click.argument("run_dir", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--results-repo", type=click.Path(file_okay=False, path_type=Path), required=True,
              help="Checkout of the results repository.")
@click.option("--unlisted", is_flag=True,
              help="Publish as an unlisted run with a secret share_token (excluded from public feeds).")
@click.option("--token-out", type=click.Path(path_type=Path), default=None,
              help="Optional file path to write the generated share_token.")
def publish(run_dir: Path, results_repo: Path, unlisted: bool, token_out: Path | None) -> None:
    """Copy a run (result.json, summary.md, load-test files, profiles) into a results repository checkout."""
    from .publishing import publish_run

    try:
        dest, token = publish_run(run_dir, results_repo, unlisted)
    except ValueError as e:
        raise click.ClickException(str(e)) from e
    if token_out and token:
        token_out.write_text(token)
    click.echo(f"published {run_dir.name} to {dest}{' (unlisted)' if unlisted else ''}")


@main.group("data")
def data_cmd() -> None:
    """Build structured JSON data indexes from published results (no HTML)."""


@data_cmd.command("build")
@click.option("--results", "results_dir", type=click.Path(exists=True, file_okay=False, path_type=Path),
              required=True, help="Directory containing runs/<run_id>/result.json.gz (or result.json).")
@click.option("--out", type=click.Path(path_type=Path), default=Path("web/bench/public"), show_default=True)
@click.option("--repo", default=None, help="owner/name for links (default: $GITHUB_REPOSITORY).")
def data_build(results_dir: Path, out: Path, repo: str | None) -> None:
    site.build_data(results_dir, out, repo)
    click.echo(f"JSON data written to {out}/data/index.json")


@main.group("site")
def site_cmd() -> None:
    """Results site data (JSON only; rendered by web/bench)."""


@site_cmd.command("build")
@click.option("--results", "results_dir", type=click.Path(exists=True, file_okay=False, path_type=Path),
              required=True, help="Directory containing runs/<run_id>/result.json.gz (or result.json).")
@click.option("--out", type=click.Path(path_type=Path), default=Path("web/bench/public"), show_default=True)
@click.option("--repo", default=None, help="owner/name for links (default: $GITHUB_REPOSITORY).")
def site_build(results_dir: Path, out: Path, repo: str | None) -> None:
    site.build_data(results_dir, out, repo)
    click.echo(f"JSON data written to {out}/data/index.json")


# ---------------------------------------------------------------- requests (GitHub form / issues)
@main.group("request")
def request_cmd() -> None:
    """Validated benchmark requests: the only way shared (GitHub) runs are started."""


def _gh_output(**kv) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        return
    with open(path, "a") as f:
        for k, v in kv.items():
            v = str(v)
            if "\n" in v:
                f.write(f"{k}<<__EOF__\n{v}\n__EOF__\n")
            else:
                f.write(f"{k}={v}\n")


def _finish_request(req, out: Path, starts: str | None = None) -> None:
    from . import request as rq

    out.mkdir(parents=True, exist_ok=True)
    if not req.errors and req.manifest is None and req.kind != "sweep" and req.targets != ["external"]:
        from . import manifest

        # what each target adds on top of the baseline; informational, never fails the request
        try:
            req.manifest = manifest.build(req.targets, req.labels)
        except Exception as e:  # noqa: BLE001
            req.manifest = {"version": 1, "error": str(e)[:300], "targets": []}
    (out / "request.json").write_text(req.to_json())
    status = "valid" if not req.errors else "invalid"
    comment = rq.describe(req, starts)
    if req.errors:
        comment += "\n\n**Problems:**\n" + "\n".join(f"- {e}" for e in req.errors)
    (out / "request.md").write_text(comment + "\n")
    runner, remote, cluster_type = None, "", ""
    if not req.errors:
        runner = profiles.cluster(req.profile)["runner"]
        remote = (profiles.cluster(req.profile).get("remote") or {}).get("kind", "")
        cluster_type = (profiles.cluster(req.profile).get("cluster") or {}).get("type", "docker")
    _gh_output(status=status, runner=runner or "", remote=remote, cluster_type=cluster_type, request=req.to_json(),
               # may start without a maintainer (issue-benchmark.yml still applies the per-author limit)
               auto_approve="true" if rq.auto_approve_blocker(req) is None else "false",
               # auto-approved runs execute untrusted code: read-only token, no secrets, caches of their own
               untrusted="true" if req.auto_approved else "false",
               dataset_key=f"dataset-{req.benchmark}-sf{req.scale_factor}-{'+'.join(sorted(req.layouts))}",
               dataset_prefix=f"dataset-{req.benchmark}-sf{req.scale_factor}-",
               # copies written by targets under test are rebuilt every run and stay out of the shared cache
               dataset_save="false" if req.loaders else "true")
    click.echo(comment)
    if req.errors:
        sys.exit(2)


@request_cmd.command("from-inputs")
@click.option("--out", type=click.Path(path_type=Path), default=Path("request"), show_default=True)
def request_from_inputs(out: Path) -> None:
    """Build a request from REQ_* environment variables (workflow form inputs)."""
    from . import request as rq

    e = os.environ
    targets = [e.get("REQ_BASELINE", ""), e.get("REQ_CHANGE", "")] + e.get("REQ_MORE_TARGETS", "").split()
    req = rq.validate(rq.Request(
        targets=[t for t in targets if t.strip()], benchmark=e.get("REQ_BENCHMARK", "tpch"),
        scale_factor=e.get("REQ_SCALE_FACTOR", "1"), profile=e.get("REQ_PROFILE", "gh-standard"),
        preset=e.get("REQ_PRESET", "standard"), queries=e.get("REQ_QUERIES") or "all",
        layouts=e.get("REQ_LAYOUTS", ""), loaders=e.get("REQ_LOADERS", ""), labels=e.get("REQ_LABELS", ""),
        match=e.get("REQ_MATCH") or None,
        variants=None if e.get("REQ_VARIANTS", "none") in ("", "none") else e["REQ_VARIANTS"],
        publish=e.get("REQ_PUBLISH", "false") == "true", profile_mode=e.get("REQ_PROFILE_MODE") == "true",
        access_control=e.get("REQ_ACCESS_CONTROL") or None, load_preset=e.get("REQ_LOAD_PRESET") or None,
        run_labels=e.get("REQ_RUN_LABELS", ""), **rq.replay_fields_from_text(e.get("REQ_REPLAY")),
        title=(e.get("REQ_TITLE") or e.get("REQ_DESCRIPTION") or "")[:150] or None,
        description=(e.get("REQ_DESCRIPTION") or "")[:2000] or None,
        kind=e.get("REQ_KIND", "request"), requested_by=e.get("GITHUB_ACTOR"),
        issue=int(e["REQ_ISSUE"]) if e.get("REQ_ISSUE") else None,
    ))
    _finish_request(req, out)


@request_cmd.command("from-json")
@click.option("--out", type=click.Path(path_type=Path), default=Path("request"), show_default=True)
def request_from_json(out: Path) -> None:
    """Validate a request passed as JSON in REQ_JSON (used by workflows calling each other)."""
    from . import request as rq

    d = json.loads(os.environ["REQ_JSON"])
    d.pop("errors", None)
    d.pop("manifest", None)  # always resolved here, never taken from the caller
    _finish_request(rq.validate(rq.Request(**d)), out)


@request_cmd.command("sweep")
@click.option("--every", default=10, show_default=True)
@click.option("--from", "from_", type=int, default=None)
@click.option("--to", default="latest", show_default=True)
@click.option("--include", default="", help="Comma-separated extra release versions to include, e.g. 476.")
@click.option("--benchmark", "-b", default="tpch")
@click.option("--sf", default="1")
@click.option("--profile", default="gh-standard")
@click.option("--preset", default="standard")
@click.option("--layouts", default="", help="Comma-separated layouts (default: the benchmark's default).")
@click.option("--kind", default="sweep")
@click.option("--publish", is_flag=True, default=False, help="Publish results to the public site.")
@click.option("--out", type=click.Path(path_type=Path), default=Path("request"), show_default=True)
def request_sweep(every, from_, to, include, benchmark, sf, profile, preset, layouts, kind, publish, out) -> None:
    """Request for a release sweep (newest, newest-N, ...), oldest version as baseline.
    With --every 1 --kind release it compares the newest release with the previous one."""
    from . import request as rq

    extra = [int(x.strip()) for x in include.split(",") if x.strip().isdigit()]
    versions = sorted(set(sweep_versions(every, from_, to)) | set(extra))
    if kind == "release":
        versions = versions[-2:]
    title = (f"Trino {versions[-1]} vs {versions[0]} (new release)" if kind == "release"
             else f"Trino releases every {every}: {versions[0]}..{versions[-1]}")
    req = rq.validate(rq.Request(targets=[str(v) for v in versions], benchmark=benchmark, scale_factor=sf,
                                 profile=profile, preset=preset, kind=kind, title=title, layouts=layouts,
                                 publish=publish, requested_by=os.environ.get("GITHUB_ACTOR")))
    _finish_request(req, out)


@request_cmd.command("by-tag")
@click.option("--target", "-t", "targets", multiple=True, required=True, help="Targets, baseline first.")
@click.option("--tags", required=True, help="Query tags, comma separated (any of them), e.g. window,recursive.")
@click.option("--profile", default="gh-standard", show_default=True)
@click.option("--preset", default="standard", show_default=True)
@click.option("--access-control", default="none", show_default=True)
@click.option("--sf", default="1", show_default=True)
@click.option("--publish", is_flag=True, default=False, help="Publish results to the public site.")
def request_by_tag(targets, tags, profile, preset, access_control, sf, publish) -> None:
    """One request per benchmark that has queries with the tags (GitHub output `requests`, a JSON list for a
    matrix), so one kind of query runs from every benchmark."""
    from . import request as rq

    names = [t.strip() for t in tags.split(",") if t.strip()]
    selection = ",".join(f"tag:{t}" for t in names)
    out, lines = [], []
    for name in benchmarks.builtin():
        req = rq.validate(rq.Request(targets=list(targets), benchmark=name, scale_factor=sf, profile=profile,
                                     preset=preset, queries=selection, access_control=access_control,
                                     publish=publish,
                                     title=f"{' / '.join(names)} queries of {name}: {' vs '.join(targets)}",
                                     kind="manual", requested_by=os.environ.get("GITHUB_ACTOR")))
        if req.errors:
            lines.append(f"- {name}: skipped ({'; '.join(req.errors)[:200]})")
            continue
        lines.append(f"- {name}: {len(rq.selected_queries(req))} queries")
        out.append(req.to_json())
    click.echo("\n".join(lines))
    if not out:
        raise click.ClickException("no benchmark has queries with these tags for this profile")
    _gh_output(requests=json.dumps(out))


@request_cmd.command("from-issue")
@click.option("--out", type=click.Path(path_type=Path), default=Path("request"), show_default=True)
def request_from_issue(out: Path) -> None:
    """Parse the benchmark issue form from ISSUE_BODY / ISSUE_TITLE / ISSUE_NUMBER / ISSUE_AUTHOR."""
    from . import request as rq

    e = os.environ
    req = rq.parse_issue(e.get("ISSUE_BODY", ""), e.get("ISSUE_TITLE"), int(e.get("ISSUE_NUMBER") or 0) or None,
                         e.get("ISSUE_AUTHOR"))
    _finish_request(req, out)


@request_cmd.command("prepare")
@click.argument("request_file", type=click.Path(exists=True, path_type=Path))
@click.option("--out", type=click.Path(path_type=Path), required=True, help="JSON file for LDBENCH_RESOLVED.")
def request_prepare(request_file: Path, out: Path) -> None:
    """Build the request's pull-request and branch targets and push them to the image cache (LDBENCH_IMAGE_CACHE),
    so a run on a cluster elsewhere (Kubernetes) only pulls them. The workflow runs this in a step without the
    cluster's credential, then the run with LDBENCH_RESOLVED=<out> and LDBENCH_NO_BUILDS=1."""
    from . import colab

    resolved = colab.prepare(request_file)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(resolved, default=str))
    click.echo(f"prepared {len(resolved)} source target(s): {', '.join(resolved) or 'none'}")


@request_cmd.command("cleanup")
@click.option("--stop", is_flag=True, help="First end the runs of this CI job that are still going. For the last step "
                                           "of a job: a cancelled step can end before the run it started.")
def request_cleanup(stop: bool) -> None:
    """Remove what a killed run of this machine left in its Kubernetes namespace, and the servers of its command
    cluster. Runs that are still going are left alone. Does nothing when every run ended by itself."""
    from . import kube

    if stop and not kube.ci_job():
        raise click.ClickException("--stop ends the runs of a CI job, and this is none: end the run itself")
    servers = command_cluster.cleanup(stop)   # first: these cost money
    namespaces = kube.cleanup(stop)
    if not servers:
        raise click.ClickException("servers may still be running, see above. Run this again, or remove them yourself")
    if not namespaces:
        raise click.ClickException("not everything could be removed, see above. Run this again; the next run in the "
                                   "namespace also removes it, after 10 minutes")


@request_cmd.command("run")
@click.argument("request_file", type=click.Path(exists=True, path_type=Path))
@click.option("--output", "-o", type=click.Path(path_type=Path), default=Path("results"), show_default=True)
def request_run(request_file: Path, output: Path) -> None:
    """Run a validated request (builds the dataset if needed)."""
    from . import progress

    try:
        run_request(request_file, output)
    except BaseException:
        progress.get().finish(ok=False)
        raise


def run_request(request_file: Path, output: Path) -> Path:
    """Run a validated request file, wherever its cluster profile runs (this machine, a cluster it deploys or an
    existing cluster, or a remote Colab runtime); returns the run directory. Used by the GitHub workflow and the
    GitLab bot alike."""
    from . import request as rq

    req = rq.load(request_file)
    if req.errors:
        raise click.ClickException("; ".join(req.errors))
    prof = profiles.cluster(req.profile)
    if prof.get("remote") and not os.environ.get("LDBENCH_ON_REMOTE"):
        # the profile's machine is elsewhere (a Colab runtime): run the request there and fetch the results
        from . import colab, progress

        progress.get().phase("remote", "colab")   # the measurements run on the Colab runtime
        run_dir = colab.run_request(request_file, output, prof)
        if run_dir is None:
            raise click.ClickException("the remote run produced no results")
        summary = (run_dir / "summary.md").read_text()
        click.echo(summary)
        if os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
                f.write(summary + "\n")
        _gh_output(run_dir=run_dir, run_id=run_dir.name)
        progress.get().finish()
        return run_dir
    return _execute(rq.to_run_config(req), output, build_dataset=True).parent


@main.group("progress")
def progress_cmd() -> None:
    """Progress of a running request: the issue comment, and the LakeDive server's per-run progress record."""


@progress_cmd.command("register")
@click.option("--server", required=True, help="LakeDive server, e.g. https://bench.lakedive.org.")
@click.option("--issue", type=int, required=True, help="The request's issue number.")
def progress_register(server: str, issue: int) -> None:
    """Register a new per-run token for this CI run (CI OIDC token: `id-token: write` on GitHub, LDBENCH_ID_TOKEN
    on GitLab) and print it. The measurement gets it as LDBENCH_PROGRESS_TOKEN; it can only write this run's
    progress."""
    from . import progress

    token = progress.new_token()
    progress.register(server, issue, token)
    click.echo(token)


@progress_cmd.command("end")
@click.option("--server", required=True)
@click.option("--issue", type=int, required=True)
@click.option("--conclusion", type=click.Choice(["success", "failure", "cancelled", "skipped"]), required=True)
def progress_end(server: str, issue: int, conclusion: str) -> None:
    """Mark this CI run's progress record ended (the server forgets the token)."""
    from . import progress

    progress.end(server, issue, conclusion)


@progress_cmd.command("fetch")
@click.option("--server", required=True)
@click.option("--issue", type=int, required=True)
@click.option("--out", type=click.Path(path_type=Path), required=True, help="Where to write the progress JSON.")
def progress_fetch(server: str, issue: int, out: Path) -> None:
    """Write the run's progress as the server has it (sanitized) to --out; the run token is LDBENCH_PROGRESS_TOKEN.
    Leaves --out as it is when the server has none yet."""
    from . import progress

    token = os.environ.get("LDBENCH_PROGRESS_TOKEN")
    if not token:
        raise click.ClickException("LDBENCH_PROGRESS_TOKEN is not set")
    data = progress.fetch(server, issue, token)
    if data:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(data) + "\n")


@progress_cmd.command("comment")
@click.option("--file", "path", type=click.Path(path_type=Path), default=None,
              help="Progress JSON (untrusted: only checked fields are shown). Missing or unreadable: no progress.")
@click.option("--workflow-url", default=None, help="Link to the workflow run or pipeline job.")
@click.option("--finished", type=click.Choice(["success", "failure", "cancelled", "skipped"]), default=None,
              help="Conclusion of the measurement job once it ended.")
def progress_comment(path: Path | None, workflow_url: str | None, finished: str | None) -> None:
    """Print the issue comment of a started request (workflow link, progress, marker for the MCP server)."""
    from . import progress

    if workflow_url and not re.fullmatch(r"https://[A-Za-z0-9.-]+(?::\d+)?/[A-Za-z0-9._~/%-]+", workflow_url):
        raise click.BadParameter("not a plain https link", param_hint="--workflow-url")
    data = progress.read(path) if path else None
    click.echo(progress.comment(data, workflow_url, finished), nl=False)


@main.group("colab")
def colab_cmd() -> None:
    """Runs on Google Colab runtimes (cluster profiles with `remote: {kind: colab}`)."""


@colab_cmd.command("prepare")
@click.argument("request_file", type=click.Path(exists=True, path_type=Path))
@click.option("--out", type=click.Path(path_type=Path), required=True, help="JSON file for LDBENCH_COLAB_RESOLVED.")
def colab_prepare(request_file: Path, out: Path) -> None:
    """Build the request's pull-request and branch targets and push them to the image cache (needs docker), so the
    Colab run only pulls them. The workflow runs this in a step without the Colab credential."""
    from . import colab

    resolved = colab.prepare(request_file)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(resolved, default=str))
    click.echo(f"prepared {len(resolved)} source target(s): {', '.join(resolved) or 'none'}")


@main.group("profiles")
def profiles_cmd() -> None:
    """Cluster profiles, presets, variants and access control profiles that requests can choose from."""


@profiles_cmd.command("list")
def profiles_list() -> None:
    from . import profiles

    for name, p in profiles.clusters().items():
        click.echo(f"{name:16s} {p['status']:9s} runner={p['runner']:20s} SF {p['scale_factors']}  {p['title']}")
    click.echo("presets: " + ", ".join(profiles.presets()))
    click.echo("variants: " + ", ".join(profiles.variants()))
    click.echo("access control: none, " + ", ".join(profiles.access_controls()))
    click.echo("load tests: " + ", ".join(profiles.load_presets()))
    click.echo("storage delays (run configs and --storage-delay only): " + ", ".join(profiles.storage_delays()))


@profiles_cmd.command("check")
@click.option("--repo-root", type=click.Path(exists=True, file_okay=False, path_type=Path), default=Path("."))
def profiles_check(repo_root: Path) -> None:
    """Check that the workflow form and the issue form offer exactly the available choices."""
    from . import profiles

    expected = {
        "profile": [n for n, p in profiles.clusters().items() if p["status"] == "available"],
        "preset": list(profiles.presets()),
        "variants": ["none", *profiles.variants()],
        "access_control": ["none", *(n for n, a in profiles.access_controls().items() if a.get("requests", True))],
        "load_preset": ["no", *profiles.load_presets()],
    }
    from .replay import CLIENT_MODES

    form_only = {"replay_identity": ["impersonate", "single-user"],   # replay.ReplaySpec identity modes
                 "replay_source_from": list(CLIENT_MODES), "replay_client_tags_from": list(CLIENT_MODES)}
    wf = yaml.safe_load((repo_root / ".github/workflows/benchmark.yml").read_text())
    inputs = wf.get("on", wf.get(True))["workflow_dispatch"]["inputs"]
    form = yaml.safe_load((repo_root / ".github/ISSUE_TEMPLATE/benchmark.yml").read_text())
    form_opts = {b["id"]: [o.split()[0] for o in b["attributes"].get("options", [])]
                 for b in form["body"] if b.get("type") == "dropdown"}
    problems = [x for p in profiles.clusters().values() for x in login.profile_problems(p)]
    for key, want in expected.items():
        if inputs[key].get("options") != want:
            problems.append(f"benchmark.yml input {key}: {inputs[key].get('options')} != {want}")
        # GitHub issue forms reserve the option "None"; the form says "defaults" instead
        form_want = ["defaults" if w == "none" else w for w in want]
        if form_opts.get(key) != form_want:
            problems.append(f"issue form {key}: {form_opts.get(key)} != {form_want}")
    for key, want in form_only.items():
        if form_opts.get(key) != want:
            problems.append(f"issue form {key}: {form_opts.get(key)} != {want}")
    mcp = repo_root / "mcp" / "src" / "index.ts"
    if mcp.exists():   # the MCP server's choice lists (open_benchmark_issue) must offer the same names
        import re as _re

        text = mcp.read_text()
        for const, key in (("PRESETS", "preset"), ("VARIANTS", "variants"), ("ACCESS_CONTROLS", "access_control"),
                           ("LOAD_PRESETS", "load_preset")):
            m = _re.search(rf"const {const} = \[([^\]]*)\]", text)
            got = _re.findall(r'"([^"]+)"', m.group(1)) if m else None
            want = ["defaults" if w == "none" else w for w in expected[key]]
            if got != want:
                problems.append(f"mcp/src/index.ts {const}: {got} != {want}")
    for b in form["body"]:
        for o in (b.get("attributes") or {}).get("options", []) or []:
            if str(o).strip().lower() == "none":
                problems.append(f"issue form {b.get('id')}: option 'None' is reserved by GitHub")
    for p in problems:
        click.echo(p)
    if problems:
        sys.exit(1)
    click.echo("workflow and issue form choices match the profiles")


if __name__ == "__main__":
    main()
