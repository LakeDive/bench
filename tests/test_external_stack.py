"""LDBENCH_STACK=external: credentials, endpoints, datasets that belong to someone else, what results show."""

import dataclasses
import http.server
import json
import os
import random
import re
import threading
from pathlib import Path
from unittest import mock
from urllib.parse import quote, urlsplit

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from pyarrow import fs

from ldbench import benchmarks, dataset, report, runner, stack
from ldbench.engines.base import ResolvedTarget
from ldbench.engines.trino import config as trino_config

LONG = {"LDBENCH_S3_ACCESS_KEY": "AKIALONGLIVED", "LDBENCH_S3_SECRET_KEY": "long-lived-secret"}
SHORT = {"LDBENCH_S3_ACCESS_KEY": "ASIASHORTLIVED", "LDBENCH_S3_SECRET_KEY": "short-lived-secret",
         "LDBENCH_S3_SESSION_TOKEN": "short-lived-token"}
AWS = {"LDBENCH_S3_REGION": "eu-west-1"}


@pytest.fixture
def external(monkeypatch, tmp_path):
    """Selects an external stack from the given variables."""
    for var in list(os.environ):
        if var.startswith(("LDBENCH_", "AWS_")):
            monkeypatch.delenv(var)
    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path / "home"))

    def use(**env):
        for k, v in {"LDBENCH_STACK": "external", "LDBENCH_CATALOG_URI": "http://catalog.example.com:8181",
                     "LDBENCH_WAREHOUSE_BUCKET": "acme-warehouse", "LDBENCH_RAW_BUCKET": "acme-raw", **env}.items():
            monkeypatch.setenv(k, v)
        monkeypatch.setattr(stack, "STACK", stack._from_env())
        monkeypatch.setattr(stack, "EXTERNAL", True)
        return stack.STACK
    return use


def _catalogs(version):
    return trino_config.render_catalogs(version, ["iceberg", "staging"], None)[0]


# ---------------------------------------------------------------- engine settings
def test_local_stack_settings_are_unchanged(monkeypatch):
    monkeypatch.setattr(stack, "STACK", stack.StackInfo())
    native = {"s3.endpoint": "http://storage:8333", "s3.region": "us-east-1", "s3.path-style-access": "true",
              "s3.aws-access-key": "ldbench", "s3.aws-secret-key": "ldbench-secret"}
    rest = {"connector.name": "iceberg", "iceberg.catalog.type": "rest",
            "iceberg.rest-catalog.uri": "http://catalog:8181", "iceberg.file-format": "PARQUET"}
    assert _catalogs(484)["iceberg"] == {**rest, **native, "fs.s3.enabled": "true"}
    assert _catalogs(470)["iceberg"] == {**rest, **native, "fs.native-s3.enabled": "true"}
    assert _catalogs(430)["iceberg"] == {
        **rest, "hive.s3.endpoint": "http://storage:8333", "hive.s3.aws-access-key": "ldbench",
        "hive.s3.aws-secret-key": "ldbench-secret", "hive.s3.path-style-access": "true",
        "hive.s3.ssl.enabled": "false"}


def test_aws_with_a_temporary_key(external):
    """Only the harness gets the temporary key; Trino is left to its own credential chain on AWS's endpoint, by TLS."""
    s = external(**AWS, **SHORT)
    assert s.session_token == "short-lived-token"
    for version in (430, 470, 484, None):
        for props in _catalogs(version).values():
            text = json.dumps(props)
            assert "short-lived" not in text and "ASIA" not in text
            assert not [k for k in props if "key" in k or "endpoint" in k]
            prefix = "hive.s3" if version == 430 else "s3"
            assert props[f"{prefix}.region"] == "eu-west-1"
            assert props[f"{prefix}.path-style-access"] == "false"
    assert _catalogs(430)["iceberg"]["hive.s3.ssl.enabled"] == "true"
    assert "short-lived" not in repr(s)


@pytest.mark.parametrize("env,key", [
    (LONG, "AKIALONGLIVED"),                                                      # as before: both use it
    ({**LONG, "LDBENCH_S3_ENGINE_CREDENTIALS": "chain"}, None),
    ({}, None),                                                                   # the harness has a role
    ({**SHORT, "LDBENCH_S3_ENGINE_ACCESS_KEY": "AKIAENGINE", "LDBENCH_S3_ENGINE_SECRET_KEY": "x"}, "AKIAENGINE"),
])
def test_engine_credentials(external, env, key):
    external(**AWS, **env)
    assert _catalogs(484)["iceberg"].get("s3.aws-access-key") == key


