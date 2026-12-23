"""Token login against a real HTTP server that speaks enough of Trino's protocol to run the harness, and that
repeats the request headers wherever a server or proxy could: error pages, query errors, rows and headers."""

import json
import logging
import os
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import requests
import yaml
from click.testing import CliRunner

from ldbench import cli, external, login, profiles, queryprofile, replay, runconfig, runner
from ldbench import load as load_mod
from ldbench import request as rq
from ldbench.engines import trino as trino_engine

TOKEN = "eyJhbGciOiJSUzI1NiJ9.secret-payload_1.signature~2"
OPAQUE = "abc+/secret/x+y=="


def _rows(sql: str):
    """(columns, rows) of the statements the harness needs an answer for."""
    if "system.runtime.nodes" in sql and "http_uri" in sql:
        return ["node_id", "http_uri", "node_version", "coordinator", "state"], [["n1", "http://n1", "480", True, "active"]]
    if "system.runtime.nodes" in sql:
        return ["node_id", "coordinator", "node_version"], [["n1", True, "480"]]
    if "system.metadata.catalogs" in sql:
        return ["catalog_name", "connector_name"], [["iceberg", "iceberg"], ["jmx", "jmx"]]
    if sql.startswith("SHOW SCHEMAS"):
        return ["Schema"], [["bench"]]
    if sql == "EXECUTE IMMEDIATE 'SELECT 1'":   # the client's probe before it sends parameters
        return ["_col0"], [[1]]
    if sql.startswith("EXPLAIN"):
        return ["Query Plan"], [["Fragment 0"]]
    if sql.startswith("DESCRIBE"):
        return ["Column", "Type"], [[c, "varchar"] for c in replay.FORMATS["lakedive-events"]["required"].values()]
    if "ldbench_rn" in sql and "count(*)" in sql:
        return ["_col0", "_col1"], [[1, 0]]
    if "ldbench_rn" in sql:
        return ["query_id", "create_time", "query", "user", "query_type", "state"], \
            [["q1", "2026-11-29T10:00:00.100", "SELECT 1", "alice", "SELECT", "FINISHED"]]
    return None


class FakeTrino(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server_address[1]}"
        self.token = TOKEN       # the token it accepts now
        self.fail_queries = False
        self.redirect_to = None  # everything is redirected there
        self.next_host = None    # nextUri points there instead
        self.on_first_page = None
        self.say = ""            # repeated in every answer, next to the request's headers
        self.seen: list[tuple[str, str, str | None]] = []   # method, path, Authorization
        threading.Thread(target=self.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def reply(self, code: int, body, reason: str | None = None, **headers) -> None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code, reason)
        for k, v in {"Content-Length": str(len(data)), "X-Echo": self.headers.get("Authorization") or "", **headers}.items():
            self.send_header(k.replace("_", "-"), v)
        self.end_headers()
        self.wfile.write(data)

    def handle_any(self) -> None:
        s = self.server
        sql = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        auth = self.headers.get("Authorization")
        s.seen.append((self.command, self.path, auth))
        echo = f"request headers: {dict(self.headers)} {s.say}"
        if s.redirect_to:
            return self.reply(307, b"", Location=f"{s.redirect_to}{self.path}?from={auth}")
        if auth != f"Bearer {s.token}":
            return self.reply(401, echo.encode(), reason=f"Refused {auth}")
        if self.path == "/v1/info":
            return self.reply(200, {"starting": False, "environment": "test", "nodeVersion": {"version": "480"},
                                    "uptime": echo})
        if self.path == "/v1/cluster":
            return self.reply(200, {"runningQueries": 0})
        if self.path.startswith("/v1/query/"):
            return self.reply(200, {"finalQueryInfo": True, "queryStats": {"totalCpuTime": "1.00s"}, "resourceGroupId": ["global", echo]})
        base = {"id": "20261129_1", "infoUri": s.url, "stats": {"state": "RUNNING"}}
        if self.path.startswith("/v1/page2"):
            return self.reply(200, {**base, "columns": [_col("c")], "data": [[echo]], "stats": {"state": "FINISHED"}})
        answer = _rows(sql)
        if answer is None and s.on_first_page:
            s.on_first_page()
        if answer is None and (s.fail_queries or "jmx" in sql):
            return self.reply(200, {**base, "error": {"message": f"failed: {echo}", "errorCode": 1, "errorName": "X",
                                                      "errorType": "INTERNAL_ERROR", "failureInfo": {}}})
        if answer is None:   # two pages
            return self.reply(200, {**base, "nextUri": f"{s.next_host or s.url}/v1/page2/x"})
        columns, rows = answer
        self.reply(200, {**base, "columns": [_col(c) for c in columns], "data": rows, "stats": {"state": "FINISHED"}})

    do_GET = do_POST = do_DELETE = do_HEAD = handle_any


