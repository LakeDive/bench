"""The scripts of deploy/aws-ec2-k3s against a fake `aws` command: what they launch, find, terminate and refuse.
This shows the scripts' logic, not that AWS accepts the calls."""

import base64
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import pytest
import yaml

from ldbench import command_cluster

SCRIPTS = Path(__file__).parents[1] / "deploy" / "aws-ec2-k3s"
RUN = "job-17-1"

FAKE_AWS = '''#!{python}
import json, os, re, sys
state_file = os.environ["FAKE_AWS_STATE"]
state = json.load(open(state_file))
args = sys.argv[1:]
state["calls"].append(args)
json.dump(state, open(state_file, "w"))
service, command = args[4:6]
opts, key = {{}}, None
for a in args[6:]:
    if a.startswith("--"):
        key = a
        opts[key] = []
    elif key:
        opts[key].append(a)
if command in state["fail"]:
    sys.exit("An error occurred (UnauthorizedOperation)")

def matching(what="instances"):
    out = []
    for i in state[what]:
        ok = True
        for f in opts.get("--filters", []):
            name, values = re.fullmatch(r"Name=([^,]+),Values=(.*)", f).groups()
            values = values.split(",")
            if name.startswith("tag:"):
                ok &= i["tags"].get(name[4:]) in values
            elif name == "tag-key":
                ok &= any(v in i["tags"] for v in values)
            elif name == "instance-state-name":
                ok &= i["state"] in values
            else:
                sys.exit("unknown filter " + name)
        if ok:
            out.append(i)
    return out

if command == "run-instances":
    tags = dict(re.findall(r"Key=([^,]+),Value=([^}}]*)}}", opts["--tag-specifications"][0]))
    for _ in range(int(opts["--count"][0])):
        n = len(state["instances"]) + 1
        user_data = open(opts["--user-data"][0].removeprefix("file://")).read()
        i = {{"id": f"i-{{n}}", "ip": f"10.0.0.{{n}}", "state": "running", "tags": tags, "user_data": user_data}}
        state["instances"].append(i)
        print(i["id"], i["ip"], sep="\\t")
elif command == "describe-instances":
    query = opts["--query"][0]
    for i in matching():
        if "'coordinator'" in query:
            if i["tags"].get("ldbench:node") == "coordinator":
                print(i["id"], i["ip"], sep="\\t")
        elif "ldbench:run-id" in query:
            print(i["tags"].get("ldbench:run-id"))
        elif "expires-at" in query:
            print(i["id"], i["tags"].get("ldbench:expires-at"), sep="\\t")
        else:
            print(i["id"])
elif command == "describe-volumes":
    print("\\n".join(v["id"] for v in matching("volumes")))
elif command == "terminate-instances":
    if set(opts["--instance-ids"]) & set(state["protected"]):
        sys.exit("An error occurred (OperationNotPermitted)")   # and then none is terminated
    for i in state["instances"]:
        if i["id"] in opts["--instance-ids"] and i["id"] not in state["stuck"]:
            i["state"] = "terminated"
    state["stuck"] = []   # the next try works
elif command == "describe-instance-information":
    print("Online")
elif command == "send-command":
    state["sent"].append(json.load(open(opts["--parameters"][0].removeprefix("file://")))["commands"])
    print("cmd-1")
elif command == "get-command-invocation":
    print(state["setup"] if opts["--query"] == ["Status"] else "the log of the setup")
elif command == "list-objects-v2":
    print(state.get("keys", 0))
elif command == "cp" and "--recursive" in args:   # the results
    src, dest = args[-2:]
    os.makedirs(os.path.join(dest, "results"), exist_ok=True)
    open(os.path.join(dest, "log"), "w").write("from " + src)
elif command == "cp":
    left = state["exit_codes"].pop(0)   # what each look at s3 finds; None: nothing yet
    if left is None:
        json.dump(state, open(state_file, "w"))
        sys.exit("404")
    print(left)
elif command != "wait":
    sys.exit("unknown command " + command)
json.dump(state, open(state_file, "w"))
'''


