"""Container images without a container runtime (process runtime, see util.runtime()).

Some machines cannot run containers at all (Google Colab: no namespaces, no bridges, no
overlay mounts). There the published images are still the unit of what is benchmarked: this
module pulls an image from its registry and unpacks its layers into a plain directory (a root
file system), and the stack and the engines run the programs inside it as ordinary processes.
Trino then runs with the same JDK, jars, launcher and default configuration as in docker.

Pulled images are cached under $BENCHOLAP_HOME/images/<manifest digest>/ (rootfs/ + config.json).
Docker Hub images are read through BENCHOLAP_REGISTRY_MIRROR first when it is set (e.g.
mirror.gcr.io, which avoids Docker Hub's anonymous pull limit on shared cloud IPs). GHCR images
use GITHUB_TOKEN when it is set (private packages such as the source build cache).
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import tarfile
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import requests

from .util import home, log

_INDEX_TYPES = ("application/vnd.oci.image.index.v1+json",
                "application/vnd.docker.distribution.manifest.list.v2+json")
_MANIFEST_TYPES = ", ".join((*_INDEX_TYPES, "application/vnd.oci.image.manifest.v1+json",
                             "application/vnd.docker.distribution.manifest.v2+json"))
_ARCH = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}

_lock = threading.Lock()
_pulled: dict[str, Image] = {}


@dataclass(frozen=True)
class Image:
    ref: str
    digest: str          # manifest digest of the platform image (sha256:...)
    rootfs: Path
    config: dict         # the image config's "config" section (Env, Entrypoint, Cmd, Labels, ...)

    @property
    def env(self) -> dict[str, str]:
        return dict(e.split("=", 1) for e in self.config.get("Env") or [] if "=" in e)

    @property
    def labels(self) -> dict[str, str]:
        return self.config.get("Labels") or {}

    def path(self, inside: str) -> Path:
        """A path of the image (absolute inside the image) on this machine."""
        return self.rootfs / inside.lstrip("/")

    def read(self, inside: str) -> str | None:
        p = self.path(inside)
        return p.read_text() if p.is_file() else None

    @property
    def repo_digest(self) -> str:
        """Same form as docker's RepoDigests entry: <repository>@sha256:..."""
        return f"{_split(self.ref)[1]}@{self.digest}"


def _split(ref: str) -> tuple[str, str, str]:
    """(registry host, repository, tag or digest) of an image reference."""
    name, digest = (ref.split("@", 1) + [""])[:2]
    first = name.split("/", 1)[0]
    if "/" in name and ("." in first or ":" in first or first == "localhost"):
        registry, repo = name.split("/", 1)
    else:
        registry, repo = "docker.io", name
    tag = "latest"
    if ":" in repo.rsplit("/", 1)[-1]:
        repo, tag = repo.rsplit(":", 1)
    if registry == "docker.io" and "/" not in repo:
        repo = f"library/{repo}"
    return registry, repo, (digest or tag)


class _Registry:
    def __init__(self, host: str, repo: str):
        self.base = f"https://{host}/v2/{repo}"
        self.host, self.repo = host, repo
        self.http = requests.Session()
        self.token: str | None = None

    def _auth(self, challenge: str) -> None:
        params = dict(re.findall(r'(\w+)="([^"]*)"', challenge))
        realm = params.pop("realm", None)
        if not realm:
            raise RuntimeError(f"{self.host}: unsupported auth challenge {challenge!r}")
        params.setdefault("scope", f"repository:{self.repo}:pull")
        auth = None
        token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
        if self.host == "ghcr.io" and token:
            auth = (os.environ.get("GITHUB_ACTOR") or "bencholap", token)
        r = requests.get(realm, params=params, auth=auth, timeout=60)
        r.raise_for_status()
        body = r.json()
        self.token = body.get("token") or body.get("access_token")

    def get(self, path: str, accept: str | None = None, stream: bool = False) -> requests.Response:
        for attempt in range(2):
            headers = {"Accept": accept} if accept else {}
            if self.token:
                headers["Authorization"] = f"Bearer {self.token}"
            r = self.http.get(f"{self.base}/{path}", headers=headers, stream=stream, timeout=(30, 60))
            # no token yet, or it expired (Docker Hub's last five minutes, shorter than a large pull)
            if r.status_code == 401 and "www-authenticate" in r.headers and attempt == 0:
                self._auth(r.headers["www-authenticate"])
                continue
            r.raise_for_status()
            return r
        r.raise_for_status()
        return r


def _platform_manifest(reg: _Registry, ref: str) -> tuple[str, dict]:
    r = reg.get(f"manifests/{ref}", accept=_MANIFEST_TYPES)
    manifest, digest = r.json(), r.headers.get("Docker-Content-Digest", "")
    if manifest.get("mediaType") in _INDEX_TYPES or "manifests" in manifest:
        arch = _ARCH.get(platform.machine(), platform.machine())
        match = [m for m in manifest["manifests"]
                 if (m.get("platform") or {}).get("os") == "linux"
                 and (m.get("platform") or {}).get("architecture") == arch]
        if not match:
            raise RuntimeError(f"{reg.repo}:{ref} has no linux/{arch} image")
        digest = match[0]["digest"]
        manifest = reg.get(f"manifests/{digest}", accept=_MANIFEST_TYPES).json()
    return digest, manifest


def _safe_member(name: str) -> str | None:
    parts = [p for p in name.split("/") if p not in ("", ".")]
    if not parts or ".." in parts:
        return None
    return "/".join(parts)


