"""Tests for the pure-stdlib re-signing S3 counting proxy (`ldbench.s3proxy`) and external/command-cluster
`storage_requests` integration across Trino, DuckDB, and DataFusion."""

from __future__ import annotations

import hashlib
import hmac
import http.server
import re
import socket
import threading
import urllib.parse
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace

import pytest
import requests

from ldbench import runconfig, runner, s3proxy, stack
from ldbench import storageproxy as sp
from ldbench.engines import _process
from ldbench.engines import get as get_engine
from ldbench.engines.trino import config as trino_config


# ---------------------------------------------------------------- AWS SigV4 official test vectors
def test_sigv4_aws_official_get_object_with_range():
    """AWS S3 SigV4 documentation example: GET Object with Range header."""
    # https://docs.aws.amazon.com/AmazonS3/latest/API/sig-v4-header-based-auth.html
    headers = s3proxy.sign_v4(
        "GET",
        "/test.txt",
        [],
        {"host": "examplebucket.s3.amazonaws.com", "range": "bytes=0-9"},
        access_key="AKIAIOSFODNN7EXAMPLE",
        secret_key="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
        region="us-east-1",
        service="s3",
        amz_date="20130524T000000Z",
    )
    assert headers["authorization"] == (
        "AWS4-HMAC-SHA256 "
        "Credential=AKIAIOSFODNN7EXAMPLE/20130524/us-east-1/s3/aws4_request, "
        "SignedHeaders=host;range;x-amz-content-sha256;x-amz-date, "
        "Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"
    )


def test_sigv4_aws_official_list_objects():
    """AWS S3 SigV4 documentation example: GET Bucket (List Objects) with query parameters."""
    headers = s3proxy.sign_v4(
        "GET",
        "/",
        [("prefix", "J"), ("max-keys", "2")],
        {"host": "examplebucket.s3.amazonaws.com"},
        access_key="AKIAIOSFODNN7EXAMPLE",
        secret_key="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
        region="us-east-1",
        service="s3",
        amz_date="20130524T000000Z",
    )
    assert headers["authorization"] == (
        "AWS4-HMAC-SHA256 "
        "Credential=AKIAIOSFODNN7EXAMPLE/20130524/us-east-1/s3/aws4_request, "
        "SignedHeaders=host;x-amz-content-sha256;x-amz-date, "
        "Signature=34b48302e7b5fa45bde8084f4b7868a86f0a534bc59db6670ed5711ef69dc6f7"
    )


def test_sigv4_special_characters_and_session_token():
    """Keys with spaces, +, =, and UTF-8 characters are RFC 3986 encoded once; session token is signed."""
    key = "/warehouse/ns/a b+c=ü.parquet"
    encoded = s3proxy.uri_encode(key, encode_slash=False)
    assert encoded == "/warehouse/ns/a%20b%2Bc%3D%C3%BC.parquet"
    headers = s3proxy.sign_v4(
        "GET",
        encoded,
        [("list-type", "2"), ("prefix", "ns/a b+c/")],
        {"host": "examplebucket.s3.us-west-2.amazonaws.com", "range": "bytes=10-99"},
        access_key="ASIAIOSFODNN7EXAMPLE",
        secret_key="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
        region="us-west-2",
        amz_date="20260102T030405Z",
        session_token="IQoJb3JpZ2luX2VjECoaCXVzLWVhc3QtMQ==",
    )
    assert headers["x-amz-security-token"] == "IQoJb3JpZ2luX2VjECoaCXVzLWVhc3QtMQ=="
    assert "SignedHeaders=host;range;x-amz-content-sha256;x-amz-date;x-amz-security-token" in headers["authorization"]
    # Verify query string encoding: space -> %20, + -> %2B, / -> %2F
    assert s3proxy.canonical_query_string([("prefix", "ns/a b+c/"), ("list-type", "2")]) == (
        "list-type=2&prefix=ns%2Fa%20b%2Bc%2F"
    )