class Aws:
    def __init__(self, where: Path):
        self.file, self.where = where / "aws.json", where
        self.bin = where / "bin"
        self.bin.mkdir()
        for name, text in (("aws", FAKE_AWS.format(python=sys.executable)), ("sleep", "#!/bin/sh\n")):
            (self.bin / name).write_text(text)
            (self.bin / name).chmod(0o755)
        self.config = where / "config"
        (self.config / "catalog").mkdir(parents=True)
        for f in ("config.properties", "worker-config.properties", "jvm.config", "catalog/iceberg.properties"):
            (self.config / f).write_text(f"file={f}\n")
        self.env = {
            "PATH": f"{self.bin}:/usr/bin:/bin", "FAKE_AWS_STATE": str(self.file), "LDBENCH_RUN_ID": RUN,
            "LDBENCH_EXPIRES_AT": _utc(7200), "LDBENCH_AWS_REGION": "eu-west-1", "LDBENCH_AWS_SUBNET": "subnet-1",
            "LDBENCH_AWS_SECURITY_GROUP": "sg-1", "LDBENCH_AWS_INSTANCE_PROFILE": "trino",
            "LDBENCH_AWS_LOADGEN_PROFILE": "loadgen", "LDBENCH_AWS_INSTANCE_TYPE": "r6i.2xlarge",
            "LDBENCH_IMAGE": "trinodb/trino:484", "LDBENCH_WORKERS": "2", "LDBENCH_MEMORY": "24g",
            "LDBENCH_CPUS": "", "LDBENCH_CONFIG_DIR": str(self.config)}
        self.set(calls=[], instances=[], volumes=[], fail=[], stuck=[], protected=[], sent=[], setup="Success")

    @property
    def state(self) -> dict:
        return json.loads(self.file.read_text())

    def set(self, **change):
        self.file.write_text(json.dumps({**(self.state if self.file.exists() else {}), **change}))

    def add(self, **tags):
        n = len(self.state["instances"]) + 1
        self.set(instances=[*self.state["instances"], {
            "id": f"i-{n}", "ip": f"10.0.0.{n}", "state": "running", "user_data": "",
            "tags": {f"ldbench:{k.replace('_', '-')}": v for k, v in tags.items()}}])

    def run(self, script: str, *args, **env) -> subprocess.CompletedProcess:
        return subprocess.run(["bash", str(SCRIPTS / script), *args], env={**self.env, **env}, text=True,
                              capture_output=True, timeout=60, check=False)

    def running(self) -> list[str]:
        return [i["id"] for i in self.state["instances"] if i["state"] == "running"]

    def calls(self, command: str) -> list[list[str]]:
        return [c for c in self.state["calls"] if command in c]


def _utc(seconds: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + seconds))


@pytest.fixture
def aws(tmp_path):
    return Aws(tmp_path)


def _sent(aws: Aws) -> tuple[str, dict[str, str]]:
    """The last script sent to the coordinator server and the files it unpacks."""
    [command] = aws.state["sent"][-1]
    script = base64.b64decode(re.fullmatch(r"echo (\S+) \| base64 -d \| bash", command).group(1)).decode()
    packed = re.search(r"<<'CONFIG'[^\n]*\n(.*?)\nCONFIG\n", script, re.DOTALL).group(1)
    with tarfile.open(fileobj=io.BytesIO(base64.b64decode(packed))) as t:
        return script, {m.name: t.extractfile(m).read().decode() for m in t.getmembers() if m.isfile()}


def test_servers_are_private_tagged_and_end_by_themselves(aws):
    r = aws.run("deploy.sh")
    assert r.returncode == 0, r.stderr
    launches = aws.calls("run-instances")
    assert len(launches) == 2 and len(aws.running()) == 3
    for call in launches:
        text = " ".join(call)
        assert "--instance-initiated-shutdown-behavior terminate" in text
        assert "--no-associate-public-ip-address" in call and "HttpTokens=required" in text
        assert "DeleteOnTermination=true" in text
        assert text.count(f"Key=ldbench:run-id,Value={RUN}") == 2   # instance and volume
        assert text.count(f"Key=ldbench:expires-at,Value={aws.env['LDBENCH_EXPIRES_AT']}") == 2
    for i in aws.state["instances"]:
        first, timer = i["user_data"].splitlines()[:2]
        assert first == "#!/bin/bash" and 118 <= int(re.fullmatch(r"shutdown -P \+(\d+)", timer).group(1)) <= 120
    assert (aws.config / "coordinator-url").read_text() == "http://10.0.0.1:8080\n"
    assert "--server https://10.0.0.1:6443" in aws.state["instances"][1]["user_data"]


