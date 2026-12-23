"""Benchmark requests from the GitHub form or an issue: parse, validate, turn into a run.

Everything in a request is untrusted text. It is only ever read by this module (never
interpolated into shell commands) and every field is checked against a whitelist:
target syntax, benchmark, scale factor allowed by the cluster profile, preset and variant
names that exist in the repository, and a bounded query filter.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import attributes, benchmarks, login, profiles, runconfig
from . import manifest as feature_manifest
from .util import strip_generated_footer

# Targets allowed in shared runs: releases, published images, GitHub forks/branches/commits
# and pull requests. Local paths and arbitrary URLs are not accepted.
_NAME = r"[A-Za-z0-9_.-]+"
_REF = r"[A-Za-z0-9_./-]+"
TARGET_PATTERNS = [
    r"latest",
    r"external",
    r"(?:release:|trino:)?\d{3,4}",
    rf"image:[a-z0-9.-]+(?::\d+)?(?:/{_NAME})+(?::{_NAME}|@sha256:[0-9a-f]{{64}})?",
    rf"github:{_NAME}/{_NAME}@{_REF}",
    rf"https://github\.com/{_NAME}/{_NAME}/(?:tree|commit)/{_REF}",
    rf"pr(?:-base)?:(?:{_NAME}/{_NAME}#)?\d+",
]
_TARGET_RX = re.compile("^(?:" + "|".join(TARGET_PATTERNS) + ")$")

# Engines a request can run, reviewed like the profiles. A request has no field for the engine; one that is added
# may only offer these, and an installed plugin (engines.GROUP) never belongs here.
ENGINES = ("trino",)

BENCHMARK_LABELS = {"tpch": "tpch", "tpc-h": "tpch", "tpcds": "tpcds", "tpc-ds": "tpcds"}


class RequestError(ValueError):
    pass


@dataclass
class Request:
    targets: list[str]
    benchmark: str = "tpch"
    scale_factor: str = "1"
    profile: str = "gh-standard"
    preset: str = "standard"
    layouts: list[str] = field(default_factory=list)
    queries: str = "all"
    match: str | None = None
    variants: str | None = None
    # access control profile (profiles/access/: opa, opa-batched) or None; the cluster profile must allow it
    access_control: str | None = None
    publish: bool = False
    profile_mode: bool = False
    # a load test preset (profiles/load/): concurrent users instead of one query at a time; None: no load test
    load_preset: str | None = None
    # replay of a window of the cluster's audit table (cluster profiles with a `replay:` section); None: no replay
    replay_table: str | None = None
    replay_from: str | None = None
    replay_to: str | None = None
    replay_filters: str | None = None     # text: `sources=a,b; !users=c; min_wall_time=1s` (replay.parse_filters)
    replay_speed: str = "1"               # levels, e.g. "1,1.5,2"
    replay_multiplier: str = "1"          # levels, e.g. "1,2"
    replay_identity: str = "impersonate"  # or single-user
    replay_source_from: str = "audit"       # the source of the replayed queries: audit (as originally) or ignore
    replay_client_tags_from: str = "audit"  # their client tags: audit or ignore
    # recorded with the run (`annotations`): labels to find and compare runs by, and what the cluster does not show
    run_labels: list[str] = field(default_factory=list)
    resource_groups_config: str | None = None   # the resource group JSON of the cluster (text)
    caching: str | None = None
    # which engines write the datasets: "default" (the pinned loader) and/or target roles
    # ("baseline", "change", "target2", ...); each one writes its own copy of every layout
    loaders: list[str] = field(default_factory=list)
    # optional names of the targets in order (e.g. the branch a commit was taken from)
    labels: list[str | None] = field(default_factory=list)
    # commits of each target on top of the baseline (manifest.build); computed, never user input
    manifest: dict | None = None
    title: str | None = None
    description: str | None = None
    kind: str = "request"
    issue: int | None = None
    requested_by: str | None = None
    # started without a maintainer (issue-benchmark.yml sets it, never the issue text): the run is treated as
    # untrusted code, with a read-only token, no secrets and caches of its own
    auto_approved: bool = False
    errors: list[str] = field(default_factory=list)

    def to_json(self) -> str:
        d = asdict(self)
        d.pop("errors")
        return json.dumps(d)


def _none(v: str | None) -> str | None:
    if v is None:
        return None
    v = v.strip()
    return None if v in ("", "_No response_", "None", "none", "-") else v


def validate(req: Request) -> Request:
    errs: list[str] = []
    req.targets = [t.strip() for t in req.targets if t and t.strip()]
    if not req.targets:
        errs.append("at least one target is required")
    for t in req.targets:
        if len(t) > 200 or not _TARGET_RX.match(t):
            errs.append(f"target `{t[:80]}` is not an accepted form (release number, `image:...`, "
                        "`github:owner/repo@ref`, a GitHub tree/commit URL, `pr:N`, `pr-base:N`)")
    req.load_preset = None if (req.load_preset or "no").strip().lower() in ("", "no", "none") else req.load_preset.strip()
    req.replay_table = (req.replay_table or "").strip() or None
    if req.replay_table in ("_No response_",):
        req.replay_table = None
    req.benchmark = BENCHMARK_LABELS.get((req.benchmark or "").strip().lower().split(" ")[0], req.benchmark)
    if req.benchmark not in benchmarks.available():
        errs.append(f"unknown benchmark `{req.benchmark}`")
    try:
        prof = profiles.cluster(req.profile)
        if prof.get("status") != "available":
            errs.append(f"cluster profile `{req.profile}` is {prof.get('status')}: it has no hardware yet")
        errs += login.profile_problems(prof)
        req.scale_factor = benchmarks.format_sf(req.scale_factor)
        allowed = profiles.scale_factors(prof, req.benchmark)
        if req.scale_factor not in allowed and not req.replay_table:   # a replay reads no benchmark data
            errs.append(f"profile `{req.profile}` supports scale factors {allowed} for {req.benchmark}, "
                        f"not {req.scale_factor}")
        req.access_control = runconfig.access_control_mode(req.access_control)
        if req.access_control and req.access_control not in (prof.get("access_control") or []):
            errs.append(f"profile `{req.profile}` cannot run access control `{req.access_control}`; it allows "
                        f"{', '.join(prof.get('access_control') or []) or 'none'}")
        if req.kind != "sweep" and len(req.targets) > prof.get("max_targets", 3):
            errs.append(f"profile `{req.profile}` allows at most {prof['max_targets']} targets")
        external = (prof.get("cluster") or {}).get("type") == "external"
        if external and req.targets != ["external"]:
            errs.append(f"profile `{req.profile}` is an existing cluster: the target is `external` (the version it "
                        "runs), not " + ", ".join(f"`{t[:40]}`" for t in req.targets))
        if not external and "external" in req.targets:
            errs.append(f"target `external` needs a profile of an existing cluster; `{req.profile}` starts its own")
        if req.profile_mode and (prof.get("cluster") or {}).get("type") not in (None, "docker", "process"):
            errs.append(f"profile mode attaches a profiler to docker containers; profile `{req.profile}` runs "
                        f"{(prof.get('cluster') or {}).get('type')} clusters")
    except (ValueError, TypeError) as e:
        errs.append(str(e))
    errs += _replay_errors(req)
    if req.load_preset:
        presets = profiles.load_presets()
        if req.load_preset not in presets:
            errs.append(f"unknown load test `{req.load_preset[:40]}`; choose one of no, {', '.join(presets)}")
        else:
            try:
                limits = profiles.cluster(req.profile).get("load")
                users = max(presets[req.load_preset]["users"])
                if not limits:
                    errs.append(f"profile `{req.profile}` cannot run load tests")
                else:
                    cap = (limits.get("max_users_by_benchmark") or {}).get(req.benchmark, limits.get("max_users", 1))
                    if users > cap:
                        errs.append(f"load test `{req.load_preset}` runs {users} users; profile `{req.profile}` "
                                    f"allows {cap} for {req.benchmark}")
            except ValueError:
                pass
        if req.profile_mode:
            errs.append("profile mode and a load test cannot be combined")
        minutes = load_minutes(req)
        if minutes and minutes > MAX_LOAD_MINUTES:
            errs.append(f"this load test would take about {minutes:.0f} minutes ({len(req.targets)} targets x variants "
                        f"x layouts x rounds of preset `{req.preset}`), more than the {MAX_LOAD_MINUTES} minutes a job "
                        "may run; use fewer targets or variants, preset `quick` or a shorter load test")
    if req.preset not in profiles.presets():
        errs.append(f"unknown preset `{req.preset}`; choose one of {', '.join(profiles.presets())}")
    if req.variants and req.variants not in profiles.variants():
        errs.append(f"unknown variants `{req.variants}`; choose one of {', '.join(profiles.variants())}")
    elif req.variants:
        used = {str(v["access_control"]).lower() for v in profiles.variants()[req.variants]["variants"]
                if v.get("access_control") not in (None, "none")}
        try:
            allowed_ac = profiles.cluster(req.profile).get("access_control") or []
            for m in sorted(used - set(allowed_ac)):
                errs.append(f"profile `{req.profile}` cannot run access control `{m}` (variants `{req.variants}`)")
        except ValueError:
            pass
    if req.match:
        if len(req.match) > 100:
            errs.append("query filter is longer than 100 characters")
        else:
            try:
                re.compile(req.match)
            except re.error as e:
                errs.append(f"query filter is not a valid regular expression: {e}")
    if isinstance(req.layouts, str):
        req.layouts = [x for x in re.split(r"[,\s]+", req.layouts) if x]
    req.layouts = list(dict.fromkeys(req.layouts or []))
    if req.benchmark in benchmarks.available():
        bench = benchmarks.load(req.benchmark)
        req.layouts = req.layouts or [bench.default_layout]
        unknown = [x for x in req.layouts if x not in bench.layouts]
        if unknown:
            errs.append(f"{req.benchmark} has no layout {', '.join(f'`{x}`' for x in unknown)}; "
                        f"available: {', '.join(bench.layouts)}")
        if len(req.layouts) > 6:
            errs.append("at most 6 layouts per request")
    if isinstance(req.loaders, str):
        req.loaders = [x for x in re.split(r"[,\s]+", req.loaders) if x]
    req.loaders = list(dict.fromkeys(x.strip().lower() for x in req.loaders or [] if x.strip()))
    if req.loaders == ["default"]:
        req.loaders = []
    roles = loader_roles(len(req.targets))
    unknown = [x for x in req.loaders if x not in roles]
    if unknown:
        errs.append(f"unknown loaders {', '.join(f'`{x[:40]}`' for x in unknown)}; choose from {', '.join(roles)}")
    if len(req.loaders) > 3:
        errs.append("at most 3 loaders per request")
    if len(req.layouts or []) * max(1, len(req.loaders)) > 6:
        errs.append("at most 6 datasets (layouts x loaders) per request")
    if isinstance(req.run_labels, str):
        req.run_labels = [x for x in re.split(r"[,\s]+", req.run_labels) if x]
    req.run_labels = list(dict.fromkeys(req.run_labels or []))
    bad = [x for x in req.run_labels if not attributes.valid(x)]
    if bad or len(req.run_labels) > attributes.MAX:
        errs.append(f"run labels: at most {attributes.MAX}, {attributes.PATTERN_TEXT}")
    if len(req.resource_groups_config or "") > 100_000 or len(req.caching or "") > 2000:
        errs.append("the resource group configuration is limited to 100 kB and caching to 2000 characters")
    req.labels = feature_manifest.parse_labels(req.labels)
    errs += feature_manifest.label_errors(req.labels, len(req.targets))
    if not errs and not req.replay_table:
        try:
            bench = benchmarks.load(req.benchmark)
            runconfig.select_queries(bench, req.scale_factor, req.queries or "all", req.match,
                                     req.access_control or _variant_access(req))
        except ValueError as e:
            errs.append(str(e))
    req.errors = errs
    if req.auto_approved and not errs and auto_approve_blocker(req):
        req.errors = [f"cannot run without a maintainer's approval: {auto_approve_blocker(req)}"]
    return req


MAX_LOAD_MINUTES = 300   # bench-job.yml allows 350 minutes; the rest is preparation (builds, datasets)


def replay_section(req: Request) -> dict:
    """The `replay:` section of the run config of a replay request (the profile supplies source format, limits)."""
    rp = profiles.cluster(req.profile).get("replay") or {}
    from . import replay

    src = {"table": req.replay_table, "format": rp.get("format", "lakedive-events")}
    for k in ("time_unit", "columns", "cluster"):
        if rp.get(k):
            src[k] = rp[k]
    return {"source": src, "from": (req.replay_from or "").strip(), "to": (req.replay_to or "").strip(),
            "filters": replay.parse_filters(req.replay_filters), "speed": req.replay_speed or "1",
            "multiplier": req.replay_multiplier or "1", "identity": req.replay_identity or "impersonate",
            "source_from": req.replay_source_from or "audit",
            "client_tags_from": req.replay_client_tags_from or "audit",
            "drain_timeout": rp.get("drain_timeout", "10m"), "store_sql": rp.get("store_sql", "hash"),
            "max_in_flight": int(rp.get("max_in_flight", 512)), "strict_identity": bool(rp.get("strict_identity"))}


def replay_minutes(req: Request) -> float | None:
    from . import replay

    try:
        spec = replay.ReplaySpec.from_dict(replay_section(req))
    except (ValueError, TypeError):
        return None
    window = (spec.end - spec.start).total_seconds()
    return sum(window / s + spec.drain_timeout for s in spec.speeds for _ in spec.multipliers) / 60 + 5


def _replay_errors(req: Request) -> list[str]:
    """A replay needs a profile that allows it (a `replay:` section listing the audit tables that may be read: the
    reviewed choice, as every other one) and a valid window, filters and levels; it is not combined with a load
    test or profile mode."""
    if not req.replay_table:
        return []
    from . import replay

    errs = []
    try:
        prof = profiles.cluster(req.profile)
    except ValueError as e:
        return [str(e)]
    rp = prof.get("replay")
    if not rp or (prof.get("cluster") or {}).get("type") != "external":
        return [(f"profile `{req.profile}` cannot replay: a replay runs on an existing cluster whose profile lists its "
                "audit tables (`replay: {tables: [...]}`)")]
    if req.replay_table not in (rp.get("tables") or []):
        errs.append(f"profile `{req.profile}` replays from {', '.join(f'`{t}`' for t in rp.get('tables') or [])}, "
                    f"not `{req.replay_table[:80]}`")
    identities = rp.get("identity") or ["impersonate", "single-user"]
    if (req.replay_identity or "impersonate") not in identities:
        errs.append(f"profile `{req.profile}` replays with identity {', '.join(identities)}")
    section = replay_section(req)
    for key, label, value in (("source_from", "Replay source from", req.replay_source_from),
                              ("client_tags_from", "Replay client tags from", req.replay_client_tags_from)):
        if (value or "audit") not in replay.CLIENT_MODES:
            errs.append(f"{label} must be {' or '.join(replay.CLIENT_MODES)}, not `{value[:20]}`")
            section[key] = "audit"   # reported once; the other checks of the replay still run
    if len(req.replay_filters or "") > 2000:
        errs.append("replay filters are longer than 2000 characters")
    try:
        replay.ReplaySpec.from_dict(section)
    except (ValueError, TypeError) as e:
        errs.append(f"replay: {e}")
    if req.load_preset:
        errs.append("a replay and a load test cannot be combined")
    if req.profile_mode:
        errs.append("profile mode and a replay cannot be combined")
    minutes = replay_minutes(req)
    if minutes and minutes > MAX_LOAD_MINUTES:
        errs.append(f"this replay would take about {minutes:.0f} minutes (window / speed plus the drain, per level), "
                    f"more than {MAX_LOAD_MINUTES}; use fewer or higher speed levels or fewer multipliers")
    return errs


def load_minutes(req: Request) -> float | None:
    """Estimated minutes of a load request: per configuration the cluster start, the warmup pass and every level."""
    from .telemetry import seconds

    p = profiles.load_presets().get(req.load_preset or "")
    if not p or req.preset not in profiles.presets():
        return None
    variants = len(profiles.variants()[req.variants]["variants"]) if req.variants in profiles.variants() else 1
    configurations = len(req.targets) * variants * max(1, len(req.layouts or [])) * profiles.presets()[req.preset]["rounds"]
    level = seconds(p.get("duration", "1m")) + seconds(p.get("ramp", "0s")) + 30   # + drain
    return configurations * (2 + 3 + len(p["users"]) * level / 60)   # start, warmup pass, levels


def auto_approve_blocker(req: Request) -> str | None:
    """Why a valid request cannot start without a maintainer, or None when it can (cluster profiles with
    `auto_approve: true`: free GitHub runners, nothing remote, nothing published)."""
    if req.errors:
        return "the request is not valid"
    prof = profiles.cluster(req.profile)
    if not prof.get("auto_approve"):
        return f"profile `{req.profile}` needs a maintainer's approval"
    if prof.get("remote") or (prof.get("cluster") or {}).get("type") not in ("docker", "process"):
        return f"profile `{req.profile}` does not run on the GitHub runner itself"
    if req.publish:
        return "publishing to the results site needs a maintainer"
    return None


def loader_roles(target_count: int) -> list[str]:
    """Names a request can use in `loaders`: the pinned default loader or a target by role."""
    return ["default"] + [_role(i) for i in range(target_count)]


def _role(i: int) -> str:
    return "baseline" if i == 0 else "change" if i == 1 else f"target{i}"


def selected_queries(req: Request) -> list[str]:
    return runconfig.select_queries(benchmarks.load(req.benchmark), req.scale_factor, req.queries or "all",
                                    req.match, req.access_control or _variant_access(req))


def _variant_access(req: Request) -> str | None:
    """An access control profile used by the request's variants (queries that need it are selectable)."""
    if not req.variants or req.variants not in profiles.variants():
        return None
    return next((v["access_control"] for v in profiles.variants()[req.variants]["variants"]
                 if v.get("access_control") not in (None, "none")), None)


