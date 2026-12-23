"""What is recorded of a configuration (ldbench.masking): result.json is published."""

import json

import pytest
import yaml

from ldbench import masking, runner
from ldbench.engines import get as get_engine
from ldbench.engines.base import ResolvedTarget


@pytest.mark.parametrize("name", [
    "internal-communication.shared-secret", "http-server.https.keystore.key", "s3.aws-access-key", "azure.access-key",
    "iceberg.rest-catalog.oauth2.credential", "iceberg.rest-catalog.oauth2.token", "exchange.azure.connection-string",
    "ldap.bind-password", "AWS_ACCESS_KEY_ID", "accessKey", "gcs.json-key-secret", "encryption-key"])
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
              "kubeconfig_env": "LDBENCH_KUBECONFIG", "password_env": "TRINO_PASSWORD", "automountServiceAccountToken": False}
    assert masking.mask_tree(values) == values


def test_secrets_inside_values():
    for text in ("connection-url=jdbc:postgresql://db/x?user=a&password=s3cret&ssl=true",
                 "uri=https://user:s3cret@host/path", "-Djavax.net.ssl.trustStorePassword=s3cret",
                 "deploy.sh --set auth.password=s3cret --wait", 'x="AccountName=a;AccountKey=s3cret;"'):
        assert "s3cret" not in masking.mask_text(text), text
    tree = {"args": ["--password", "s3cret", "--user", "a"], "env": [{"name": "API_KEY", "value": "s3cret"}],
            "extraManifests": [{"kind": "Secret", "data": {"x": "s3cret"}, "stringData": {"y": "s3cret"}}],
            "additionalConfigProperties": ["a.b=c", "x.shared-secret=s3cret"], "text": "a: b\npassword: s3cret\n"}
    shown = masking.mask_tree(tree)
    assert "s3cret" not in str(shown) and shown["args"][2:] == ["--user", "a"]
    assert "s3cret" in str(tree)   # a copy


def test_manifests_of_a_deploy_script():
    plain = "# values\nserver:\n  workers: 2   # two\n"
    assert masking.mask_manifests(plain) == plain
    text = plain + "---\nkind: Secret\nmetadata: {name: catalogs}\ndata: {iceberg.properties: czNjcmV0}\n"
    shown = masking.mask_manifests(text)
    assert "czNjcmV0" not in shown and next(iter(yaml.safe_load_all(shown))) == {"server": {"workers": 2}}
    assert "s3cret" not in masking.mask_manifests("{{ not yaml\npassword: s3cret\n")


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