def test_trino_gets_the_rendered_configuration(aws):
    aws.run("deploy.sh", LDBENCH_CPUS="8")
    script, files = _sent(aws)
    assert files["catalog/iceberg.properties"] == "file=catalog/iceberg.properties\n"
    assert files["worker-config.properties"] == "file=worker-config.properties\n"
    docs = {(d["kind"], d["metadata"]["name"]): d for d in yaml.safe_load_all(files["trino.yaml"]) if d}
    assert set(docs) == {("Deployment", "trino-coordinator"), ("DaemonSet", "trino-worker"),
                         ("Service", "ldbench-trino")}
    pod = docs["Deployment", "trino-coordinator"]["spec"]["template"]["spec"]
    assert pod["containers"][0]["image"] == "trinodb/trino:484" and pod["hostNetwork"] is True
    assert pod["containers"][0]["resources"]["limits"] == {"memory": "24Gi", "cpu": "8"}
    assert docs["Deployment", "trino-coordinator"]["spec"]["strategy"] == {"type": "Recreate"}
    assert (aws.config / "deployment.yaml").read_text() == files["trino.yaml"]
    assert subprocess.run(["bash", "-n"], input=script, text=True, check=False).returncode == 0

    aws.run("deploy.sh", LDBENCH_WORKERS="0", LDBENCH_RUN_ID="job-18-1")
    script, files = _sent(aws)
    assert "worker-config.properties" not in files and "DaemonSet" not in files["trino.yaml"]


def test_restart_replaces_trino_on_the_same_servers(aws):
    aws.run("deploy.sh")
    before = _sent(aws)[1]["trino.yaml"]
    r = aws.run("restart.sh", LDBENCH_IMAGE="trinodb/trino:483")
    assert r.returncode == 0, r.stderr
    after = _sent(aws)[1]["trino.yaml"]
    assert "trinodb/trino:483" in after and len(aws.running()) == 3
    started = [re.findall(r"ldbench/started: \"(.+)\"", t)[0] for t in (before, after)]
    assert started[0] != started[1]   # pods are replaced also when only the configuration changed


@pytest.fixture
def service(aws):
    """The settings of a DuckDB or DataFusion configuration, with the folder that ldbench renders for it."""
    folder = aws.config / "service"
    folder.mkdir()
    for name in ("_service.py", "worker.py", "service.json"):
        (folder / name).write_text(f"file={name}\n")
    return {"LDBENCH_ENGINE": "duckdb", "LDBENCH_WORKERS": "0", "LDBENCH_IMAGE": "", "LDBENCH_PYTHON": "3.13"}


def test_duckdb_and_datafusion_get_their_service(aws, service):
    r = aws.run("deploy.sh", **service, LDBENCH_CPUS="8")
    assert r.returncode == 0, r.stderr
    script, files = _sent(aws)
    assert set(files) == {"service/_service.py", "service/worker.py", "service/service.json", "service.yaml"}
    assert (aws.config / "coordinator-url").read_text() == "http://10.0.0.1:8080\n" and len(aws.running()) == 1
    d = yaml.safe_load(files["service.yaml"])
    pod = d["spec"]["template"]["spec"]
    [c] = pod["containers"]
    assert re.fullmatch(r"docker\.io/library/python@sha256:[0-9a-f]{64}", c["image"])
    # the private address, and nothing that opens it to others
    assert c["command"] == ["python3", "-I", "-S", "/service/_service.py", "10.0.0.1", "8080", "/data"]
    assert c["resources"]["limits"] == {"memory": "26Gi"} and pod["hostNetwork"] is True
    assert pod["securityContext"]["runAsNonRoot"] and c["securityContext"]["readOnlyRootFilesystem"]
    volumes = {v["name"]: v for v in pod["volumes"]}
    assert volumes["service"]["secret"]["secretName"] == "ldbench-service" and volumes["data"]["emptyDir"] == {}
    assert "create secret generic ldbench-service --from-file=service" in script and "configmap" not in script
    assert (aws.config / "deployment.yaml").read_text() == files["service.yaml"]   # published: without the token
    assert "service.json" not in files["service.yaml"] and "trap 'rm -rf \"$dir\"' EXIT" in script
    assert subprocess.run(["bash", "-n"], input=script, text=True, check=False).returncode == 0