def to_run_config(req: Request) -> dict:
    if req.errors:
        raise RequestError("; ".join(req.errors))
    prof = profiles.cluster(req.profile)
    preset = profiles.presets()[req.preset]
    targets = []
    for i, t in enumerate(req.targets):
        short = re.sub(r"[^A-Za-z0-9._-]+", "-", t.split("@")[-1].split("/")[-1].split(":")[-1])[:30]
        if req.kind in ("sweep", "release") and re.fullmatch(r"\d+", t):
            name = f"trino-{t}"
        else:
            name = f"{_role(i)}-{short}"
        targets.append({"name": name, "source": t})
    names_by_role = {_role(i): t["name"] for i, t in enumerate(targets)}
    for i, t in enumerate(targets):
        if i < len(req.labels) and req.labels[i]:
            t["label"] = req.labels[i]
    d = {
        "name": req.title or " vs ".join(req.targets),
        "kind": req.kind,
        "description": req.description,
        "benchmark": req.benchmark, "scale_factor": req.scale_factor, "layouts": req.layouts,
        "queries": req.queries or "all", "match": req.match,
        "warmup": preset["warmup"], "repetitions": preset["repetitions"], "rounds": preset["rounds"],
        "resources": prof["resources"], "cluster": prof["cluster"],
        "targets": targets,
        "profile": prof["name"], "preset": req.preset,
        "profile_mode": bool(req.profile_mode),
        "access_control": req.access_control,
        "loaders": [names_by_role.get(x, "default") for x in req.loaders] if req.loaders else ["default"],
        "manifest": feature_manifest.with_names(req.manifest, names_by_role),
        "request": {"issue": req.issue, "requested_by": req.requested_by, "variants": req.variants,
                    "repo": os.environ.get("GITHUB_REPOSITORY")},
    }
    if req.variants:
        d["variants"] = profiles.variants()[req.variants]["variants"]
    ann = {k: v for k, v in (("notes", req.description), ("labels", req.run_labels),
                             ("resource_groups", req.resource_groups_config), ("caching", req.caching)) if v}
    if ann:
        d["annotations"] = attributes.annotate(ann)
    if req.replay_table:
        d["replay"] = replay_section(req)
        d["telemetry"] = {"interval": "5s"}
        d["timeout"] = (prof.get("replay") or {}).get("timeout", "30m")
        d["targets"] = [{"name": "cluster", "source": "external"}]
        d["rounds"] = 1   # the levels are the repetitions: every speed x multiplier once
        d.pop("variants", None)
    if req.load_preset:
        p = profiles.load_presets()[req.load_preset]
        d["load"] = {k: p[k] for k in ("users", "duration", "ramp", "think_time") if k in p}
        d["load"]["preset"] = req.load_preset
        d["telemetry"] = {"interval": "5s"}
    return _reviewed_engines(d)