# ---------------------------------------------------------------- SigV4-verifying stand-in S3 store
class _SigV4Store:
    """In-memory S3 stand-in that strictly verifies AWS SigV4 signatures and logs every request."""

    def __init__(self, access_key: str, secret_key: str, region: str = "us-east-1", session_token: str = ""):
        self.access_key = access_key
        self.secret_key = secret_key
        self.region = region
        self.session_token = session_token
        self.objects: dict[str, bytes] = {}   # "/bucket/key" -> bytes
        self.access_log: list[dict] = []
        self._lock = threading.Lock()
        self._server = self._make_server()
        self.port = self._server.server_address[1]
        self.endpoint = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)

    def _verify_sigv4(self, handler: http.server.BaseHTTPRequestHandler) -> bool:
        auth = handler.headers.get("Authorization", "")
        m = re.fullmatch(
            r"AWS4-HMAC-SHA256 Credential=([^/]+)/(\d{8})/([^/]+)/([^/]+)/aws4_request, "
            r"SignedHeaders=([^,]+), Signature=([0-9a-f]{64})",
            auth,
        )
        if not m:
            return False
        ak, date_stamp, region, service, signed_hdrs, given_sig = m.groups()
        if ak != self.access_key or region != self.region or service != "s3":
            return False
        if self.session_token and handler.headers.get("X-Amz-Security-Token", "") != self.session_token:
            return False
        amz_date = handler.headers.get("X-Amz-Date", "")
        if not amz_date.startswith(date_stamp):
            return False
        payload_hash = handler.headers.get("X-Amz-Content-Sha256", "")
        hdr_names = signed_hdrs.split(";")
        req_hdrs = {k.lower(): " ".join(v.strip().split()) for k, v in handler.headers.items()}
        if any(name not in req_hdrs for name in hdr_names):
            return False
        raw_path, _, raw_query = handler.path.partition("?")
        query_params = []
        if raw_query:
            for item in raw_query.split("&"):
                rk, _, rv = item.partition("=")
                query_params.append((urllib.parse.unquote(rk), urllib.parse.unquote(rv)))
        canonical_headers = "".join(f"{k}:{req_hdrs[k]}\n" for k in hdr_names)
        cqs = s3proxy.canonical_query_string(query_params)
        canonical = f"{handler.command}\n{raw_path}\n{cqs}\n{canonical_headers}\n{signed_hdrs}\n{payload_hash}"
        scope = f"{date_stamp}/{region}/{service}/aws4_request"
        to_sign = f"AWS4-HMAC-SHA256\n{amz_date}\n{scope}\n{hashlib.sha256(canonical.encode()).hexdigest()}"
        key = s3proxy.signing_key(self.secret_key, date_stamp, region, service)
        expected_sig = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected_sig, given_sig)

    def _make_server(self):
        store = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def _serve(self):
                with store._lock:
                    store.access_log.append({"method": self.command, "path": self.path})
                if not store._verify_sigv4(self):
                    self.send_response(403)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                raw_path, _, raw_query = self.path.partition("?")
                decoded = urllib.parse.unquote(raw_path)
                if raw_query and "list-type=2" in raw_query:
                    body = b"<ListBucketResult><IsTruncated>false</IsTruncated></ListBucketResult>"
                    self.send_response(200)
                    self.send_header("Content-Type", "application/xml")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    if self.command == "GET":
                        self.wfile.write(body)
                    return
                data = store.objects.get(decoded)
                if data is None:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                rng = self.headers.get("Range")
                if self.command == "GET" and rng and rng.startswith("bytes="):
                    start_s, _, end_s = rng.removeprefix("bytes=").partition("-")
                    start = int(start_s)
                    end = min(int(end_s) if end_s else len(data) - 1, len(data) - 1)
                    part = data[start : end + 1]
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{end}/{len(data)}")
                    self.send_header("Content-Length", str(len(part)))
                    self.end_headers()
                    self.wfile.write(part)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                if self.command == "GET":
                    self.wfile.write(data)

            do_GET = do_HEAD = do_PUT = do_POST = do_DELETE = _serve

        class Server(http.server.ThreadingHTTPServer):
            allow_reuse_address = True
            daemon_threads = True

        return Server(("127.0.0.1", 0), Handler)


def test_sigv4_store_refuses_wrong_key_and_accepts_resigned_requests():
    """Verify the stand-in store actually checks SigV4, then verify ResigningProxy re-signs with real keys
    and its counts/bytes match the store's own access log."""
    real_ak, real_sk, real_tok = "ASIAEXAMPLE123456789", "super-secret-signing-key-value", "session-token-xyz"
    store = _SigV4Store(real_ak, real_sk, region="us-east-1", session_token=real_tok)
    key_special = "/warehouse/ns/a b+c=ü.parquet"
    payload = b"PAR1" + (b"0123456789" * 200) + b"PAR1"
    store.objects[key_special] = payload
    store.objects["/warehouse/ns"] = b""   # folder marker for HEAD /bucket/prefix

    try:
        # 1. Prove the stand-in refuses a wrong key (otherwise the test would prove nothing!)
        wrong_headers = s3proxy.sign_v4(
            "GET",
            s3proxy.uri_encode(key_special, encode_slash=False),
            [],
            {"host": f"127.0.0.1:{store.port}"},
            access_key=real_ak,
            secret_key="wrong-secret-key",
            region="us-east-1",
            session_token=real_tok,
        )
        bad = requests.get(store.endpoint + s3proxy.uri_encode(key_special, encode_slash=False),
                           headers=wrong_headers, timeout=10)
        assert bad.status_code == 403
        store.access_log.clear()

        # 2. Run through ResigningProxy with dummy/forged client signature -> proxy re-signs with real creds
        proxy = s3proxy.ResigningProxy(
            bucket="warehouse",
            region="us-east-1",
            upstream_endpoint=store.endpoint,
            upstream_path_style=True,
            prefix="ns/",
            bind="127.0.0.1:0",
            credentials=s3proxy.CredentialProvider.static(real_ak, real_sk, real_tok),
        )
        try:
            # Control port is strictly on loopback
            assert urllib.parse.urlsplit(proxy.control_url).hostname == "127.0.0.1"

            dummy_auth = {"Authorization": "AWS4-HMAC-SHA256 Credential=dummy/20260101/us-east-1/s3/aws4_request, "
                                           "SignedHeaders=host, Signature=" + "0" * 64}
            encoded_key = s3proxy.uri_encode(key_special, encode_slash=False)

            r_head = requests.head(proxy.endpoint + encoded_key, headers=dummy_auth, timeout=10)
            assert r_head.status_code == 200 and r_head.headers["Content-Length"] == str(len(payload))

            r_folder_head = requests.head(proxy.endpoint + "/warehouse/ns", headers=dummy_auth, timeout=10)
            assert r_folder_head.status_code == 200   # knowingly allowed HEAD on folder without trailing slash

            r_range = requests.get(proxy.endpoint + encoded_key, headers={**dummy_auth, "Range": "bytes=4-103"},
                                   timeout=10)
            assert r_range.status_code == 206 and r_range.content == payload[4:104]

            r_full = requests.get(proxy.endpoint + encoded_key, headers=dummy_auth, timeout=10)
            assert r_full.status_code == 200 and r_full.content == payload

            r_list = requests.get(proxy.endpoint + "/warehouse?list-type=2&prefix=ns/", headers=dummy_auth, timeout=10)
            assert r_list.status_code == 200 and b"ListBucketResult" in r_list.content

            rs = proxy.requests()
            assert len(rs) == len(store.access_log) == 5
            assert sum(sp.payload_bytes(r) for r in rs if r["method"] == "GET" and sp.operation(r) == "GET") == (
                100 + len(payload)
            )
            # Zero secret leaks in logged records
            dumped = str(rs)
            for secret in (real_ak, real_sk, real_tok, "Signature"):
                assert secret not in dumped
        finally:
            proxy.close()
    finally:
        store.close()


