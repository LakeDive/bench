"""Re-signing S3 counting proxy for external S3 / AWS S3 and remote (`command`) clusters.

Why re-signing instead of host-header passthrough:
* Engines talk plain HTTP + path-style + dummy keys to this proxy over the private network, only during the untimed
  counting pass. No real AWS credentials ever touch the counting-pass engine config, and no TLS MITM or custom DNS/SNI
  hacks are needed across Trino, DuckDB, and DataFusion's different S3 clients.
* The proxy validates every request strictly (read-only GET/HEAD, single bucket, single prefix, no traversal, no body,
  no repeated query params), drops the engine's signature, re-signs with AWS Signature Version 4 using the harness's
  keys or AWS credential chain (renewing temporary keys before expiry), and forwards to the configured S3 endpoint over
  TLS (or HTTP for local stand-ins).
* Counts, state, and drain are served on a second port bound strictly to loopback (`127.0.0.1`), never exposed to
  engines. A per-process identity token detects restarts, and any refused request or upstream error fails that query's
  count instead of silently returning a lower number.
"""

from __future__ import annotations

import calendar
import configparser
import datetime as dt
import hashlib
import hmac
import http.client
import http.server
import ipaddress
import json
import os
import socket
import ssl
import threading
import time
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
DUMMY_ACCESS_KEY = "ldbench-proxy"
DUMMY_SECRET_KEY = "ldbench-proxy-secret"

METADATA = "http://169.254.169.254"
CONTAINER_METADATA = ("169.254.170.2", "169.254.170.23", "fd00:ec2::23")
RENEW_BEFORE_S = 300.0   # renew temporary credentials 5 minutes before expiry

# Only these safe read headers are forwarded from the engine to upstream S3.
_FORWARDED_HEADERS = frozenset({
    "range", "if-match", "if-none-match", "if-modified-since", "if-unmodified-since",
})
# Response headers safe to forward back to the engine.
_RESPONSE_HEADERS = frozenset({
    "content-type", "content-range", "etag", "last-modified", "accept-ranges",
    "x-amz-request-id", "x-amz-id-2", "x-amz-version-id", "x-amz-bucket-region",
})
# Query parameters that carry client-side auth/presigned signatures (never forwarded).
_AUTH_QUERY_PARAMS = frozenset({
    "x-amz-signature", "x-amz-credential", "x-amz-security-token", "x-amz-algorithm",
    "x-amz-signedheaders", "x-amz-date", "x-amz-expires", "awsaccesskeyid", "signature",
})
# Only ListObjects / ListObjectsV2 query parameters are allowed on bucket-level GET requests.
_LIST_QUERY_PARAMS = frozenset({
    "list-type", "prefix", "delimiter", "continuation-token", "max-keys",
    "start-after", "marker", "encoding-type", "fetch-owner",
})
_WILDCARD_HOSTS = frozenset({"", "0", "0.0.0.0", "::", "*"})
_STREAM_CHUNK = 65536


# ---------------------------------------------------------------- AWS Signature Version 4
def uri_encode(text: str, encode_slash: bool = True) -> str:
    """RFC 3986 URI encoding as required by AWS Signature Version 4."""
    return urllib.parse.quote(text, safe="-_.~" if encode_slash else "/-_.~")


def canonical_query_string(params: list[tuple[str, str]]) -> str:
    """Sorted, RFC 3986 percent-encoded query string for SigV4."""
    encoded = [(uri_encode(k, encode_slash=True), uri_encode(v, encode_slash=True)) for k, v in params]
    encoded.sort()
    return "&".join(f"{k}={v}" for k, v in encoded)


def _norm_header_value(value: str) -> str:
    return " ".join(value.strip().split())


def signing_key(secret_key: str, date_stamp: str, region: str, service: str = "s3") -> bytes:
    """Derive the AWS SigV4 signing key."""
    def _hmac(key: bytes, msg: str) -> bytes:
        return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()

    k_date = _hmac(b"AWS4" + secret_key.encode("utf-8"), date_stamp)
    k_region = _hmac(k_date, region)
    k_service = _hmac(k_region, service)
    return _hmac(k_service, "aws4_request")