@pytest.mark.parametrize("env,message", [
    ({}, "needs its region"),
    ({**AWS, "LDBENCH_S3_ACCESS_KEY": "AKIA"}, "set both"),
    ({**AWS, "LDBENCH_S3_SESSION_TOKEN": "t"}, "needs LDBENCH_S3_ACCESS_KEY"),
    ({**AWS, "LDBENCH_S3_ACCESS_KEY": "ASIAX", "LDBENCH_S3_SECRET_KEY": "s"}, "needs LDBENCH_S3_SESSION_TOKEN"),
    ({**AWS, "LDBENCH_S3_ENGINE_ACCESS_KEY": "ASIAX", "LDBENCH_S3_ENGINE_SECRET_KEY": "s"}, "temporary key"),
    ({**AWS, "LDBENCH_S3_PATH_STYLE": "maybe"}, "true or false"),
])
def test_unusable_settings_are_refused(external, env, message):
    with pytest.raises(ValueError, match=message):
        external(**env)


def test_custom_endpoint_keeps_its_defaults(external):
    s = external(LDBENCH_S3_ENDPOINT="https://s3.example.com", **LONG)
    assert s.region == "us-east-1" and s.path_style
    props = _catalogs(484)["iceberg"]
    assert props["s3.endpoint"] == "https://s3.example.com" and props["s3.path-style-access"] == "true"
    assert _catalogs(430)["iceberg"]["hive.s3.ssl.enabled"] == "true"
    external(LDBENCH_S3_ENDPOINT="https://s3.example.com", LDBENCH_S3_PATH_STYLE="false", **LONG)
    assert _catalogs(484)["iceberg"]["s3.path-style-access"] == "false"


# ---------------------------------------------------------------- the harness's requests
@pytest.fixture
def server():
    """A web server that records requests and answers GETs from `pages` ({path: JSON})."""
    seen, pages = [], {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_HEAD(self):
            seen.append(self.headers)
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self):
            body = json.dumps(pages.get(self.path, {})).encode()
            self.send_response(200 if self.path in pages else 404)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    s.seen, s.pages, s.url = seen, pages, f"http://127.0.0.1:{s.server_port}"
    yield s
    s.shutdown()


@pytest.mark.parametrize("env,key,token", [
    (SHORT, "ASIASHORTLIVED", "short-lived-token"),
    ({"AWS_ACCESS_KEY_ID": "ASIAFROMCHAIN", "AWS_SECRET_ACCESS_KEY": "s", "AWS_SESSION_TOKEN": "chain-token"},
     "ASIAFROMCHAIN", "chain-token"),
    (LONG, "AKIALONGLIVED", None),
])
def test_harness_signs_with_its_credentials(external, server, env, key, token):
    external(LDBENCH_S3_ENDPOINT=server.url, **env)
    stack.s3_filesystem().get_file_info("acme-raw/x")
    assert f"Credential={key}/" in server.seen[0]["Authorization"]
    assert server.seen[0].get("x-amz-security-token") == token


# ---------------------------------------------------------------- datasets of an external stack
DS = dataset.DatasetId("tpch", "1", "unpartitioned")


def _manifest(**change):
    b = benchmarks.load("tpch")
    return {"id": DS.schema, "layout": b.layout("unpartitioned").as_dict(), "generator": b.generator,
            "tables": {"region": {"snapshot_id": 7}}, **change}


@pytest.fixture
def buckets(external, server, monkeypatch, tmp_path):
    """An external stack whose buckets are directories and whose catalog has tpch.region at snapshot 7."""
    root = tmp_path / "s3"
    (root / "acme-raw" / "ldbench-datasets").mkdir(parents=True)
    external(LDBENCH_S3_ENDPOINT="http://s3.example.com", LDBENCH_CATALOG_URI=server.url, **LONG)
    server.pages["/v1/config"] = {"overrides": {"prefix": "ws/one"}}
    server.pages[f"/v1/ws/one/namespaces/{DS.schema}/tables/region"] = {"metadata": {"current-snapshot-id": 7}}
    monkeypatch.setattr(stack, "s3_filesystem", lambda **kw: fs.SubTreeFileSystem(str(root), fs.LocalFileSystem()))
    # anything that generates data or starts an engine is a rebuild
    monkeypatch.setattr(dataset, "generate", lambda *a: pytest.fail("the dataset would be rebuilt"))
    return root