# ---------------------------------------------------------------- strict refusal tests (0 upstream hits)
def _raw_http(host: str, port: int, payload: bytes) -> tuple[int, bytes]:
    with socket.create_connection((host, port), timeout=10) as s:
        s.sendall(payload)
        s.shutdown(socket.SHUT_WR)
        out = b""
        while chunk := s.recv(4096):
            out += chunk
    status = int(out.split(b" ", 2)[1])
    return status, out


def test_every_refused_request_reaches_upstream_zero_times_and_closes_connection():
    store = _SigV4Store("AK", "SK")
    proxy = s3proxy.ResigningProxy(
        bucket="warehouse",
        region="us-east-1",
        upstream_endpoint=store.endpoint,
        upstream_path_style=True,
        prefix="ns/",
        bind="127.0.0.1:0",
        credentials=s3proxy.CredentialProvider.static("AK", "SK"),
    )
    host, port = proxy.bind_address
    try:
        refused_raw = [
            # Write / disallowed methods
            b"PUT /warehouse/ns/a.parquet HTTP/1.1\r\nHost: x\r\nContent-Length: 0\r\n\r\n",
            b"POST /warehouse/ns/a.parquet HTTP/1.1\r\nHost: x\r\nContent-Length: 0\r\n\r\n",
            b"DELETE /warehouse/ns/a.parquet HTTP/1.1\r\nHost: x\r\n\r\n",
            b"PATCH /warehouse/ns/a.parquet HTTP/1.1\r\nHost: x\r\n\r\n",
            b"OPTIONS /warehouse/ns/a.parquet HTTP/1.1\r\nHost: x\r\n\r\n",
            b"TRACE /warehouse/ns/a.parquet HTTP/1.1\r\nHost: x\r\n\r\n",
            b"FOOBAR /warehouse/ns/a.parquet HTTP/1.1\r\nHost: x\r\n\r\n",
            b"GET /warehouse/ns/a.parquet HTTP/1.1\r\nHost: x\r\nExpect: 100-continue\r\n\r\n",
            # Outside bucket / outside prefix
            b"GET /other/ns/a.parquet HTTP/1.1\r\nHost: x\r\n\r\n",
            b"GET /warehouse/other/a.parquet HTTP/1.1\r\nHost: x\r\n\r\n",
            b"GET /warehouse/ns2/a.parquet HTTP/1.1\r\nHost: x\r\n\r\n",
            b"GET /warehouse/ns HTTP/1.1\r\nHost: x\r\n\r\n",   # GET on folder without slash is refused (only HEAD allowed)
            b"HEAD /warehouse HTTP/1.1\r\nHost: x\r\n\r\n",
            b"GET /warehouse?list-type=2&prefix=other/ HTTP/1.1\r\nHost: x\r\n\r\n",
            b"GET /warehouse?list-type=2 HTTP/1.1\r\nHost: x\r\n\r\n",
            # Bucket-level S3 subresources (even with valid prefix)
            b"GET /warehouse?policy&prefix=ns/ HTTP/1.1\r\nHost: x\r\n\r\n",
            b"GET /warehouse?acl&prefix=ns/ HTTP/1.1\r\nHost: x\r\n\r\n",
            b"GET /warehouse?location&prefix=ns/ HTTP/1.1\r\nHost: x\r\n\r\n",
            b"GET /warehouse?tagging&prefix=ns/ HTTP/1.1\r\nHost: x\r\n\r\n",
            # HTTP/0.9, tab-delimited request line, and malformed headers (headers.defects)
            b"GET //warehouse/ns/a\r\n",
            b"GET\t//warehouse/ns/a\tHTTP/1.1\r\nHost: x\r\n\r\n",
            b"GET /warehouse/ns/a.parquet HTTP/1.1\r\nHost: x\r\nContent-Length : 5\r\n\r\nhello",
            b"GET /warehouse/ns/a.parquet HTTP/1.1\r\nHost: x\r\nTransfer-Encoding : chunked\r\n\r\n0\r\n\r\n",
            # Path traversal (plain, single-encoded, double-encoded)
            b"GET /warehouse/ns/../secret HTTP/1.1\r\nHost: x\r\n\r\n",
            b"GET /warehouse/ns/./a.parquet HTTP/1.1\r\nHost: x\r\n\r\n",
            b"GET /warehouse/ns/%2e%2e/secret HTTP/1.1\r\nHost: x\r\n\r\n",
            b"GET /warehouse/ns/%2e/a.parquet HTTP/1.1\r\nHost: x\r\n\r\n",
            b"GET /warehouse/ns/%252e%252e/secret HTTP/1.1\r\nHost: x\r\n\r\n",
            b"GET /warehouse/ns/%252e/a.parquet HTTP/1.1\r\nHost: x\r\n\r\n",
            # Control characters & backslashes
            b"GET /warehouse/ns/a%00b HTTP/1.1\r\nHost: x\r\n\r\n",
            b"GET /warehouse/ns/a%0db HTTP/1.1\r\nHost: x\r\n\r\n",
            b"GET /warehouse/ns/a\\b HTTP/1.1\r\nHost: x\r\n\r\n",
            b"GET /warehouse/ns/a%5cb HTTP/1.1\r\nHost: x\r\n\r\n",
            b"GET /warehouse/ns/a%255cb HTTP/1.1\r\nHost: x\r\n\r\n",
            # Double leading slash & absolute-URI (tested via raw socket!)
            b"GET //warehouse/ns/a.parquet HTTP/1.1\r\nHost: x\r\n\r\n",
            b"GET http://example.com/warehouse/ns/a.parquet HTTP/1.1\r\nHost: example.com\r\n\r\n",
            # Repeated query parameters & auth query params
            b"GET /warehouse?list-type=2&prefix=ns/&prefix=other/ HTTP/1.1\r\nHost: x\r\n\r\n",
            b"GET /warehouse/ns/a.parquet?X-Amz-Signature=deadbeef HTTP/1.1\r\nHost: x\r\n\r\n",
            # Non-empty body / Transfer-Encoding / duplicate Content-Length
            b"GET /warehouse/ns/a.parquet HTTP/1.1\r\nHost: x\r\nContent-Length: 5\r\n\r\nhello",
            b"GET /warehouse/ns/a.parquet HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n",
            b"GET /warehouse/ns/a.parquet HTTP/1.1\r\nHost: x\r\nContent-Length: 0\r\nContent-Length: 0\r\n\r\n",
        ]
        for raw in refused_raw:
            status, resp = _raw_http(host, port, raw)
            assert status in (400, 403, 417), f"expected refusal for {raw!r}, got {status}"
            assert b"Connection: close" in resp

        # Smuggling test: refused request with unread body followed by a valid GET on the SAME socket
        # Connection MUST close after refusal so the second request is NEVER executed.
        store.objects["/warehouse/ns/ok.parquet"] = b"ok"
        smuggled = (
            b"GET /warehouse/ns/ok.parquet HTTP/1.1\r\nHost: x\r\nContent-Length: 5\r\n\r\n"
            b"GET /warehouse/ns/ok.parquet HTTP/1.1\r\nHost: x\r\n\r\n"
        )
        status, resp = _raw_http(host, port, smuggled)
        assert status == 400
        assert resp.count(b"HTTP/1.1 ") == 1

        # Zero requests reached the upstream store!
        assert store.access_log == []
        # And proxy.requests() fails the count instead of silently returning []
        with pytest.raises(RuntimeError, match="refused"):
            proxy.requests()
        # Next call after drain is clean
        assert proxy.requests() == []
    finally:
        proxy.close()
        store.close()