def sign_v4(
    method: str,
    canonical_uri: str,
    query_params: list[tuple[str, str]],
    headers: dict[str, str],
    *,
    access_key: str,
    secret_key: str,
    region: str,
    service: str = "s3",
    payload_hash: str = EMPTY_SHA256,
    amz_date: str | None = None,
    session_token: str = "",
) -> dict[str, str]:
    """Compute AWS Signature Version 4 headers for an HTTP request.

    `canonical_uri` must already be URI-encoded per S3 SigV4 rules (single encoding, slashes preserved).
    Returns a new lowercase header dict including `x-amz-date`, `x-amz-content-sha256`,
    optional `x-amz-security-token`, and `authorization`.
    """
    if amz_date is None:
        amz_date = dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%SZ")
    date_stamp = amz_date[:8]

    h = {k.lower(): _norm_header_value(v) for k, v in headers.items()}
    h["x-amz-date"] = amz_date
    h["x-amz-content-sha256"] = payload_hash
    if session_token:
        h["x-amz-security-token"] = session_token

    sorted_names = sorted(h)
    canonical_headers = "".join(f"{k}:{h[k]}\n" for k in sorted_names)
    signed_headers = ";".join(sorted_names)
    cqs = canonical_query_string(query_params)
    uri = canonical_uri or "/"

    canonical_req = f"{method}\n{uri}\n{cqs}\n{canonical_headers}\n{signed_headers}\n{payload_hash}"
    scope = f"{date_stamp}/{region}/{service}/aws4_request"
    req_hash = hashlib.sha256(canonical_req.encode("utf-8")).hexdigest()
    to_sign = f"AWS4-HMAC-SHA256\n{amz_date}\n{scope}\n{req_hash}"
    key = signing_key(secret_key, date_stamp, region, service)
    sig = hmac.new(key, to_sign.encode("utf-8"), hashlib.sha256).hexdigest()

    h["authorization"] = (
        f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, SignedHeaders={signed_headers}, Signature={sig}"
    )
    return h


# ---------------------------------------------------------------- credentials & renewal
@dataclass(frozen=True)
class Credentials:
    access_key: str
    secret_key: str = field(repr=False)
    session_token: str = field(default="", repr=False)
    expires_at: float | None = None   # epoch seconds; None for static keys


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _http_get_metadata(url: str, headers: dict[str, str], method: str = "GET", timeout: float = 5.0) -> str:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
    with opener.open(urllib.request.Request(url, headers=headers, method=method), timeout=timeout) as resp:
        return resp.read(65536).decode("utf-8")


def _parse_iso_utc(text: str) -> float:
    return float(calendar.timegm(time.strptime(text.strip(), "%Y-%m-%dT%H:%M:%SZ")))


def _load_shared_credentials() -> Credentials | None:
    path = Path(os.environ.get("AWS_SHARED_CREDENTIALS_FILE") or (Path.home() / ".aws" / "credentials"))
    if not path.is_file():
        return None
    profile = os.environ.get("AWS_PROFILE") or os.environ.get("AWS_DEFAULT_PROFILE") or "default"
    parser = configparser.RawConfigParser()
    parser.read(path, encoding="utf-8")
    if not parser.has_section(profile):
        return None
    ak = parser.get(profile, "aws_access_key_id", fallback="").strip()
    sk = parser.get(profile, "aws_secret_access_key", fallback="").strip()
    st = parser.get(profile, "aws_session_token", fallback="").strip()
    return Credentials(ak, sk, st) if ak and sk else None


def _load_role_credentials() -> Credentials:
    """Fetch temporary credentials from AWS container metadata or EC2 IMDSv2."""
    url = os.environ.get("AWS_CONTAINER_CREDENTIALS_FULL_URI", "").strip()
    if rel := os.environ.get("AWS_CONTAINER_CREDENTIALS_RELATIVE_URI", "").strip():
        url = f"http://{CONTAINER_METADATA[0]}{rel}"
    if url:
        parts = urllib.parse.urlsplit(url)
        if parts.scheme != "http" or parts.hostname not in CONTAINER_METADATA:
            raise RuntimeError("container credentials URI is not an AWS metadata address")
        token = os.environ.get("AWS_CONTAINER_AUTHORIZATION_TOKEN", "").strip()
        if token_file := os.environ.get("AWS_CONTAINER_AUTHORIZATION_TOKEN_FILE", "").strip():
            token = Path(token_file).read_text(encoding="utf-8").strip()
        answer = json.loads(_http_get_metadata(url, {"Authorization": token} if token else {}))
    else:
        token = _http_get_metadata(
            f"{METADATA}/latest/api/token", {"X-aws-ec2-metadata-token-ttl-seconds": "300"}, method="PUT"
        )
        headers = {"X-aws-ec2-metadata-token": token}
        roles_url = f"{METADATA}/latest/meta-data/iam/security-credentials/"
        role_name = _http_get_metadata(roles_url, headers).splitlines()[0].strip()
        answer = json.loads(_http_get_metadata(roles_url + urllib.parse.quote(role_name, safe=""), headers))
    return Credentials(
        access_key=answer["AccessKeyId"],
        secret_key=answer["SecretAccessKey"],
        session_token=answer.get("Token", ""),
        expires_at=_parse_iso_utc(answer["Expiration"]) if answer.get("Expiration") else None,
    )