def _store(root, text):
    (root / "acme-raw" / "ldbench-datasets" / f"{DS.schema}.json").write_text(text)


def test_dataset_found_from_the_manifest_next_to_the_data(buckets):
    _store(buckets, json.dumps(_manifest()))
    assert dataset.build("tpch", "1", "unpartitioned")["tables"] == {"region": {"snapshot_id": 7}}


@pytest.mark.parametrize("text", ["{not json", json.dumps(_manifest(id="someone_elses")),
                                  json.dumps(_manifest(layout={"name": "other"})),
                                  json.dumps(_manifest(generator={"tool": "other"})),
                                  json.dumps(_manifest(tables={"region": {"snapshot_id": 8}})),
                                  json.dumps(_manifest(tables={"nation": {"snapshot_id": 7}}))])
def test_unusable_or_mismatching_manifest_stops_the_run(buckets, text):
    _store(buckets, text)
    with pytest.raises(RuntimeError, match="(?i)nothing was changed"):
        dataset.build("tpch", "1", "unpartitioned")
    with pytest.raises(RuntimeError, match="(?i)nothing was changed"):   # also without --build-dataset
        manifest = dataset.get_manifest(DS)
        dataset.check_shared(DS, manifest, benchmarks.load("tpch"))


def test_local_manifest_counts_only_for_the_stack_it_describes(buckets, server):
    """The same LDBENCH_HOME may hold the manifest of a local stack's dataset."""
    dataset.write_json(dataset.manifest_path(DS), _manifest())
    assert dataset.get_manifest(DS) == _manifest()
    server.pages[f"/v1/ws/one/namespaces/{DS.schema}/tables/region"]["metadata"]["current-snapshot-id"] = 9
    assert dataset.get_manifest(DS) is None


class Trino:
    """A loader that remembers its statements. Loading a table counts the rows of the raw files its location has."""
    def __init__(self, root, schemas=None):
        self.root, self.schemas, self.sent, self.raw, self.loaded = root, schemas or {}, [], {}, {}
        self.before_load = lambda: None

    def resolve(self, source):
        return ResolvedTarget("trino", source, "trinodb/trino:484", "484", 484, {})

    def start(self, *args, **kw):
        return mock.Mock(session=lambda *a: self)

    def close(self):
        pass

    def execute(self, sql):
        self.sent.append(sql)
        if m := re.match(r"CREATE TABLE (staging\.\S+) .*external_location = 's3://(\S+)/'", sql):
            self.raw[m[1]] = self.root / m[2]
        elif m := re.match(r"CREATE TABLE iceberg\.\S+\.(\w+) WITH .* FROM (staging\.\S+)", sql):
            self.before_load()
            self.loaded[m[1]] = sum(pq.read_metadata(f).num_rows for f in self.raw[m[2]].glob("*.parquet"))
        rows = [[1, 1]]
        if sql.startswith("SHOW SCHEMAS"):
            rows = [[s] for s in self.schemas]
        elif sql.startswith("SHOW TABLES"):
            rows = [[t] for t in self.schemas[sql.rpartition(".")[2]]]
        elif m := re.fullmatch(r"SELECT count\(\*\) FROM iceberg\.\w+\.(\w+)", sql):
            rows = [[self.loaded[m[1]]]]
        elif m := re.fullmatch(r"SELECT count\(\*\) FROM (staging\.\S+)", sql):
            rows = [[sum(pq.read_metadata(f).num_rows for f in self.raw[m[1]].glob("*.parquet"))]]
        return mock.Mock(rows=rows)


@pytest.fixture
def builds(buckets, monkeypatch):
    """dataset.build() with five rows per generated table; `use(trino)` chooses the loader."""
    def generate(bench, sf, out):
        for t in bench.tables:
            (out / t).mkdir(parents=True, exist_ok=True)
            pq.write_table(pa.table({"a": [1, 2, 3, 4, 5]}), out / t / f"{t}.parquet")
        return out

    def copy_files(src, dst, **kw):   # an object store needs no directories
        (buckets / dst).parent.mkdir(parents=True, exist_ok=True)
        (buckets / dst).write_bytes(Path(src).read_bytes())

    monkeypatch.setattr(dataset, "generate", generate)
    monkeypatch.setattr(fs, "copy_files", copy_files)
    return lambda t: monkeypatch.setattr(dataset, "get_engine", lambda name: t) or t


