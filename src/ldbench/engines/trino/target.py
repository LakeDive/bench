"""Resolve user-supplied Trino target strings into runnable docker images.

Accepted forms (published images are preferred; nothing is built unless needed):

  484 | release:484 | trino:484          official image trinodb/trino:484
  latest                               newest numeric release tag on Docker Hub
  image:<ref>                          any image, e.g. image:ghcr.io/me/trino:pr-123
  tarball:<url-or-path>                trino-server-*.tar.gz overlaid on an official image
  github:<owner>/<repo>@<ref>          fork + branch/tag/commit
  git:<clone-url>@<ref>                any git repository + ref
  https://github.com/<owner>/<repo>/tree/<ref>   same, pasted from the browser
  pr:<n> | pr:<owner>/<repo>#<n>         head commit of a pull request (default repo trinodb/trino)
  pr-base:<n>                          merge base of that pull request (the fair baseline)

A git target whose repository is trinodb/trino and whose ref is a release tag resolves to
the published image. Anything else is built from source once and cached by commit (locally,
and in the image registry LDBENCH_IMAGE_CACHE when set, so other runs pull it).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tarfile
import threading
import time
import urllib.request
from pathlib import Path

import requests

from ... import images
from ...util import OfflineError, home, is_offline, log, mirrored, run, runtime
from ..base import ResolvedTarget

OFFICIAL_IMAGE = os.environ.get("LDBENCH_TRINO_IMAGE_REPO") or mirrored("trinodb/trino")
UPSTREAM_REPOS = {"trinodb/trino"}


def version_number(version: str | None) -> int | None:
    m = re.match(r"^(\d+)", version or "")
    return int(m.group(1)) if m else None


def release_tags() -> list[int]:
    """Release numbers that exist as tags of OFFICIAL_IMAGE: from Docker Hub's API for trinodb/trino there, from the
    registry's own tag list for anything else (a mirror in a private registry, which has only the releases copied
    into it)."""
    if is_offline():
        raise OfflineError("offline mode forbids fetching Trino release tags; use an exact release version "
                           "instead of 'latest'")
    registry, repo, _ = images.split_ref(OFFICIAL_IMAGE)
    if registry != "docker.io":
        return sorted({int(t) for t in images.list_tags(OFFICIAL_IMAGE) if t.isdigit()})
    tags: list[int] = []
    url = f"https://hub.docker.com/v2/repositories/{repo}/tags?page_size=100"
    for _ in range(3):  # newest ~300 tags is plenty
        resp = requests.get(url, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        tags += [int(t["name"]) for t in data["results"] if t["name"].isdigit()]
        url = data.get("next")
        if not url:
            break
    return sorted(set(tags))


def latest_release() -> int:
    return release_tags()[-1]


def _process() -> bool:
    return runtime() == "process"


def _image_exists_locally(image: str) -> bool:
    if _process():
        return images.is_cached(image)
    return run(["docker", "image", "inspect", image], check=False, capture=True).returncode == 0


def ensure_image(image: str) -> None:
    if _process():
        images.pull(image)
        return
    if not _image_exists_locally(image):
        if is_offline():
            raise OfflineError(f"Docker image {image} is not available locally; run `ldbench prepare` first")
        log.info("pulling %s", image)
        run(["docker", "pull", "-q", image], capture=True)


def image_digest(image: str) -> str | None:
    if _process():
        return images.pull(image).repo_digest
    out = run(["docker", "image", "inspect", "--format", "{{json .RepoDigests}} {{.Id}}", image],
              capture=True, check=False)
    return out.stdout.strip() if out.returncode == 0 else None


def image_trino_version(image: str) -> str | None:
    """The version recorded by _overlay as an image label, else read from the server jar name inside the
    image: [io.trino_]trino-main-<v>.jar or trino-server-main-<v>.jar. Images have no grep, so the
    listing is filtered here."""
    if _process():
        img = images.pull(image)
        label = img.labels.get("io.ldbench.trino.version")
        names = "\n".join(sorted(p.name for p in img.path("/usr/lib/trino/lib").glob("*.jar")))
        m = re.search(r"^(?:io\.trino_)?trino-(?:server-)?main-(.+)\.jar$", names, re.MULTILINE)
        return label or (m.group(1) if m else None)
    out = run(["docker", "image", "inspect", "-f", '{{index .Config.Labels "io.ldbench.trino.version"}}', image],
              capture=True, check=False)
    label = (out.stdout or "").strip()
    if out.returncode == 0 and label and label != "<no value>":
        return label
    pull_flag = ["--pull=never"] if is_offline() else []
    out = run(["docker", "run", "--rm", *pull_flag, "--entrypoint", "ls", image, "/usr/lib/trino/lib"],
              capture=True, check=False)
    m = re.search(r"^(?:io\.trino_)?trino-(?:server-)?main-(.+)\.jar$", out.stdout or "", re.MULTILINE)
    return m.group(1) if m else None


def _release(n: int, spec: str) -> ResolvedTarget:
    image = f"{OFFICIAL_IMAGE}:{n}"
    ensure_image(image)
    return ResolvedTarget("trino", spec, image, str(n), n,
                          {"kind": "release", "image": image, "digest": image_digest(image)})


def _parse_git(spec: str) -> tuple[str, str, str | None] | None:
    """Return (clone_url, ref, owner/repo) for git-like specs."""
    m = re.match(r"^https?://github\.com/([^/]+/[^/]+?)(?:\.git)?/(?:tree|commit)/(.+)$", spec)
    if m:
        return f"https://github.com/{m.group(1)}.git", m.group(2), m.group(1)
    if spec.startswith("github:"):
        repo, _, ref = spec[len("github:"):].partition("@")
        return f"https://github.com/{repo}.git", ref or "master", repo
    if spec.startswith("git:"):
        url, _, ref = spec[len("git:"):].rpartition("@")
        if not url:
            url, ref = ref, "master"
        m = re.search(r"github\.com[:/]([^/]+/[^/]+?)(?:\.git)?$", url)
        return url, ref, m.group(1) if m else None
    return None


def _github_get(path: str) -> dict:
    if is_offline():
        raise OfflineError(f"offline mode forbids querying GitHub API ({path})")
    headers = {"Accept": "application/vnd.github+json"}
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    r = requests.get(f"https://api.github.com/{path}", headers=headers, timeout=30)
    r.raise_for_status()
    return r.json()


def _pull_request(spec: str) -> tuple[str, int]:
    """'pr:123' (trinodb/trino) or 'pr:owner/repo#123'."""
    body = spec.split(":", 1)[1]
    repo, _, num = body.rpartition("#")
    return (repo or "trinodb/trino"), int(num)


def _preresolved(spec: str) -> ResolvedTarget | None:
    """Resolutions made on another machine (LDBENCH_RESOLVED, a JSON map spec -> ResolvedTarget fields): the
    Colab driver builds source targets on the GitHub runner and the VM only pulls their images."""
    path = os.environ.get("LDBENCH_RESOLVED")
    if not path or not os.path.exists(path):
        return None
    d = json.loads(Path(path).read_text()).get(spec)
    if not d:
        return None
    ensure_image(d["image"])
    return ResolvedTarget(**d)


def resolve(spec: str) -> ResolvedTarget:
    s = spec.strip()
    pre = _preresolved(s)
    if pre:
        return pre
    if s == "external":   # an already running cluster (cluster.type external): its version is discovered
        return ResolvedTarget("trino", spec, "", "external", None, {"kind": "external"})
    if s.startswith(("pr:", "pr-base:")):
        repo, num = _pull_request(s)
        pr = _github_get(f"repos/{repo}/pulls/{num}")
        if s.startswith("pr:"):
            url, sha = pr["head"]["repo"]["clone_url"], pr["head"]["sha"]
        else:
            cmp = _github_get(f"repos/{repo}/compare/{pr['base']['sha']}...{pr['head']['sha']}")
            url, sha = pr["base"]["repo"]["clone_url"], cmp["merge_base_commit"]["sha"]
        t = _from_source(url, sha, spec)
        t.source.update({"pull_request": f"{repo}#{num}", "pr_title": pr.get("title")})
        return t
    if s == "latest":
        return _release(latest_release(), spec)
    m = re.match(r"^(?:release:|trino:)?(\d+)$", s)
    if m:
        return _release(int(m.group(1)), spec)
    if s.startswith("image:"):
        image = s[len("image:"):]
        ensure_image(image)
        version = image_trino_version(image)
        return ResolvedTarget("trino", spec, image, version or "unknown", version_number(version),
                              {"kind": "image", "image": image, "digest": image_digest(image)})
    if s.startswith("tarball:"):
        return _from_tarball(s[len("tarball:"):], spec)
    git = _parse_git(s)
    if git:
        url, ref, repo = git
        if repo in UPSTREAM_REPOS and re.fullmatch(r"\d+", ref):
            return _release(int(ref), spec)
        return _from_source(url, ref, spec)
    raise ValueError(f"cannot understand Trino target {spec!r}; see `ldbench targets --help`")


# ---------------------------------------------------------------------------------------
# Overlay builds: put a custom trino-server (lib + plugin) on top of an official image so
# the JDK, launcher and default configs stay those of a real release.

def _cache() -> Path:
    p = home() / "cache" / "trino"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _base_image_for(version: str | None) -> str:
    """Closest release not newer than the build (N-SNAPSHOT builds on release N-1)."""
    n = version_number(version)
    tags = release_tags()
    if n is not None:
        older = [t for t in tags if t < n or (t == n and "SNAPSHOT" not in (version or ""))]
        if older:
            return f"{OFFICIAL_IMAGE}:{older[-1]}"
    return f"{OFFICIAL_IMAGE}:{tags[-1]}"


def _overlay(server_dir: Path, version: str, tag: str, base_image: str | None) -> str:
    base = base_image or os.environ.get("LDBENCH_TRINO_BASE_IMAGE") or _base_image_for(version)
    ensure_image(base)
    ctx = server_dir.parent
    # the source label links an image pushed to GHCR to this repository, so its workflows can read it
    repo = os.environ.get("GITHUB_REPOSITORY")
    source = (f'LABEL org.opencontainers.image.source="{os.environ.get("GITHUB_SERVER_URL", "https://github.com")}'
              f'/{repo}"\n') if repo and re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo) else ""
    (ctx / "Dockerfile").write_text(
        f"FROM {base}\n"
        f'LABEL io.ldbench.trino.version="{version}" io.ldbench.trino.base-image="{base}"\n'
        f"{source}"
        "USER root\n"
        "RUN rm -rf /usr/lib/trino/lib /usr/lib/trino/plugin\n"
        f"COPY {server_dir.name}/lib /usr/lib/trino/lib\n"
        f"COPY {server_dir.name}/plugin /usr/lib/trino/plugin\n"
        "USER trino:trino\n"
    )
    log.info("building overlay image %s on %s", tag, base)
    run(["docker", "build", "-q", "-t", tag, str(ctx)], capture=True)
    return base


def _extract_server(tarball: Path, dest: Path) -> tuple[Path, str]:
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    with tarfile.open(tarball) as tar:
        tar.extractall(dest, filter="data")
    roots = [p for p in dest.iterdir() if p.is_dir() and p.name.startswith("trino-server-")]
    if len(roots) != 1:
        raise RuntimeError(f"{tarball} does not look like a trino-server tarball")
    return roots[0], roots[0].name[len("trino-server-"):]


MVND_VERSION = os.environ.get("LDBENCH_MVND_VERSION", "1.0.6")


def _mvnd() -> Path | None:
    """Download (once) the mvnd distribution for this architecture; None if unavailable."""
    arch = {"x86_64": "amd64", "aarch64": "aarch64", "arm64": "aarch64"}.get(os.uname().machine)
    if not arch or os.environ.get("LDBENCH_NO_MVND"):
        return None
    name = f"maven-mvnd-{MVND_VERSION}-linux-{arch}"
    root = _cache() / "mvnd"
    home_dir = root / name
    if (home_dir / "bin" / "mvnd").exists():
        return home_dir
    if is_offline():
        return None
    try:
        root.mkdir(parents=True, exist_ok=True)
        archive = root / f"{name}.tar.gz"
        for mirror in ("https://downloads.apache.org", "https://archive.apache.org/dist"):
            try:
                urllib.request.urlretrieve(f"{mirror}/maven/mvnd/{MVND_VERSION}/{name}.tar.gz", archive)
                break
            except OSError:
                continue
        with tarfile.open(archive) as tar:
            tar.extractall(root, filter="data")
        archive.unlink()
        return home_dir if (home_dir / "bin" / "mvnd").exists() else None
    except Exception as e:  # noqa: BLE001 - fall back to ./mvnw
        log.warning("mvnd not available (%s); using ./mvnw", e)
        return None


def _from_tarball(location: str, spec: str, base_image: str | None = None) -> ResolvedTarget:
    if _process():
        raise RuntimeError("tarball targets are built into a docker image; the process runtime cannot do that")
    work = _cache() / "tarball" / re.sub(r"[^A-Za-z0-9._-]", "_", location)[-80:]
    work.mkdir(parents=True, exist_ok=True)
    local = work / "trino-server.tar.gz"
    if re.match(r"^https?://", location):
        if not local.exists():
            if is_offline():
                raise OfflineError(f"offline mode forbids downloading {location}")
            log.info("downloading %s", location)
            urllib.request.urlretrieve(location, local)
    else:
        local = Path(location).expanduser().resolve()
    server_dir, version = _extract_server(local, work / "ctx")
    tag = f"ldbench/trino:tarball-{version}-{abs(hash(location)) % 10**8}"
    base = _overlay(server_dir, version, tag, base_image)
    return ResolvedTarget("trino", spec, tag, version, version_number(version),
                          {"kind": "tarball", "location": location, "base_image": base, "image": tag})


def _server_modules(src: Path) -> list[str]:
    """Every in-repo module the trino-server tarball is assembled from. trino-server declares no Maven
    dependencies: its contents (trino-server-core, every plugin) are listed only in provisio descriptors,
    so `-pl :trino-server -am` alone would leave them out of the reactor and Maven would look for the
    SNAPSHOT artifacts in remote repositories. Follows descriptors transitively (trino-server-core has its
    own)."""
    modules: dict[str, Path] = {}
    for pom in src.rglob("pom.xml"):
        if "target" in pom.parts or "src" in pom.relative_to(src).parts:
            continue
        text = re.sub(r"<parent>.*?</parent>", "", pom.read_text(), count=1, flags=re.DOTALL)
        m = re.search(r"<artifactId>([^<]+)</artifactId>", text)
        if m:
            modules[m.group(1).strip()] = pom.parent
    ref = re.compile(r"(?:\$\{project\.groupId\}|io\.trino):([A-Za-z0-9_.-]+)")
    seen, queue = set(), ["trino-server"]
    while queue:
        name = queue.pop()
        if name in seen or name not in modules:
            continue
        seen.add(name)
        for xml in sorted((modules[name] / "src" / "main" / "provisio").glob("*.xml")):
            queue.extend(ref.findall(xml.read_text()))
    return sorted(seen)


# ---------------------------------------------------------------------------------------
# Registry cache for source builds: an image built from a commit is pushed to
# LDBENCH_IMAGE_CACHE (an image repository, e.g. ghcr.io/me/ldbench-trino) as
# <repo>:git-<full commit>, and later runs pull it instead of building again. Unset: no
# registry cache. A failed pull means "build it"; a failed push only loses the sharing.
# Neither ever fails a run.

_logged_in: set[str] = set()
_login_lock = threading.Lock()


def _cache_ref(commit: str) -> str | None:
    repo = os.environ.get("LDBENCH_IMAGE_CACHE", "").strip().lower()
    return f"{repo}:git-{commit}" if repo and len(commit) == 40 else None


def _registry_login(ref: str) -> None:
    """Log in to GHCR with the workflow token (GITHUB_TOKEN); other registries use existing credentials."""
    registry = ref.split("/")[0]
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    with _login_lock:
        if registry != "ghcr.io" or not token or registry in _logged_in:
            return
        out = subprocess.run(["docker", "login", registry, "-u", os.environ.get("GITHUB_ACTOR") or "ldbench",
                              "--password-stdin"], input=token, text=True, capture_output=True, timeout=120,
                             check=False)
        if out.returncode != 0:
            log.warning("docker login %s failed: %s", registry, (out.stderr or "").strip()[:300])
        _logged_in.add(registry)


def _pull_cached(commit: str, tag: str) -> bool:
    if is_offline():
        return False
    ref = _cache_ref(commit)
    if not ref:
        return False
    try:
        _registry_login(ref)
        t0 = time.monotonic()
        out = run(["docker", "pull", "-q", ref], capture=True, check=False, timeout=1200)
        if out.returncode != 0:
            log.info("no cached image %s (%s); building", ref,
                     ((out.stderr or "").strip().splitlines() or [""])[-1][:200])
            return False
        run(["docker", "tag", ref, tag], capture=True)
        log.info("pulled cached build %s in %.0f s", ref, time.monotonic() - t0)
        return True
    except Exception as e:  # noqa: BLE001 - the cache is optional
        log.warning("pulling cached image %s failed (%s); building", ref, e)
        return False


def _push_cached(commit: str, tag: str) -> bool:
    ref = _cache_ref(commit)
    if not ref:
        return False
    if os.environ.get("LDBENCH_IMAGE_CACHE_PUSH", "true").lower() in ("0", "false", "no"):
        # untrusted runs (auto-approved requests) only pull: what they build never reaches the shared cache
        log.info("not pushing %s: the image cache is read-only for this run", ref)
        return False
    try:
        _registry_login(ref)
        t0 = time.monotonic()
        run(["docker", "tag", tag, ref], capture=True)
        out = run(["docker", "push", "-q", ref], capture=True, check=False, timeout=1800)
        if out.returncode == 0:
            log.info("pushed %s to the image cache in %.0f s", ref, time.monotonic() - t0)
            return True
        log.warning("pushing %s failed: %s", ref, (out.stderr or "").strip()[:300])
    except Exception as e:  # noqa: BLE001 - the cache is optional
        log.warning("pushing %s failed: %s", ref, e)
    return False


def _image_label(image: str, label: str) -> str | None:
    if _process():
        return images.pull(image).labels.get(label)
    out = run(["docker", "image", "inspect", "-f", f'{{{{index .Config.Labels "{label}"}}}}', image],
              capture=True, check=False)
    value = (out.stdout or "").strip()
    return value if out.returncode == 0 and value and value != "<no value>" else None


def source_of(spec: str) -> dict:
    """Where the source of a target is: {"url", "ref", "commit", ...} for git, pull request and release specs
    (a release N is the tag N of trinodb/trino). Used by builds that need the source, not an image (JMH)."""
    s = spec.strip()
    extra: dict = {}
    if s.startswith(("pr:", "pr-base:")):
        repo, num = _pull_request(s)
        pr = _github_get(f"repos/{repo}/pulls/{num}")
        if s.startswith("pr:"):
            url, ref = pr["head"]["repo"]["clone_url"], pr["head"]["sha"]
        else:
            cmp = _github_get(f"repos/{repo}/compare/{pr['base']['sha']}...{pr['head']['sha']}")
            url, ref = pr["base"]["repo"]["clone_url"], cmp["merge_base_commit"]["sha"]
        extra = {"pull_request": f"{repo}#{num}", "pr_title": pr.get("title")}
    elif re.fullmatch(r"(?:release:|trino:)?\d+", s):
        url, ref = "https://github.com/trinodb/trino.git", re.sub(r"\D", "", s)
    elif _parse_git(s):
        url, ref, _ = _parse_git(s)
    else:
        raise ValueError(f"{spec!r} has no source repository (use a release, github:..., git:... or pr:N)")
    return {"url": url, "ref": ref, "commit": _commit_of(url, ref), **extra}


def _commit_of(url: str, ref: str) -> str:
    if is_offline():
        if re.fullmatch(r"[0-9a-f]{7,40}", ref):
            return ref
        raise OfflineError(f"offline mode forbids querying git remote {url} for ref {ref!r}")
    out = run(["git", "ls-remote", "--", url, ref, f"refs/heads/{ref}", f"refs/tags/{ref}"], capture=True)
    lines = [ln.split() for ln in out.stdout.splitlines() if ln.strip()]
    if lines:
        return lines[0][0]
    if re.fullmatch(r"[0-9a-f]{7,40}", ref):
        return ref
    raise ValueError(f"ref {ref!r} not found in {url}")


def checkout(url: str, commit: str) -> Path:
    """Shallow checkout of a commit in the source cache (shared by image builds and JMH builds)."""
    src = _cache() / "src" / commit[:12]
    if not (src / "pom.xml").exists():
        if is_offline():
            raise OfflineError(f"offline mode forbids fetching git source {url}@{commit}")
        src.mkdir(parents=True, exist_ok=True)
        run(["git", "init", "-q", str(src)])
        run(["git", "-C", str(src), "fetch", "-q", "--depth", "1", url, commit])
        run(["git", "-C", str(src), "checkout", "-q", "FETCH_HEAD"])
    return src


def source_version(src: Path) -> str:
    m = re.search(r"<artifactId>trino-root</artifactId>\s*<version>([^<]+)</version>", (src / "pom.xml").read_text())
    return m.group(1) if m else "unknown"


def maven_in_docker(src: Path, base_image: str, goals: str | list[str], extra_mounts: list[str] | None = None,
                    then: str = "") -> None:
    """Run Maven `goals` (one invocation, or several one after the other) on the checkout inside `base_image` (its
    JDK), with the shared local repository and mvnd when available; `then` is a shell command run afterwards in the
    same container."""
    m2 = _cache() / "m2"
    m2.mkdir(exist_ok=True)
    mvnd = _mvnd()
    goals = [goals] if isinstance(goals, str) else goals
    if mvnd:
        # the mvnd client sometimes dies at startup on GitHub runners (java.lang.ExceptionInInitializerError,
        # 4 of 19 builds on 2026-11-30); then run the goal with the plain Maven bundled in the mvnd
        # distribution (./mvnw cannot unpack its download: the Trino images have no gzip)
        build = " && ".join(f"(/mvnd/bin/mvnd -Dmvnd.noBuffering=true {g} || "
                            f"(echo 'mvnd failed; retrying with the bundled mvn' >&2 && "
                            f"/mvnd/mvn/bin/mvn -T 1C {g}))" for g in goals)
    else:
        build = " && ".join(f"./mvnw -T 1C {g}" for g in goals)
    mounts = ["-v", f"{mvnd}:/mvnd:ro"] if mvnd else []
    log.info("building with %s", "mvnd" if mvnd else "./mvnw")
    run(["docker", "run", "--rm", "--user", f"{os.getuid()}:{os.getgid()}",
         "-e", "MAVEN_OPTS=-Xmx3g", "-e", "HOME=/tmp", "-e", "MVND_DAEMON_STORAGE=/tmp/mvnd",
         "-v", f"{src}:/src", "-v", f"{m2}:/m2", *mounts, *(extra_mounts or []), "-w", "/src",
         "--entrypoint", "bash", base_image, "-c", build + (f" && {then}" if then else "")])


def _from_source(url: str, ref: str, spec: str) -> ResolvedTarget:
    if os.environ.get("LDBENCH_NO_BUILDS"):
        # a step that holds a cluster credential builds nothing: the build runs code under test
        raise RuntimeError(f"{spec} was not built before this step (`ldbench request prepare` and LDBENCH_RESOLVED); "
                           "LDBENCH_NO_BUILDS is set, so it is not built here")
    commit = _commit_of(url, ref)
    tag = f"ldbench/trino:git-{commit[:12]}"
    source = {"kind": "git", "repo": url, "ref": ref, "commit": commit, "image": tag}
    if _process():
        # no docker to build with: use the build another machine pushed to the image cache (the benchmark workflow
        # resolves source targets on the GitHub runner before it hands a request to a Colab runtime)
        ref_ = _cache_ref(commit)
        if not ref_ or not images.try_pull(ref_):
            raise RuntimeError(f"{spec}: commit {commit[:12]} has no image in the build cache "
                               f"({ref_ or 'LDBENCH_IMAGE_CACHE is not set'}) and the process runtime cannot build; "
                               "resolve it first where docker runs (`ldbench targets resolve`)")
        source["image"] = ref_
        version = image_trino_version(ref_)
        base = _image_label(ref_, "io.ldbench.trino.base-image")
        if base:
            source["base_image"] = base
        return ResolvedTarget("trino", spec, ref_, version or "unknown", version_number(version), source)
    local = _image_exists_locally(tag)
    if local or _pull_cached(commit, tag):
        # machines without docker (Colab) pull the build from the cache: say where it is
        if not local or (os.environ.get("LDBENCH_PUSH_LOCAL_BUILDS") and _push_cached(commit, tag)):
            source["cached_image"] = _cache_ref(commit)
        version = image_trino_version(tag)
        base = _image_label(tag, "io.ldbench.trino.base-image")
        if base:
            source["base_image"] = base
        return ResolvedTarget("trino", spec, tag, version or "unknown", version_number(version), source)

    src = checkout(url, commit)
    version = source_version(src)
    base = os.environ.get("LDBENCH_TRINO_BASE_IMAGE") or _base_image_for(version)
    ensure_image(base)
    log.info("building Trino %s from %s@%s (%s) inside %s; this takes a while", version, url, ref,
             commit[:12], base)
    # Build with the JDK of the base release image so the result runs on it. mvnd (the Maven
    # daemon, parallel by default) is used when it can be installed; plain ./mvnw otherwise.
    modules = _server_modules(src)
    if "trino-server" not in modules:
        raise RuntimeError(f"no trino-server module found in {url}@{ref}")
    log.info("building trino-server and the %d modules its tarball contains", len(modules) - 1)
    maven_in_docker(src, base, "-B -Dmaven.repo.local=/m2 -DskipTests -Dair.check.skip-all=true "
                    "-Dmaven.javadoc.skip=true -Dmaven.source.skip=true "
                    f"-pl {','.join(':' + m for m in modules)} -am package")
    tarballs = list((src / "core" / "trino-server" / "target").glob("trino-server-*.tar.gz"))
    if not tarballs:
        raise RuntimeError("source build finished but no trino-server tarball was produced")
    server_dir, version = _extract_server(tarballs[0], _cache() / "overlay" / commit[:12])
    source["base_image"] = _overlay(server_dir, version, tag, base)
    if _push_cached(commit, tag):
        source["cached_image"] = _cache_ref(commit)
    return ResolvedTarget("trino", spec, tag, version, version_number(version), source)