def test_the_engine_before_is_gone_before_the_next_one_starts(aws, service):
    aws.run("deploy.sh", LDBENCH_WORKERS="0")
    assert aws.run("restart.sh", **service).returncode == 0
    script = _sent(aws)[0]
    assert script.index("remove deployment/trino-coordinator daemonset/trino-worker deployment/ldbench-service "
                        "secret/ldbench-service") < script.index("kubectl apply")
    assert aws.run("restart.sh", LDBENCH_WORKERS="0", LDBENCH_ENGINE="trino").returncode == 0
    script = _sent(aws)[0]
    assert script.index("remove deployment/ldbench-service secret/ldbench-service") < script.index("kubectl apply")
    assert "--cascade=foreground" in script and len(aws.running()) == 1


@pytest.mark.parametrize("env, message", [
    ({"LDBENCH_WORKERS": "1"}, "must be 0"), ({"LDBENCH_PYTHON": "3.9"}, "no image for"), ({"LDBENCH_PYTHON": ""}, "no image"),
    ({"LDBENCH_ENGINE": "x; id"}, "do not know the engine")])
def test_a_service_that_cannot_run_there_is_refused(aws, service, env, message):
    r = aws.run("deploy.sh", **{**service, **env})
    assert r.returncode != 0 and message in r.stderr and aws.state["sent"] == []


def test_every_python_that_ldbench_runs_on_has_an_image():
    text = (SCRIPTS / "common.sh").read_text()
    assert re.findall(r"^  (3\.\d+)\) digest=[0-9a-f]{64} ;;$", text, re.MULTILINE) == ["3.11", "3.12", "3.13", "3.14"]


@pytest.mark.parametrize("env,message", [
    ({"LDBENCH_RUN_ID": ""}, "LDBENCH_RUN_ID"), ({"LDBENCH_RUN_ID": "a,b*"}, "LDBENCH_RUN_ID"),
    ({"LDBENCH_EXPIRES_AT": "tomorrow"}, "LDBENCH_EXPIRES_AT"), ({"LDBENCH_EXPIRES_AT": _utc(60)}, "5 minutes")])
def test_nothing_is_launched_without_an_id_and_an_end(aws, env, message):
    for script in ("deploy.sh", "loadgen.sh"):
        r = aws.run(script, "start", **env)
        assert r.returncode != 0 and message in r.stderr
    assert aws.state["instances"] == []


@pytest.mark.parametrize("env", [
    {"LDBENCH_IMAGE": 'x"; touch pwned; "'}, {"LDBENCH_MEMORY": "24g}"}, {"LDBENCH_CPUS": "$(id)"}])
def test_odd_values_do_not_reach_the_servers(aws, env):
    r = aws.run("deploy.sh", **env)
    assert r.returncode != 0 and "error: " in r.stderr and aws.state["sent"] == []


def test_static_keys_do_not_leave_the_load_generator(aws):
    (aws.config / "catalog" / "iceberg.properties").write_text("s3.aws-secret-key=long-lived-secret\n")
    r = aws.run("deploy.sh")
    assert r.returncode != 0 and "LDBENCH_S3_ENGINE_CREDENTIALS=chain" in r.stderr
    assert "long-lived-secret" not in r.stderr + r.stdout + aws.file.read_text()


def test_failed_setup_fails_the_deploy(aws):
    aws.set(setup="Failed")
    r = aws.run("deploy.sh")
    assert r.returncode != 0 and "the log of the setup" in r.stderr


def test_teardown_and_verify_see_only_their_run(aws):
    aws.run("loadgen.sh", "start")   # runs the teardown itself, so it must survive it
    aws.add(run_id="other", role="cluster", expires_at=_utc(60))
    aws.run("deploy.sh")
    assert aws.run("verify.sh").returncode != 0
    assert aws.run("teardown.sh").returncode == 0
    assert aws.running() == ["i-1", "i-2"]   # the load generator and the other run
    assert aws.run("verify.sh").returncode == 0 and aws.run("teardown.sh").returncode == 0
    aws.run("loadgen.sh", "stop")
    assert aws.running() == ["i-2"]