def _reviewed_engines(d: dict) -> dict:
    refused = {t.get("engine", d.get("engine", "trino")) for t in d["targets"]} - set(ENGINES)
    if refused:
        raise RequestError(f"requests can run the engines {', '.join(ENGINES)}, not {', '.join(sorted(refused))}")
    return d


# --------------------------------------------------------------------------- issue forms
ISSUE_FIELDS = {
    "baseline": "targets0", "change": "targets1", "more targets": "targets_more",
    "benchmark": "benchmark", "scale factor": "scale_factor", "cluster profile": "profile",
    "repetitions": "preset", "queries": "queries", "query filter": "match",
    "settings variants": "variants", "publish results": "publish", "what are you testing?": "description",
    "table layouts": "layouts", "profile mode": "profile_mode", "access control": "access_control",
    "load test": "load_preset",
    "replay audit table": "replay_table", "replay from": "replay_from", "replay to": "replay_to",
    "replay filters": "replay_filters", "replay speed": "replay_speed", "replay multiplier": "replay_multiplier",
    "replay identity": "replay_identity", "replay source from": "replay_source_from",
    "replay client tags from": "replay_client_tags_from",
    "run labels": "run_labels", "resource groups configuration": "resource_groups_config", "caching": "caching",
}


REPLAY_KEYS = {"table": "replay_table", "from": "replay_from", "to": "replay_to", "speed": "replay_speed",
               "multiplier": "replay_multiplier", "identity": "replay_identity",
               "source_from": "replay_source_from", "client_tags_from": "replay_client_tags_from"}


