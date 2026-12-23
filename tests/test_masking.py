"""What is recorded of a configuration (ldbench.masking): result.json is published."""

import json
import time

import pytest
import yaml

from ldbench import clusterprofile, masking, runner
from ldbench.engines import get as get_engine
from ldbench.engines.base import ResolvedTarget


@pytest.mark.parametrize("name", [
    "internal-communication.shared-secret", "http-server.https.keystore.key", "s3.aws-access-key", "azure.access-key",
    "iceberg.rest-catalog.oauth2.credential", "iceberg.rest-catalog.oauth2.token", "exchange.azure.connection-string",
    "ldap.bind-password", "AWS_ACCESS_KEY_ID", "accessKey", "gcs.json-key-secret", "encryption-key", "gcs.json-key",
    "s3.sse.customer-key", "kafka.schema-registry.auth", "x.signing-key", "master-key", "sharedKeys", "gcs.json-key-b64",
    "x.basic-auth-user-info", "db.pw", "Authorization", "ssl.key-passphrase", "db.pass"])
def test_secret_settings_are_masked(name):
    assert masking.mask_properties({name: "s3cret"}) == {name: "***"}
    assert masking.mask_text(f"a=b\n{name}=s3cret\n") == f"a=b\n{name}=***\n"


def test_other_settings_stay_readable():
    props = {"query.max-memory": "4GB", "http-server.authentication.type": "PASSWORD", "s3.endpoint": "http://storage:8333",
             "iceberg.rest-catalog.vended-credentials-enabled": "false", "discovery.uri": "http://ldbench-trino:8080",
             "opa.policy.uri": "http://opa:8181/v1/data/trino/allow", "node-scheduler.include-coordinator": "true"}
    assert masking.mask_properties(props) == props
    values = {"imagePullSecrets": [{"name": "regcred"}], "secretMounts": [{"secretName": "x", "path": "/etc/x"}],
              "tolerations": [{"key": "bench", "operator": "Exists"}], "image_pull_secrets": ["regcred"],
              "affinity": [{"topologyKey": "zone", "matchExpressions": [{"key": "node", "operator": "Exists"}]}],
              "env": [{"name": "X", "valueFrom": {"secretKeyRef": {"name": "s", "key": "password"}}}],
              "volumes": [{"secret": {"secretName": "x"}}], "key-bloom-filters": ["o_orderkey"], "author": "a",
              "kubeconfig_env": "LDBENCH_KUBECONFIG", "password_env": "TRINO_PASSWORD", "automountServiceAccountToken": False}
    assert masking.mask_tree(values) == values


def test_secrets_inside_values():
    for text in ("connection-url=jdbc:postgresql://db/x?user=a&password=s3cret&ssl=true",
                 "uri=https://user:s3cret@host/path", "https://s3cret@host/x", "jdbc:oracle:thin:a/s3cret@host:1", "https://user:s3@cret@host/x", "mongodb://u:a/s3cret@h/db",
                 "curl -H 'Authorization: Bearer s3cret' x", "curl -H 'X-Trino: a' -u admin:s3cret", "got Bearer s3cret1",
                 "run --password s3cret --wait", 'x={\\"password\\": \\"s3cret\\", \\"b\\": 1}', 'a password="x s3cret" b',
                 "a password='x s3cret", "db.password=x s3cret", "Authorization: Basic s3cret",
"-Djavax.net.ssl.trustStorePassword=s3cret",
                 "deploy.sh --set auth.password=s3cret --wait", 'x="AccountName=a;AccountKey=s3cret;"'):
        assert "s3cret" not in masking.mask_text(text) and "cret@" not in masking.mask_text(text), text
    for text in ("s3://bucket/a@b", "https://host:8080/image@sha256:abc", "see https://host/a b@c"):   # no login
        assert masking.mask_text(text) == text
    tree = {"args": ["--password", "s3cret", "--user", "a"], "env": [{"name": "API_KEY", "value": "s3cret"}],
            "extraManifests": [{"kind": "Secret", "data": {"x": "s3cret"}, "stringData": {"y": "s3cret"}}],
            "additionalConfigProperties": ["a.b=c", "x.shared-secret=s3cret"], "text": "a: b\npassword: s3cret\n"}
    shown = masking.mask_tree(tree)
    assert "s3cret" not in str(shown) and shown["args"][2:] == ["--user", "a"]
    assert "s3cret" in str(tree)   # a copy