def _col(name: str) -> dict:
    return {"name": name, "type": "varchar", "typeSignature": {"rawType": "varchar", "arguments": [{"kind": "LONG", "value": 99}]}}


@pytest.fixture(autouse=True)
def no_proxy_settings(monkeypatch):
    for k in list(os.environ):
        if k.lower().endswith("_proxy"):
            monkeypatch.delenv(k)


@pytest.fixture
def server(monkeypatch, tmp_path):
    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("TRINO_TOKEN", TOKEN)
    monkeypatch.delenv("TRINO_PASSWORD", raising=False)
    s = FakeTrino()
    yield s
    s.shutdown()
    s.server_close()


def _cluster(s, **kw) -> dict:
    kw = kw or {"token_env": "TRINO_TOKEN"}
    return {"type": "external", "url": s.url, "user": "bench", "schema": "bench", "no_load": True, **kw}


def _session(s, **kw):
    access = trino_engine.external_access(_cluster(s, **kw))
    return trino_engine.RunningTrino(None, {}, Path(), s.url, [], access=access).session(None, {})


def _assert_only_with_token(s) -> None:
    assert s.seen and {a for _, _, a in s.seen} == {f"Bearer {TOKEN}"}


def _assert_no_token(*texts: str) -> None:
    for t in texts:
        assert "secret-payload" not in t


# ---------------------------------------------------------------- every request path
RUN = {"benchmark": "tpch", "queries": ["q01", "q06"], "warmup": 0, "repetitions": 1,
       "targets": [{"name": "cluster", "source": "external"}]}
REPLAY = {"source": {"table": "lake.audit.events"}, "from": "2026-11-29T10:00:00Z", "to": "2026-11-29T10:00:01Z",
          "drain_timeout": "5s"}


def test_a_query_profile_is_read_with_the_token(server):
    doc = queryprofile.finish(_session(server).query_profile("SELECT 1"), "trino")
    assert doc["engine"]["version"] == "480"
    _assert_only_with_token(server)
    _assert_no_token(json.dumps(doc))


@pytest.mark.parametrize("fail", [False, True])
@pytest.mark.parametrize("kind", ["benchmark", "load", "replay"])
def test_a_run_sends_the_token_everywhere_and_records_it_nowhere(server, tmp_path, caplog, kind, fail):
    """Discovery, SQL, query info, cluster profile and telemetry, with working and with failing queries."""
    caplog.set_level(logging.DEBUG)
    server.fail_queries = fail
    d = {**RUN, "cluster": _cluster(server), "telemetry": True}
    if kind == "benchmark":
        path = runner.run_benchmark(runconfig.from_dict(d), tmp_path)
    elif kind == "load":
        path = load_mod.run_load({**d, "load": {"users": [2], "duration": "1s", "ramp": "0s"}}, tmp_path)
    else:
        path = replay.run_replay({**d, "replay": REPLAY}, tmp_path)
    _assert_only_with_token(server)
    paths = {p.split("?")[0] for _, p, _ in server.seen}
    assert {"/v1/info", "/v1/statement"} <= paths and (fail or "/v1/query/20261129_1" in paths)
    result = path.read_text()
    assert "***" in result   # the server's echo is there, without the token
    _assert_no_token(result, caplog.text)
    assert json.loads(result)["configurations"][0]["effective_config"]["cluster"]["token_env"] == "TRINO_TOKEN"


