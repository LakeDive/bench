"""Pre-deploy scan of a built private site for private values, secrets and forbidden words.

Every file that would be deployed (including compressed and nested archive files such as .gz, .bz2, .xz, .zip and .br)
is searched before anything is deployed, also in --dry-run. Decompression is strictly bounded in size, entry count and
nesting depth, symlinks are refused, and findings name only the file path and the kind of value found, never the
matched value itself.
"""

from __future__ import annotations

import bz2
import gzip
import io
import lzma
import re
import zipfile
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from .private_site import InstallError

MAX_ENTRY_BYTES = 50 * 2**20      # 50 MiB uncompressed per file / archive entry
MAX_TOTAL_BYTES = 200 * 2**20     # 200 MiB total uncompressed across one scan
MAX_ZIP_ENTRIES = 1000            # max entries per zip archive
MAX_ARCHIVE_DEPTH = 3             # max nested archive depth
_CHUNK = 65536
_COMPRESSED = {".gz", ".bz2", ".xz", ".br", ".zip"}


@dataclass(frozen=True)
class Finding:
    """A private value found in a file to be deployed. Never holds the matched text."""

    path: str
    kind: str


class _Budget:
    """Tracks total uncompressed bytes scanned so compressed bombs fail closed."""

    def __init__(self, limit: int | None = None):
        self.limit = MAX_TOTAL_BYTES if limit is None else limit
        self.used = 0

    def add(self, n: int) -> None:
        self.used += n
        if self.used > self.limit:
            raise InstallError("cannot scan site: total uncompressed size exceeds limit")


# Placeholder values that appear in documentation or already-masked config (never real secrets)
_PLACEHOLDER = re.compile(r"^(?:\*+|x+|X+|<[^>]+>|\$\{?[A-Za-z_][A-Za-z0-9_]*\}?|true|false|null|none|undefined)$")
# Unquoted JS/TS property access expressions like `env.OAUTH_CLIENT_SECRET` or `params.refresh_token`
_JS_MEMBER = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]*(?:\.[A-Za-z_$][A-Za-z0-9_$]*)+$")

_PEM_KEY = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
_AWS_KEY = re.compile(r"\b(?:AKIA|ASIA|AIDA|AROA|AIPA|ANPA|ANVA|AGPA)[0-9A-Z]{16}\b")
_KEY_ASSIGN = re.compile(
    r"(?i)(?:api[_-]?key|secret[_-]?key|aws_secret_access_key|private[_-]?key|client[_-]?secret|"
    r"signing[_-]?key|encryption[_-]?key)(?:\\?[\"'])?[ \t]*([:=])[ \t]*(\\?[\"'])?([^\s\"',;}{\\]{8,})")

_GH_TOKEN = re.compile(r"\b(?:(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")
_GL_TOKEN = re.compile(r"\bglpat-([A-Za-z0-9_-]{16,})\b")
_SLACK_TOKEN = re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")
_AUTH_SCHEME = re.compile(r"\b(?:Bearer|Basic)\s+([A-Za-z0-9._~+/=-]{16,})\b")
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")
_TOKEN_ASSIGN = re.compile(
    r"(?i)(?:access[_-]?token|auth[_-]?token|refresh[_-]?token|cloudflare[_-]?api[_-]?token|"
    r"bearer[_-]?token|api[_-]?token)(?:\\?[\"'])?[ \t]*([:=])[ \t]*(\\?[\"'])?([^\s\"',;}{\\]{8,})")

_PASSWORD_ASSIGN = re.compile(
    r"(?i)(?:[A-Za-z0-9_.-]*?)(?:password|passwd|passphrase)(?![A-Za-z0-9_-])"
    r"(?:\\?[\"'])?[ \t]*([:=])[ \t]*(\\?[\"'])?([^\s\"',;}{\\]{4,})")
_URL_PASSWORD = re.compile(r"://[^/\s\"'<>:@]{1,64}:([^/\s\"'<>@]{4,128})@")

_AWS_ARN = re.compile(r"\barn:aws[a-z-]*:[a-z0-9-]+:[a-z0-9-]*:\d{12}:")
_ACCOUNT_ID_ASSIGN = re.compile(
    r"(?i)(?:\\?\"|\b)(?:aws[_-]?)?account[_-]?id(?:\\?\"|\b)[ \t]*[:=][ \t]*(?:\\?[\"'])?\d{12}\b")

_PRIVATE_IP = re.compile(
    r"(?<![\d.])("
    r"10\.(?:\d{1,3}\.){2}\d{1,3}|"
    r"172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}|"
    r"192\.168\.\d{1,3}\.\d{1,3}|"
    r"169\.254\.\d{1,3}\.\d{1,3}"
    r")(?![\d.])")
_PRIVATE_HOST = re.compile(
    r"\b[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*"
    r"\.(?:internal|local|corp|lan|intranet|home\.arpa)\b", re.IGNORECASE)

_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,24}\b")