def _files(root):
    return sorted(str(f.relative_to(root / "acme-raw")) for f in (root / "acme-raw").rglob("*") if f.is_file())


def test_build_leaves_only_the_manifest_and_what_was_there(builds, buckets):
    theirs = buckets / "acme-raw" / "tpch" / "sf1" / "region"
    theirs.mkdir(parents=True)
    pq.write_table(pa.table({"a": [1]}), theirs / "theirs.parquet")
    t = builds(Trino(buckets, {"other": ["region"]}))
    m = dataset.build("tpch", "1", "unpartitioned")
    assert {x["rows"] for x in m["tables"].values()} == {5}
    assert not [s for s in t.sent if s.startswith("DROP") and "iceberg." in s]
    assert _files(buckets) == [f"ldbench-datasets/{DS.schema}.json", "tpch/sf1/region/theirs.parquet"]


def test_tables_of_others_are_never_dropped(builds, buckets):
    t = builds(Trino(buckets, {DS.schema: ["lineitem"]}))
    with pytest.raises(RuntimeError, match="already has tables"):
        dataset.build("tpch", "1", "unpartitioned")
    assert not [s for s in t.sent if not s.startswith("SHOW")] and _files(buckets) == []
    dataset.build("tpch", "1", "unpartitioned", force=True)
    assert f"DROP TABLE IF EXISTS iceberg.{DS.schema}.lineitem" in t.sent


def test_two_builds_at_once_do_not_share_files(builds, buckets):
    """The second one starts, loads and removes its files while the first one loads."""
    first, second = Trino(buckets), Trino(buckets)

    def another():
        first.before_load = lambda: None
        builds(second)
        dataset.build("tpch", "1", "unpartitioned")

    first.before_load = another
    builds(first)
    m = dataset.build("tpch", "1", "unpartitioned")
    assert second.loaded == first.loaded == dict.fromkeys(m["tables"], 5)
    assert not set(first.raw) & set(second.raw) and not set(first.raw.values()) & set(second.raw.values())


def test_layouts_of_one_run_share_the_upload(builds, buckets):
    t = builds(Trino(buckets))
    dataset.build_many("tpch", "1", ["unpartitioned", "date-sorted"])
    assert len({p.parent for p in t.raw.values()}) == 1
    assert not [f for f in _files(buckets) if f.endswith(".parquet")]


@pytest.fixture
def local_builds(builds, monkeypatch):
    """`builds` on a stack of one user."""
    monkeypatch.setattr(stack, "STACK", dataclasses.replace(stack.STACK, shared=False))
    monkeypatch.setattr(stack, "EXTERNAL", False)
    monkeypatch.setattr(stack, "ensure_up", lambda: None)
    return builds


def _while_another_builds(call):
    """(whether it waits, its result) of a call during a build of another layout, which then ends."""
    out = []
    thread = threading.Thread(target=lambda: out.append(call()), daemon=True)
    with dataset._raw_data_lock(dataset.home() / "data" / "tpch" / "sf1.build"):
        thread.start()
        thread.join(1.5)
        waited = thread.is_alive()
    thread.join(20)
    return waited, *out


def test_only_a_dataset_that_is_built_does_not_wait_for_another_build(local_builds, buckets, monkeypatch):
    t = local_builds(Trino(buckets))
    m = dataset.build("tpch", "1", "unpartitioned")
    sent = len(t.sent)
    assert _while_another_builds(lambda: dataset.build("tpch", "1", "unpartitioned")) == (False, m)
    assert _while_another_builds(lambda: dataset.build_many("tpch", "1", ["unpartitioned"])) == (False, [m])
    assert len(t.sent) == sent
    dataset._rebuilding(DS).touch()   # its tables are dropped at the moment, or the rebuild did not finish
    waited, _ = _while_another_builds(lambda: dataset.build("tpch", "1", "unpartitioned"))
    assert waited and len(t.sent) > sent and not dataset._rebuilding(DS).exists()

    sent = len(t.sent)
    waited, _ = _while_another_builds(lambda: dataset.build("tpch", "1", "unpartitioned", force=True))
    assert waited and len(t.sent) > sent and not dataset._rebuilding(DS).exists()
    waited, two = _while_another_builds(lambda: dataset.build_many("tpch", "1", ["unpartitioned", "date-sorted"]))
    assert waited and [x["layout"]["name"] for x in two] == ["unpartitioned", "date-sorted"]
    sent = len(t.sent)
    changed = dataclasses.replace(benchmarks.load("tpch"), generator={"tool": "other"})
    monkeypatch.setattr(benchmarks, "load", lambda name: changed)
    waited, m = _while_another_builds(lambda: dataset.build("tpch", "1", "unpartitioned"))
    assert waited and m["generator"] == {"tool": "other"} and len(t.sent) > sent