@pytest.mark.parametrize("text", [
    "a: 1\npassword: |\n  x\n  s3cret\nb: 2\n", "a: {{ x }}\npassword: >-\n\n    s3cret\nb: 2\n",
    "a = 1\npassword = x\\\n   s3cret\\\n s3cret\nb: 2\n", "a = 1\ntokens:\n- s3cret\n- {x: s3cret}\nb: 2\n",
    "a = 1\nauth:\n  type: x\n  user: s3cret\nb: 2", "a = 1\nkey: x\n -----BEGIN RSA PRIVATE KEY-----\ns3cret\n-----END RSA PRIVATE KEY-----\nb: 2",
    "a = 1\nx: -----BEGIN PRIVATE KEY-----\\ns3cret\\n-----END PRIVATE KEY-----\nb: 2",
    "env:\n- name: TOKEN\n  value: s3cret\nb: 2", "# password: s3cret\nb: 2"])
def test_secrets_over_several_lines(text):
    shown = masking.mask_text(text)
    assert "s3cret" not in shown and "b: 2" in shown


def test_json_inside_a_value():
    account = json.dumps({"type": "service_account", "private_key": "s3cret", "client_email": "a@example.com"})
    shown = masking.mask_properties({"x.config": account})["x.config"]
    assert "s3cret" not in shown and json.loads(shown)["client_email"] == "a@example.com"
    assert masking.mask_text('{"a": 1}') == '{"a": 1}'


def test_everything_below_a_secret_name():
    tree = {"credentials": {"user": "s3cret"}, "tokens": ["s3cret"], "auth": {"x": [{"y": "s3cret"}]}, "n": {"auth": {}},
            "headers": [{"key": "Authorization", "value": "s3cret"}]}
    assert masking.mask_tree(tree) == {"credentials": "***", "tokens": "***", "auth": "***", "n": {"auth": {}},
                                       "headers": [{"key": "Authorization", "value": "***"}]}


def test_commands_are_only_named():
    text = "TOKEN=s3cret deploy/up.sh --set a.b=s3cret --password s3cret -u admin:s3cret s3cret && echo s3cret | sh"
    shown = masking.mask_command(text)
    assert "s3cret" not in shown and shown.split()[1:] == ["TOKEN", "deploy/up.sh", "--set", "--password"]
    assert shown != masking.mask_command(text + " ") and shown == masking.mask_command(text)
    assert masking.mask_tree({"cluster": {"deploy": text, "teardown": text}})["cluster"] == {"deploy": shown, "teardown": shown}


def test_long_values_are_masked_in_linear_time():
    for text in ("a" * 200_000, "password" * 25_000, "a." * 100_000 + "=", "://" * 60_000, "://a:b" * 30_000, "a = " * 50_000, "\\" * 200_000,
                 "password=\\\"" * 20_000, "bearer " * 30_000, " " * 200_000, "-" * 200_000, "BEGIN PRIVATE KEY-----" * 9000,
                 "-----BEGIN PRIVATE KEY-----" * 7000, "password='" * 20_000):
        started = time.monotonic()
        masking.mask_text(text)
        masking.mask_text("x=1\n" + text)
        assert time.monotonic() - started < 2, text[:30]


def test_nested_yaml_aliases_do_not_stall():
    text = "a0: &a0 [x, x, x, x, x, x, x, x, x]\n" + "".join(
        f"a{i}: &a{i} [{', '.join([f'*a{i - 1}'] * 9)}]\n" for i in range(1, 9))
    started = time.monotonic()
    assert masking.mask_text(text + "password: s3cret\n") == text + "password: ***\n"
    masking.mask_manifests(text)
    assert time.monotonic() - started < 2