# ---------------------------------------------------------------- bind address & credential renewal
@pytest.mark.parametrize(
    "bad_host",
    ["", "0", "0.0.0.0", "::", "::0", "0:0:0:0:0:0:0:0", "::ffff:0.0.0.0", "::ffff:8.8.8.8", "*", "8.8.8.8", "1.1.1.1"],
)
def test_bind_address_refuses_wildcard_and_public_ips(bad_host):
    with pytest.raises(ValueError):
        s3proxy.validate_bind_address(bad_host)


def test_ipv6_loopback_bind_and_request():
    """IPv6 loopback bind ([::1]:0) uses AF_INET6, brackets the endpoint URL, and serves requests."""
    store = _SigV4Store("AK", "SK")
    store.objects["/warehouse/ns/v6.parquet"] = b"PAR1v6PAR1"
    proxy = s3proxy.ResigningProxy(
        bucket="warehouse",
        region="us-east-1",
        upstream_endpoint=store.endpoint,
        upstream_path_style=True,
        prefix="ns/",
        bind="[::1]:0",
        credentials=s3proxy.CredentialProvider.static("AK", "SK"),
    )
    try:
        assert proxy.endpoint.startswith("http://[::1]:")
        r = requests.get(proxy.endpoint + "/warehouse/ns/v6.parquet", timeout=10)
        assert r.status_code == 200 and r.content == b"PAR1v6PAR1"
        rs = proxy.requests()
        assert len(rs) == 1 and len(store.access_log) == 1
    finally:
        proxy.close()
        store.close()


