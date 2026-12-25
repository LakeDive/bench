"""Pre-deploy scan of a built private site for private values, secrets and forbidden words.

Every file that would be deployed (including compressed files such as .gz, .bz2, .xz, .zip and .br) is searched
before anything is deployed, also in --dry-run. Findings name only the file path and the kind of value found,
never the matched value itself.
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


@dataclass(frozen=True)
class Finding:
    """A private value found in a file to be deployed. Never holds the matched text."""

    path: str
    kind: str


# Placeholder values that appear in documentation or already-masked config (never real secrets)
_PLACEHOLDER = re.compile(r"^(?:\*+|x+|X+|<[^>]+>|\$\{?[A-Za-z_][A-Za-z0-9_]*\}?|true|false|null|none|undefined)$")

_PEM_KEY = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
_AWS_KEY = re.compile(r"\b(?:AKIA|ASIA|AIDA|AROA|AIPA|ANPA|ANVA|AGPA)[0-9A-Z]{16}\b")
_KEY_ASSIGN = re.compile(
    r"(?i)(?:api[_-]?key|secret[_-]?key|aws_secret_access_key|private[_-]?key|client[_-]?secret|"
    r"signing[_-]?key|encryption[_-]?key)[\"']?[ \t]*[:=][ \t]*[\"']?([^\s\"',;}{]{8,})")

_GH_TOKEN = re.compile(r"\b(?:(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")
_GL_TOKEN = re.compile(r"\bglpat-([A-Za-z0-9_-]{16,})\b")
_SLACK_TOKEN = re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")
_AUTH_SCHEME = re.compile(r"\b(?:Bearer|Basic)\s+([A-Za-z0-9._~+/=-]{16,})\b")
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")
_TOKEN_ASSIGN = re.compile(
    r"(?i)(?:access[_-]?token|auth[_-]?token|refresh[_-]?token|cloudflare[_-]?api[_-]?token|"
    r"bearer[_-]?token|api[_-]?token)[\"']?[ \t]*[:=][ \t]*[\"']?([^\s\"',;}{]{8,})")

_PASSWORD_ASSIGN = re.compile(
    r"(?i)(?:[A-Za-z0-9_.-]*?)(?:password|passwd|passphrase)(?![A-Za-z0-9_-])[\"']?[ \t]*[:=][ \t]*[\"']?([^\s\"',;}{]{4,})")
_URL_PASSWORD = re.compile(r"://[^/\s\"'<>:@]{1,64}:([^/\s\"'<>@]{4,128})@")

_AWS_ARN = re.compile(r"\barn:aws[a-z-]*:[a-z0-9-]+:[a-z0-9-]*:\d{12}:")
_ACCOUNT_ID_ASSIGN = re.compile(r"(?i)(?:\"|\b)(?:aws[_-]?)?account[_-]?id(?:\"|\b)[ \t]*[:=][ \t]*[\"']?\d{12}\b")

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


def _decompress_brotli(raw: bytes, rel_path: str) -> bytes:
    for mod_name in ("brotli", "brotlicffi"):
        try:
            mod = __import__(mod_name)
            return mod.decompress(raw)
        except ImportError:
            continue
        except Exception as e:  # noqa: BLE001
            raise InstallError(f"cannot scan compressed file {rel_path}: {type(e).__name__}") from None
    raise InstallError(f"cannot scan brotli file {rel_path}: install brotli to scan .br files")


def _iter_payloads(path: Path, rel_path: str) -> Iterable[tuple[str, bytes]]:
    """Yield (display_path, uncompressed_bytes) for a file, expanding compressed archives."""
    raw = path.read_bytes()
    suffix = path.suffix.lower()
    if suffix == ".gz":
        try:
            yield rel_path, gzip.decompress(raw)
        except (OSError, EOFError, ValueError) as e:
            raise InstallError(f"cannot scan compressed file {rel_path}: {type(e).__name__}") from None
    elif suffix == ".bz2":
        try:
            yield rel_path, bz2.decompress(raw)
        except OSError as e:
            raise InstallError(f"cannot scan compressed file {rel_path}: {type(e).__name__}") from None
    elif suffix == ".xz":
        try:
            yield rel_path, lzma.decompress(raw)
        except lzma.LZMAError as e:
            raise InstallError(f"cannot scan compressed file {rel_path}: {type(e).__name__}") from None
    elif suffix == ".br":
        yield rel_path, _decompress_brotli(raw, rel_path)
    elif suffix == ".zip":
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                for info in zf.infolist():
                    if not info.is_dir():
                        yield f"{rel_path}!{info.filename}", zf.read(info.filename)
        except (zipfile.BadZipFile, OSError, RuntimeError) as e:
            raise InstallError(f"cannot scan compressed file {rel_path}: {type(e).__name__}") from None
    else:
        yield rel_path, raw


def _files_to_scan(folder: Path) -> list[tuple[Path, str]]:
    """Every file in the deploy directory that would be served or executed (excluding wrangler.json)."""
    files: list[tuple[Path, str]] = []
    public = folder / "public"
    if public.is_dir():
        for p in sorted(public.rglob("*")):
            if p.is_file():
                files.append((p, p.relative_to(public).as_posix()))
    for name in ("worker.mjs", "mcp.mjs"):
        p = folder / name
        if p.is_file():
            files.append((p, name))
    return files


def scan_site(folder: Path, forbid_words: Sequence[str] = ()) -> list[Finding]:
    """Scan every file in a built site directory and return all findings (path + kind only)."""
    findings: list[Finding] = []
    for path, rel_path in _files_to_scan(folder):
        # Vite bundles LakeDive's own docs (with example *.internal hostnames) into assets/*.js.
        check_internal = not rel_path.startswith("assets/")
        for display_path, payload in _iter_payloads(path, rel_path):
            text = payload.decode("utf-8", errors="replace")
            findings.extend(scan_text(text, display_path, forbid_words, check_internal_hosts=check_internal))
    return findings


def check_site(folder: Path, forbid_words_file: Path | None = None) -> None:
    """Scan the built site and raise InstallError if any private value is found. Never prints values."""
    words = load_forbid_words(forbid_words_file) if forbid_words_file else []
    findings = scan_site(folder, words)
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
