"""Secrets out of what is recorded: configuration that goes into result.json, and from there to the site.

Results are published, so every copy of a configuration passes through here first: catalogs, config.properties,
JVM options, Helm values and manifests, and the run config itself. Values are masked by the name of their setting,
and passwords inside values (JDBC and other URLs, command lines) by their form. A name that says nothing cannot be
recognized, so files ldbench did not write (those of an image) are never recorded, only named.
"""

from __future__ import annotations

import re
from typing import Any

import yaml

MASK = "***"
SECRET_NAME = re.compile(r"secret|passw|pwd|credential|token|(?:access|account|private|api|encryption)[-_.]?key|"
                         r"connection[-_.]?string|\.key$", re.IGNORECASE)
# names of a Kubernetes object, not its content: secretName, imagePullSecrets
_REFERENCE = re.compile(r"name$|^imagePullSecrets$|^image_pull_secrets$|_env$", re.IGNORECASE)
_IN_VALUE = re.compile(r"((?:[\w.-]*(?:secret|passw(?:or)?d|pwd|token|credential)|[\w.-]*(?:access|account|api)[-_]?key)"
                       r"\s*=\s*)(\"[^\"]*\"|'[^']*'|[^&;,\s\"']+)", re.IGNORECASE)
_USERINFO = re.compile(r"(://[^:/@\s]*:)[^@/\s]+@")
_LINE = re.compile(r"^(\s*(?:- )?[\"']?(-D)?([\w.-]+)[\"']?\s*[=:]\s*)(\S.*)$")


def is_secret(name: str, value: Any = "") -> bool:
    """True for a setting whose value must not be recorded; switches (true / false) and object names are no secrets."""
    return bool(SECRET_NAME.search(name)) and not _REFERENCE.search(name) and value is not None \
        and str(value).strip().lower() not in ("", "true", "false")


def mask_text(text: str) -> str:
    """Properties, YAML, JVM options or a command line, with secret values replaced."""
    out = []
    for line in text.split("\n"):
        m = _LINE.match(line)
        if m and is_secret(m.group(3), m.group(4)):
            line = m.group(1) + MASK
        out.append(_USERINFO.sub(rf"\1{MASK}@", _IN_VALUE.sub(rf"\1{MASK}", line)))
    return "\n".join(out)


def mask_properties(props: dict[str, Any]) -> dict[str, Any]:
    return {k: MASK if is_secret(k, v) else mask_text(v) if isinstance(v, str) else v for k, v in props.items()}


def mask_tree(obj: Any) -> Any:
    """A copy of nested settings (Helm values, manifests, a run config) without the secrets."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if obj.get("kind") == "Secret" and k in ("data", "stringData") and isinstance(v, dict):
                out[k] = dict.fromkeys(v, MASK)
            elif not isinstance(v, (dict, list)) and is_secret(str(obj.get("name") or "") if k == "value" else str(k), v):
                out[k] = MASK   # `value`: of an environment variable, {name: X_PASSWORD, value: ...}
            else:
                out[k] = mask_tree(v)
        return out
    if isinstance(obj, (list, tuple)):
        out = []
        for i, v in enumerate(obj):
            flag = obj[i - 1] if i else None
            if isinstance(v, str) and isinstance(flag, str) and flag.startswith("-") and "=" not in flag \
                    and is_secret(flag.lstrip("-"), v):   # --password x
                out.append(MASK)
            else:
                out.append(mask_tree(v))
        return out
    return mask_text(obj) if isinstance(obj, str) else obj


def mask_manifests(text: str) -> str:
    """YAML a deploy script applied. Read as YAML, because the data of a Secret looks harmless line by line."""
    try:
        docs = list(yaml.safe_load_all(text))
    except yaml.YAMLError:
        return mask_text(text)
    if any(isinstance(d, (dict, list)) for d in docs) and (masked := mask_tree(docs)) != docs:
        return yaml.safe_dump_all(masked, sort_keys=False)
    return text
