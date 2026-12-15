"""JMH micro-benchmarks of two Trino builds on the same machine.

Most Trino performance pull requests are justified with a JMH benchmark from Trino's own test sources (for example
BenchmarkBlockSerDe or BenchmarkFloatingPointToDecimal), run by hand on master and on the branch. This module does
the same reproducibly:

1. check out both targets (releases, forks and branches, pull requests: like `compare`) and build the benchmark's
   module with its test classes inside the JDK of the matching release image, then copy the module's classes and its
   test classpath so later builds cannot change them (builds share one local Maven repository);
2. run JMH for both builds alternately, one fork per run, `rounds` times (A B, B A, ...), so drift of the machine
   affects both builds equally;
3. compare every benchmark and parameter combination on all measurement iterations: ratio of medians with a
   bootstrap 95% interval, like the query benchmarks.

Results: results/<run>/jmh.json (raw JMH output per run), result.json and summary.md.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import stats
from .engines.trino import target as tgt
from .util import home, log, run, stable_hash, strip_generated_footer, write_json

MODULE_RX = re.compile(r"^[a-z0-9][a-z0-9-]{1,60}$")
BENCHMARK_RX = re.compile(r"^[A-Za-z0-9_.*$|()\[\]^+-]{1,200}$")
PARAM_RX = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,60}=[A-Za-z0-9_.,:+-]{1,200}$")
TIME_RX = re.compile(r"^\d{1,3}(ms|s)$")


@dataclass
class JmhRequest:
    baseline: str
    change: str
    module: str                       # Maven artifactId of the module with the benchmark, e.g. trino-main
    benchmark: str                    # JMH include regex, e.g. BenchmarkBlockSerDe.deserialize
    params: list[str] = field(default_factory=list)   # JMH -p values, e.g. ["type=BIGINT,VARCHAR"]
    warmup: int = 5                   # warmup iterations per fork
    iterations: int = 8               # measurement iterations per fork
    rounds: int = 2                   # forks per build, alternating with the other build
    iteration_time: str = "1s"
    cpus: str | None = None           # docker --cpus for the JMH container
    name: str | None = None
    # "change": both builds run the benchmark classes of the change (pull requests often add or fix the benchmark
    # itself; the same benchmark code then measures both builds' main code); "own": each build its own
    benchmark_source: str = "change"
    # where the request came from (issue form, workflow form); never affects what runs
    description: str | None = None
    issue: int | None = None
    requested_by: str | None = None
    # started without a maintainer (issue-jmh.yml sets it): the jmh workflow treats it as untrusted code
    auto_approved: bool = False

    def validate(self) -> JmhRequest:
        errs = self.errors()
        if errs:
            raise ValueError("; ".join(errs))
        return self

    def errors(self) -> list[str]:
        from .request import _TARGET_RX  # the target forms shared runs accept

        errs = []
        for role, t in (("baseline", self.baseline), ("change", self.change)):
            t = (t or "").strip()
            if not t or len(t) > 200 or not _TARGET_RX.match(t) or t.startswith("image:") or t == "external":
                errs.append(f"{role} `{t[:80]}` must be a release, `github:owner/repo@ref`, a GitHub tree/commit URL, "
                            "`pr:N` or `pr-base:N` (JMH builds from source)")
        if not MODULE_RX.match(self.module):
            errs.append(f"module {self.module!r} is not a Maven artifactId")
        if not BENCHMARK_RX.match(self.benchmark):
            errs.append("benchmark must be a JMH include regex of letters, digits and . * $ | ( ) [ ] ^ + -")
        for p in self.params:
            if not PARAM_RX.match(p):
                errs.append(f"parameter {p!r} must look like name=value1,value2")
        for k, lo, hi in (("warmup", 0, 50), ("iterations", 1, 50), ("rounds", 1, 10)):
            if not lo <= int(getattr(self, k)) <= hi:
                errs.append(f"{k} must be between {lo} and {hi}")
        if not TIME_RX.match(self.iteration_time):
            errs.append("iteration time must look like 1s or 500ms")
        if self.cpus is not None and not re.fullmatch(r"\d{1,3}(\.\d{1,2})?", str(self.cpus)):
            errs.append("cpus must be a number")
        if self.benchmark_source not in ("change", "own"):
            errs.append("benchmark source must be change or own")
        return errs

    def to_json(self) -> str:
        return json.dumps(self.__dict__)


ISSUE_FIELDS = {
    "what are you testing?": "description", "baseline": "baseline", "change": "change", "module": "module",
    "benchmark": "benchmark", "parameters": "params", "warmup iterations": "warmup",
    "measurement iterations": "iterations", "rounds": "rounds", "iteration time": "iteration_time",
    "benchmark source": "benchmark_source",
}
_INT_FIELDS = {"warmup": 5, "iterations": 8, "rounds": 3}


def parse_issue(body: str, number: int | None = None, author: str | None = None) -> tuple[JmhRequest, list[str]]:
    """Parse the Markdown GitHub renders for the JMH issue form (.github/ISSUE_TEMPLATE/jmh.yml)."""
    sections: dict[str, str] = {}
    current = None
    for line in (body or "").splitlines():
        m = re.match(r"^###\s+(.+?)\s*$", line)
        if m:
            current = m.group(1).strip().lower()
            sections[current] = ""
        elif current is not None:
            sections[current] += line + "\n"
    v: dict[str, str | None] = {}
    for label, key in ISSUE_FIELDS.items():
        x = (sections.get(label) or "").strip()
        v[key] = None if x in ("", "_No response_", "None", "none", "-") else x
    errs: list[str] = []
    ints = {}
    for k, default in _INT_FIELDS.items():
        try:
            ints[k] = int(v[k]) if v[k] else default
        except ValueError:
            errs.append(f"{k} must be a whole number")
            ints[k] = default
    req = JmhRequest(
        baseline=(v["baseline"] or "").split()[0] if v["baseline"] else "",
        change=(v["change"] or "").split()[0] if v["change"] else "",
        module=(v["module"] or "").strip(), benchmark=(v["benchmark"] or "").strip(),
        params=(v["params"] or "").split(), **ints, iteration_time=(v["iteration_time"] or "1s").strip(),
        benchmark_source=(v["benchmark_source"] or "change").split()[0],
        description=strip_generated_footer((v["description"] or "")[:2000]) or None, issue=number, requested_by=author,
    )
    return req, errs + req.errors()


def describe(req: JmhRequest, errors: list[str]) -> str:
    """Markdown description of a parsed request (for the issue comment)."""
    def cell(x) -> str:
        return " ".join(str(x).split())[:200].replace("|", "\\|")
    lines = ["| | |", "|---|---|"]
    if req.description:
        lines.append(f"| testing | {cell(req.description)} |")
    lines += [f"| baseline | `{cell(req.baseline)}` |", f"| change | `{cell(req.change)}` |",
              f"| module | `{cell(req.module)}` |", f"| benchmarks | `{cell(req.benchmark)}` |"]
    if req.params:
        lines.append(f"| parameters | {', '.join(f'`{cell(p)}`' for p in req.params)} |")
    lines.append(f"| forks | {cell(req.rounds)} per build, alternating; {cell(req.warmup)} warmup and "
                 f"{cell(req.iterations)} measurement iterations of {cell(req.iteration_time)} |")
    lines.append(f"| benchmark source | `{cell(req.benchmark_source)}` |")
    if not errors:
        lines.append("| start | automatic (free GitHub runner; runs as untrusted code with a read-only token) |")
    else:
        lines += ["", "**Problems:**", *[f"- {e}" for e in errors]]
    return "\n".join(lines)


def load(path: Path) -> JmhRequest:
    d = json.loads(Path(path).read_text())
    known = JmhRequest.__dataclass_fields__
    return JmhRequest(**{k: v for k, v in d.items() if k in known}).validate()


def _module_dir(src: Path, module: str) -> Path:
    for pom in src.rglob("pom.xml"):
        if "target" in pom.parts or "src" in pom.relative_to(src).parts:
            continue
        text = re.sub(r"<parent>.*?</parent>", "", pom.read_text(), count=1, flags=re.DOTALL)
        m = re.search(r"<artifactId>([^<]+)</artifactId>", text)
        if m and m.group(1).strip() == module:
            return pom.parent
    raise ValueError(f"module {module} not found in the source tree")


def benchmark_sources(src: Path, module: str, benchmark: str) -> dict[str, str]:
    """Test source files (path relative to the checkout -> text) of the benchmark classes the include regex
    selects: Benchmark*.java of the module whose class name is in the regex or whose qualified name matches it."""
    root = _module_dir(src, module) / "src" / "test" / "java"
    out = {}
    for f in sorted(root.rglob("Benchmark*.java")):
        fqcn = ".".join(f.relative_to(root).with_suffix("").parts)
        if f.stem in benchmark or re.search(benchmark, fqcn):
            out[str(f.relative_to(src))] = f.read_text()
    return out


def build(spec: str, module: str, extra_sources: dict[str, str] | None = None) -> dict:
    """Build `module` of a target with its test classes; returns where the classes and the classpath are.
    `extra_sources` (path -> text) are written into the checkout for this build only (benchmark classes of
    another build)."""
    source = tgt.source_of(spec)
    commit = source["commit"]
    variant = "-" + stable_hash(extra_sources, 8) if extra_sources else ""
    out = home() / "cache" / "jmh" / f"{commit[:12]}{variant}" / module
    if (out / "test-classes" / "META-INF" / "BenchmarkList").exists() and (out / "image").exists():
        log.info("JMH build of %s %s@%s is cached", module, spec, commit[:12])
        return {**source, "spec": spec, "dir": out, "image": (out / "image").read_text().strip(),
                "copied_sources": sorted(extra_sources or {})}
    src = tgt.checkout(source["url"], commit)
    version = tgt.source_version(src)
    base = os.environ.get("LDBENCH_TRINO_BASE_IMAGE") or tgt._base_image_for(version)   # only its JDK is used
    tgt.ensure_image(base)
    rel = _module_dir(src, module).relative_to(src)
    out.mkdir(parents=True, exist_ok=True)
    log.info("building %s with test classes from %s (%s, Trino %s) inside %s%s", module, spec, commit[:12], version,
             base, f", with {len(extra_sources)} benchmark source(s) of the change" if extra_sources else "")
    # since JDK 23 javac runs annotation processors only when asked: -proc:full makes JMH generate its benchmarks
    common = ("-B -Dmaven.repo.local=/m2 -Dair.check.skip-all=true -Dmaven.javadoc.skip=true -Dmaven.source.skip=true "
              "-Dmaven.compiler.proc=full")
    # install the module and what it needs (test jars included), then write the module's test classpath and copy
    # it out of the shared local repository, which the next build overwrites
    copy = (f"mvn_cp=/src/{rel}/target/ldbench-classpath.txt && test -s $mvn_cp && rm -rf /out/lib /out/classes /out/test-classes && "
            f"mkdir -p /out/lib && tr ':' '\\n' < $mvn_cp | while read -r j; do [ -f \"$j\" ] && cp \"$j\" /out/lib/; "
            f"done && cp -r /src/{rel}/target/classes /src/{rel}/target/test-classes /out/")
    written, saved = [], {}
    try:
        for path, text in (extra_sources or {}).items():
            f = src / path
            if f.exists():
                saved[path] = f.read_text()
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text)
            written.append(path)
        tgt.maven_in_docker(
            src, base,
            [f"{common} -DskipTests -pl :{module} -am install",
             # without air.check.skip-all, which also skips the dependency plugin
             (f"-B -q -Dmaven.repo.local=/m2 -pl :{module} dependency:build-classpath -Dmdep.includeScope=test "
              f"-Dmdep.outputFile=/src/{rel}/target/ldbench-classpath.txt")],  # absolute: mvnd has its own cwd
            extra_mounts=["-v", f"{out}:/out"], then=copy)
    finally:
        for path in written:   # leave the shared checkout as it was
            if path in saved:
                (src / path).write_text(saved[path])
            else:
                (src / path).unlink(missing_ok=True)
    if not (out / "test-classes" / "META-INF" / "BenchmarkList").exists():
        raise RuntimeError(f"{module} has no JMH benchmarks (no META-INF/BenchmarkList in its test classes)")
    (out / "image").write_text(base)
    return {**source, "spec": spec, "dir": out, "image": base, "version": version,
            "copied_sources": sorted(extra_sources or {})}


def _run_jmh(b: dict, req: JmhRequest, dest: Path) -> list[dict]:
    args = ["-f", "1", "-wi", str(req.warmup), "-i", str(req.iterations), "-w", req.iteration_time,
            "-r", req.iteration_time, "-rf", "json", "-rff", f"/res/{dest.name}"]
    for p in req.params:
        args += ["-p", p]
    limits = ["--cpus", str(req.cpus)] if req.cpus else []
    cmd = ["docker", "run", "--rm", *limits, "-v", f"{b['dir']}:/jmh:ro", "-v", f"{dest.parent}:/res",
           "--user", f"{os.getuid()}:{os.getgid()}", "--entrypoint", "java", b["image"],
           "-cp", "/jmh/test-classes:/jmh/classes:/jmh/lib/*", "org.openjdk.jmh.Main", req.benchmark, *args]
    log.info("$ %s", " ".join(shlex.quote(c) for c in cmd[cmd.index("org.openjdk.jmh.Main"):]))
    run(cmd)
    return json.loads(dest.read_text())


def _key(entry: dict) -> str:
    params = entry.get("params") or {}
    return entry["benchmark"].rsplit(".", 2)[-2] + "." + entry["benchmark"].rsplit(".", 1)[-1] + \
        ("" if not params else " (" + ", ".join(f"{k}={v}" for k, v in sorted(params.items())) + ")")


def compare(req: JmhRequest, output: Path) -> Path:
    req.validate()
    started = time.time()
    change = build(req.change, req.module)
    extra = None
    if req.benchmark_source == "change":
        csrc = tgt.checkout(change["url"], change["commit"])
        extra = benchmark_sources(csrc, req.module, req.benchmark)
        if not extra:
            raise ValueError(f"no Benchmark*.java in {req.module} of {req.change} matches {req.benchmark!r}")
        base_source = tgt.source_of(req.baseline)
        bsrc = tgt.checkout(base_source["url"], base_source["commit"])
        # only what differs from the baseline's own files
        extra = {p: t for p, t in extra.items() if not (bsrc / p).exists() or (bsrc / p).read_text() != t} or None
    builds = {"baseline": build(req.baseline, req.module, extra), "change": change}
    run_id = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(started)) + "-" + stable_hash(
        {"b": req.baseline, "c": req.change, "m": req.module, "x": req.benchmark}, 6)
    out = output / run_id
    out.mkdir(parents=True, exist_ok=True)
    samples: dict[str, dict[str, list[float]]] = {}
    meta: dict[str, dict] = {}
    raw = []
    for rnd in range(req.rounds):
        order = ["baseline", "change"] if rnd % 2 == 0 else ["change", "baseline"]
        for role in order:
            log.info("round %d/%d: %s (%s)", rnd + 1, req.rounds, role, builds[role]["spec"])
            entries = _run_jmh(builds[role], req, out / f"jmh-{role}-{rnd + 1}.json")
            raw.append({"round": rnd + 1, "role": role, "entries": entries})
            for e in entries:
                k = _key(e)
                pm = e["primaryMetric"]
                meta[k] = {"mode": e["mode"], "unit": pm["scoreUnit"]}
                samples.setdefault(k, {}).setdefault(role, []).extend(v for fork in pm["rawData"] for v in fork)
    rows = []
    for k, by in sorted(samples.items()):
        b, c = by.get("baseline") or [], by.get("change") or []
        r = stats.ratio_ci(b, c)
        higher_better = meta[k]["mode"] == "thrpt"
        better = None
        if r and r["significant"]:
            better = (r["ratio"] > 1) == higher_better
        rows.append({"benchmark": k, **meta[k], "baseline": stats.summarize(b), "change": stats.summarize(c),
                     "ratio": r, "better": better})
    result = {"kind": "jmh", "run_id": run_id, "name": req.name or f"JMH {req.benchmark}: {req.baseline} vs {req.change}",
              "request": req.__dict__, "builds": {k: {x: str(v) for x, v in b.items()} for k, b in builds.items()},
              "rows": rows, "seconds": round(time.time() - started, 1)}
    write_json(out / "result.json", result)
    (out / "jmh.json").write_text(json.dumps(raw, indent=1))
    (out / "summary.md").write_text(markdown(result))
    log.info("JMH results written to %s", out)
    return out / "result.json"


def _fmt(v: float) -> str:
    return f"{v:.4g}" if abs(v) < 1000 else f"{v:,.0f}"


def markdown(result: dict) -> str:
    req = result["request"]
    b, c = result["builds"]["baseline"], result["builds"]["change"]
    lines = [f"## ldbench JMH: {result['name']}", "",
             f"Module `{req['module']}`, benchmarks matching `{req['benchmark']}`"
             + (f", parameters {', '.join(f'`{p}`' for p in req['params'])}" if req["params"] else "")
             + f". {req['rounds']} fork(s) per build, alternating, {req['warmup']} warmup and {req['iterations']} "
             f"measurement iterations of {req['iteration_time']} per fork.", "",
             f"- baseline: `{b['spec']}` ({b['commit'][:12]})", f"- change: `{c['spec']}` ({c['commit'][:12]})",
             *([f"- the baseline ran the change's benchmark sources: {b['copied_sources']}"]
               if b.get("copied_sources") not in (None, "[]", []) else []), "",
             "| benchmark | mode | unit | baseline (median) | change (median) | change [95% CI] | |",
             "|---|---|---|---|---|---|---|"]
    for r in result["rows"]:
        ratio = r["ratio"]
        if ratio:
            ci = f" [{(ratio['low'] - 1) * 100:+.1f}%, {(ratio['high'] - 1) * 100:+.1f}%]" if ratio["low"] else ""
            change = f"{(ratio['ratio'] - 1) * 100:+.1f}%{ci}"
        else:
            change = "–"
        verdict = {True: "better", False: "worse", None: ""}[r["better"]]
        bm = r["baseline"]["median"] if r["baseline"] else None
        cm = r["change"]["median"] if r["change"] else None
        lines.append(f"| {r['benchmark']} | {r['mode']} | {r['unit']} | {_fmt(bm) if bm is not None else '–'} | "
                     f"{_fmt(cm) if cm is not None else '–'} | {change} | {verdict} |")
    lines += ["", ("_thrpt: higher is better; avgt / sample / ss: lower is better. \"better\" / \"worse\" only when the "
              "95% interval excludes no change._"), ""]
    return "\n".join(lines)