@pytest.mark.parametrize("stops", ["after the drops", "at the row check"])
def test_a_rebuild_that_did_not_finish_is_repeated(local_builds, buckets, stops):
    t = local_builds(Trino(buckets))
    dataset.build("tpch", "1", "unpartitioned")
    short = buckets / "short"
    short.mkdir()
    pq.write_table(pa.table({"a": [1]}), short / "a.parquet")

    def fail():
        if stops == "after the drops":
            raise RuntimeError("stopped")
        t.raw = dict.fromkeys(t.raw, short)   # the loader reads one row; the raw files are fine

    t.before_load = fail
    with pytest.raises(RuntimeError, match="stopped" if stops == "after the drops" else "loaded 1 rows"):
        dataset.build("tpch", "1", "unpartitioned", force=True)
    assert dataset._rebuilding(DS).exists() and dataset.get_manifest(DS)   # the old one
    t.before_load = lambda: None
    t.sent.clear()
    m = dataset.build("tpch", "1", "unpartitioned")
    assert f"DROP TABLE IF EXISTS iceberg.{DS.schema}.region" in t.sent
    assert {x["rows"] for x in m["tables"].values()} == {5} and not dataset._rebuilding(DS).exists()
    t.sent.clear()
    assert dataset.build("tpch", "1", "unpartitioned") == m and not t.sent


def test_two_builds_of_one_missing_dataset_load_it_once(local_builds, buckets):
    t = local_builds(Trino(buckets))
    out = []
    second = threading.Thread(target=lambda: out.append(dataset.build("tpch", "1", "unpartitioned")), daemon=True)

    def another():
        t.before_load = lambda: None
        second.start()
        second.join(1)
        assert second.is_alive()

    t.before_load = another
    m = dataset.build("tpch", "1", "unpartitioned")
    second.join(20)
    assert out == [m]
    assert len([s for s in t.sent if s.startswith("CREATE TABLE iceberg.")]) == len(m["tables"])


@pytest.mark.parametrize("rows", [0, 4])
def test_missing_rows_fail_the_build(builds, buckets, rows):
    """Counted against the generated files: the staging table would show the same loss."""
    t = builds(Trino(buckets))

    def lose():
        for d in t.raw.values():
            for f in d.glob("*.parquet"):
                pq.write_table(pa.table({"a": list(range(rows))}), f)

    t.before_load = lose
    with pytest.raises(RuntimeError, match=f"loaded {rows} rows, the generated files have 5"):
        dataset.build("tpch", "1", "unpartitioned")
    assert _files(buckets) == []


# ---------------------------------------------------------------- results
@pytest.mark.parametrize("endpoint,storage", [
    (None, "AWS S3"), ("https://s3.eu-west-1.amazonaws.com", "AWS S3"),
    ("https://s3.example.com", "S3-compatible (external)"), ("https://amazonaws.com.example.com", "S3-compatible (external)")])
def test_results_record_the_kind_of_storage(external, endpoint, storage):
    external(**AWS, **LONG, **({"LDBENCH_S3_ENDPOINT": endpoint} if endpoint else {}))
    old = {"id": "x", "stack": {"storage_image": "chrislusf/seaweedfs:4.55"}}
    recorded = runner._dataset_summary(old)["stack"]
    assert recorded["storage"] == storage and "seaweed" not in json.dumps(recorded)