def replay_fields_from_text(text: str | None) -> dict:
    """The one-line replay of the workflow form: `table=...; from=...; to=...; speed=1,2; multiplier=1;
    identity=impersonate; source_from=audit; client_tags_from=ignore`, the other entries are filters (replay.parse_filters)."""
    out: dict = {}
    filters = []
    for item in re.split(r"[\n;]+", text or ""):
        key, sep, value = item.strip().partition("=")
        if sep and key.strip() in REPLAY_KEYS:
            out[REPLAY_KEYS[key.strip()]] = value.strip()
        elif item.strip():
            filters.append(item.strip())
    if filters:
        out["replay_filters"] = "; ".join(filters)
    return out


def _strip_fence(text: str | None) -> str | None:
    """Issue forms with `render: json` wrap a textarea in a code fence."""
    if not text:
        return None
    t = re.sub(r"^```[a-z]*\n|\n?```\s*$", "", text.strip())
    return t.strip() or None


def parse_issue(body: str, title: str | None = None, number: int | None = None,
                author: str | None = None) -> Request:
    """Parse the Markdown that GitHub renders for the benchmark issue form."""
    sections: dict[str, str] = {}
    current = None
    for line in (body or "").splitlines():
        m = re.match(r"^###\s+(.+?)\s*$", line)
        if m:
            current = m.group(1).strip().lower()
            sections[current] = ""
        elif current is not None:
            sections[current] += line + "\n"
    v = {key: _none(sections.get(label)) for label, key in ISSUE_FIELDS.items()}
    targets = [v["targets0"], v["targets1"]] + (v["targets_more"] or "").split()
    def first_word(x, default):
        return (x or default).split()[0] if (x or default) else default
    req = Request(
        targets=[t for t in targets if t],
        benchmark=first_word(v["benchmark"], "tpch"),
        scale_factor=first_word(v["scale_factor"], "1"),
        profile=first_word(v["profile"], "gh-standard"),
        preset=first_word(v["preset"], "standard"),
        queries=v["queries"] or "all",
        match=v["match"],
        layouts=[x.split()[0] for x in (v["layouts"] or "").split(",") if x.strip()],
        variants=None if (v["variants"] or "none").split()[0] in ("none", "defaults") else v["variants"].split()[0],
        # Issue submitters cannot self-publish; maintainers opt in via the `benchmark: publish` label.
        publish=False,
        profile_mode=(v["profile_mode"] or "no").lower().startswith(("yes", "true")),
        access_control=first_word(v["access_control"], "none"),
        load_preset=first_word(v["load_preset"], "no"),
        replay_table=v["replay_table"], replay_from=v["replay_from"], replay_to=v["replay_to"],
        replay_filters=v["replay_filters"], replay_speed=v["replay_speed"] or "1",
        replay_multiplier=v["replay_multiplier"] or "1",
        replay_identity=first_word(v["replay_identity"], "impersonate"),
        replay_source_from=first_word(v["replay_source_from"], "audit"),
        replay_client_tags_from=first_word(v["replay_client_tags_from"], "audit"),
        run_labels=v["run_labels"] or "", resource_groups_config=_strip_fence(v["resource_groups_config"]),
        caching=v["caching"],
        title=(title or "")[:150] or None,
        description=strip_generated_footer((v["description"] or "")[:2000]) or None,
        kind="request", issue=number, requested_by=author,
    )
    return validate(req)


