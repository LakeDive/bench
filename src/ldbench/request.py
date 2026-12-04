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

from . import benchmarks, profiles, runconfig
from . import manifest as feature_manifest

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
    req.benchmark = BENCHMARK_LABELS.get((req.benchmark or "").strip().lower().split(" ")[0], req.benchmark)
    if req.benchmark not in benchmarks.available():
        errs.append(f"unknown benchmark `{req.benchmark}`")
    try:
        prof = profiles.cluster(req.profile)
        if prof.get("status") != "available":
            errs.append(f"cluster profile `{req.profile}` is {prof.get('status')}: it has no hardware yet")
        req.scale_factor = benchmarks.format_sf(req.scale_factor)
        allowed = profiles.scale_factors(prof, req.benchmark)
        if req.scale_factor not in allowed:
            errs.append(f"profile `{req.profile}` supports scale factors {allowed} for {req.benchmark}, "
                        f"not {req.scale_factor}")
        req.access_control = runconfig.access_control_mode(req.access_control)
        if req.access_control and req.access_control not in (prof.get("access_control") or []):
            errs.append(f"profile `{req.profile}` cannot run access control `{req.access_control}`; it allows "
                        f"{', '.join(prof.get('access_control') or []) or 'none'}")
        if req.kind != "sweep" and len(req.targets) > prof.get("max_targets", 3):
            errs.append(f"profile `{req.profile}` allows at most {prof['max_targets']} targets")
    except (ValueError, TypeError) as e:
        errs.append(str(e))
    if req.kind == "replay":
        errs.append("replay runs only on-prem (`ldbench replay run`): it needs your audit table, catalogs and "
                    "credentials, which shared runners never get")
    req.load_preset = None if (req.load_preset or "no").strip().lower() in ("", "no", "none") else req.load_preset.strip()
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
    req.labels = feature_manifest.parse_labels(req.labels)
    errs += feature_manifest.label_errors(req.labels, len(req.targets))
    if not errs:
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
    if req.load_preset:
        p = profiles.load_presets()[req.load_preset]
        d["load"] = {k: p[k] for k in ("users", "duration", "ramp", "think_time") if k in p}
        d["load"]["preset"] = req.load_preset
        d["telemetry"] = {"interval": "5s"}
        d["annotations"] = {"notes": req.description} if req.description else {}
    return d


# --------------------------------------------------------------------------- issue forms
ISSUE_FIELDS = {
    "baseline": "targets0", "change": "targets1", "more targets": "targets_more",
    "benchmark": "benchmark", "scale factor": "scale_factor", "cluster profile": "profile",
    "repetitions": "preset", "queries": "queries", "query filter": "match",
    "settings variants": "variants", "publish results": "publish", "what are you testing?": "description",
    "table layouts": "layouts", "profile mode": "profile_mode", "access control": "access_control",
    "load test": "load_preset",
}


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
        title=(title or "")[:150] or None,
        description=(v["description"] or "")[:2000] or None,
        kind="request", issue=number, requested_by=author,
    )
    return validate(req)


def describe(req: Request) -> str:
    """Markdown description of a parsed request (for the issue comment)."""
    lines = ["| | |", "|---|---|"]
    if req.description:
        lines.append(f"| testing | {' '.join(req.description.split())[:300].replace('|', chr(92) + '|')} |")
    roles = ["baseline", "change"] + [f"target {i}" for i in range(3, 10)]
    for i, (role, t) in enumerate(zip(roles, req.targets)):
        shown = t[:120].replace("|", "\\|")  # keep the Markdown table intact
        label = req.labels[i] if i < len(req.labels) else None
        label = label if label and feature_manifest.LABEL_RX.match(label) else None
        lines.append(f"| {role} | `{shown}`{f' (`{label}`)' if label else ''} |")
    lines.append(f"| benchmark | {req.benchmark} SF{req.scale_factor} |")
    if not req.errors and req.benchmark in benchmarks.available():
        bench = benchmarks.load(req.benchmark)
        shown = [f"`{x}`" + ("" if bench.layouts[x].validated else " (ldbench layout)")
                 for x in req.layouts if x in bench.layouts]
        lines.append(f"| table layouts | {', '.join(shown)} |")
    if not req.errors:
        try:
            p = profiles.cluster(req.profile)
            lines.append(f"| cluster profile | `{req.profile}`: {p['title']} |")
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
    if req.access_control:
        lines.append(f"| access control | `{req.access_control}`: "
                     f"{profiles.access_controls()[req.access_control]['title']} |")
    if req.profile_mode:
        lines.append("| profile mode | yes: after the measurements, one more profiled pass per configuration |")
    if req.load_preset and req.load_preset in profiles.load_presets():
        minutes = load_minutes(req)
        lines.append(f"| load test | `{req.load_preset}`: {profiles.load_presets()[req.load_preset]['title']}; "
                     "concurrent users instead of one query at a time, with cluster telemetry"
                     + (f"; about {minutes:.0f} minutes" if minutes else "") + " |")
    lines.append(f"| publish | {'yes' if req.publish else 'no (results only in the workflow artifact)'} |")
    if not req.errors and req.kind == "request" and req.issue:
        blocker = auto_approve_blocker(req)
        lines.append("| start | " + ("automatic (free GitHub runner; runs as untrusted code with a read-only token)"
                                     if blocker is None else f"after a maintainer's approval: {blocker}") + " |")
    features = feature_manifest.markdown(req.manifest)
    if features:
        lines += ["", features.rstrip()]
    return "\n".join(lines)


def load(path: Path) -> Request:
    return validate(Request(**json.loads(Path(path).read_text())))