def test_results_do_not_show_where_the_storage_is(external):
    external(LDBENCH_S3_ENDPOINT="https://minio.example.com:9000", LDBENCH_WAREHOUSE_BUCKET="tpch", **LONG)
    r = stack.mask_secrets({
        "ddl": "CREATE TABLE iceberg.tpch.region (r bigint) WITH (location = 's3://tpch/tpch_sf1/region-1')",
        "catalog": trino_config.render_catalogs(484, ["iceberg", "staging"], None)[0],
        "errors": ["GET https://minio.example.com:9000/tpch/a: 503", "UnknownHost: minio.example.com",
                   "User: arn:aws:sts::123456789012:assumed-role/bench/i-1 may not read arn:aws:s3:::acme-raw/a", "The bucket name 'acme-raw' is wrong",
                   "https://acme-raw.s3.eu-west-1.amazonaws.com/a", "key long-lived-secret"],
        "query": "SELECT * FROM iceberg.tpch.region -- raw", "n": 3, "none": None})
    text = json.dumps(r)
    for hidden in ("example.com", "acme-raw", "123456789012", "s3://tpch", "/tpch/a", "long-lived-secret", "AKIA"):
        assert hidden not in text, hidden
    assert r["query"] == "SELECT * FROM iceberg.tpch.region -- raw" and r["n"] == 3 and r["none"] is None
    assert "iceberg.tpch.region" in r["ddl"]


@pytest.mark.parametrize("text", [
    "https://s3.eu-west-1.amazonaws.com/acme-warehouse/t/a.parquet", "s3%3A%2F%2Facme-warehouse%2Fx",
    '{"bucketName":"acme-warehouse"}', "bucket_name=acme-raw", "GetObject acme-warehouse/x failed", "GET https://ACME-raw.s3.amazonaws.com/x",
    "arn:aws:kms:eu-west-1:123456789012:key/abcd-1", "arn:aws:s3:eu-west-1:123456789012:accesspoint/ap",
    "http://CATALOG.example.com:8181/v1", "key ASIAIOSFODNN7EXAMPLE is not valid",
    "https://x/y?X-Amz-Security-Token=FwoGZXIvYXdzE&X-Amz-Signature=0a1b&X-Amz-Date=20260101",
    {"s3://acme-warehouse/a": 1}])
def test_storage_and_keys_in_other_forms(external, text):
    """With a role: the keys are not known to ldbench."""
    external(**AWS)
    out = json.dumps(stack.mask_secrets(text))
    for hidden in ("acme-", "123456789012", "example.com", "EXAMPLE", "FwoG", "0a1b"):
        assert hidden.lower() not in out.lower(), out
    assert "20260101" in out or "Date" not in str(text)


def test_ordinary_words_stay(external):
    external(**AWS, LDBENCH_WAREHOUSE_BUCKET="orders", LDBENCH_RAW_BUCKET="raw")
    for text in ("SELECT * FROM iceberg.tpch.orders", "scan orders: 5 rows", "raw size", "partitioned by bucket(orders_id, 8)",
                 "tpch/orders/a.parquet", "x-amz-request-id: 77"):
        assert stack.mask_secrets(text) == text


@pytest.mark.parametrize("uri", ["http://iceberg", "http://iceberg/", "http://Iceberg/cat"])
def test_a_host_of_one_word_hides_only_urls(external, uri):
    """A service name on the default port is often also the name of a catalog, a field or a table."""
    external(**AWS, LDBENCH_CATALOG_URI="https://cat.example.com", LDBENCH_CATALOG_URI_INTERNAL=uri)
    r = {"iceberg": {"iceberg.metadata-cache.enabled": "false"}, "sql": "SELECT * FROM iceberg.tpch.region, iceberg",
         "see": "https://iceberg.apache.org/spec and http://iceberg-docs/x", "plan": ["iceberg:tpch.region", "iceberg:8080"]}
    assert stack.mask_secrets(r) == r
    assert stack.mask_secrets(["http://iceberg/v1/config", "http://iceberg:80/v1", "Connect to iceberg:80 failed", "at HTTP://ICEBERG."]) \
        == ["<catalog endpoint>/v1/config", "<catalog endpoint>:80/v1", "Connect to <catalog endpoint> failed",
            "at <catalog endpoint>."]


def test_field_names_are_not_places(external):
    external(**AWS, **LONG, LDBENCH_WAREHOUSE_BUCKET="read-ahead", LDBENCH_CATALOG_URI="http://cat.internal")
    r = stack.mask_secrets({"read-ahead": 1, "cat.internal": 2, "s3://read-ahead/x": 3, "of long-lived-secret": 4})
    assert r == {"read-ahead": 1, "cat.internal": 2, "s3://<warehouse bucket>/x": 3, "of ***": 4}