def test_one_set_of_servers_at_a_time(aws):
    """The teardown of the run before gets some time; then the start is refused."""
    aws.add(run_id="other", role="cluster", expires_at=_utc(600))
    r = aws.run("loadgen.sh", "start")
    assert r.returncode == 1 and "still servers of other" in r.stderr and aws.calls("run-instances") == []
    aws.set(calls=[], fail=["describe-instances"])   # no answer does not mean no servers
    assert aws.run("loadgen.sh", "start").returncode != 0 and aws.calls("run-instances") == []
    aws.set(fail=[])
    # the other teardown ends while this one waits: the fake's `sleep` does it
    (aws.bin / "sleep").write_text(f"#!/bin/sh\nsed -i 's/\"state\": \"running\"/\"state\": \"terminated\"/' {aws.file}\n")
    aws.add(name="somebody else's")
    r = aws.run("loadgen.sh", "start")
    assert r.returncode == 0 and "waiting for the servers of other" in r.stderr and aws.running() == ["i-2", "i-3"]


def test_verify_does_not_believe_a_failed_question(aws):
    for command in ("describe-instances", "describe-volumes"):
        aws.set(fail=[command])
        assert aws.run("verify.sh").returncode != 0
    aws.set(fail=["describe-instances"])
    assert aws.run("teardown.sh").returncode != 0 and aws.run("sweep.sh").returncode != 0
    tags = {"ldbench:run-id": RUN, "ldbench:role": "cluster", "ldbench:deployment": "a1"}
    aws.set(fail=[], volumes=[{"id": "vol-1", "tags": tags}])
    assert "vol-1" in aws.run("verify.sh").stderr
    assert "vol-1" in aws.run("verify.sh", LDBENCH_DEPLOYMENT_ID="a1").stderr
    other = aws.run("verify.sh", LDBENCH_DEPLOYMENT_ID="b2")   # says that it looked at one deployment only
    assert other.returncode == 0 and f"deployment b2 of run {RUN}" in other.stdout
    assert f"deployment b2 of run {RUN}" in aws.run("teardown.sh", LDBENCH_DEPLOYMENT_ID="b2").stdout


def test_sweep_takes_only_what_has_expired(aws):
    aws.add(run_id="a", role="cluster", expires_at=_utc(-60))
    aws.add(run_id="b", role="loadgen", expires_at=_utc(-60))
    aws.add(run_id="c", role="cluster", expires_at=_utc(600))
    aws.add(name="somebody else's")
    assert aws.run("sweep.sh").returncode == 0
    assert aws.running() == ["i-3", "i-4"]
    aws.add(run_id="d", role="cluster")
    aws.add(run_id="e", role="cluster", expires_at="1 year ago")
    r = aws.run("sweep.sh")
    assert r.returncode != 0 and "i-5" in r.stderr and "i-6" in r.stderr
    assert aws.running() == ["i-3", "i-4", "i-5", "i-6"]


def test_sweep_goes_on_after_a_server_it_cannot_terminate(aws):
    for run in "abc":
        aws.add(run_id=run, role="cluster", expires_at=_utc(-60))
    aws.set(protected=["i-2"])
    assert aws.run("sweep.sh").returncode != 0 and aws.running() == ["i-2"]


def test_a_run_id_is_used_once(aws):
    assert aws.run("deploy.sh").returncode == 0
    r = aws.run("deploy.sh")   # e.g. somebody else who copied the same id
    assert r.returncode != 0 and "already has servers" in r.stderr
    assert len(aws.running()) == 3 and len(aws.state["sent"]) == 1
    aws.add(run_id=RUN, role="cluster", node="coordinator", expires_at=_utc(600))   # both launched at once
    r = aws.run("restart.sh")
    assert r.returncode != 0 and "several coordinator" in r.stderr and len(aws.state["sent"]) == 1