def test_a_cluster_profile_uses_the_same_rule():
    given = {"config_properties": "a=b\ngcs.json-key=s3cret\n", "cluster_notes": "see https://s3cret@host",
             "resource_groups": '{"rootGroups": [{"name": "a"}], "db": {"password": "s3cret"}}'}
    shown = clusterprofile.provided(given)
    assert "s3cret" not in json.dumps(shown) and shown["config_properties"]["text"] == "a=b\ngcs.json-key=***\n"
    assert shown["resource_groups"]["parsed"]["rootGroups"] == [{"name": "a"}]
    assert clusterprofile._jvm_args("[-Dx.api-key=s3cret, -Xmx1G]") == ["-Dx.api-key=***", "-Xmx1G"]


def test_manifests_of_a_deploy_script():
    plain = "# token s3cret\nserver:\n  workers: 2   # two\n"
    assert masking.mask_manifests(plain) == "server:\n  workers: 2\n"   # comments can hold anything
    text = plain + "---\nkind: Secret\nmetadata: {name: catalogs}\ndata: {iceberg.properties: czNjcmV0}\n"
    shown = masking.mask_manifests(text)
    assert "czNjcmV0" not in shown and next(iter(yaml.safe_load_all(shown))) == {"server": {"workers": 2}}
    applied = {"kind": "Secret", "data": {"x": "s3cret"}, "metadata": {"annotations": {
        "kubectl.kubernetes.io/last-applied-configuration": json.dumps({"kind": "Secret", "data": {"x": "s3cret"}})}}}
    assert "s3cret" not in masking.mask_manifests(json.dumps(applied))
    broken = "kind: Secret\nmetadata: {{ x }}\ndata:\n  x: s3cret\n---\nkind: ConfigMap\n"
    shown = masking.mask_manifests(broken)
    assert shown.startswith("sha256:") and shown.split()[1:] == ["Secret", "ConfigMap"]
    assert masking.mask_manifests("just s3cret text").startswith("sha256:")


def test_no_secret_of_an_image_reaches_the_results(monkeypatch, tmp_path):
    """A `kubernetes` run of an image that brings its own configuration, up to the record in result.json."""
    from ldbench import kube
    from ldbench.engines import trino as engine

    image = {"config.properties": "coordinator=true\ninternal-communication.shared-secret=s3cret\n",
             "jvm.config": "-Xmx1G\n-Djavax.net.ssl.keyStorePassword=s3cret\n"}
    deployed = {}

    class FakeKube:
        namespace, release, access, pull_secrets, security = "bench", "ldbench", "port-forward", [], {}
        ending = False

        def deploy_trino(self, values):
            deployed.update(values)
            return "http://trino"

        def _chart_args(self):
            return ["trino.tgz"]

        def __getattr__(self, name):
            return lambda *a, **kw: {}

    monkeypatch.setenv("LDBENCH_HOME", str(tmp_path))
    monkeypatch.setenv("LDBENCH_RUNTIME", "process")
    monkeypatch.setattr(engine.images, "pull", lambda ref: type("I", (), {
        "read": lambda self, p: image.get(p.rsplit("/", 1)[-1])})())
    monkeypatch.setattr(kube, "image_etc", lambda ref: {k: v.encode() for k, v in image.items()} | {
        "event-listener.properties": b"listener.pin=s3cret"})
    monkeypatch.setattr(kube, "get", lambda cluster: FakeKube())
    monkeypatch.setattr(engine, "_cluster_info", lambda *a, **kw: {
        "starting": False, "nodes": 1, "workers": 0, "node_versions": ["484"], "version": "484"})
    cluster = {"type": "kubernetes", "helm_values": {"env": [{"name": "TOKEN", "value": "s3cret"}]}}
    target = ResolvedTarget("trino", "image:acme/trino:1", "acme/trino:1", "484", 484)
    running = get_engine("trino").start(target, {"catalog": {"iceberg": {"x.oauth2.credential": "s3cret"}}},
                                        {"memory": "2g"}, cluster=cluster)
    shown = json.dumps(running.effective_config)
    assert deployed and "s3cret" not in shown and "czNjcmV0" not in shown
    assert "event-listener.properties" in shown   # its name is recorded
    for f in tmp_path.rglob("deployment.json"):
        assert "s3cret" not in f.read_text()

    from ldbench import runconfig

    cfg = runconfig.from_dict({"benchmark": "tpch", "targets": ["484"], "cluster": cluster})
    assert "s3cret" not in json.dumps(runner.describe_machine(cfg))