def test_bucket_named_by_a_storage_error(external):
    """Request paths and the XML of an S3 error, for a bucket whose name could also be a word."""
    external(LDBENCH_S3_ENDPOINT="https://s3.example.com", LDBENCH_WAREHOUSE_BUCKET="warehouse", LDBENCH_RAW_BUCKET="acmeraw", **LONG)
    for text in ("GET /acmeraw/tpch?list-type=2 HTTP/1.1", "HEAD /acmeraw HTTP/1.1", '"path": "/acmeraw/tpch/x"', "/acmeraw?location",
                 "<BucketName>acmeraw</BucketName>", "<Error><Bucket>acmeraw</Bucket>", "<Resource>/acmeraw</Resource>",
                 "<Resource>/acmeraw/tpch/x</Resource>"):
        assert stack.mask_secrets(text) == text.replace("acmeraw", "<raw bucket>")
    assert stack.mask_secrets("PUT /warehouse/x HTTP/1.1") == "PUT /<warehouse bucket>/x HTTP/1.1"
    for text in ("/data/acmeraw/x", "tpch/acmeraw/x", "https://example.org/acmeraw/x", "a/acmeraw", "/acmeraw.parquet", "/acmeraws/x",
                 "/warehouse/tablespace/external/hive", "acmeraw", "<Name>acmeraw</Name>", "SELECT x /acmeraw FROM t"):
        assert stack.mask_secrets(text) == text


@pytest.mark.parametrize("text", [
    "https%3A%2F%2Fs3.example.com%3A9000%2Facmeraw%2Fx", "https%253A%252F%252Fs3.example.com", r"https:\u002F\u002Fs3.example.com\u002Fx",
    r'{"u":"https:\/\/s3.example.com:9000\/acmeraw\/x"}', "u=https%3a%2f%2fcat.example.com%2fv1", "to%3As3.example.com",
    "http%3A%2F%2Fnessie%2Fv1", r"http:\/\/nessie\/v1", "http%3A%2F%2Fminio%3A9000%2Fx", "at minio%3A9000",
    r"s3:\/\/acmeraw\/x", r's3a:\u002F\u002Facmeraw', "path=%2Facmeraw%2Fx", r'"\/acmeraw\/x"', "%2Facme-lake%2Fx", r"\u002Facme-lake",
    r'{\"bucket\":\"acmeraw\"}', "bucket%3Aacmeraw", "resource: /acmeraw", "[/acmeraw]", '"/acmeraw"\n', "/acmeraw"])
def test_places_in_urls_that_are_encoded_or_escaped(external, text):
    external(LDBENCH_S3_ENDPOINT="https://s3.example.com:9000", LDBENCH_S3_ENDPOINT_INTERNAL="http://minio:9000",
             LDBENCH_CATALOG_URI="https://cat.example.com", LDBENCH_CATALOG_URI_INTERNAL="http://nessie",
             LDBENCH_WAREHOUSE_BUCKET="acme-lake", LDBENCH_RAW_BUCKET="acmeraw", **LONG)
    out = stack.mask_secrets(text)
    assert "<" in out and not any(place in out for place in ("example.com", "nessie", "minio", "acme")), out


@pytest.mark.parametrize("bucket", ["data", "tmp", "trino", "home", "usr", "var", "warehouse"])
def test_a_bucket_named_like_a_folder_does_not_change_paths(external, bucket):
    external(**AWS, **LONG, LDBENCH_RAW_BUCKET=bucket)
    for text in (f"node.data-dir=/{bucket}/trino", f"-v /{bucket}/x:/{bucket}/x", f"cannot open '/{bucket}/a.log'", f"/{bucket}",
                 rf'"\/{bucket}\/x"', f"dir=%2F{bucket}%2Fx"):
        assert stack.mask_secrets(text) == text
    for text in (f"GET /{bucket}/x", f"s3://{bucket}/x", f"<Resource>/{bucket}/x</Resource>"):
        assert stack.mask_secrets(text) == text.replace(bucket, "<raw bucket>")