def default_credential_loader() -> Credentials:
    """Resolve AWS credentials from environment, shared credentials file, container metadata, or IMDSv2.

    Never includes secret values or raw exception details in raised errors.
    """
    ak = os.environ.get("AWS_ACCESS_KEY_ID", "").strip()
    sk = os.environ.get("AWS_SECRET_ACCESS_KEY", "").strip()
    if ak and sk:
        return Credentials(ak, sk, os.environ.get("AWS_SESSION_TOKEN", "").strip())
    try:
        shared = _load_shared_credentials()
        if shared is not None:
            return shared
    except (OSError, configparser.Error):
        shared = None
    try:
        return _load_role_credentials()
    except Exception as e:  # noqa: BLE001 - never leak metadata body or secrets
        raise RuntimeError(f"no AWS credentials available ({type(e).__name__})") from None


class CredentialProvider:
    """Thread-safe credential holder that renews temporary keys before expiry."""

    def __init__(
        self,
        loader: Callable[[], Credentials],
        *,
        renew_before_s: float = RENEW_BEFORE_S,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._loader = loader
        self._renew_before_s = renew_before_s
        self._clock = clock
        self._lock = threading.Lock()
        self._creds: Credentials | None = None

    @classmethod
    def static(cls, access_key: str, secret_key: str, session_token: str = "") -> CredentialProvider:
        creds = Credentials(access_key, secret_key, session_token)
        return cls(lambda: creds)

    def get(self) -> Credentials:
        with self._lock:
            now = self._clock()
            needs_refresh = (
                self._creds is None
                or (self._creds.expires_at is not None and now >= self._creds.expires_at - self._renew_before_s)
            )
            if needs_refresh:
                try:
                    fresh = self._loader()
                except Exception as e:  # noqa: BLE001 - fail closed if no valid creds remain
                    if self._creds is not None and (
                        self._creds.expires_at is None or now < self._creds.expires_at
                    ):
                        return self._creds
                    raise RuntimeError(f"credentials unavailable ({type(e).__name__})") from None
                if not fresh.access_key or not fresh.secret_key:
                    raise RuntimeError("credentials unavailable (empty keys)")
                self._creds = fresh
            return self._creds


# ---------------------------------------------------------------- bind address & request validation
def _is_unspecified_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if ip.is_unspecified:
        return True
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped.is_unspecified
    return False


def _is_private_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip.is_unspecified:
        return False
    return ip.is_private or ip.is_loopback or ip.is_link_local


def validate_bind_address(host: str, *, allow_wildcard: bool = False) -> str:
    """Ensure the proxy binds only to a private/loopback address unless wildcard is explicitly allowed."""
    h = host.strip()
    if h in _WILDCARD_HOSTS:
        if not allow_wildcard:
            raise ValueError(
                f"refusing to bind storage proxy on wildcard address {host!r}; "
                "set a private-network IP in LDBENCH_STORAGE_PROXY_BIND"
            )
        return "0.0.0.0" if h in ("", "0", "*") else h
    try:
        ip = ipaddress.ip_address(h)
    except ValueError:
        try:
            infos = socket.getaddrinfo(h, None, type=socket.SOCK_STREAM)
        except OSError as e:
            raise ValueError(f"cannot resolve storage proxy bind address {host!r}") from e
        ips = [ipaddress.ip_address(info[4][0]) for info in infos]
        if not ips or not all(_is_private_ip(a) or (allow_wildcard and _is_unspecified_ip(a)) for a in ips):
            raise ValueError(f"storage proxy bind address {host!r} is not on a private network")
        return h
    if _is_unspecified_ip(ip):
        if not allow_wildcard:
            raise ValueError(
                f"refusing to bind storage proxy on wildcard address {host!r}; "
                "set a private-network IP in LDBENCH_STORAGE_PROXY_BIND"
            )
        return h
    if not _is_private_ip(ip):
        raise ValueError(f"storage proxy bind address {host!r} is not a private or loopback IP")
    return h


def parse_bind_spec(spec: str, default_port: int = 0) -> tuple[str, int]:
    """Parse `host` or `host:port` (or `[ipv6]:port`)."""
    s = spec.strip()
    if s.startswith("["):
        host, _, rest = s[1:].partition("]")
        port = int(rest[1:]) if rest.startswith(":") else default_port
        return host, port
    if s.count(":") == 1:
        host, port_s = s.rsplit(":", 1)
        return host, int(port_s)
    return s, default_port


def _has_control_chars(text: str) -> bool:
    return any(ord(c) < 0x20 or ord(c) == 0x7F for c in text)


class RefusedRequest(ValueError):
    """Raised when a client request violates the proxy's strict read-only single-bucket/prefix policy."""

    def __init__(self, status: int, reason: str) -> None:
        super().__init__(reason)
        self.status = status
        self.reason = reason


@dataclass(frozen=True)
class ValidatedRequest:
    method: str
    bucket: str
    key: str                          # decoded object key without leading slash ("" for bucket-level GET)
    trailing_slash: bool              # True when request was /<bucket>/
    query_params: list[tuple[str, str]]
    forwarded_headers: dict[str, str]


def validate_request(
    method: str,
    raw_target: str,
    headers: list[tuple[str, str]],
    *,
    bucket: str,
    prefix: str = "",
) -> ValidatedRequest:
    """Strictly validate an incoming S3 HTTP request.

    Rules (fail-closed):
    * Only GET and HEAD are allowed.
    * No request body (reject Transfer-Encoding and non-zero/malformed/duplicate Content-Length).
    * Origin-form path starting with a single `/` (reject absolute-URI, `*`, and `//`).
    * Reject control characters and backslashes before and after decoding.
    * Decode path once, reject `.` and `..` segments, and reject double-encoded `.` / `..` / `\\` / control chars.
    * Reject repeated query parameter names and client-side auth query parameters.
    * Must target only the configured `bucket` and `prefix`.
      Note on folder HEAD: when `prefix` is `"ns/"`, `HEAD /<bucket>/ns` (the prefix without trailing slash)
      is knowingly allowed because some S3 clients probe the folder path itself; `GET /<bucket>/ns` is refused.
      Bucket-level `GET /<bucket>` (ListObjects/ListObjectsV2) is allowed only when `prefix` is empty OR the
      request's `prefix` query parameter starts with the configured `prefix`.
    """
    if method not in ("GET", "HEAD"):
        raise RefusedRequest(403, f"method {method} is not allowed")

    cl_values: list[str] = []
    forwarded: dict[str, str] = {}
    for k, v in headers:
        lk = k.lower()
        if lk == "transfer-encoding":
            raise RefusedRequest(400, "request with Transfer-Encoding is not allowed")
        if lk == "content-length":
            cl_values.append(v.strip())
        elif lk in _FORWARDED_HEADERS:
            if _has_control_chars(v):
                raise RefusedRequest(400, f"control character in header {lk}")
            forwarded[lk] = v.strip()

    if len(cl_values) > 1:
        raise RefusedRequest(400, "multiple Content-Length headers are not allowed")
    if cl_values:
        try:
            length = int(cl_values[0])
        except ValueError:
            raise RefusedRequest(400, "invalid Content-Length header") from None
        if length != 0:
            raise RefusedRequest(400, "request body is not allowed")

    if not raw_target or not raw_target.startswith("/") or raw_target.startswith("//"):
        raise RefusedRequest(403, "invalid request target")
    if _has_control_chars(raw_target):
        raise RefusedRequest(400, "control character in request target")

    raw_path, _, raw_query = raw_target.partition("?")
    if "\\" in raw_path or "//" in raw_path:
        raise RefusedRequest(403, "invalid path characters")

    try:
        decoded_path = urllib.parse.unquote(raw_path, errors="strict")
    except UnicodeDecodeError:
        raise RefusedRequest(400, "invalid percent-encoding in path") from None

    if _has_control_chars(decoded_path) or "\\" in decoded_path or "//" in decoded_path:
        raise RefusedRequest(403, "invalid decoded path")

    segments = [s for s in decoded_path.split("/") if s != ""]
    if any(s in (".", "..") for s in segments):
        raise RefusedRequest(403, "path traversal segment not allowed")

    # Catch double-encoded traversal / separators / control chars (e.g. %252e%252e, %255c)
    try:
        twice = urllib.parse.unquote(decoded_path, errors="strict")
    except UnicodeDecodeError:
        twice = urllib.parse.unquote(decoded_path, errors="replace")
    if _has_control_chars(twice) or "\\" in twice or any(s in (".", "..") for s in twice.split("/") if s):
        raise RefusedRequest(403, "double-encoded traversal or invalid character not allowed")

    # Query parameters: decode once, reject control chars, duplicates, and auth params
    query_params: list[tuple[str, str]] = []
    seen_keys: set[str] = set()
    query_map: dict[str, str] = {}
    if raw_query:
        for part in raw_query.split("&"):
            rk, _, rv = part.partition("=")
            try:
                dk = urllib.parse.unquote(rk, errors="strict")
                dv = urllib.parse.unquote(rv, errors="strict")
            except UnicodeDecodeError:
                raise RefusedRequest(400, "invalid percent-encoding in query") from None
            if _has_control_chars(dk) or _has_control_chars(dv):
                raise RefusedRequest(400, "control character in query parameter")
            if dk in seen_keys:
                raise RefusedRequest(400, f"repeated query parameter {dk!r}")
            if dk.lower() in _AUTH_QUERY_PARAMS:
                raise RefusedRequest(403, f"query parameter {dk!r} is not allowed")
            seen_keys.add(dk)
            query_map[dk] = dv
            query_params.append((dk, dv))

    trimmed = decoded_path.lstrip("/")
    req_bucket, sep, key = trimmed.partition("/")
    if req_bucket != bucket:
        raise RefusedRequest(403, "request outside configured bucket")

    norm_prefix = prefix.strip("/")
    prefix_dir = f"{norm_prefix}/" if norm_prefix else ""

    if key == "":
        # Bucket-level request: /<bucket> or /<bucket>/ — only ListObjects/ListObjectsV2 query params allowed
        disallowed = [k for k in query_map if k not in _LIST_QUERY_PARAMS]
        if disallowed:
            raise RefusedRequest(403, f"bucket subresource or query parameter {disallowed[0]!r} is not allowed")
        if prefix_dir:
            if method != "GET":
                raise RefusedRequest(403, "HEAD on bucket is not allowed when restricted to a prefix")
            q_prefix = query_map.get("prefix", "")
            if (
                not q_prefix
                or "\\" in q_prefix
                or _has_control_chars(q_prefix)
                or any(s in (".", "..") for s in q_prefix.split("/") if s)
                or not q_prefix.startswith(prefix_dir)
            ):
                raise RefusedRequest(403, "bucket listing outside configured prefix")
    elif prefix_dir:
        allowed_folder_head = method == "HEAD" and key == norm_prefix
        if not key.startswith(prefix_dir) and not allowed_folder_head:
            raise RefusedRequest(403, "request outside configured prefix")

    return ValidatedRequest(
        method=method,
        bucket=bucket,
        key=key,
        trailing_slash=bool(sep) and key == "",
        query_params=query_params,
        forwarded_headers=forwarded,
    )


# ---------------------------------------------------------------- the re-signing proxy server
class _ThreadingHTTPServer(http.server.ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def handle_error(self, request: Any, client_address: Any) -> None:
        pass   # never dump raw tracebacks, URLs, or credentials to stderr


class _ThreadingHTTPServerV6(_ThreadingHTTPServer):
    address_family = socket.AF_INET6


def _upstream_target(
    upstream_endpoint: str,
    region: str,
    path_style: bool,
    req: ValidatedRequest,
) -> tuple[str, str, int, str, str]:
    """Return `(scheme, connect_host, connect_port, host_header, canonical_uri_path)`."""
    if not upstream_endpoint:
        scheme = "https"
        if path_style:
            connect_host = f"s3.{region}.amazonaws.com"
            host_header = connect_host
            raw_uri = f"/{req.bucket}" + (f"/{req.key}" if req.key else ("/" if req.trailing_slash else ""))
        else:
            connect_host = f"{req.bucket}.s3.{region}.amazonaws.com"
            host_header = connect_host
            raw_uri = f"/{req.key}"
        return scheme, connect_host, 443, host_header, uri_encode(raw_uri, encode_slash=False)

    u = urllib.parse.urlsplit(upstream_endpoint)
    scheme = u.scheme or "https"
    if scheme not in ("http", "https"):
        raise ValueError(f"unsupported upstream scheme {scheme!r}")
    base_host = u.hostname or ""
    if not base_host:
        raise ValueError("upstream endpoint has no hostname")
    default_port = 443 if scheme == "https" else 80
    port = u.port or default_port
    port_suffix = "" if port == default_port else f":{port}"

    if path_style:
        connect_host = base_host
        host_header = f"{base_host}{port_suffix}"
        raw_uri = f"/{req.bucket}" + (f"/{req.key}" if req.key else ("/" if req.trailing_slash else ""))
    else:
        connect_host = f"{req.bucket}.{base_host}"
        host_header = f"{connect_host}{port_suffix}"
        raw_uri = f"/{req.key}"
    return scheme, connect_host, port, host_header, uri_encode(raw_uri, encode_slash=False)


class ResigningProxy:
    """In-process re-signing S3 counting proxy with a loopback-only control port.

    Exposes the same `.endpoint` and `.requests(timeout=...)` interface as `storageproxy.Proxy`.
    """

    def __init__(
        self,
        *,
        bucket: str,
        region: str,
        upstream_endpoint: str = "",
        upstream_path_style: bool = False,
        prefix: str = "",
        bind: str = "127.0.0.1:0",
        advertise_endpoint: str | None = None,
        allow_wildcard: bool = False,
        credentials: CredentialProvider | None = None,
        upstream_timeout: float = 60.0,
        ssl_context: ssl.SSLContext | None = None,
    ) -> None:
        self.bucket = bucket
        self.region = region
        self.upstream_endpoint = upstream_endpoint.rstrip("/")
        self.upstream_path_style = upstream_path_style
        self.prefix = prefix.strip("/")
        self.upstream_timeout = upstream_timeout
        self._ssl_context = ssl_context or ssl.create_default_context()
        self._credentials = credentials or CredentialProvider(default_credential_loader)
        self.identity = uuid.uuid4().hex

        bind_host, bind_port = parse_bind_spec(bind)
        bind_host = validate_bind_address(bind_host, allow_wildcard=allow_wildcard)

        self._lock = threading.Lock()
        self._received = 0
        self._in_flight = 0
        self._logged = 0
        self._refused = 0
        self._refused_reasons: list[str] = []
        self._upstream_errors = 0
        self._upstream_error_kinds: list[str] = []
        self._records: list[dict[str, Any]] = []

        self._data_server = self._make_data_server(bind_host, bind_port)
        actual_host, actual_port = self._data_server.server_address[:2]
        self.bind_address = (actual_host, actual_port)
        url_host = f"[{actual_host}]" if ":" in actual_host else actual_host
        self.endpoint = (advertise_endpoint or f"http://{url_host}:{actual_port}").rstrip("/")

        # Control port ALWAYS listens on loopback 127.0.0.1 only
        self._control_server = self._make_control_server()
        ctrl_port = self._control_server.server_address[1]
        self.control_url = f"http://127.0.0.1:{ctrl_port}"

        self._threads = [
            threading.Thread(target=self._data_server.serve_forever, name="s3proxy-data", daemon=True),
            threading.Thread(target=self._control_server.serve_forever, name="s3proxy-control", daemon=True),
        ]
        for t in self._threads:
            t.start()

    def close(self) -> None:
        for srv in (self._data_server, self._control_server):
            try:
                srv.shutdown()
                srv.server_close()
            except OSError:
                continue
        for t in self._threads:
            t.join(timeout=5)

    # ------------------------------------------------------------ data plane
    def _make_data_server(self, host: str, port: int) -> _ThreadingHTTPServer:
        proxy = self

        class DataHandler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:
                pass   # never log request URLs, headers, keys, or exception text

            def handle_expect_100(self) -> bool:
                with proxy._lock:
                    proxy._received += 1
                proxy._refuse(self, 417, "Expect header is not allowed")
                return False

            def _handle(self) -> None:
                with proxy._lock:
                    proxy._received += 1
                    proxy._in_flight += 1
                try:
                    proxy._process_request(self)
                finally:
                    with proxy._lock:
                        proxy._in_flight -= 1

            do_GET = do_HEAD = do_PUT = do_POST = do_DELETE = do_PATCH = do_OPTIONS = _handle

            def __getattr__(self, name: str) -> Any:
                if name.startswith("do_"):
                    return self._handle
                raise AttributeError(name)

        is_v6 = False
        try:
            is_v6 = isinstance(ipaddress.ip_address(host), ipaddress.IPv6Address)
        except ValueError:
            is_v6 = False
        server_cls = _ThreadingHTTPServerV6 if is_v6 else _ThreadingHTTPServer
        return server_cls((host, port), DataHandler)

    def _refuse(self, handler: http.server.BaseHTTPRequestHandler, status: int, reason: str) -> None:
        handler.close_connection = True   # close immediately so an unread body cannot smuggle a second request
        with self._lock:
            self._refused += 1
            if len(self._refused_reasons) < 10:
                self._refused_reasons.append(reason)
        try:
            if handler.request_version == "HTTP/0.9":
                handler.request_version = "HTTP/1.1"
            handler.send_response(status)
            handler.send_header("Content-Length", "0")
            handler.send_header("Connection", "close")
            handler.end_headers()
        except OSError:
            pass

    def _process_request(self, handler: http.server.BaseHTTPRequestHandler) -> None:
        started = time.monotonic_ns() // 1000
        # Refuse HTTP/0.9, non-single-SP request lines (e.g. tabs), and malformed headers (e.g. "Content-Length : 5").
        if handler.request_version not in ("HTTP/1.0", "HTTP/1.1"):
            self._refuse(handler, 400, "unsupported HTTP version")
            return
        req_line = handler.requestline or ""
        req_parts = req_line.split(" ")
        if "\t" in req_line or len(req_parts) != 3 or any(not p for p in req_parts):
            self._refuse(handler, 400, "malformed request line")
            return
        if getattr(handler.headers, "defects", None):
            self._refuse(handler, 400, "malformed HTTP headers")
            return
        raw_headers = list(handler.headers.items())
        raw_target = req_parts[1]
        try:
            req = validate_request(
                handler.command,
                raw_target,
                raw_headers,
                bucket=self.bucket,
                prefix=self.prefix,
            )
        except RefusedRequest as e:
            self._refuse(handler, e.status, e.reason)
            return

        try:
            creds = self._credentials.get()
        except Exception as e:  # noqa: BLE001 - never leak key/exception details
            self._record_upstream_error(handler, f"credentials:{type(e).__name__}", 503)
            return

        scheme, connect_host, connect_port, host_header, canonical_uri = _upstream_target(
            self.upstream_endpoint, self.region, self.upstream_path_style, req
        )
        signed_headers = sign_v4(
            req.method,
            canonical_uri,
            req.query_params,
            {"host": host_header, **req.forwarded_headers},
            access_key=creds.access_key,
            secret_key=creds.secret_key,
            region=self.region,
            session_token=creds.session_token,
        )
        cqs = canonical_query_string(req.query_params)
        upstream_target = f"{canonical_uri}?{cqs}" if cqs else canonical_uri

        conn: http.client.HTTPConnection | None = None
        try:
            if scheme == "https":
                conn = http.client.HTTPSConnection(
                    connect_host, connect_port, timeout=self.upstream_timeout, context=self._ssl_context
                )
            else:
                conn = http.client.HTTPConnection(connect_host, connect_port, timeout=self.upstream_timeout)
            conn.request(req.method, upstream_target, headers=signed_headers)
            resp = conn.getresponse()
        except Exception as e:  # noqa: BLE001 - never leak upstream details or secrets
            if conn is not None:
                conn.close()
            self._record_upstream_error(handler, f"upstream:{type(e).__name__}", 502)
            return

        term = "--"
        sent = 0
        status = resp.status
        content_range = resp.getheader("Content-Range") or ""
        content_length = resp.getheader("Content-Length") or ""
        try:
            resp_headers = [(k, v) for k, v in resp.getheaders() if k.lower() in _RESPONSE_HEADERS]
            if req.method == "HEAD" or status in (204, 304):
                try:
                    resp.read()   # drain empty body
                except (OSError, http.client.HTTPException) as e:
                    self._record_upstream_error(handler, f"upstream:{type(e).__name__}", 502)
                    return
                try:
                    handler.send_response(status)
                    for k, v in resp_headers:
                        handler.send_header(k, v)
                    if content_length:
                        handler.send_header("Content-Length", content_length)
                    elif status not in (204, 304):
                        handler.send_header("Content-Length", "0")
                    handler.end_headers()
                except OSError:
                    term = "CD"
                    handler.close_connection = True
            elif content_length:
                try:
                    expected_length = int(content_length)
                    if expected_length < 0:
                        raise ValueError("negative Content-Length")
                except ValueError:
                    self._record_upstream_error(handler, "upstream:InvalidContentLength", 502)
                    return
                try:
                    handler.send_response(status)
                    for k, v in resp_headers:
                        handler.send_header(k, v)
                    handler.send_header("Content-Length", content_length)
                    handler.end_headers()
                except OSError:
                    term = "CD"
                    handler.close_connection = True
                if term == "--":
                    while True:
                        try:
                            chunk = resp.read(_STREAM_CHUNK)
                        except (OSError, http.client.HTTPException) as e:
                            self._record_upstream_error(handler, f"upstream:{type(e).__name__}", 0)
                            return
                        if not chunk:
                            break
                        try:
                            handler.wfile.write(chunk)
                        except OSError:
                            term = "CD"
                            handler.close_connection = True
                            break
                        sent += len(chunk)
                    if term == "--" and sent != expected_length:
                        self._record_upstream_error(handler, "upstream:IncompleteRead", 0)
                        return
            else:
                # Chunked or unknown-length response (e.g. ListObjectsV2 XML): buffer before writing to client
                try:
                    body = resp.read()
                except (OSError, http.client.HTTPException) as e:
                    self._record_upstream_error(handler, f"upstream:{type(e).__name__}", 502)
                    return
                content_length = str(len(body))
                try:
                    handler.send_response(status)
                    for k, v in resp_headers:
                        handler.send_header(k, v)
                    handler.send_header("Content-Length", content_length)
                    handler.end_headers()
                    if body:
                        handler.wfile.write(body)
                        sent = len(body)
                except OSError:
                    term = "CD"
                    handler.close_connection = True
        finally:
            conn.close()

        ended = time.monotonic_ns() // 1000
        log_path = f"/{req.bucket}/{req.key}" if req.key else f"/{req.bucket}"
        record = {
            "start": started,
            "end": ended,
            "method": req.method,
            "path": uri_encode(log_path, encode_slash=False),
            "content_range": content_range,
            "length": content_length,
            "status": status,
            "term": term,
            "sent": sent,
            "head": 0,
            "received": 0,
            "received_head": 0,
            "received_length": "",
        }
        with self._lock:
            self._logged += 1
            self._records.append(record)

    def _record_upstream_error(self, handler: http.server.BaseHTTPRequestHandler, kind: str, status: int) -> None:
        handler.close_connection = True
        with self._lock:
            self._upstream_errors += 1
            if len(self._upstream_error_kinds) < 10:
                self._upstream_error_kinds.append(kind)
        if not status:
            return
        try:
            handler.send_response(status)
            handler.send_header("Content-Length", "0")
            handler.send_header("Connection", "close")
            handler.end_headers()
        except OSError:
            pass

    # ------------------------------------------------------------ control plane (loopback only)
    def _make_control_server(self) -> _ThreadingHTTPServer:
        proxy = self

        class ControlHandler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:
                pass

            def _send_json(self, payload: dict[str, Any], status: int = 200) -> None:
                data = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:
                if self.path == "/health":
                    self._send_json({"ok": True, "identity": proxy.identity})
                elif self.path == "/state":
                    with proxy._lock:
                        self._send_json({
                            "identity": proxy.identity,
                            "received": proxy._received,
                            "in_flight": proxy._in_flight,
                            "logged": proxy._logged,
                            "refused": proxy._refused,
                            "upstream_errors": proxy._upstream_errors,
                        })
                else:
                    self._send_json({"error": "not found"}, 404)

            def do_POST(self) -> None:
                if self.path == "/drain":
                    with proxy._lock:
                        payload = {
                            "identity": proxy.identity,
                            "received": proxy._received,
                            "in_flight": proxy._in_flight,
                            "logged": proxy._logged,
                            "refused": proxy._refused,
                            "refused_reasons": list(proxy._refused_reasons),
                            "upstream_errors": proxy._upstream_errors,
                            "upstream_error_kinds": list(proxy._upstream_error_kinds),
                            "requests": list(proxy._records),
                        }
                        proxy._records.clear()
                        proxy._refused_reasons.clear()
                        proxy._upstream_error_kinds.clear()
                        proxy._received = proxy._in_flight
                        proxy._logged = 0
                        proxy._refused = 0
                        proxy._upstream_errors = 0
                    self._send_json(payload)
                else:
                    self._send_json({"error": "not found"}, 404)

        return _ThreadingHTTPServer(("127.0.0.1", 0), ControlHandler)

    # ------------------------------------------------------------ client API (matches storageproxy.Proxy)
    def _control(self, method: str, path: str, timeout: float = 5.0) -> dict[str, Any]:
        u = urllib.parse.urlsplit(self.control_url)
        conn = http.client.HTTPConnection(u.hostname, u.port, timeout=timeout)
        try:
            conn.request(method, path)
            resp = conn.getresponse()
            body = resp.read()
            if resp.status != 200:
                raise RuntimeError(f"storage proxy control error: HTTP {resp.status}")
            return json.loads(body.decode("utf-8"))
        finally:
            conn.close()

    def requests(self, timeout: float = 30.0) -> list[dict[str, Any]]:
        """Wait until idle, verify proxy identity, and return requests since the last call.

        Raises RuntimeError on proxy restart (identity mismatch), timeout with in-flight requests,
        counter mismatch, any refused request, or any upstream/credential error.
        """
        deadline = time.monotonic() + timeout
        while True:
            try:
                state = self._control("GET", "/state", timeout=min(5.0, max(0.5, deadline - time.monotonic())))
            except Exception as e:  # noqa: BLE001
                raise RuntimeError(f"storage proxy control unreachable: {type(e).__name__}") from None
            if state.get("identity") != self.identity:
                raise RuntimeError("storage proxy restarted during query (identity mismatch)")
            if state["in_flight"] == 0:
                break
            if time.monotonic() > deadline:
                raise RuntimeError(
                    f"storage proxy: {state['in_flight']} requests still in progress after {timeout:.0f} s"
                )
            time.sleep(0.02)

        drained = self._control("POST", "/drain", timeout=5.0)
        if drained.get("identity") != self.identity:
            raise RuntimeError("storage proxy restarted during query (identity mismatch)")
        accounted = drained["logged"] + drained["refused"] + drained["upstream_errors"]
        if drained["in_flight"] != 0 or accounted != drained["received"]:
            raise RuntimeError(
                f"storage proxy: {drained['received']} requests received, {accounted} accounted, "
                f"{drained['in_flight']} in progress"
            )
        if drained["refused"]:
            reasons = ", ".join(dict.fromkeys(drained["refused_reasons"])) or "policy"
            raise RuntimeError(f"storage proxy refused {drained['refused']} request(s): {reasons}")
        if drained["upstream_errors"]:
            kinds = ", ".join(dict.fromkeys(drained["upstream_error_kinds"])) or "upstream"
            raise RuntimeError(
                f"storage proxy had {drained['upstream_errors']} upstream error(s): {kinds}"
            )
        return drained["requests"]