@pytest.fixture
def cluster(aws, monkeypatch):
    """The cluster of profile.yaml, as the reviewed profile `aws`, with the settings of the load generator."""
    cluster = yaml.safe_load((SCRIPTS / "profile.yaml").read_text())["cluster"]
    folder = aws.where / "profiles" / "clusters"
    folder.mkdir(parents=True)
    (folder / "aws.yaml").write_text(yaml.safe_dump({"name": "aws", "cluster": cluster}))
    monkeypatch.chdir(SCRIPTS.parents[1])
    monkeypatch.setattr(command_cluster, "RETRY_PAUSE", 0)
    monkeypatch.setenv("LDBENCH_HOME", str(aws.where / "home"))
    monkeypatch.setenv("LDBENCH_PROFILES_DIR", str(aws.where / "profiles"))
    monkeypatch.setenv("LDBENCH_DEPLOYMENT_ID", "from0outside")
    for k, v in aws.env.items():
        monkeypatch.setenv(k, v)
    command_cluster.profiles.clusters.cache_clear()
    yield cluster
    command_cluster.profiles.clusters.cache_clear()
    command_cluster._deployments.clear()


def test_a_refused_deploy_leaves_the_servers_of_the_other_run(aws, cluster):
    assert aws.run("deploy.sh", LDBENCH_DEPLOYMENT_ID="a1").returncode == 0   # somebody else, with the same run id
    with command_cluster.guard([cluster]):
        with pytest.raises(RuntimeError, match="deploy command failed"):
            command_cluster.start(cluster, aws.env, "a")
        [d] = command_cluster.finish()
    assert d["teardown"]["status"] == "ok" and len(aws.running()) == 3
    assert aws.run("teardown.sh").returncode == 0 and aws.running() == []   # by hand: the whole run


def test_two_deployments_with_one_run_id_do_not_meet(aws, cluster):
    """Launched at the same moment, so neither deploy saw the other's servers."""
    with command_cluster.guard([cluster]):
        d = command_cluster.start(cluster, aws.env, "a")
        assert d.id != "from0outside"
        assert {i["tags"]["ldbench:deployment"] for i in aws.state["instances"]} == {d.id}
        aws.add(run_id=RUN, role="cluster", node="coordinator", deployment="a1", expires_at=_utc(600))
        d.release()
        assert command_cluster.start(cluster, aws.env, "b") is d   # restarts its own Trino
        assert d.url() == "http://10.0.0.1:8080"
    assert d.status == "ok" and aws.running() == ["i-4"]


def test_cleanup_of_a_killed_run_leaves_a_live_one_with_the_same_run_id(aws, cluster, monkeypatch):
    dead = command_cluster.start(cluster, aws.env, "a")
    note = json.loads(dead._record.read_text())
    aws.add(run_id=RUN, role="cluster", node="coordinator", deployment="a1" * 8, expires_at=_utc(600))
    live = dead._record.with_name("live.json")
    live.write_text(json.dumps({**note, "env": {**note["env"], "LDBENCH_DEPLOYMENT_ID": "a1" * 8}}))
    dead._record.write_text(json.dumps({**note, "started": "gone"}))
    # what the shell of the cleanup has set does not matter
    for name, value in (("RUN_ID", "Not valid"), ("DEPLOYMENT_ID", "a1" * 8), ("EXPIRES_AT", "never")):
        monkeypatch.setenv(f"LDBENCH_{name}", value)
    assert command_cluster.cleanup()
    assert aws.running() == ["i-4"] and live.exists() and not dead._record.exists()


@pytest.mark.parametrize("break_it", [{"setup": "Failed"}, {"fail": ["send-command"]}, {"fail": ["run-instances"]}, {}])
def test_the_token_does_not_stay_on_the_load_generator(aws, tmp_path, break_it):
    temp = tmp_path / "tmp"
    temp.mkdir()
    aws.set(**break_it)
    r = aws.run("deploy.sh", TMPDIR=str(temp))
    assert (r.returncode != 0) == bool(break_it) and list(temp.iterdir()) == []


@pytest.fixture
def job(aws, tmp_path):
    """What a private GitHub install has where it calls `loadgen.sh run`, and a function that calls it."""
    where = tmp_path / "repo"
    (where / "profiles" / "clusters").mkdir(parents=True)
    (where / "profiles" / "clusters" / "small.yaml").write_text("name: small\n")
    shutil.copytree(SCRIPTS, where / "deploy" / "aws-ec2-k3s")
    (where / "request.json").write_text(json.dumps({"description": "$(touch pwned) `id` '\nJOB\n"}))
    aws.set(exit_codes=[None, None, "0"])

    def run(**env):
        return subprocess.run(["bash", "deploy/aws-ec2-k3s/loadgen.sh", "run", "request.json", "out"], cwd=where, env={
            **aws.env, "LAKEDIVE_IMAGE": "ghcr.io/lakedive/bench:v9", "LDBENCH_RAW_BUCKET": "acme-raw",
            "LDBENCH_WAREHOUSE_BUCKET": "acme-warehouse", "LDBENCH_RESULTS_BUCKET": "acme-results",
            "LDBENCH_CATALOG_URI": "http://catalog.example.com:8181/a b;$(id)", **env},
            text=True, capture_output=True, timeout=60, check=False)

    run.where = where
    return run


