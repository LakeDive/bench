"""Login of an existing cluster: what a `cluster:` section may say about it, and bearer tokens.

A section names where the secret is, never the secret itself, because run configs are copied into result.json:

* `password_env`: the environment variable with the password of `user`;
* `token_env`: the environment variable with a bearer token (e.g. a JWT);
* `token_file`: a file with the token. It is read again for every request, so a token that something else renews
  (a projected service account token, a Vault agent) stays valid during a long run. Renew it by an atomic rename:
  a file that is missing or empty for a moment is noticed, a half-written token is not.

`TokenAuth` sends the token. It is bound to the cluster's address: requests to any other host, port or scheme (a
redirect, a `nextUri` that points elsewhere) go out without it, and it refuses plain http except to this machine
without a proxy in between. Servers and proxies may repeat request headers in an error page or message, so the
token is removed from every response before anything reads it (what _Cleaner recognizes).
"""

from __future__ import annotations

import ipaddress
import os
import re
import threading
from functools import partial
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import requests

from .util import log

METHODS = ("password_env", "token_env", "token_file")
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_TOKEN = re.compile(r"[A-Za-z0-9._~+/-]+=*")   # what a bearer token may contain (RFC 6750)
MIN_TOKEN = 16   # replacing a shorter one in responses would also hit ordinary values
_ERROR_HINT = "run configs are copied into result.json"


class LoginError(ValueError):
    pass


def check(cluster: Any, where: str = "cluster") -> None:
    """Raise LoginError for a cluster section with a literal secret, more than one login method, or a token on a
    cluster ldbench starts itself. Messages never repeat a value: it may be a secret in the wrong place."""
    if not isinstance(cluster, dict):
        return
    for key in cluster:
        if str(key).lower() in ("password", "token"):
            raise LoginError(f"{where}: give `{str(key).lower()}_env` (the environment variable that holds the "
                             f"{str(key).lower()}), never `{key}`: {_ERROR_HINT}")
    try:
        in_url = urlsplit(str(cluster.get("url") or "")).password is not None
    except ValueError:
        in_url = False   # not a URL: connecting reports it
    if in_url:
        raise LoginError(f"{where}: `url` contains a password; use `password_env`: {_ERROR_HINT}")
    for key in ("token_env", "token_file"):
        if key in cluster and not cluster[key]:   # an empty name must not turn into a run without a login
            raise LoginError(f"{where}: `{key}` is empty")
    used = [m for m in METHODS if cluster.get(m)]
    if len(used) > 1:
        raise LoginError(f"{where}: give exactly one login method, not {' and '.join(f'`{m}`' for m in used)}")
    if not used or used == ["password_env"]:
        return
    if cluster.get("type", "docker") != "external":
        raise LoginError(f"{where}: `{used[0]}` is for an existing cluster (`type: external`)")
    if used == ["token_env"] and not _ENV_NAME.fullmatch(str(cluster["token_env"])):
        raise LoginError(f"{where}: `token_env` is the name of an environment variable, not the token")
    if used == ["token_file"] and not os.path.isabs(str(cluster["token_file"])):
        raise LoginError(f"{where}: `token_file` is the absolute path of a file with the token")


def profile_problems(profile: dict) -> list[str]:
    """What is wrong with the logins of a cluster profile (its cluster and the one of its audit table)."""
    out = []
    replay = profile.get("replay") or {}
    source = replay.get("cluster") if isinstance(replay, dict) else None
    for section, where in ((profile.get("cluster"), "cluster"),
                           ({"type": "external", **source} if isinstance(source, dict) else None, "replay.cluster")):
        try:
            check(section, f"profile `{profile.get('name')}`: {where}")
        except LoginError as e:
            out.append(str(e))
    return out


def _origin(url: str) -> tuple[str, str, int | None]:
    u = urlsplit(url)
    return u.scheme, (u.hostname or "").lower(), u.port or {"http": 80, "https": 443}.get(u.scheme)