_HOME_UNIX = re.compile(r"(?<![A-Za-z0-9_])/(?:home|Users)/[A-Za-z0-9._-]+(?=/|[\s\"'`,;:)\]}]|$)")
_HOME_WIN = re.compile(r"[A-Za-z]:(?:\\|\\\\)Users(?:\\|\\\\)[A-Za-z0-9._-]+")


def _is_placeholder(value: str) -> bool:
    s = value.strip()
    return not s or bool(_PLACEHOLDER.fullmatch(s)) or len(set(s.lower())) <= 1


def _has_real_match(pattern: re.Pattern[str], text: str) -> bool:
    for m in pattern.finditer(text):
        if m.lastindex == 3:
            sep, quote, val = m.group(1), m.group(2), m.group(3)
            if sep == ":" and not quote and _JS_MEMBER.fullmatch(val):
                continue
        else:
            val = m.group(1) if m.lastindex else m.group(0)
        if not _is_placeholder(val):
            return True
    return False


def _has_private_ip(text: str) -> bool:
    for m in _PRIVATE_IP.finditer(text):
        parts = m.group(1).split(".")
        if all(0 <= int(p) <= 255 for p in parts):
            return True
    return False


def load_forbid_words(path: Path) -> list[str]:
    """Read custom forbidden words from a file (one per line, ignoring blank lines and # comments)."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as e:
        raise InstallError(f"cannot read --forbid-words file {path}: {e.strerror or e}") from None
    words = []
    for line in lines:
        word = line.strip()
        if word and not word.startswith("#"):
            words.append(word)
    return words


def scan_text(text: str, rel_path: str, forbid_words: Sequence[str] = (), *, check_internal_hosts: bool = True) -> list[Finding]:
    """Search one decoded text for private values. Returns deduplicated Finding(path, kind) entries."""
    kinds: list[str] = []

    if _PEM_KEY.search(text) or _AWS_KEY.search(text) or _has_real_match(_KEY_ASSIGN, text):
        kinds.append("key")
    if (_GH_TOKEN.search(text) or _has_real_match(_GL_TOKEN, text) or _SLACK_TOKEN.search(text)
            or _has_real_match(_AUTH_SCHEME, text) or _JWT.search(text) or _has_real_match(_TOKEN_ASSIGN, text)):
        kinds.append("token")
    if _has_real_match(_PASSWORD_ASSIGN, text) or _has_real_match(_URL_PASSWORD, text):
        kinds.append("password")
    if _AWS_ARN.search(text) or _ACCOUNT_ID_ASSIGN.search(text):
        kinds.append("account_id")
    if _has_private_ip(text) or (check_internal_hosts and _PRIVATE_HOST.search(text)):
        kinds.append("private_address")
    if _EMAIL.search(text):
        kinds.append("email")
    if _HOME_UNIX.search(text) or _HOME_WIN.search(text):
        kinds.append("home_folder")
    if forbid_words:
        lower = text.lower()
        if any(w.lower() in lower for w in forbid_words):
            kinds.append("forbidden_word")

    return [Finding(rel_path, k) for k in kinds]


def _read_bounded(stream, rel_path: str, budget: _Budget, max_entry: int | None = None) -> bytes:
    limit = MAX_ENTRY_BYTES if max_entry is None else max_entry
    buf = bytearray()
    while chunk := stream.read(_CHUNK):
        if len(buf) + len(chunk) > limit:
            raise InstallError(f"cannot scan compressed file {rel_path}: uncompressed size exceeds limit")
        budget.add(len(chunk))
        buf.extend(chunk)
    return bytes(buf)


def _decompress_brotli(raw: bytes, rel_path: str, budget: _Budget) -> bytes:
    for mod_name in ("brotli", "brotlicffi"):
        try:
            mod = __import__(mod_name)
            data = mod.decompress(raw)
            if len(data) > MAX_ENTRY_BYTES:
                raise InstallError(f"cannot scan compressed file {rel_path}: uncompressed size exceeds limit")
            budget.add(len(data))
            return data
        except ImportError:
            continue
        except InstallError:
            raise
        except Exception as e:  # noqa: BLE001
            raise InstallError(f"cannot scan compressed file {rel_path}: {type(e).__name__}") from None
    raise InstallError(f"cannot scan brotli file {rel_path}: install brotli to scan .br files")


def _suffix_of(display_path: str) -> str:
    leaf = display_path.rsplit("!", 1)[-1]
    return Path(leaf).suffix.lower()


def _iter_payloads_bytes(raw: bytes, rel_path: str, budget: _Budget, depth: int = 0) -> Iterable[tuple[str, bytes]]:
    """Yield (display_path, uncompressed_bytes) recursively, with strict size, entry and depth caps."""
    suffix = _suffix_of(rel_path)
    if suffix not in _COMPRESSED:
        if depth == 0:
            if len(raw) > MAX_ENTRY_BYTES:
                raise InstallError(f"cannot scan {rel_path}: file size exceeds limit")
            budget.add(len(raw))
        yield rel_path, raw
        return

    if depth >= MAX_ARCHIVE_DEPTH:
        raise InstallError(
            f"cannot scan compressed file {rel_path}: archive nesting exceeds limit ({MAX_ARCHIVE_DEPTH})")

    if suffix == ".zip":
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                infos = [i for i in zf.infolist() if not i.is_dir()]
                if len(infos) > MAX_ZIP_ENTRIES:
                    raise InstallError(
                        f"cannot scan compressed file {rel_path}: archive has too many entries ({len(infos)})")
                for info in infos:
                    entry_path = f"{rel_path}!{info.filename}"
                    with zf.open(info, "r") as member:
                        data = _read_bounded(member, entry_path, budget)
                    yield from _iter_payloads_bytes(data, entry_path, budget, depth + 1)
        except InstallError:
            raise
        except (zipfile.BadZipFile, OSError, RuntimeError) as e:
            raise InstallError(f"cannot scan compressed file {rel_path}: {type(e).__name__}") from None
        return

    if suffix == ".gz":
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(raw), mode="rb") as f:
                inner = _read_bounded(f, rel_path, budget)
        except InstallError:
            raise
        except (OSError, EOFError, ValueError) as e:
            raise InstallError(f"cannot scan compressed file {rel_path}: {type(e).__name__}") from None
    elif suffix == ".bz2":
        try:
            with bz2.BZ2File(io.BytesIO(raw), mode="rb") as f:
                inner = _read_bounded(f, rel_path, budget)
        except InstallError:
            raise
        except (OSError, EOFError) as e:
            raise InstallError(f"cannot scan compressed file {rel_path}: {type(e).__name__}") from None
    elif suffix == ".xz":
        try:
            with lzma.LZMAFile(io.BytesIO(raw), mode="rb") as f:
                inner = _read_bounded(f, rel_path, budget)
        except InstallError:
            raise
        except (lzma.LZMAError, OSError, EOFError) as e:
            raise InstallError(f"cannot scan compressed file {rel_path}: {type(e).__name__}") from None
    else:
        inner = _decompress_brotli(raw, rel_path, budget)

    inner_name = rel_path[:-len(suffix)]
    if _suffix_of(inner_name) in _COMPRESSED:
        yield from _iter_payloads_bytes(inner, inner_name, budget, depth + 1)
    else:
        yield rel_path, inner


def _files_under(root: Path, base: Path | None = None) -> list[tuple[Path, str]]:
    """Every regular file under `root`, refusing symlinks."""
    base = base or root
    if root.is_symlink():
        raise InstallError(f"links are not allowed in a site to deploy: {root.name}")
    files: list[tuple[Path, str]] = []
    if not root.is_dir():
        return files
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(base).as_posix()
        if p.is_symlink():
            raise InstallError(f"links are not allowed in a site to deploy: {rel}")
        if p.is_file():
            files.append((p, rel))
    return files


def _files_to_scan(folder: Path) -> list[tuple[Path, str]]:
    """Every file in the deploy directory that would be served or executed (excluding wrangler.json)."""
    files = _files_under(folder / "public")
    for name in ("worker.mjs", "mcp.mjs"):
        p = folder / name
        if p.is_symlink():
            raise InstallError(f"links are not allowed in a site to deploy: {name}")
        if p.is_file():
            files.append((p, name))
    return files


def _scan_files(files: Sequence[tuple[Path, str]], forbid_words: Sequence[str] = ()) -> list[Finding]:
    budget = _Budget()
    findings: list[Finding] = []
    for path, rel_path in files:
        # Vite bundles LakeDive's own docs (with example *.internal hostnames) into assets/*.js.
        check_internal = not rel_path.startswith("assets/")
        raw = path.read_bytes()
        for display_path, payload in _iter_payloads_bytes(raw, rel_path, budget):
            text = payload.decode("utf-8", errors="replace")
            findings.extend(scan_text(text, display_path, forbid_words, check_internal_hosts=check_internal))
    return findings


def scan_site(folder: Path, forbid_words: Sequence[str] = ()) -> list[Finding]:
    """Scan every file in a built site directory and return all findings (path + kind only)."""
    return _scan_files(_files_to_scan(folder), forbid_words)


def _raise_if_found(findings: Sequence[Finding]) -> None:
    if not findings:
        return
    by_path: dict[str, list[str]] = {}
    for f in findings:
        by_path.setdefault(f.path, [])
        if f.kind not in by_path[f.path]:
            by_path[f.path].append(f.kind)
    lines = [f"  - {path}: {', '.join(kinds)}" for path, kinds in sorted(by_path.items())]
    raise InstallError(
        "the site was not deployed, because private values were found in the files to deploy:\n"
        + "\n".join(lines)
        + "\nRemove or mask these values before publishing."
    )


def check_site(folder: Path, forbid_words_file: Path | None = None) -> None:
    """Scan the built site and raise InstallError if any private value is found. Never prints values."""
    words = load_forbid_words(forbid_words_file) if forbid_words_file else []
    _raise_if_found(scan_site(folder, words))


def check_directory(root: Path, forbid_words_file: Path | None = None) -> None:
    """Scan every file under a directory (e.g. trial results/site before pushing) and raise on any finding."""
    words = load_forbid_words(forbid_words_file) if forbid_words_file else []
    _raise_if_found(_scan_files(_files_under(root), words))