def test_a_request_runs_on_the_load_generator(aws, job, tmp_path):
    aws.run("loadgen.sh", "start")
    aws.add(run_id="other", role="loadgen", expires_at=_utc(600))
    r = job()
    assert r.returncode == 0, r.stderr
    [sent] = aws.calls("send-command")
    assert sent[sent.index("--instance-ids") + 1] == "i-1"
    assert (job.where / "out" / "log").read_text() == f"from s3://acme-results/ldbench-runs/{RUN}/out"
    assert "s3://acme-results/" in str(aws.state["calls"]) and "s3://acme-raw" not in str(aws.state["calls"])
    assert not (job.where / "pwned").exists()

    # the script that was sent, on a stand-in for the server
    [command] = aws.state["sent"][-1]
    server = tmp_path / "server"
    script = base64.b64decode(re.fullmatch(r"echo (\S+) \| base64 -d \| bash", command).group(1)).decode()
    fake = tmp_path / "server-bin"
    fake.mkdir()
    for name in ("cloud-init", "systemd-run", "docker"):
        (fake / name).write_text(f'#!/bin/bash\necho "{name} $*" >> {tmp_path}/server-calls\n'
                                 'case "$*" in *" run request.json "*) exit 3 ;; *" - s3://"*) cat ;; esac\n')
        (fake / name).chmod(0o755)
    env = {"PATH": f"{fake}:{aws.bin}:/usr/bin:/bin"}
    subprocess.run(["bash", "-c", script.replace("/ldbench", str(server))], env=env, check=True)
    assert json.loads((server / "request.json").read_text())["description"].startswith("$(touch pwned)")
    assert (server / "profiles" / "clusters" / "small.yaml").exists()
    assert os.access(server / "deploy" / "aws-ec2-k3s" / "deploy.sh", os.X_OK)
    settings = dict(line.split("=", 1) for line in (server / "env").read_text().splitlines())
    assert settings["LDBENCH_RUN_ID"] == RUN and settings["LDBENCH_NO_BUILDS"] == "1"
    assert settings["LDBENCH_EXPIRES_AT"] == aws.env["LDBENCH_EXPIRES_AT"], "no Trino server outlives the run"
    assert "acme-results" not in str(settings)
    assert settings["LDBENCH_CATALOG_URI"] == "http://catalog.example.com:8181/a b;$(id)"
    assert not any("AWS_ACCESS" in k or "SECRET" in k or "TOKEN" in k for k in settings)
    ran = subprocess.run(["bash", "-c", (server / "run.sh").read_text().replace("/ldbench", str(server))], env=env,
                         text=True, capture_output=True, check=True)
    assert ran.stdout.strip() == "3", "the exit code of ldbench is what is stored"
    calls = (tmp_path / "server-calls").read_text().splitlines()
    assert (server / "run.sh").read_text().count(f"s3://acme-results/ldbench-runs/{RUN}/") == 2
    assert "request run request.json" in calls[-3] and "--recursive" in calls[-2] and "/exit-code" in calls[-1]


def test_a_failed_request_fails_the_job_after_its_results_are_here(aws, job):
    aws.run("loadgen.sh", "start")
    aws.set(exit_codes=[None, "3"])
    assert job().returncode == 3 and (job.where / "out" / "log").exists()


@pytest.mark.parametrize("code", ["", "256", "-1", "0; id", "x"])
def test_an_odd_exit_code_is_no_success(aws, job, code):
    aws.run("loadgen.sh", "start")
    aws.set(exit_codes=[code])
    r = job()
    assert r.returncode == 1 and "bad exit code" in r.stderr