def _is_this_machine(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class _Cleaner:
    """Replaces one token in responses, also with its `+`, `/`, `=` and `~` escaped as JSON, HTML or URLs write them
    (once or twice). Not found: named HTML entities, a part of the token, another encoding of it such as base64."""

    def __init__(self, token: str):
        self.token = token
        # escaping never changes letters and digits, so a response without this part cannot contain the token;
        # responses are read inside the measured time, and the search is much faster than the pattern
        self._part = max(re.findall(r"[A-Za-z0-9]*", token), key=len).encode()

        def char(c: str) -> str:
            if c not in "+/=~":
                return re.escape(c)
            code = f"(?i:{ord(c):02x})"
            return (rf"(?:\\{{0,4}}{re.escape(c)}|\\{{1,4}}u00{code}|%(?:25){{0,2}}{code}"
                    rf"|&#(?:{ord(c)}|[xX]{code});)")

        self._pattern = re.compile("".join(map(char, token)).encode())

    def __call__(self, text: Any) -> Any:
        raw = text.encode("latin-1", "replace") if isinstance(text, str) else text
        if not raw or self._part not in raw or not self._pattern.search(raw):
            return text
        raw = self._pattern.sub(b"***", raw)
        return raw.decode("latin-1") if isinstance(text, str) else raw


class TokenAuth(requests.auth.AuthBase):
    """Bearer token for requests and, through set_http_session(), for the trino client."""

    def __init__(self, url: str, env: str | None = None, file: str | None = None):
        self._env, self._file = env, file
        if _origin(url)[0] in ("http", "https"):
            # as requests writes it (international names, odd separators): the checks must see the host it will use
            url = requests.Request("GET", url).prepare().url or ""
        self._origin = _origin(url)
        scheme, host, _ = self._origin
        if scheme != "https" and not (scheme == "http" and _is_this_machine(host)):
            raise LoginError("a token is only sent over https (plain http only to localhost); the cluster's url is "
                             f"{scheme or '?'}://{host}")
        if scheme == "http" and requests.utils.select_proxy(url, requests.utils.get_environ_proxies(url)):
            raise LoginError(f"the proxy settings of the environment (HTTP_PROXY or ALL_PROXY) apply to {host}, so the "
                             f"token would go to the proxy in clear text; add {host} to NO_PROXY")
        self._lock = threading.Lock()
        self._sent: list[_Cleaner] = []   # the last tokens, newest first
        self._warned: set[str] = set()
        self._token()   # a missing token fails here, before anything runs

    def __repr__(self) -> str:
        return f"TokenAuth({'token_env' if self._env else 'token_file'})"

    # ------------------------------------------------------------ the token
    def _read(self) -> str:
        if self._env:
            token, what = os.environ.get(self._env) or "", f"environment variable {self._env} (token_env)"
        else:
            what = f"token_file {self._file}"
            try:
                token = Path(self._file or "").read_text(encoding="ascii")
            except OSError as e:
                raise LoginError(f"{what} cannot be read: {e.strerror}") from None
            except UnicodeDecodeError:   # its message quotes the content
                raise LoginError(f"{what} does not contain a token") from None
        token = token.strip()
        if not token:
            raise LoginError(f"{what} is empty or not set")
        if not _TOKEN.fullmatch(token):   # http.client would quote the header in its error
            raise LoginError(f"{what} does not contain a token")
        if len(token) < MIN_TOKEN:
            raise LoginError(f"{what} is shorter than {MIN_TOKEN} characters, too short for a token")
        return token

    def _token(self) -> _Cleaner:
        """The current token (with what removes it from responses). While something rewrites the file it can be
        missing or empty for a moment: the last token is used then."""
        try:
            token = self._read()
        except LoginError as e:
            if not self._sent:
                raise
            self._warn(f"{e}; using the last token")
            return self._sent[0]
        with self._lock:
            if not self._sent or self._sent[0].token != token:
                self._sent = [_Cleaner(token), *(c for c in self._sent if c.token != token)][:3]
            return self._sent[0]

    def _warn(self, msg: str) -> None:
        if msg not in self._warned:
            self._warned.add(msg)
            log.warning("%s", msg)

    # ------------------------------------------------------------ requests
    def __call__(self, r: requests.PreparedRequest) -> requests.PreparedRequest:
        origin = _origin(r.url or "")
        if origin != self._origin:
            self._warn(f"the cluster at {self._address(self._origin)} answered with a link to "
                       f"{self._address(origin)}; the token is not sent there")
            r.register_hook("response", partial(self._clean, None))
            return r
        current = self._token()
        r.headers["Authorization"] = f"Bearer {current.token}"
        r.register_hook("response", partial(self._clean, current))
        return r

    @staticmethod
    def _address(origin: tuple[str, str, int | None]) -> str:
        return f"{origin[0]}://{origin[1]}:{origin[2]}"

    def _clean(self, sent: _Cleaner | None, r: requests.Response, *_args: Any, **_kw: Any) -> None:
        """Remove tokens from a response (body, headers, reason): the one its request sent, which may be older than
        the last ones when the request was slow, and the last ones, which an error may repeat later."""
        login = r.request.headers.get("Authorization")
        if login is not None and (sent is None or login != f"Bearer {sent.token}"):
            # requests does this after a redirect to a host that ~/.netrc lists
            raise LoginError("the cluster redirected a request and ~/.netrc has another login for that host; the run "
                             "would continue as that user. Remove the entry, or use the address it redirects to")
        for clean in dict.fromkeys([*([sent] if sent else []), *self._sent]):
            r._content = clean(r.content)
            r.reason = clean(r.reason)
            for k, v in list(r.headers.items()):
                r.headers[k] = clean(v)

    # ------------------------------------------------------------ trino client (trino.auth.Authentication)
    def set_http_session(self, http_session: requests.Session) -> requests.Session:
        http_session.auth = self
        return http_session

    def get_exceptions(self) -> tuple:
        return ()

    def connect_args(self) -> dict[str, Any]:
        """Arguments of trino.dbapi.connect(). The client refuses any login over http by itself; the only http
        address this class accepts is this machine."""
        return {"auth": self, **({"allow_insecure_auth": True} if self._origin[0] == "http" else {})}
