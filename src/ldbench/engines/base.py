"""Engine plugin interface: what the core calls, and nothing else.

An engine plugin knows how to turn a user-supplied target string (release, image, fork
and branch, ...) into something runnable, how to start it against the shared stack, and
how to execute SQL and report engine-native metrics. Everything else (datasets, query
selection, translation, repetitions, validation, results, reports) is engine-agnostic.

`Engine`, `RunningEngine` and `EngineSession` are what every plugin implements. Everything optional is a
capability: the engine names it in `capabilities` and then has the hook listed in `CAPABILITIES`. The core never
calls the hook of a capability the engine does not name; it records the feature as `not_supported`, which is
neither a failure nor a zero. `ldbench engines check <name>` tests an implementation.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Protocol

# capability -> (the object that has the hook, the hook)
CAPABILITIES: dict[str, tuple[str, str]] = {
    "explain": ("session", "explain"),                  # plan text of a query, for plan changes
    "query_profile": ("session", "query_profile"),      # profile mode: where the time of one execution went
    "concurrent_sessions": ("running", "session"),      # load tests: several sessions that run at the same time
    "telemetry": ("running", "sampler"),                # the cluster's state while a run goes on
    "cluster_profile": ("running", "cluster_profile"),  # what the cluster shows about its settings
    "cpu_profile": ("running", "cpu_profile"),          # profile mode: an extra, untimed pass
    "access_control": ("engine", "start"),              # start() accepts `access_control`
    "external": ("engine", "prepare_external"),         # existing clusters that hold their own tables
    "kubernetes": ("engine", "start"),                  # start() deploys into a namespace (kube)
    "command": ("engine", "start"),                     # start() deploys with a profile's scripts (command_cluster)
    "storage_proxy": ("engine", "start"),               # start() reads S3 at stack.engine_s3_endpoint()
}

# `error_kind` of an exception of execute(). Without one, the statement is counted as failed ("error").
ERROR_KINDS = (
    "timeout",            # a limit of the engine: time, CPU, data to scan
    "cancelled",          # somebody stopped it
    "rejected",           # the engine was too busy: a full queue, no memory left for it
    "engine_restarted",   # the engine ended while the statement ran, and not because of the statement
)

# Targets that only need a download: resolved in parallel. Others may be built, one at a time.
PULLED_SPEC = re.compile(r"(?:latest|(?:release:|trino:)?\d+|image:.+)")


@dataclass
class ResolvedTarget:
    """A concrete, reproducible engine build."""

    engine: str
    spec: str                      # what the user asked for, e.g. "github:me/trino@my-branch"
    image: str | None              # runnable docker image; None for an engine that is not started from one
    version: str                   # engine version string, e.g. "484" or "485-SNAPSHOT"
    version_number: int | None     # Trino's release number, for its config profiles and history; others: None
    # kind, repo, ref, commit, image digest... The kinds "release" and "pypi" are official releases: with a version that is
    # only numbers (2.0.1) they are in the release history on the site.
    source: dict[str, Any] = field(default_factory=dict)


def build_hashes(source: dict[str, Any]) -> dict[str, str]:
    """{file: SHA-256} of all that a build consists of, from its build.json or from the `source` in a result,
    which can hold anything. Empty when it does not say."""
    try:
        extensions = (source.get("extensions") or {}).items()
        found = {**(source.get("wheels") or {}), **{name: e["sha256"] for name, e in extensions}}
        if all(isinstance(x, str) for x in found.values()):
            return found
    except (AttributeError, KeyError, TypeError):
        pass
    raise ValueError("the recorded hashes cannot be read")

@dataclass
class StatementResult:
    """One executed statement.

    `rows` hold Python values, so that results of different engines can be compared (validate.exact_cell):
    None for NULL; bool; int for every integer type, exact; float; Decimal; str; bytes; date; time; datetime, with
    tzinfo for a timestamp with time zone (the instant is compared, not the zone) and without for one that has none;
    timedelta for a day-time interval and the str "<years>-<months>" for a year-month one; list for an array, tuple
    for a row (field names are not compared), dict for a map. Anything else is compared as its str().
    `wall_ms` runs from sending the statement until the last row was read.
    `engine_stats` are the engine's own numbers. Those with the meaning of a Trino statistic use its name, so
    reports show them side by side: total_cpu_ms, planning_ms, queued_ms, physical_input_bytes,
    physical_input_positions, peak_user_memory_reservation_bytes, spilled_bytes. Leave out what the engine
    does not report; 0 means it was measured and was zero."""

    rows: list[tuple] | None
    columns: list[str] | None
    query_id: str | None
    wall_ms: float
    engine_stats: dict[str, Any]
    row_count: int | None = None   # rows returned (also when they were not kept)


class EngineSession(Protocol):
    """A connection. One thread uses it at a time, except for cancel()."""

    def execute(self, sql: str, fetch: bool = True) -> StatementResult:
        """Run one statement and read its whole result. `fetch=False`: the rows are only counted (`row_count`) and
        `rows` may be None; do not keep them in memory. A failed or cancelled statement raises, and the session stays
        usable. The exception may have an `error_kind` of ERROR_KINDS, which a load test counts by."""

    def cancel(self) -> None:
        """Stop the running statement, called from another thread; does nothing when none runs, also not to the next
        statement. For a query over the time limit it is called again and again until execute() is back, so it may
        come several times, or before the engine knows the statement. It must not wait for the statement to end."""

    def close(self) -> None: ...

    # Optional:
    #   explain(sql) -> str | None                      ("explain") the plan as text, without running the query
    #   query_profile(sql) -> dict                      ("query_profile") run the statement with whatever profiling
    #                                                   the engine needs switched on (and off again), and return what
    #                                                   it reports in the format of ldbench/queryprofile.py. Leave
    #                                                   out what it does not report. Published: no SQL, values of the
    #                                                   data, host names, users or storage locations.


class RunningEngine(Protocol):
    target: ResolvedTarget
    # Stored in result.json and published, like the text of every exception and plan: no secrets. The core masks only
    # the key of the storage (stack.mask_secrets). The report compares `settings` ({name: value}) between
    # configurations; `client` says how the harness reaches the engine when that is not HTTP ("in-process":
    # in its own process or a child of it; "network": the service of _service.py), because wall time includes fetching
    # the result. Wall times of the same engine reached in two ways are not compared.
    # `restarts`: a list of texts, one for each time the engine ended and was started again between start() and stop()
    # (a crash, too much memory); the engine adds to it, and the reports show it.
    # `notes`: a list of texts, what a reader must know to compare this engine; the reports show them.
    # On an existing cluster: `cluster` {version, environment, workers, nodes, url}, for the version and the machine
    # of the run (target.version is only "external" there).
    effective_config: dict[str, Any]

    def session(self, schema: str | None, session_properties: dict[str, Any],
                user: str | None = None) -> EngineSession:
        """A session whose unqualified table names are those of `schema` in the run's catalog (`iceberg` on the
        shared stack). `user`: run as this user; set with access control or when a load test uses distinct user names
        (`load.distinct_users`).

        With "concurrent_sessions", sessions are opened and used in several threads at the same time, and:
        * their statements run at the same time, not one after the other;
        * closing or cancelling one does not change the results of the others. When the engine cannot stop a statement
          without ending the others, those fail with the error_kind "engine_restarted";
        * a restart is in effective_config["restarts"] before the statements it ended fail. A load test then counts
          all of them as "engine_restarted", also the one that caused it when another one ran at the same time;
        * what the engine warmed up (caches, compiled code, a running process) stays when sessions are closed, also
          when all are: a load test closes them between its levels."""

    def stop(self) -> None:
        """Stop what start() started; the next configuration starts right after."""

    # Optional:
    #   sampler(interval) -> Sampler                     ("telemetry") e.g. interval "5s"; not started yet
    #   cluster_profile(annotations) -> dict             ("cluster_profile") JSON; `annotations` of the run config
    #   cpu_profile(queries, sessions, dest) -> dict     ("cpu_profile") `queries`: benchmarks.Query to run;
    #                                                    sessions(user) -> session; files go to `dest`. Returns the
    #                                                    configuration's part of `profile` (all but errors optional,
    #                                                    a missing number is shown as "n/a"):
    #                                                      errors: [str]; files: [name in dest]
    #                                                      queries: {query id: {wall_ms (required), total_cpu_ms,
    #                                                        operators: [{operator, cpu_share 0..1}] by CPU, error,
    #                                                        counters: {name: change during the query}}}
    #                                                      cpu_event, cpu_pass_seconds; jmx_tables (JVM engines: which
    #                                                        of the gc_, jit_ and allocated_bytes counters exist)
    #                                                    and {cpu,alloc}.collapsed in `dest` (nanoseconds / bytes per
    #                                                    stack) for the hottest frames
    #   opa_request_count() -> int | None                (access_control) requests the policy server answered so
    #                                                    far; the core reads it before and after every query
    #   opa_memory_bytes() -> int | None                 (access_control) its memory, read after every query. Both are
    #                                                    those of opa.Server, whose cpu_targets() belong to the
    #                                                    engine's too
    #   cpu_targets() -> list[dict]                      (optional) control groups, processes, Docker containers,
    #                                                    Kubernetes pods or remote CPU meters to measure with cgroup
    #                                                    v2 (`engine_cpu_ms`), e.g. [{"name": ..., "role": ...,
    #                                                    "pid": ... | "docker": ... | "cgroup": ... | "meter": ...}].
    #                                                    Leave unimplemented (or return []) when not measurable.


class Engine(Protocol):
    name: str                      # the name in run configs; the entry point has the same one
    sql_dialect: str               # SQLGlot dialect; "trino" gets the canonical SQL as it is
    capabilities: frozenset[str]   # of CAPABILITIES

    def resolve(self, spec: str) -> ResolvedTarget:
        """The build a target string means, built or pulled if needed. Called more than once per run, so a
        repeated call must be cheap and give the same build. Specs like PULLED_SPEC are resolved in several threads
        at once, also the same one twice."""

    def start(self, target: ResolvedTarget, overrides: dict[str, Any], resources: dict[str, Any], *,
              cluster: dict[str, Any] | None = None, catalogs: tuple[str, ...] = ("iceberg",), label: str = "run",
              access_control: dict[str, Any] | None = None) -> RunningEngine:
        """A fresh engine that is ready for queries, reading the tables of `ldbench.stack.STACK`.

        `overrides`: config / catalog / session / jvm / resource_groups of the configuration (`session` is also
        passed to every session). `resources`: {memory, cpus} per node. `cluster`: the run config's cluster
        section ({type, workers, ...}). `label`: names the configuration, e.g. for a work directory. Raise
        ValueError for a setting, cluster or number of workers the engine does not have, instead of ignoring it.

        `access_control` (None: off): the access control profile. With the profile `rules` its key `rules` holds the
        benchmark's rules.yaml (None: nobody is restricted), which the engine enforces with its own access control:
          tables        the tables the rules apply to, in the schema of the run
          row_filters   name -> {column, op, value} (a column of the table), or {lookup, keys, where, user_column}: a
                        row of the table `lookup` has the same `keys` (column of the filtered table: column of
                        `lookup`), meets every condition in `where` and has the current user in `user_column`
                        (both optional)
          column_masks  name -> {column: {kind: "null" | hash | keep_suffix, keep}}
          users         user -> {row_filter, column_masks}: names of the two above. All other users see everything
        Raise ValueError for a rule the engine cannot express, never run without it. If only some rules can be
        expressed, name their kinds in `access_rules` (below), and sessions of the other users must fail. The user comes
        with RunningEngine.session().
        An engine that asks an OPA server instead has a profile of its own with `engines: [<name>]`, like
        profiles/access/opa.yaml, and starts the server with ldbench.opa, on every type of cluster.

        With "command": call command_cluster.start(cluster, env, label) and, from stop(), release() of the
        deployment it returns. `env` is what the profile's scripts get: LDBENCH_ENGINE (the engine's name, so
        that one `restart` script can start several engines on the same servers), LDBENCH_IMAGE,
        LDBENCH_VERSION, LDBENCH_LABEL, LDBENCH_CONFIG_DIR and command_cluster.sizes(cluster, resources).
        Configurations with the same cluster section and resources share a deployment if it has a `restart`,
        also when their engines differ. When the engine does not get ready, call close() instead: the servers
        are then not used again. Access rules work as on any other cluster: write what your engine needs for them into
        LDBENCH_CONFIG_DIR before command_cluster.start(), with the rest of its configuration."""

    # Optional, looked up when they are needed:
    #   timeout_settings(timeout) -> dict | None         session properties that limit a query to `timeout` ("10m").
    #                                                    Without it the core cancels the query itself.
    #   access_rules: frozenset[str]                     ("access_control") the kinds of rules the engine enforces, when
    #                                                    it is not all of them: filter:column, filter:lookup,
    #                                                    filter:user-lookup (with `user_column`), mask:null,
    #                                                    mask:hash, mask:keep_suffix. Queries of users with another
    #                                                    kind are recorded as not supported, with the kind, and the
    #                                                    others run
    #   single_node: bool                                True: a run config with workers is refused before it starts
    #   check_stack(cluster) -> None                     ValueError when the engine cannot read `ldbench.stack.STACK`
    #                                                    on that cluster (a section or None), e.g. without keys for it;
    #                                                    called before a run starts
    #   prepare_tables(schemas) -> None                  for an engine that has to know the tables before it starts:
    #                                                    called once per run, before anything starts, with the schemas
    #                                                    of the run, which are built. ValueError refuses the run
    #   tables_changed(schemas) -> str | None            called once when everything was measured: why the engine may
    #                                                    have read other tables than prepare_tables() saw. The results
    #                                                    then count as failed
    #   release, check_config(overrides), resolve(spec, recorded)
    #                                                    only of built-in engines in a process of this
    #                                                    machine, for `ldbench gate --confirm`, which does
    #                                                    not trust the result it repeats: the pattern of an
    #                                                    exact release; ValueError for settings a run config
    #                                                    must not have; the build with exactly the `recorded`
    #                                                    hashes, compared before any of it runs
    #   overrides_dir: Path                              the plugin's own query overrides,
    #                                                    <benchmark>/[sf<N>/]<query>.sql with a `-- reason:` line
    #   monitoring_catalogs: tuple[str, ...]             catalogs start() has to add for sampler() / cpu_profile()
    #   normalize_plan(text) -> str                      ("explain") the plan without what changes between two runs
    #                                                    of the same plan; its hash tells "plan changed"
    #   plan_joins(text) -> dict[str, int]               ("explain") join operators by kind and distribution
    #   prepare_external(cluster, bench, scale_factor,   ("external") `cluster: {type: external}`: check the tables
    #                    schemas) -> None                of each {layout: schema} there, or load them


class Sampler(Protocol):
    samples: list[dict]            # flat dicts with `ts` (epoch seconds)

    def start(self) -> None: ...
    def stop(self) -> None: ...
    def info(self) -> dict: ...    # interval, what is missing, errors