def describe(req: Request, starts: str | None = None) -> str:
    """Markdown description of a parsed request (for the issue comment). `starts` says when a request starts that a
    private install has already allowed."""
    lines = ["| | |", "|---|---|"]
    if req.description:
        lines.append(f"| testing | {' '.join(req.description.split())[:300].replace('|', chr(92) + '|')} |")
    roles = ["baseline", "change"] + [f"target {i}" for i in range(3, 10)]
    for i, (role, t) in enumerate(zip(roles, req.targets)):
        shown = t[:120].replace("|", "\\|")  # keep the Markdown table intact
        label = req.labels[i] if i < len(req.labels) else None
        label = label if label and feature_manifest.LABEL_RX.match(label) else None
        lines.append(f"| {role} | `{shown}`{f' (`{label}`)' if label else ''} |")
    if not req.replay_table:
        lines.append(f"| benchmark | {req.benchmark} SF{req.scale_factor} |")
    if not req.errors and req.benchmark in benchmarks.available() and not req.replay_table:
        bench = benchmarks.load(req.benchmark)
        shown = [f"`{x}`" + ("" if bench.layouts[x].validated else " (ldbench layout)")
                 for x in req.layouts if x in bench.layouts]
        lines.append(f"| table layouts | {', '.join(shown)} |")
    if not req.errors:
        try:
            p = profiles.cluster(req.profile)
            lines.append(f"| cluster profile | `{req.profile}`: {p['title']} |")
            if not req.replay_table:
                pr = profiles.presets()[req.preset]
                lines.append(f"| repetitions | `{req.preset}`: {pr['description']} |")
                qs = selected_queries(req)
                lines.append(f"| queries | {len(qs)}: {', '.join(qs[:30])}{' …' if len(qs) > 30 else ''} |")
        except ValueError:
            pass
    if req.variants:
        lines.append(f"| settings variants | `{req.variants}`: {profiles.variants()[req.variants].get('title', '')} |")
    if req.loaders:
        lines.append(f"| dataset loaders | {', '.join(f'`{x}`' for x in req.loaders)}: every layout is written by "
                     "each of them and every configuration reads every copy |")
    if req.access_control in profiles.access_controls():   # unchecked text when the cluster profile is unknown
        lines.append(f"| access control | `{req.access_control}`: "
                     f"{profiles.access_controls()[req.access_control]['title']} |")
    if req.profile_mode:
        lines.append("| profile mode | yes: after the measurements, one more profiled pass per configuration |")
    if req.run_labels:
        lines.append(f"| run labels | {', '.join(f'`{x}`' for x in req.run_labels)} |")
    if req.resource_groups_config or req.caching:
        lines.append("| cluster notes | " + "; ".join(x for x in (
            "resource group configuration attached" if req.resource_groups_config else "",
            f"caching: {' '.join((req.caching or '').split())[:200]}" if req.caching else "") if x) + " |")
    if req.replay_table:
        lines.append(f"| replay | `{req.replay_table[:100]}` from {(req.replay_from or '?')[:40]} to "
                     f"{(req.replay_to or '?')[:40]}, speed {req.replay_speed[:40]}, multiplier "
                     f"{req.replay_multiplier[:40]}, identity `{req.replay_identity[:20]}`, "
                     f"source `{req.replay_source_from[:20]}`, client tags `{req.replay_client_tags_from[:20]}` |")
        if req.replay_filters:
            lines.append(f"| replay filters | `{' '.join(req.replay_filters.split())[:300].replace('|', chr(92) + '|')}` |")
        minutes = replay_minutes(req)
        if minutes:
            lines.append(f"| replay length | about {minutes:.0f} minutes (each level: window / speed, then the drain) |")
    if req.load_preset and req.load_preset in profiles.load_presets():
        minutes = load_minutes(req)
        lines.append(f"| load test | `{req.load_preset}`: {profiles.load_presets()[req.load_preset]['title']}; "
                     "concurrent users instead of one query at a time, with cluster telemetry"
                     + (f"; about {minutes:.0f} minutes" if minutes else "") + " |")
    lines.append(f"| publish | {'yes' if req.publish else 'no (results only in the workflow artifact)'} |")
    if not req.errors and req.kind == "request" and req.issue:
        blocker = auto_approve_blocker(req)
        lines.append("| start | " + (starts or (
            "automatic (free GitHub runner; runs as untrusted code with a read-only token)" if blocker is None
            else f"after a maintainer's approval: {blocker}")) + " |")
    features = feature_manifest.markdown(req.manifest)
    if features:
        lines += ["", features.rstrip()]
    return "\n".join(lines)


def load(path: Path) -> Request:
    return validate(Request(**json.loads(Path(path).read_text())))