def test_the_quick_check_never_skips_what_a_rule_would_change(external):
    rnd, hidden = random.Random(1), 0
    for endpoint, catalog, bucket in (("https://S3.example.com:9000/", "http://nessie/ice", "acmeraw"), ("http://minio", "http://[fd00::5]:80", "acme-raw"),
                                      ("http://10.0.0.5:9000", "https://cat.example.com", "Acme.raw")):
        external(LDBENCH_S3_ENDPOINT=endpoint, LDBENCH_CATALOG_URI=catalog, LDBENCH_RAW_BUCKET=bucket, **LONG)
        rules = [*map(stack._key_rule, stack.secret_keys()), *stack._key_rules(), *stack._place_rules()]
        parts = [endpoint, catalog, bucket, urlsplit(endpoint).netloc, urlsplit(catalog).netloc, "long-lived-secret", "AKIALONGLIVED"]
        glue = ["", " ", "/", "%2F", "%3A", "\\/", "\\u002F", ":80", ".", "-", "a", '"', "s3://", "bucket=", "GET /", "x-amz-signature="]
        forms = [str, str.upper, str.lower, quote, lambda p: quote(p, safe=""), lambda p: p.replace("/", "\\/")]
        for _ in range(3000):
            text = "".join(rnd.choice(glue) + rnd.choice(forms)(rnd.choice(parts)) for _ in range(rnd.randint(1, 4)))
            expected = text
            for _, rx, to in rules:
                expected = rx.sub(to, expected)
            assert stack.mask_secrets(text) == expected
            hidden += expected != text
    assert hidden > 5000


def test_a_large_result_is_looked_through_once_per_text(external, monkeypatch):
    """A published result has millions of texts and is written several times."""
    external(**AWS, **LONG)
    seen = []

    class Rule:
        def sub(self, to, text):
            seen.append(text)
            return text.replace("acme-raw", to)
    monkeypatch.setattr(stack, "_place_rules", lambda: [("acme-raw", Rule(), "<raw bucket>")])
    r = stack.mask_secrets([{"operator": "TableScan", "from": "ACME-RAW", "to": "acme-raw"}] * 1000)
    assert r == [{"operator": "TableScan", "from": "ACME-RAW", "to": "<raw bucket>"}] * 1000 and sorted(seen) == ["ACME-RAW", "acme-raw"]


def test_local_results_are_not_rewritten(monkeypatch):
    monkeypatch.setattr(stack, "STACK", stack.StackInfo())
    r = {"ddl": "location = 's3://warehouse/x'", "endpoint": "http://storage:8333"}
    assert stack.mask_secrets(r) == r
    assert stack.describe()["storage_image"] == stack.SEAWEEDFS_IMAGE


# ---------------------------------------------------------------- cold and warm
def _query(cid, walls, warmup=1, rounds=1, status="ok"):
    ex = [{"round": r, "rep": i, "warmup": i < warmup, "ok": True, "wall_ms": w}
          for r in range(rounds) for i, w in enumerate(walls)]
    return {"config_id": cid, "query": "q01", "status": status, "executions": ex, "summary": {}}


def _config(cid, kind="docker"):
    return {"id": cid, "effective_config": {"cluster": {"type": kind}}}


def test_cold_and_warm():
    r = {"queries": [_query("a", [900, 100, 120, 140], rounds=2), _query("b", [500, 100, 200], warmup=0)]}
    cw = report.cold_and_warm(r, [_config("a"), _config("b")])
    assert cw["queries"]["q01"] == {"a": {"cold_ms": 900, "warm_ms": 120}, "b": {"cold_ms": 500, "warm_ms": 150}}
    with_plans, without = ("\n".join(report._cold_markdown(cw, plans)) for plans in (True, False))
    assert "900 ms / 120 ms (7.5x)" in with_plans and "900 ms / 120 ms (7.5x)" in without
    assert "Its plan was read just before in the first round, and earlier queries may have" in with_plans
    assert "after it. Earlier queries may have filled" in without and "plan was read" not in without


def test_cold_needs_a_fresh_engine_and_both_kinds():
    r = {"queries": [_query("a", [900, 100])]}
    assert report.cold_and_warm(r, [_config("a", "external")])["totals"] == {}
    assert report.cold_and_warm({"queries": [_query("a", [900], warmup=0)]}, [_config("a")])["totals"] == {}
    assert report._cold_markdown({"totals": {}}, True) == []