def test_truncated_upstream_content_length_and_chunked_fail_count_without_traceback(capsys):
    """Truncated Content-Length and truncated chunked upstream responses both fail proxy.requests()
    with upstream:IncompleteRead, close the client connection, and emit no stderr tracebacks."""
    mode = ["cl"]
    srv_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv_sock.bind(("127.0.0.1", 0))
    srv_sock.listen(5)
    srv_port = srv_sock.getsockname()[1]
    stop_flag = threading.Event()

    def serve():
        srv_sock.settimeout(0.2)
        while not stop_flag.is_set():
            try:
                conn, _ = srv_sock.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            with conn:
                conn.settimeout(2.0)
                try:
                    conn.recv(4096)
                except OSError:
                    continue
                if mode[0] == "cl":
                    conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\nshort")
                else:
                    conn.sendall(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n10\r\nabc")

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    proxy = s3proxy.ResigningProxy(
        bucket="warehouse",
        region="us-east-1",
        upstream_endpoint=f"http://127.0.0.1:{srv_port}",
        upstream_path_style=True,
        bind="127.0.0.1:0",
        credentials=s3proxy.CredentialProvider.static("AK", "SK"),
    )
    host, port = proxy.bind_address
    try:
        # 1. Truncated Content-Length upstream
        mode[0] = "cl"
        status, raw_resp = _raw_http(host, port, b"GET /warehouse/a.parquet HTTP/1.1\r\nHost: x\r\n\r\n")
        assert status == 200 and raw_resp.endswith(b"short")
        with pytest.raises(RuntimeError, match="upstream:IncompleteRead"):
            proxy.requests()
        assert proxy.requests() == []

        # 2. Truncated chunked upstream
        mode[0] = "chunked"
        status, raw_resp = _raw_http(host, port, b"GET /warehouse/a.parquet HTTP/1.1\r\nHost: x\r\n\r\n")
        assert status == 502 and b"Connection: close" in raw_resp
        with pytest.raises(RuntimeError, match="upstream:IncompleteRead"):
            proxy.requests()
        assert proxy.requests() == []

        # No raw tracebacks printed to stderr
        assert capsys.readouterr().err == ""
    finally:
        proxy.close()
        stop_flag.set()
        srv_sock.close()
        t.join(timeout=5)


def test_logged_path_preserves_literal_percent_without_double_unquoting():
    """Keys containing literal %20 or %25 are logged percent-encoded once so storageproxy.purpose()
    does not double-unquote them."""
    store = _SigV4Store("AK", "SK")
    literal_key = "/warehouse/ns/file%20name%251.parquet"
    payload = b"PAR1" + b"x" * 100 + b"PAR1"
    store.objects[literal_key] = payload
    proxy = s3proxy.ResigningProxy(
        bucket="warehouse",
        region="us-east-1",
        upstream_endpoint=store.endpoint,
        upstream_path_style=True,
        prefix="ns/",
        bind="127.0.0.1:0",
        credentials=s3proxy.CredentialProvider.static("AK", "SK"),
    )
    try:
        wire_path = s3proxy.uri_encode(literal_key, encode_slash=False)
        assert wire_path == "/warehouse/ns/file%2520name%25251.parquet"
        r = requests.get(proxy.endpoint + wire_path, headers={"Range": "bytes=4-50"}, timeout=10)
        assert r.status_code == 206
        [rec] = proxy.requests()
        assert rec["path"] == wire_path
        assert urllib.parse.unquote(rec["path"]).strip("/") == literal_key.lstrip("/")

        seen_paths: list[str] = []

        class FakeLayouts:
            def get(self, p: str):
                seen_paths.append(p)
                return {"footer": 90, "chunks": [(4, 80)], "delete": False}

        assert sp.purpose(rec, FakeLayouts()) == "data"
        assert seen_paths == [literal_key.lstrip("/")]
    finally:
        proxy.close()
        store.close()


def test_bind_address_accepts_private_and_wildcard_opt_in():
    assert s3proxy.validate_bind_address("127.0.0.1") == "127.0.0.1"
    assert s3proxy.validate_bind_address("10.0.1.5") == "10.0.1.5"
    assert s3proxy.validate_bind_address("172.17.0.1") == "172.17.0.1"
    assert s3proxy.validate_bind_address("192.168.1.10") == "192.168.1.10"
    assert s3proxy.validate_bind_address("0.0.0.0", allow_wildcard=True) == "0.0.0.0"


def test_temporary_credentials_renew_before_expiry():
    now = [1000.0]
    calls = [0]

    def loader():
        calls[0] += 1
        return s3proxy.Credentials(
            access_key=f"ASIA{calls[0]}",
            secret_key=f"secret-{calls[0]}",
            session_token=f"tok-{calls[0]}",
            expires_at=now[0] + 600.0,
        )

    provider = s3proxy.CredentialProvider(loader, renew_before_s=300.0, clock=lambda: now[0])
    c1 = provider.get()
    assert c1.access_key == "ASIA1" and calls[0] == 1
    now[0] = 1250.0   # 350 s left (> 300 s renew window): reuse cached
    assert provider.get().access_key == "ASIA1" and calls[0] == 1
    now[0] = 1301.0   # 299 s left (<= 300 s renew window): refresh!
    assert provider.get().access_key == "ASIA2" and calls[0] == 2


# ---------------------------------------------------------------- failure modes: count fails, run continues
def test_failure_modes_no_store_no_keys_restart_and_zero_reads(monkeypatch):
    # 1. No upstream store (closed port)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    dead_port = sock.getsockname()[1]
    sock.close()
    proxy = s3proxy.ResigningProxy(
        bucket="warehouse",
        region="us-east-1",
        upstream_endpoint=f"http://127.0.0.1:{dead_port}",
        upstream_path_style=True,
        bind="127.0.0.1:0",
        credentials=s3proxy.CredentialProvider.static("AK", "SK"),
    )
    try:
        r = requests.get(proxy.endpoint + "/warehouse/a.parquet", timeout=10)
        assert r.status_code == 502
        with pytest.raises(RuntimeError, match="upstream error"):
            proxy.requests()
        assert proxy.requests() == []   # drained; next query can proceed
    finally:
        proxy.close()

    # 2. No credentials available (never leaks secret/exception details)
    def no_creds():
        raise ValueError("secret-token-should-never-appear")

    proxy_no_keys = s3proxy.ResigningProxy(
        bucket="warehouse",
        region="us-east-1",
        upstream_endpoint=f"http://127.0.0.1:{dead_port}",
        upstream_path_style=True,
        bind="127.0.0.1:0",
        credentials=s3proxy.CredentialProvider(no_creds),
    )
    try:
        r = requests.get(proxy_no_keys.endpoint + "/warehouse/a.parquet", timeout=10)
        assert r.status_code == 503
        with pytest.raises(RuntimeError, match="credentials:") as exc:
            proxy_no_keys.requests()
        assert "secret-token-should-never-appear" not in str(exc.value)
    finally:
        proxy_no_keys.close()

    # 3. Proxy restart mid-query (identity mismatch)
    store = _SigV4Store("AK", "SK")
    proxy_restart = s3proxy.ResigningProxy(
        bucket="warehouse",
        region="us-east-1",
        upstream_endpoint=store.endpoint,
        upstream_path_style=True,
        bind="127.0.0.1:0",
        credentials=s3proxy.CredentialProvider.static("AK", "SK"),
    )
    try:
        expected = proxy_restart.identity
        proxy_restart.identity = "different-identity-after-restart"
        # Control server still serves `proxy_restart.identity`; simulate client expecting `expected`
        orig_control = proxy_restart._control
        monkeypatch.setattr(
            proxy_restart,
            "_control",
            lambda method, path, timeout=5.0: {**orig_control(method, path, timeout), "identity": expected},
        )
        with pytest.raises(RuntimeError, match="restarted.*identity mismatch"):
            proxy_restart.requests()
    finally:
        proxy_restart.close()
        store.close()


def test_zero_counted_reads_fails_that_query_and_run_continues(monkeypatch):
    """If an engine returns 0 reads before any read has been seen through the proxy, that query fails and the next
    query still runs; once a query has gone through the proxy, a later fully-cached query with 0 reads is allowed."""
    reads = {"zero_q": [0, 0], "good_q": [3, 1], "cached_q": [0, 0]}

    class FakeSession:
        def __init__(self):
            self.pending = []

        def execute(self, stmt):
            n = reads[stmt].pop(0)
            self.pending.extend(
                {"start": 1000, "end": 2000, "method": "GET", "path": "/warehouse/ns/metadata/m.avro",
                 "content_range": "", "length": "10", "status": 200, "term": "--", "sent": 10, "head": 0,
                 "received": 0, "received_head": 0, "received_length": ""}
                for _ in range(n)
            )

    class FakeProxy:
        def __init__(self, sess):
            self.sess = sess

        def requests(self):
            out, self.sess.pending = list(self.sess.pending), []
            return out

    sess = FakeSession()
    conf = SimpleNamespace(storage_proxy=FakeProxy(sess), session=lambda user: sess)
    monkeypatch.setattr(runner, "open_configuration", lambda *a, **kw: contextmanager(lambda: (yield conf))())
    cfg = runconfig.from_dict({"benchmark": "tpch", "queries": ["q01"], "targets": ["484"],
                               "storage_requests": True, "warmup": 1})
    cfg.queries = ["zero_q", "good_q", "cached_q"]
    bench = SimpleNamespace(query=lambda qid, sf, eng: SimpleNamespace(requires=None, user=None, statements=[qid]))
    out = sp.run_count_pass(cfg, bench, {"484": None}, {cfg.layouts[0]: {"schema": "s"}})
    qs = out["configurations"]["484/default"]["queries"]
    assert "0 reads" in qs["zero_q"]["error"]
    assert sum(r["count"] for r in qs["good_q"]["first_execution"]["requests"]) == 3
    assert sum(r["count"] for r in qs["good_q"]["storage"]["requests"]) == 1
    assert qs["cached_q"]["first_execution"]["requests"] == []
    assert qs["cached_q"]["storage"]["requests"] == []


# ---------------------------------------------------------------- zero spillover & timed runs isolation
def test_counting_pass_leaves_nothing_behind_for_normal_starts(monkeypatch):
    """Endpoint, plain HTTP, path-style, and dummy keys set by the re-signing proxy NEVER leak to normal starts."""
    aws_stack = stack.StackInfo(
        s3_endpoint_internal="",
        s3_endpoint_host="",
        catalog_uri_internal="https://catalog.example.com",
        catalog_uri_host="https://catalog.example.com",
        access_key="AKIAHARNESSKEY1234",
        secret_key="harness-secret-key-value",
        region="eu-west-1",
        warehouse_bucket="my-warehouse",
        raw_bucket="my-raw",
        engine_access_key="",
        engine_secret_key="",
        path_style=False,
        shared=True,
    )
    monkeypatch.setattr(stack, "STACK", aws_stack)
    monkeypatch.setattr(stack, "EXTERNAL", True)

    before_trino = trino_config.placeholders()
    before_duckdb = _process.storage("DuckDB", {"type": "command"})
    assert before_trino["s3_endpoint"] == ""
    assert before_trino["s3_access_key"] == ""
    assert before_trino["s3_path_style"] == "false"
    assert before_trino["s3_tls"] == "true"
    assert before_duckdb["s3_endpoint"] == "" and before_duckdb["access_key"] == "" and before_duckdb["path_style"] is False

    with pytest.raises(RuntimeError), sp.running(count=True, host_engine=True) as proxy:
        during_trino = trino_config.placeholders()
        during_duckdb = _process.storage("DuckDB", {"type": "docker"})
        during_df = _process.storage("DataFusion", {"type": "command"})
        for view in (during_trino,):
            assert view["s3_endpoint"] == proxy.endpoint
            assert view["s3_access_key"] == s3proxy.DUMMY_ACCESS_KEY
            assert view["s3_secret_key"] == s3proxy.DUMMY_SECRET_KEY
            assert view["s3_path_style"] == "true"
            assert view["s3_tls"] == "false"
        for view in (during_duckdb, during_df):
            assert view["s3_endpoint"] == proxy.endpoint
            assert view["access_key"] == s3proxy.DUMMY_ACCESS_KEY
            assert view["secret_key"] == s3proxy.DUMMY_SECRET_KEY
            assert view["path_style"] is True
        raise RuntimeError("boom")

    assert trino_config.placeholders() == before_trino
    assert _process.storage("DuckDB", {"type": "command"}) == before_duckdb


def test_timed_runs_never_go_through_the_proxy(monkeypatch, tmp_path):
    """During run_benchmark with storage_requests=True, timed executions hit direct storage (0 proxy calls)
    while the untimed counting pass routes through the proxy."""
    endpoints_seen: list[tuple[str, str]] = []

    class FakeSession:
        def __init__(self, endpoint):
            self.endpoint = endpoint

        def execute(self, sql, fetch=True):
            endpoints_seen.append(("exec", self.endpoint))
            return SimpleNamespace(rows=[(1,)], columns=["a"], query_id="q1", wall_ms=5.0,
                                   engine_stats={}, row_count=1)

        def explain(self, sql):
            return "plan"

        def close(self):
            pass

    class FakeEngine:
        name = "duckdb"
        capabilities = frozenset({"explain", "storage_proxy"})

        def resolve(self, spec):
            return SimpleNamespace(engine="duckdb", spec=spec, image=None, version="2.0.1",
                                   version_number=None, source={})

        def start(self, target, overrides, resources, **kw):
            ep = stack.engine_s3_config(host=True)["endpoint"]
            endpoints_seen.append(("start", ep))
            return SimpleNamespace(
                target=target, effective_config={},
                session=lambda schema, props, user=None: FakeSession(ep),
                stop=lambda: None,
            )

    store = _SigV4Store("AK", "SK")
    store.objects["/warehouse/ns/a.parquet"] = b"PAR1dataPAR1"
    ext_stack = stack.StackInfo(
        s3_endpoint_internal=store.endpoint,
        s3_endpoint_host=store.endpoint,
        catalog_uri_internal="http://127.0.0.1:18181",
        catalog_uri_host="http://127.0.0.1:18181",
        access_key="AK",
        secret_key="SK",
        region="us-east-1",
        warehouse_bucket="warehouse",
        path_style=True,
        shared=True,
    )
    monkeypatch.setattr(stack, "STACK", ext_stack)
    monkeypatch.setattr(stack, "EXTERNAL", True)

    fake = FakeEngine()
    monkeypatch.setattr(runner, "get_engine", lambda name: fake)
    monkeypatch.setattr(runconfig, "get_engine", lambda name: fake)
    monkeypatch.setattr(runner, "prepare", lambda cfg: (
        SimpleNamespace(
            name="tpch", title="TPC-H", builtin=True, overrides={}, user_queries={},
            engine_overrides=lambda e: {},
            answer_file=lambda qid, sf: None,
            query=lambda qid, sf, eng: SimpleNamespace(id=qid, sql="SELECT 1", statements=["SELECT 1"],
                                                       override=None, translated=None, requires=None, user=None),
        ),
        {"t": fake.resolve("2.0.1")},
        {"unpartitioned": {"schema": "ns", "tables": {}}},
    ))

    # During counting pass, make FakeSession also perform a real GET to its endpoint so the proxy counts it
    orig_exec = FakeSession.execute

    def exec_with_s3(self, sql, fetch=True):
        if self.endpoint != store.endpoint:
            r = requests.get(self.endpoint + "/warehouse/ns/a.parquet", timeout=10)
            assert r.status_code == 200
        return orig_exec(self, sql, fetch)

    monkeypatch.setattr(FakeSession, "execute", exec_with_s3)

    try:
        cfg = runconfig.from_dict({
            "benchmark": "tpch", "queries": ["q01"], "warmup": 1, "repetitions": 2, "rounds": 1,
            "capture_plans": False, "storage_requests": True,
            "targets": [{"name": "t", "source": "2.0.1", "engine": "duckdb"}],
        })
        result_path = runner.run_benchmark(cfg, tmp_path)
        result = __import__("json").loads(result_path.read_text())

        # Timed start + 3 timed executions (1 warmup + 2 reps) ALL went directly to store.endpoint (0 proxy!)
        timed = endpoints_seen[:4]
        assert timed == [("start", store.endpoint)] + [("exec", store.endpoint)] * 3
        # Counting pass start + 2 executions went through the re-signing proxy (different port from store.endpoint)
        counted_starts = [ep for kind, ep in endpoints_seen[4:] if kind == "start"]
        assert len(counted_starts) == 1 and counted_starts[0] != store.endpoint
        assert result["storage_requests"]["proxy"] == "ldbench-s3proxy"
        q01 = result["storage_requests"]["configurations"]["t/default"]["queries"]["q01"]
        assert q01["first_execution"]["requests"][0]["count"] == 1
        assert q01["storage"]["requests"][0]["count"] == 1
    finally:
        store.close()


# ---------------------------------------------------------------- runconfig validation & capabilities
def test_all_builtin_engines_have_storage_proxy_capability():
    for name in ("trino", "duckdb", "datafusion"):
        assert "storage_proxy" in get_engine(name).capabilities


def test_runconfig_allows_external_and_command_for_requests_but_refuses_for_delay(monkeypatch):
    ext = replace(stack.STACK, shared=True)
    monkeypatch.setattr(stack, "STACK", ext)
    monkeypatch.setattr(stack, "EXTERNAL", True)

    # storage_requests allowed on external stack and command cluster for all built-in engines
    for engine in ("trino", "duckdb", "datafusion"):
        cfg = runconfig.from_dict({
            "benchmark": "tpch", "queries": ["q01"], "storage_requests": True,
            "cluster": {"type": "command", "deploy": "./deploy.sh"},
            "targets": [{"name": engine, "source": "484" if engine == "trino" else "2.0.1", "engine": engine}],
        })
        assert cfg.storage_requests is True and cfg.storage_delay is None

    # storage_delay still refused on external stack
    with pytest.raises(ValueError, match="storage_delay"):
        runconfig.from_dict({"benchmark": "tpch", "queries": ["q01"], "storage_delay": "s3-standard",
                             "targets": ["484"]})

    # storage_requests still refused on external cluster (existing cluster) and kubernetes cluster
    for bad_cluster in ({"type": "external", "url": "http://trino:8080"}, {"type": "kubernetes", "namespace": "ns"}):
        with pytest.raises(ValueError, match="storage_requests"):
            runconfig.from_dict({"benchmark": "tpch", "queries": ["q01"], "storage_requests": True,
                                 "cluster": bad_cluster, "targets": ["external" if bad_cluster["type"] == "external" else "484"]})


def test_storage_requests_own_warmup_setting(monkeypatch):
    """storage_requests: {warmup: N} overrides the counting pass's warmup without changing cfg.warmup."""
    cfg_default = runconfig.from_dict({"benchmark": "tpch", "queries": ["q01"], "targets": ["484"],
                                       "warmup": 15, "storage_requests": True})
    assert cfg_default.storage_requests is True and cfg_default.storage_request_warmup() == 15

    cfg_small = runconfig.from_dict({"benchmark": "tpch", "queries": ["q01"], "targets": ["484"],
                                     "warmup": 15, "storage_requests": {"warmup": 1}})
    assert cfg_small.storage_requests is True and cfg_small.warmup == 15
    assert cfg_small.storage_request_warmup() == 1

    cfg_zero = runconfig.from_dict({"benchmark": "tpch", "queries": ["q01"], "targets": ["484"],
                                    "warmup": 15, "storage_requests": {"warmup": 0}})
    assert cfg_zero.storage_requests is True and cfg_zero.storage_request_warmup() == 0

    for bad in ({"warmup": -1}, {"warmup": True}, {"warmup": "1"}, {"warmups": 1}, "yes", 2):
        with pytest.raises(ValueError, match="storage_requests"):
            runconfig.from_dict({"benchmark": "tpch", "queries": ["q01"], "targets": ["484"],
                                 "storage_requests": bad})

    # Verify run_count_pass executes only warmup+1 = 2 times instead of 16
    calls = []

    class FakeSession:
        def __init__(self):
            self.pending = []

        def execute(self, stmt):
            calls.append(stmt)
            self.pending.append(
                {"start": 1000, "end": 2000, "method": "GET", "path": "/warehouse/ns/metadata/m.avro",
                 "content_range": "", "length": "10", "status": 200, "term": "--", "sent": 10, "head": 0,
                 "received": 0, "received_head": 0, "received_length": ""}
            )

    class FakeProxy:
        def __init__(self, sess):
            self.sess = sess

        def requests(self):
            out, self.sess.pending = list(self.sess.pending), []
            return out

    sess = FakeSession()
    conf = SimpleNamespace(storage_proxy=FakeProxy(sess), session=lambda user: sess)
    monkeypatch.setattr(runner, "open_configuration", lambda *a, **kw: contextmanager(lambda: (yield conf))())
    bench = SimpleNamespace(query=lambda qid, sf, eng: SimpleNamespace(requires=None, user=None, statements=[qid]))
    out = sp.run_count_pass(cfg_small, bench, {"484": None}, {cfg_small.layouts[0]: {"schema": "s"}})
    assert out["warmup"] == 1
    assert calls == ["q01", "q01"]
    q01 = out["configurations"]["484/default"]["queries"]["q01"]
    assert "first_execution" in q01 and "storage" in q01