@pytest.mark.parametrize(("env", "change", "message"), [
    ({"LAKEDIVE_IMAGE": "x\nRUN id"}, {}, "bad LAKEDIVE_IMAGE"), ({"LAKEDIVE_IMAGE": ""}, {}, "LAKEDIVE_IMAGE is not"),
    ({"LDBENCH_RESULTS_BUCKET": "a/$(id)"}, {}, "bad LDBENCH_RESULTS_BUCKET"),
    ({"LDBENCH_RESULTS_BUCKET": ""}, {}, "LDBENCH_RESULTS_BUCKET is not"),
    ({"LDBENCH_RESULTS_BUCKET": "acme-raw"}, {}, "bucket of its own"),
    ({"LDBENCH_RESULTS_BUCKET": "acme-warehouse"}, {}, "bucket of its own"), ({"LDBENCH_RUN_ID": "a*"}, {}, "bad LDBENCH_RUN_ID"),
    ({"LDBENCH_CATALOG_URI": "http://a\nLDBENCH_NO_BUILDS="}, {}, "bad LDBENCH_CATALOG_URI"),
    ({}, {"keys": 1}, "has results already"), ({}, {"fail": ["list-objects-v2"]}, ""),
    ({}, {"instances": []}, "exactly one load generator"), ({}, {"fail": ["describe-instances"]}, "")])
def test_nothing_is_sent_when_something_is_odd(aws, job, env, change, message):
    aws.run("loadgen.sh", "start")
    aws.set(**change)
    r = job(**env)
    assert r.returncode != 0 and message in r.stderr and aws.state["sent"] == []


def test_waiting_ends_with_the_load_generator_and_with_the_time(aws, job):
    aws.run("loadgen.sh", "start")
    aws.set(exit_codes=[None] * 50)
    r = job(LDBENCH_EXPIRES_AT=_utc(60))
    assert r.returncode == 1 and "less than 5 minutes" in r.stderr
    # terminated while ldbench ran: the fake's `sleep` does it
    (aws.bin / "sleep").write_text(f"#!/bin/sh\nsed -i 's/\"state\": \"running\"/\"state\": \"terminated\"/' {aws.file}\n")
    r = job()
    assert r.returncode == 1 and "is gone" in r.stderr


def test_a_failed_question_while_waiting_is_asked_again_after_a_pause(aws, job):
    """The fake's `sleep` counts the pauses; the question fails until the third."""
    aws.run("loadgen.sh", "start")
    aws.set(exit_codes=[None] * 3 + ["0"])
    broken, works = (f"sed -i 's/\"fail\": [^]]*]/\"fail\": [{what}]/' {aws.file}" for what in ('"describe-instances"', ""))
    pauses = aws.where / "pauses"
    (aws.bin / "sleep").write_text(f"#!/bin/sh\n[ $1 = 30 ] || exit 0\necho >> {pauses}\n"
                                   f"if [ $(wc -l < {pauses}) -lt 3 ]; then {broken}; else {works}; fi\n")
    assert job().returncode == 0
    assert pauses.read_text() == "\n" * 3


def test_profile_runs_the_scripts(aws, cluster):
    """The whole path: ldbench runs the commands of profile.yaml, and nothing is left when a teardown got stuck once."""
    command_cluster.check(cluster)
    env = {k: v for k, v in aws.env.items() if k != "LDBENCH_EXPIRES_AT"}
    aws.set(stuck=["i-2"])
    with command_cluster.guard([cluster]):
        d = command_cluster.start(cluster, env, "a")
        assert d.url() == "http://10.0.0.1:8080"
        d.release()
        assert command_cluster.start(cluster, env, "b") is d and len(aws.running()) == 3
    assert aws.running() == []
    assert d.record()["teardown"] == {"status": "ok", "verified": True, "attempts": [
        {"exit_code": 0, "verify_exit_code": 1}, {"exit_code": 0, "verify_exit_code": 0}]}


@pytest.mark.skipif(not shutil.which("shellcheck"), reason="needs shellcheck")
def test_shellcheck():
    names = sorted(p.name for p in SCRIPTS.glob("*.sh"))
    r = subprocess.run(["shellcheck", "-x", *names], cwd=SCRIPTS, text=True, capture_output=True, check=False)
    assert names and r.returncode == 0, r.stdout
    assert all(os.access(SCRIPTS / n, os.X_OK) for n in names if n != "common.sh")