def _apply_layer(fileobj, root: Path) -> None:
    """Extract one layer onto root: OCI whiteouts delete, absolute symlinks are made relative to the root (so
    they point inside it), device nodes and ownership are skipped, everything stays writable by us."""
    with tarfile.open(fileobj=fileobj, mode="r|*") as tar:
        for m in tar:
            name = _safe_member(m.name)
            if name is None:
                continue
            target = root / name
            parent, base = target.parent, target.name
            if base == ".wh..wh..opq":
                if parent.is_dir():
                    for child in parent.iterdir():
                        _remove(child)
                continue
            if base.startswith(".wh."):
                _remove(parent / base[len(".wh."):])
                continue
            if not (m.isdir() or m.isreg() or m.issym() or m.islnk()):
                continue
            parent.mkdir(parents=True, exist_ok=True)
            if m.isdir():
                if target.is_symlink() or (target.exists() and not target.is_dir()):
                    _remove(target)
                target.mkdir(exist_ok=True)
                target.chmod((m.mode & 0o7777) | 0o700)
                continue
            _remove(target)
            if m.issym():
                link = m.linkname
                if link.startswith("/"):
                    link = os.path.relpath(root / link.lstrip("/"), parent)
                os.symlink(link, target)
            elif m.islnk():
                src_name = _safe_member(m.linkname)
                if src_name and (root / src_name).exists():
                    shutil.copy2(root / src_name, target, follow_symlinks=False)
            else:
                with tar.extractfile(m) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)
                target.chmod((m.mode & 0o777) | 0o600)


def _remove(p: Path) -> None:
    if p.is_symlink() or p.is_file():
        p.unlink()
    elif p.is_dir():
        shutil.rmtree(p)


def _pull_from(host: str, repo: str, ref: str) -> tuple[str, dict, _Registry, dict]:
    reg = _Registry(host, repo)
    digest, manifest = _platform_manifest(reg, ref)
    return digest, manifest, reg, reg.get(f"blobs/{manifest['config']['digest']}").json()


def pull(ref: str) -> Image:
    """The unpacked image for a reference, pulled once per process and cached on disk by digest."""
    with _lock:
        if ref in _pulled:
            return _pulled[ref]
        registry, repo, tag = _split(ref)
        sources = [("registry-1.docker.io" if registry == "docker.io" else registry, repo)]
        mirror = os.environ.get("BENCHOLAP_REGISTRY_MIRROR", "").strip()
        if registry == "docker.io" and mirror:
            sources.insert(0, (mirror, repo))
        last: Exception | None = None
        origin = _Registry(*sources[-1])   # layers the mirror refuses (429, not cached) come from the registry itself
        for host, rp in sources:
            try:
                digest, manifest, reg, config = _pull_from(host, rp, tag)
                break
            except (requests.RequestException, RuntimeError, KeyError) as e:
                log.info("image %s not available from %s (%s)", ref, host, str(e)[:200])
                last = e
        else:
            # offline or no longer authorized (a registry token that was removed after the first pull): an image
            # pulled before by this reference is still the same image when the reference is a digest or a commit tag
            known = _refs().get(ref)
            if not known or not (home() / "images" / known / "complete").exists() or not _immutable(ref):
                raise RuntimeError(f"cannot pull image {ref}: {last}")
            cache = home() / "images" / known
            img = Image(ref, known.replace("-", ":", 1), cache / "rootfs", json.loads((cache / "config.json").read_text()))
            _pulled[ref] = img
            return img
        cache = home() / "images" / digest.replace(":", "-")
        if not (cache / "complete").exists():
            log.info("pulling %s (%s) from %s", ref, digest[:19], host)
            shutil.rmtree(cache, ignore_errors=True)
            cache.parent.mkdir(parents=True, exist_ok=True)
            tmp = Path(tempfile.mkdtemp(prefix="pull-", dir=cache.parent))
            try:
                root = tmp / "rootfs"
                root.mkdir()
                for layer in manifest["layers"]:
                    if "zstd" in layer.get("mediaType", ""):
                        raise RuntimeError(f"{ref}: zstd layers are not supported")
                    for attempt in range(4):   # a stalled download is started again; re-applying a layer is harmless
                        src = reg if attempt < 2 or reg.host == origin.host else origin
                        try:
                            resp = src.get(f"blobs/{layer['digest']}", stream=True)
                            resp.raw.decode_content = False
                            _apply_layer(resp.raw, root)   # "r|*" reads gzip or plain tar streams
                            break
                        except (requests.RequestException, OSError, tarfile.TarError, EOFError) as e:
                            if attempt == 3:
                                raise
                            log.warning("layer %s of %s from %s: %s; retrying", layer["digest"][:19], ref, src.host,
                                        str(e)[:200])
                            time.sleep(2 * (attempt + 1))
                (tmp / "config.json").write_text(json.dumps(config.get("config") or {}, indent=1))
                (tmp / "ref").write_text(ref)
                (tmp / "complete").write_text("")
                tmp.rename(cache)
            except BaseException:
                shutil.rmtree(tmp, ignore_errors=True)
                raise
        img = Image(ref, digest, cache / "rootfs", json.loads((cache / "config.json").read_text()))
        _pulled[ref] = img
        refs = _refs()
        if refs.get(ref) != cache.name:
            refs[ref] = cache.name
            (home() / "images" / "refs.json").write_text(json.dumps(refs, indent=1, sort_keys=True))
        return img


def _refs() -> dict[str, str]:
    try:
        return json.loads((home() / "images" / "refs.json").read_text())
    except (OSError, ValueError):
        return {}


def _immutable(ref: str) -> bool:
    return "@sha256:" in ref or bool(re.search(r":git-[0-9a-f]{40}$", ref))


def try_pull(ref: str) -> Image | None:
    try:
        return pull(ref)
    except (RuntimeError, requests.RequestException, OSError) as e:
        log.info("image %s not available (%s)", ref, str(e)[:200])
        return None