def test_external_command_loads_runs_and_reports_without_showing_the_token(server, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    out = tmp_path / "out"
    args = ["external", "--host", server.url, "--catalog", "iceberg", "--schema", "bench", "--no-load", "-q", "q06",
            "-n", "1", "--warmup", "0", "-o", str(out)]
    r = CliRunner().invoke(cli.main, [*args, "--token-env", "TRINO_TOKEN"], catch_exceptions=False)
    assert r.exit_code == 0, r.output
    _assert_only_with_token(server)
    files = [f for f in out.rglob("*") if f.is_file()]
    assert files
    _assert_no_token(r.output, caplog.text, *(f.read_text() for f in files))
    # without a schema to reuse it creates one and loads: the same login on that connection
    server.seen.clear()
    r = CliRunner().invoke(cli.main, [a for a in args if a != "--no-load"] + ["--token-env", "TRINO_TOKEN"])
    assert "To load tpch" in str(r.exception)
    _assert_only_with_token(server)


def test_discover_command(server, tmp_path):
    f = tmp_path / "token"
    f.write_text(TOKEN + "\n")
    args = ["discover", "--host", server.url, "--catalog", "iceberg"]
    r = CliRunner().invoke(cli.main, [*args, "--token-file", str(f)], catch_exceptions=False)
    assert r.exit_code == 0 and json.loads(r.output)["version"] == "480"
    _assert_only_with_token(server)
    _assert_no_token(r.output)
    r = CliRunner().invoke(cli.main, [*args, "--token-file", str(f), "--password-env", "TRINO_PASSWORD"])
    assert r.exit_code == 2 and "exactly one login method" in r.output
    r = CliRunner().invoke(cli.main, [*args, "--token-file", str(f), "--token-env", "TRINO_TOKEN"])
    assert r.exit_code == 2
    r = CliRunner().invoke(cli.main, [*args, "--token-env", ""])
    assert r.exit_code == 2 and "`token_env` is empty" in r.output
    r = CliRunner().invoke(cli.main, [*args, "--token-env", "NOT_SET"])
    assert r.exit_code == 1 and "NOT_SET" in r.output


@pytest.mark.parametrize("flags, verify", [([], True), (["--insecure"], False)])
def test_discover_verifies_certificates_unless_told_otherwise(monkeypatch, flags, verify):
    for k in ("LDBENCH_CA_BUNDLE", "REQUESTS_CA_BUNDLE", "SSL_CERT_FILE"):
        monkeypatch.delenv(k, raising=False)
    seen = {}
    monkeypatch.setattr(external, "discover_cluster", lambda *a, **kw: seen.update(kw) or {})
    r = CliRunner().invoke(cli.main, ["discover", "--host", "https://trino.example.com", "--catalog", "c", *flags],
                           catch_exceptions=False)
    assert r.exit_code == 0 and seen["verify"] is verify


def test_token_file_option_keeps_a_symlink(tmp_path, monkeypatch):
    """A Kubernetes token file is a symlink into a folder that every renewal replaces."""
    (tmp_path / "first").write_text(TOKEN)
    (tmp_path / "token").symlink_to("first")
    monkeypatch.chdir(tmp_path)
    keys = cli._login("https://trino.example.com", None, None, Path("token"))
    assert keys["token_file"] == os.path.join(os.getcwd(), "token")


@pytest.mark.parametrize("token", [TOKEN, OPAQUE])
def test_errors_and_rows_that_repeat_the_headers(server, monkeypatch, token):
    monkeypatch.setenv("TRINO_TOKEN", token)
    session = _session(server)
    server.token = "another"
    with pytest.raises(Exception, match="error 401") as e:   # an error page
        session.execute("SELECT 1")
    assert "***" in str(e.value) and token not in str(e.value) and token not in repr(e.value)
    server.token = token
    assert "Bearer ***" in session.execute("SELECT 1").rows[0][0]
    server.fail_queries = True
    with pytest.raises(Exception, match=r"Bearer \*\*\*") as e:   # a failed query
        session.execute("SELECT 1")
    assert token not in str(e.value) and "secret" not in str(e.value)


@pytest.mark.parametrize("written", [
    "abc+/secret/x+y==", r"abc+\/secret\/x+y==", r"abc+\\/secret\\/x+y==", r"abc\u002b\u002Fsecret/x+y\u003d=",
    r"abc\\u002b/secret/x\\u002by==", "abc%2B%2Fsecret%2fx%2By%3D%3D", "abc%252B%252Fsecret%252fx%252By%253D%253D",
    "abc&#43;/secret/x&#43;y&#61;&#61;", "abc&#x2B;&#x2f;secret&#x2F;x&#x2B;y&#x3D;="])
def test_escaped_tokens_are_found(written):
    clean = login._Cleaner(OPAQUE)
    assert clean(f"<{written}>".encode()) == b"<***>" and clean(f"<{written}>") == "<***>"
    assert clean(b"abc and secret") == b"abc and secret"


def test_the_status_line_is_cleaned(server):
    server.token = "another"
    r = requests.get(f"{server.url}/v1/info", auth=trino_engine.external_access(_cluster(server)).token, timeout=5)
    with pytest.raises(requests.HTTPError, match=r"Refused Bearer \*\*\*"):
        r.raise_for_status()


# ---------------------------------------------------------------- renewal
def test_a_token_renewed_during_a_query_is_used_for_the_next_request(server, tmp_path):
    f = tmp_path / "token"
    f.write_text(TOKEN)
    session = _session(server, token_file=str(f))

    def renew():
        (tmp_path / "new").write_text("the-renewed-token\n")
        os.replace(tmp_path / "new", f)
        server.token = "the-renewed-token"

    server.on_first_page = renew
    session.execute("SELECT 1")
    assert [a for _, _, a in server.seen] == [f"Bearer {TOKEN}", "Bearer the-renewed-token",
                                             "Bearer the-renewed-token"]


@pytest.mark.parametrize("renewals", [1, 2, 9])
def test_an_answer_that_repeats_a_token_renewed_meanwhile(server, tmp_path, renewals):
    """An error of a slow request repeats the token it was sent with; a later one those of earlier requests."""
    f = tmp_path / "token"
    f.write_text(TOKEN)
    session = _session(server, token_file=str(f))

    def renew():
        for i in range(renewals):
            f.write_text(f"the-renewed-token-{i}")
            session.conn.auth(requests.Request("GET", server.url).prepare())

    server.on_first_page, server.fail_queries = renew, True
    with pytest.raises(Exception, match=r"Bearer \*\*\*") as e:
        session.execute("SELECT 1")
    _assert_no_token(str(e.value))
    if renewals <= 2:   # the last three are remembered
        server.token = f.read_text()
        server.on_first_page, server.say = None, f"started with {TOKEN}"
        with pytest.raises(Exception, match=r"started with \*\*\*"):
            session.execute("SELECT 1")


def test_a_token_file_that_is_missing_or_empty_for_a_moment(server, tmp_path, caplog):
    f = tmp_path / "token"
    f.write_text(TOKEN)
    session = _session(server, token_file=str(f))
    for broken in (f.unlink, lambda: f.write_text(""), lambda: f.write_text("two words")):
        broken()
        session.execute("SELECT 1")
    _assert_only_with_token(server)
    assert "using the last token" in caplog.text and "two words" not in caplog.text


@pytest.mark.parametrize("content", [None, "", "  \n", "top secret and more", "sec\nret-0123456789", "sécret-0123456789",
                                     "secret", "secret-01234567"])
def test_no_usable_token_fails_at_the_start_without_quoting_it(server, tmp_path, monkeypatch, content):
    f = tmp_path / "token"
    if content is not None:
        f.write_text(content)
    monkeypatch.setenv("TRINO_TOKEN", content or "")
    for kw in ({"token_file": str(f)}, {"token_env": "TRINO_TOKEN"}):
        with pytest.raises(login.LoginError) as e:
            trino_engine.external_access(_cluster(server, **kw))
        assert "secret" not in str(e.value) and "ret" not in str(e.value).split()
    assert not server.seen


# ---------------------------------------------------------------- where the token goes
def test_redirects_and_links_to_another_address_do_not_carry_the_token(server, caplog):
    other = FakeTrino()
    try:
        access = trino_engine.external_access(_cluster(server))
        session = _session(server)
        server.next_host = other.url
        with pytest.raises(Exception, match="error 401"):   # the next page of the result is elsewhere
            session.execute("SELECT 1")
        assert "the token is not sent there" in caplog.text
        server.redirect_to = other.url
        assert requests.get(f"{server.url}/v1/info", auth=access.http_auth(), timeout=5).status_code == 401
        with pytest.raises(Exception, match="error 401"):
            session.execute("SELECT 1")
        assert len(other.seen) == 3 and {a for _, _, a in other.seen} == {None}
        assert all(TOKEN not in path for _, path, _ in other.seen)   # nor in a redirect that repeats it
        # what the other address answers is cleaned too
        server.redirect_to, other.say = None, f"I know {TOKEN}"
        with pytest.raises(Exception, match=r"I know \*\*\*") as e:
            session.execute("SELECT 1")
        _assert_no_token(str(e.value))
        # the same machine under another name is another address
        server.seen.clear()
        access.token(requests.Request("GET", server.url.replace("127.0.0.1", "localhost")).prepare())
        r = access.token(requests.Request("GET", server.url.replace("http:", "https:")).prepare())
        assert "Authorization" not in r.headers
    finally:
        other.shutdown()
        other.server_close()


def test_a_netrc_login_never_replaces_the_token(server, tmp_path, monkeypatch):
    """After a redirect to a host in ~/.netrc, requests logs in as that user by itself."""
    netrc = tmp_path / "netrc"
    netrc.write_text("machine 127.0.0.1 login someone password other-secret\n")
    netrc.chmod(0o600)
    monkeypatch.setenv("NETRC", str(netrc))
    session = _session(server)
    session.execute("SELECT 1")   # no redirect: the token is used
    _assert_only_with_token(server)
    server.redirect_to = server.url
    with pytest.raises(login.LoginError, match="netrc") as e:
        session.execute("SELECT 1")
    assert "other-secret" not in str(e.value) and "someone" not in str(e.value)
    _assert_no_token(str(e.value))


@pytest.mark.parametrize("url", ["http://trino.example.com:8080", "http://10.0.0.1", "http://localhost.example.com",
                                 "http://127.0.0.1.example.com", "http://example.com\\@localhost:8080",
                                 "ftp://localhost", "trino.example.com:8443", ""])
def test_no_token_over_plain_http(monkeypatch, url):
    monkeypatch.setenv("TRINO_TOKEN", TOKEN)
    monkeypatch.delenv("TRINO_HOST", raising=False)
    with pytest.raises(login.LoginError, match="only sent over https"):
        trino_engine.external_access({"url": url, "token_env": "TRINO_TOKEN"})
    monkeypatch.setenv("MY_TRINO", url)
    with pytest.raises(login.LoginError, match="only sent over https"):
        trino_engine.external_access({"url_env": "MY_TRINO", "token_env": "TRINO_TOKEN"})


@pytest.mark.parametrize("variable", ["HTTP_PROXY", "http_proxy", "ALL_PROXY"])
@pytest.mark.parametrize("host", ["127.0.0.1", "localhost"])
def test_no_token_to_an_http_proxy(server, monkeypatch, variable, host):
    """requests sends http requests to localhost through the proxy too, unless NO_PROXY lists it."""
    proxy = FakeTrino()
    try:
        monkeypatch.setenv(variable, proxy.url.replace("//", "//user:secret-payload@"))
        url = server.url.replace("127.0.0.1", host)
        args = ["discover", "--host", url, "--catalog", "iceberg", "--token-env", "TRINO_TOKEN"]
        r = CliRunner().invoke(cli.main, args)
        assert r.exit_code == 1 and f"add {host} to NO_PROXY" in r.output
        _assert_no_token(r.output)
        assert not proxy.seen and not server.seen
        monkeypatch.setenv("NO_PROXY", host)
        r = CliRunner().invoke(cli.main, args, catch_exceptions=False)
        assert r.exit_code == 0 and not proxy.seen
        # https goes through the proxy as an encrypted tunnel
        login.TokenAuth("https://trino.example.com", env="TRINO_TOKEN")
    finally:
        proxy.shutdown()
        proxy.server_close()


@pytest.mark.parametrize("url", ["https://trino.example.com", "https://trinö.example.com", "http://localhost:8080", "http://127.0.0.1:8080",
                                 "http://[::1]:8080"])
def test_token_over_https_or_to_this_machine(monkeypatch, url):
    monkeypatch.setenv("TRINO_TOKEN", TOKEN)
    token = trino_engine.external_access({"url": url, "token_env": "TRINO_TOKEN"}).token
    r = token(requests.Request("GET", url + "/v1/info").prepare())
    assert r.headers["Authorization"] == f"Bearer {TOKEN}"
    assert token.connect_args().get("allow_insecure_auth", False) is url.startswith("http:")


def test_repr_shows_no_secret(monkeypatch):
    monkeypatch.setenv("TRINO_TOKEN", TOKEN)
    monkeypatch.setenv("TRINO_PASSWORD", "secret-pw")
    url = "https://trino.example.com"
    access = trino_engine.external_access({"url": url, "token_env": "TRINO_TOKEN"})
    _assert_no_token(repr(access), str(access), repr(access.token))
    access = trino_engine.external_access({"url": url, "password_env": "TRINO_PASSWORD"})
    assert access.http_auth() == ("ldbench", "secret-pw") and "secret-pw" not in repr(access)


# ---------------------------------------------------------------- config checks
EXTERNAL = {"type": "external", "url": "https://trino.example.com"}


@pytest.mark.parametrize("keys, message", [
    ({"token": TOKEN}, "give `token_env`"),
    ({"token": None, "token_env": "T"}, "give `token_env`"),
    ({"Token": TOKEN}, "never `Token`"),
    ({"password": "secret-payload"}, "give `password_env`"),
    ({"url": "https://u:secret-payload@trino.example.com"}, "`url` contains a password"),
    ({"token_env": "T", "password_env": "P"}, "`password_env` and `token_env`"),
    ({"token_env": "T", "token_file": "/t"}, "`token_env` and `token_file`"),
    ({"token_env": TOKEN}, "not the token"),
    ({"token_env": None}, "is empty"),
    ({"token_file": "token"}, "absolute path"),
    ({"type": "docker", "token_env": "T"}, "existing cluster"),
])
def test_rejected_logins_in_every_place(monkeypatch, tmp_path, keys, message):
    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path))
    bad = {**EXTERNAL, **keys}
    targets = [{"name": "cluster", "source": "external"}]
    window = {"from": "2026-11-29T10:00:00Z", "to": "2026-11-29T10:30:00Z"}
    places = [lambda: runconfig.from_dict({**RUN, "cluster": bad}),
              lambda: runconfig.from_dict({**RUN, "cluster": EXTERNAL, "targets": [{**targets[0], "cluster": bad}]})]
    if bad["type"] == "external":
        places += [lambda: replay.ReplaySpec.from_dict({"source": {"table": "a.b.c", "cluster": bad}, **window}),
                   lambda: replay.plan({"cluster": bad, "replay": {"source": {"table": "a.b.c"}, **window}}),
                   lambda: trino_engine.external_access(bad)]
    for place in places:
        with pytest.raises(ValueError, match=re.escape(message)) as e:
            place()
        _assert_no_token(str(e.value))


