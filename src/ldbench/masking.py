"""Secrets out of what is recorded: configuration that goes into result.json, and from there to the site.

Results are published, so every copy of a configuration passes through here first: catalogs, config.properties,
JVM options, Helm values and manifests, the run config itself, and what the user tells about a cluster
(clusterprofile.py). Values are masked by the name of their setting, with everything below it, and by their form:
passwords in URLs and options, Authorization headers, private keys. This cannot be complete. A name that says nothing
is not recognized, so files ldbench did not write (those of an image) are never recorded, only named, and commands
and broken YAML, where a value can be anywhere, only as a hash with the names in them.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

import yaml

MASK = "***"
SECRET_NAME = re.compile(
    r"secret|passw|passphrase|pwd|credential|token|authoriz|bearer|cookie|signature|connection[-_.]?string|"
    r"(?:access|account|api|customer|encryption|json|master|private|shared|signing)[-_.]?key|"
    r"(?:keys?|auth)$|(?:^|[-_.])(?:pass|pw|sig)$|(?:^|[-_.])auth[-_.]", re.IGNORECASE)
# what is about a secret, or names one: password.file, secretName, authentication.type, password_env, secretKeyRef
_HARMLESS = re.compile(r"(?:names?|types?|path|file|dir|enabled|_env|ref|mode)$|^topologyKey$|"
                       r"^image_?pull_?secrets$|^secretMounts$", re.IGNORECASE)
_COMMANDS = ("deploy", "teardown", "verify_teardown", "restart")   # of a cluster section: shell
_ORACLE = re.compile(r"(:thin:)[^\s\"'<>]*@")   # jdbc:oracle:thin:user/password@host
# a password can hold a `/` as it is; `host:8080/...@` is no login. The length keeps a long text without `@` linear
_USERINFO = re.compile(r"(://)(?:[^/\s\"'<>]*|[^/:\s\"'<>]*:(?!\d+/)[^\s\"'<>]{0,300})@")
_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*-----|\Z)", re.DOTALL)
_SCHEME = re.compile(r"\b(bearer|basic)(\s+)(?=[\w.~+/-]*[\d=._+/])[\w.~+/=-]{6,}", re.IGNORECASE)
# possessive (`++`): the text can be long, and nothing here may read it more than once
_WORD = re.compile(r"(?<![\w.-])[\w.-]++")
_ASSIGN = re.compile(r"\\*+[\"']?[ \t]*+[=:][ \t]*+")
_VALUE = re.compile(r"\"(?:[^\"\\\n]|\\.)*+\"?|'[^'\n]*+'?|(\\++[\"']).*?(?:\1|$)|"
                    r"(?:[^&;\s\"']|[\"'](?![\s,;)\]}]|$))++", re.MULTILINE)
_HEADER = re.compile(r"[^\"'\n]++")
_LINE = re.compile(r"([ \t]*+(?:- +)?(?:export +|#+ *)?[\"']?)([\w.-]++)([\"']?[ \t]*+[=:][ \t]*+)(.*)")


class _Loader(yaml.SafeLoader):
    """YAML without aliases: a short text with nested ones stands for a tree that takes minutes to go through."""

    def compose_node(self, parent: Any, index: Any) -> Any:
        if self.check_event(yaml.AliasEvent):
            raise yaml.YAMLError("aliases are not read here")
        return super().compose_node(parent, index)


def is_secret(name: str, value: Any = "x") -> bool:
    """True for a setting whose value must not be recorded; switches (true / false) are no secrets."""
    return bool(SECRET_NAME.search(name)) and not _HARMLESS.search(name) and value is not None \
        and str(value).strip().lower() not in ("", "true", "false")


def _mask_line(line: str) -> str:
    """The secrets inside a line: name=value, name: value, --name value, -u user:password, URLs, headers."""
    line = _SCHEME.sub(rf"\1\2{MASK}", _ORACLE.sub(rf"\1{MASK}@", _USERINFO.sub(rf"\1{MASK}@", line)))
    out, pos = [], 0
    while m := _WORD.search(line, pos):
        name, end = m[0], m.end()
        out.append(line[pos:end])
        pos = end
        if sep := _ASSIGN.match(line, end):
            if not is_secret(name):
                continue
            pos = sep.end()
            value = (_HEADER if "authoriz" in name.lower() else _VALUE).match(line, pos) or _VALUE.match(line, pos)
        elif name.startswith("-") and line[end:end + 1] in (" ", "\t"):   # an option with its value after a space
            pos = end + len(line[end:]) - len(line[end:].lstrip()) if is_secret(name) or name in _USER else end
            value = _VALUE.match(line, pos) if pos > end and line[pos:pos + 1] != "-" else None
            if value and name in _USER and ":" not in value[0]:
                value = None
        else:
            continue
        out.append(line[end:pos])
        if value and is_secret("secret", value[0].strip("\\\"'")):
            out.append(MASK)
            pos = value.end()
    return "".join(out) + line[pos:]


_USER = ("-u", "-U", "--user", "--proxy-user")   # curl: user:password


def _mask_lines(text: str) -> str:
    out: list[str] = []
    below: int | None = None   # the indentation of a secret setting: what is deeper belongs to its value
    lists = continued = False
    for line in _PRIVATE_KEY.sub(MASK, text).split("\n"):
        stripped = line.lstrip()
        indent = len(line) - len(stripped)
        if not stripped and not continued:
            out.append(line)
            continue
        if continued or (below is not None and (indent > below or (lists and indent == below
                                                                   and stripped.startswith("- ")))):
            continued = continued and _continues(line)
            continue
        below = None
        m = _LINE.fullmatch(line)
        if not m or not is_secret(m[2]) or m[4].strip(" \t\r,\"'").lower() in ("true", "false"):
            out.append(_mask_line(line))
            continue
        out.append(m[1] + m[2] + m[3] + (MASK if m[4].strip() else ""))
        below, lists = indent + (2 if stripped.startswith("- ") else 0), not m[4].strip()
        continued = _continues(line)
    return "\n".join(out)


def _continues(line: str) -> bool:
    """A line of a properties file or a script that goes on in the next one."""
    return (len(line) - len(line.rstrip("\\"))) % 2 == 1


def mask_text(text: str) -> str:
    """Properties, JSON, YAML, JVM options or a message, with secret values replaced."""
    try:
        if text.lstrip()[:1] in ("{", "["):
            tree = json.loads(text)
            masked = mask_tree(tree)
            return text if masked == tree else json.dumps(masked, indent=2 if "\n" in text else None)
        if "\n" in text and len(text) < 200_000 and isinstance(tree := yaml.load(text, _Loader), (dict, list)) \
                and (masked := mask_tree(tree)) != tree:
            return yaml.safe_dump(masked, sort_keys=False)
    except (ValueError, yaml.YAMLError, RecursionError):   # none of them: line by line
        pass
    return _mask_lines(text)


def mask_properties(props: dict[str, Any]) -> dict[str, Any]:
    return {k: MASK if is_secret(k, v) else mask_text(v) if isinstance(v, str) else v for k, v in props.items()}


def mask_tree(obj: Any, reference: bool = False) -> Any:
    """A copy of nested settings (Helm values, manifests, a run config) without the secrets. `reference`: `obj` names
    a key of a Secret ({name: ..., key: ...})."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            name = str(k)
            if name == "value" and ("name" in obj or "key" in obj):   # of an environment variable, a header
                name = str(obj.get("name") or obj.get("key"))
            if obj.get("kind") == "Secret" and k in ("data", "stringData"):
                out[k] = dict.fromkeys(v, MASK) if isinstance(v, dict) else MASK
            elif is_secret(name, v) and v not in ({}, []) and not (
                    k == "key" and (reference or {"operator", "effect", "path", "value"} & set(obj))   # a toleration
                    or k == "secret" and isinstance(v, dict) and "secretName" in v):   # a volume
                out[k] = MASK
            elif k in _COMMANDS and isinstance(v, str):
                out[k] = mask_command(v)
            else:
                out[k] = mask_tree(v, reference=str(k).endswith("Ref"))
        return out
    if isinstance(obj, (list, tuple)):
        out = []
        for i, v in enumerate(obj):
            flag = obj[i - 1] if i else None
            if isinstance(v, str) and isinstance(flag, str) and flag.startswith("-") and "=" not in flag and (
                    is_secret(flag, v) and not v.startswith("--") or flag in _USER and ":" in v):   # --password x
                out.append(MASK)
            else:
                out.append(mask_tree(v))
        return out
    return mask_text(obj) if isinstance(obj, str) else obj


def _digest(text: str, names: list[str]) -> str:
    return " ".join([f"sha256:{hashlib.sha256(text.encode()).hexdigest()[:16]}", *dict.fromkeys(names)])


def mask_command(text: str) -> str:
    """A shell command: a hash, to see whether two runs used the same one, and the scripts, options and variables it
    names. A secret can be anywhere in it."""
    return _digest(text, re.findall(r"(?<!\S)(?:[\w./-]+\.(?:sh|py|tf|ya?ml)(?!\S)|--[a-z][a-z-]*(?=[\s=]|$)|"
                                    r"[A-Z][A-Z0-9_]*(?==[^=\s]))", text))


def mask_manifests(text: str) -> str:
    """YAML a deploy script applied, without its comments. Of a file that is no YAML, a hash and the kinds in it."""
    try:
        docs = list(yaml.load_all(text, _Loader))
        if all(d is None or isinstance(d, (dict, list)) for d in docs):
            return yaml.safe_dump_all(mask_tree(docs), sort_keys=False)
    except (ValueError, yaml.YAMLError, RecursionError):
        pass
    return _digest(text, re.findall(r"^kind: *([A-Za-z]+) *$", text, re.MULTILINE))