def test_accepted_logins():
    for keys in ({}, {"password_env": "P"}, {"token_env": "T"}, {"token_file": "/run/token"},
                 {"password_env": None, "token_env": "T"}, {"url": "https://user@trino.example.com"}):
        runconfig.from_dict({**RUN, "cluster": {**EXTERNAL, **keys}})


def test_profiles_with_a_bad_login_are_reported(monkeypatch):
    base = profiles.clusters()["external-example"]
    assert login.profile_problems(base) == []
    bad = {**base, "status": "available", "cluster": {**base["cluster"], "token_env": "T"},
           "replay": {**base["replay"], "cluster": {"url": "https://audit.example.com", "token": TOKEN}}}
    monkeypatch.setattr(profiles, "clusters", lambda: {"external-example": bad})
    req = rq.validate(rq.Request(targets=["external"], benchmark="tpch", scale_factor="1", profile="external-example"))
    root = str(Path(__file__).resolve().parents[1])
    r = CliRunner().invoke(cli.main, ["profiles", "check", "--repo-root", root])
    assert r.exit_code == 1
    for text in ("\n".join(req.errors), r.output):
        assert "cluster: give exactly one login method" in text and "replay.cluster: give `token_env`" in text
        _assert_no_token(text)


# ---------------------------------------------------------------- installers and workflows
@pytest.mark.parametrize("method", ["password", "token"])
def test_init_onprem_writes_the_chosen_login(tmp_path, method):
    r = CliRunner().invoke(cli.main, ["init-onprem", "--provider", "github", "--host", "https://trino.example.com",
                                      "--login", method, "--out", str(tmp_path)], catch_exceptions=False)
    assert r.exit_code == 0
    prof = yaml.safe_load((tmp_path / "profiles/clusters/my-trino.yaml").read_text())
    assert login.profile_problems(prof) == []
    name = f"TRINO_{method.upper()}"
    assert {k: v for k, v in prof["cluster"].items() if k in login.METHODS} == {f"{method}_env": name}
    jobs = yaml.safe_load((tmp_path / ".github/workflows/benchmark.yml").read_text())["jobs"]
    assert [n for n, j in jobs.items() if f"secrets.{name}" in json.dumps(j)] == ["run"]


def test_untrusted_jobs_get_no_login():
    wf = Path(__file__).resolve().parents[1] / ".github" / "workflows"
    job = yaml.safe_load((wf / "bench-job.yml").read_text())["jobs"]["bench"]
    used = [(k, v) for s in job["steps"] for k, v in (s.get("env") or {}).items() if "secrets.TRINO_" in str(v)]
    assert [k for k, _ in used] == ["TRINO_PASSWORD", "TRINO_TOKEN"]
    assert all(v.startswith("${{ !inputs.untrusted && inputs.cluster_type == 'external' && ") for _, v in used)
    jobs = yaml.safe_load((wf / "benchmark.yml").read_text())["jobs"]
    assert [n for n, j in jobs.items() if "secrets.TRINO_TOKEN" in json.dumps(j)] == \
        [n for n, j in jobs.items() if "secrets.TRINO_PASSWORD" in json.dumps(j)]
