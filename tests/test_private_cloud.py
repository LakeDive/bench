"""Temporary servers for a request of a private GitHub install: who and what may start them, with which rights, and that
the job which removes them always runs. The scripts themselves: test_aws_example.py. Nothing here ran on AWS."""

from __future__ import annotations

import json
import os
import re
import subprocess

import pytest
import yaml
from click.testing import CliRunner

from ldbench import private_site, profiles
from ldbench.cli import main

IDS = {"GITHUB_REPOSITORY_ID": "1296269", "GITHUB_RUN_ID": "9876543210", "GITHUB_RUN_ATTEMPT": "2"}
LIMITS = {"LDBENCH_CLOUD_MAX_WORKERS": "4", "LDBENCH_CLOUD_MAX_HOURS": "5"}


def _init(out, *args):
    return CliRunner().invoke(main, ["init-onprem", "--provider", "github", "--profile", "small", "--image",
                                     "ghcr.io/lakedive/bench:v9.9.9", "--out", str(out), *args])


@pytest.fixture
def repo(tmp_path):
    res = _init(tmp_path / "repo", "--aws")
    assert res.exit_code == 0, res.output
    yield tmp_path / "repo"
    profiles.clusters.cache_clear()


@pytest.fixture
def flows(repo):
    return {p.name: yaml.safe_load(p.read_text()) for p in (repo / ".github" / "workflows").iterdir()}


@pytest.fixture
def decide(repo, tmp_path):
    """`ldbench private-cloud` for a request, with a changed profile, environment or request: (exit code, outputs,
    message)."""
    path = repo / "profiles" / "clusters" / "small.yaml"
    available = path.read_text().replace("status: planned", "status: available")

    def run(profile=lambda text: text, env=None, **change):
        path.write_text(profile(available))
        profiles.clusters.cache_clear()
        out = tmp_path / "output"
        out.unlink(missing_ok=True)
        (tmp_path / "request.json").write_text(json.dumps({
            "targets": ["484"], "benchmark": "tpch", "scale_factor": 100, "profile": "small", "preset": "quick", **change}))
        res = CliRunner().invoke(main, ["private-cloud", str(tmp_path / "request.json")], env={
            **IDS, **LIMITS, "LDBENCH_OWN_PROFILES": "1", "LDBENCH_PROFILES_DIR": str(repo / "profiles"),
            "GITHUB_OUTPUT": str(out), **(env or {})})
        text = out.read_text() if out.exists() else ""
        return res.exit_code, dict(line.split("=", 1) for line in text.splitlines()), res.output

    return run


def test_the_run_id_comes_from_github_and_nothing_else(decide):
    """The teardown removes every server with this id, so no request may choose it, and no two attempts share it."""
    expected = {"run_id": "gh-1296269-9876543210-2", "minutes": "345"}
    assert decide()[:2] == (0, expected)
    assert decide(env={"LDBENCH_RUN_ID": "mine", "LDBENCH_DEPLOYMENT_ID": "x"}, description="gh-1-1-1",
                  requested_by="gh-1-1-1", issue=7)[:2] == (0, expected)
    others = [decide(env={k: "77"})[1]["run_id"] for k in IDS]
    assert len({*others, expected["run_id"]}) == 4
    from ldbench.command_cluster import _RUN_ID

    longest = decide(env=dict.fromkeys(IDS, "9" * 18))[1]["run_id"]
    assert _RUN_ID.fullmatch(longest)


@pytest.mark.parametrize("key", sorted(IDS))
@pytest.mark.parametrize("value", ["", "0", "1-2", "a", "1\n2", "*"])
def test_no_servers_without_an_id_of_their_own(decide, key, value):
    code, out, _ = decide(env={key: value})
    assert code == 1 and out == {}


@pytest.mark.parametrize(("change", "message"), [
    ({"env": {"LDBENCH_CLOUD_MAX_WORKERS": "3"}}, "limit is 3"),
    ({"env": {"LDBENCH_CLOUD_MAX_HOURS": "4"}}, "limit of 4 hours"),
    ({"env": {"LDBENCH_CLOUD_MAX_HOURS": "nan"}}, "limit"),
    ({"env": {"LDBENCH_CLOUD_MAX_WORKERS": ""}}, "must be set"), ({"env": {"LDBENCH_CLOUD_MAX_HOURS": ""}}, "must be set"),
    ({"profile": lambda t: re.sub(r"  max_lifetime.*\n", "", t)}, "limit of 5 hours"),   # the default is 6 hours
    ({"profile": lambda t: t.replace("  workers: 4\n", "  workers: 1\n  loader: {workers: 9}\n")}, "9 workers"),
    ({"profile": lambda t: re.sub(r"  verify_teardown.*\n", "", t)}, "does not start and remove"),
    ({"profile": lambda t: t.replace("aws-ec2-k3s/teardown.sh", "aws-ec2-k3s/../x.sh")}, "does not start and remove"),
    ({"profile": lambda t: t.replace("aws-ec2-k3s/restart.sh", "aws-ec2-k3s/x.sh")}, "does not start and remove"),
    ({"profile": lambda t: t.replace("type: command", "type: external\n  url: http://a")}, ""),
    ({"profile": lambda t: t.replace("status: available", "status: planned")}, ""),
    ({"targets": ["pr:1"]}, ""), ({"targets": ["484", "branch:master"]}, ""),
    ({"auto_approved": True}, ""), ({"profile_name": "gh-standard"}, "")])
def test_what_never_gets_servers(decide, change, message):
    if name := change.pop("profile_name", None):
        path_change = {"profile": lambda t: t.replace("name: small", f"name: {name}")}
        change = path_change
    code, out, text = decide(**change)
    assert code == 1 and out == {} and message in text


def test_a_new_install_starts_nothing_before_somebody_says_so(repo):
    profile = yaml.safe_load((repo / "profiles" / "clusters" / "small.yaml").read_text())
    assert (profile["name"], profile["status"], profile["cluster"]["type"]) == ("small", "planned", "command")
    assert not profile.get("auto_approve")


def test_the_scripts_are_in_the_repository(repo):
    cluster = yaml.safe_load((repo / "profiles" / "clusters" / "small.yaml").read_text())["cluster"]
    for key in ("deploy", "restart", "teardown", "verify_teardown"):
        assert os.access(repo / cluster[key], os.X_OK)
    text = "".join(p.read_text() for p in (repo / ".github" / "workflows").iterdir())
    for path in re.findall(r"deploy/aws-ec2-k3s/[a-z]+\.sh", text):
        assert os.access(repo / path, os.X_OK)


def test_no_login_of_an_existing_trino_is_left_in_the_workflow(repo):
    assert "TRINO_" not in (repo / ".github" / "workflows" / "benchmark.yml").read_text()


def test_rights_of_each_job(flows):
    jobs = flows["benchmark.yml"]["jobs"]
    read, login = {"contents": "read"}, {"contents": "read", "id-token": "write"}
    assert flows["benchmark.yml"]["permissions"] == flows["cloud-sweep.yml"]["permissions"] == {}
    assert {n: j["permissions"] for n, j in jobs.items()} == {
        "check": read, "run": login, "teardown": login, "publish": {"contents": "write"}, "site": read}
    assert flows["request.yml"]["jobs"]["run"]["permissions"] == {"contents": "write", "id-token": "write"}

    def roles(job):
        return [s["with"]["role-to-assume"] for s in job["steps"] if "role-to-assume" in s.get("with", {})]

    # the job that starts servers and the ones that remove them have different roles; the check has none
    assert roles(jobs["check"]) == [] and roles(jobs["run"]) == ["${{ vars.LDBENCH_AWS_ROLE }}"]
    for job in (jobs["teardown"], flows["cloud-sweep.yml"]["jobs"]["sweep"]):
        assert roles(job) == ["${{ vars.LDBENCH_AWS_CLEANUP_ROLE }}"]
    for name in ("check", "run", "teardown"):
        assert "secrets." not in json.dumps(jobs[name]), "no stored key"
    assert "secrets." not in json.dumps(flows["cloud-sweep.yml"])
    for flow in flows.values():
        for job in flow["jobs"].values():
            for step in job.get("steps", []):
                assert "${{" not in step.get("run", "")
                assert re.fullmatch(r"(actions/[a-z-]+|aws-actions/configure-aws-credentials)@v\d+", step.get("uses", "actions/x@v1"))


def test_the_teardown_always_runs_and_the_check_comes_first(flows):
    jobs = flows["benchmark.yml"]["jobs"]
    assert jobs["run"]["needs"] == "check" and "if" not in jobs["run"]
    assert jobs["run"]["concurrency"] == {"group": "ldbench-cloud", "queue": "max", "cancel-in-progress": False}, \
        "one at a time, and a waiting request is not cancelled by the next one"
    assert jobs["run"]["timeout-minutes"] <= 360
    down = jobs["teardown"]
    assert down["if"] == "always() && needs.check.outputs.run_id != ''" and set(down["needs"]) == {"check", "run"}
    for name in ("run", "teardown"):
        assert jobs[name]["env"]["LDBENCH_RUN_ID"] == "${{ needs.check.outputs.run_id }}"
    assert "schedule" in flows["cloud-sweep.yml"][True]


def test_the_run_form_works_as_it_opens(flows, decide, tmp_path):
    """Actions -> benchmark -> Run workflow, with nothing changed but the description."""
    form = flows["benchmark.yml"][True]["workflow_dispatch"]["inputs"]
    [step] = [s for s in flows["benchmark.yml"]["jobs"]["check"]["steps"] if s.get("id") == "request"]
    given = {f"${{{{ inputs.{k} }}}}": str(v.get("default", "x")) for k, v in form.items()}
    env = {k: given.get(v, "" if v == "${{ inputs.request }}" else v) for k, v in step["env"].items()}
    assert decide()[0] == 0   # makes the profile available
    assert not any("${{" in v for v in env.values())
    res = CliRunner().invoke(main, ["request", "from-inputs", "--out", str(tmp_path / "request")], env={
        **env, "LDBENCH_OWN_PROFILES": "1", "LDBENCH_PROFILES_DIR": str(tmp_path / "repo" / "profiles")})
    assert res.exit_code == 0, res.output
    profile = yaml.safe_load((tmp_path / "repo" / "profiles" / "clusters" / "small.yaml").read_text())
    offered = [int(o) for o in form["scale_factor"]["options"]]
    assert all(factors == offered for factors in profile["scale_factors"].values())


def _step(flows, job, name):
    [step] = [s for s in flows["benchmark.yml"]["jobs"][job]["steps"] if s.get("name") == name]
    return step["run"]


def test_only_a_private_repository_at_its_default_branch_with_a_cleanup_role_and_a_results_bucket(flows):
    script = _step(flows, "check", "The repository must be private and complete")
    good = {"PRIVATE": "true", "REVIEWED": "true", "CLEANUP": "arn:aws:iam::111122223333:role/cleanup",
            "RESULTS": "acme-results", "RAW": "acme-raw", "WAREHOUSE": "acme-warehouse"}
    bad = [{"PRIVATE": ""}, {"PRIVATE": "false"}, {"REVIEWED": ""}, {"REVIEWED": "false"}, {"CLEANUP": ""},
           {"RESULTS": ""}, {"RESULTS": "acme-raw"}, {"RESULTS": "acme-warehouse"}]
    for env in (good, *({**good, **change} for change in bad)):
        r = subprocess.run(["bash", "-ec", script], env={**os.environ, **env}, check=False, capture_output=True)
        assert (r.returncode == 0) is (env == good), env


def test_a_repeated_job_does_not_use_an_old_id(flows):
    """`Re-run failed jobs` keeps the outputs of the check of the earlier attempt."""
    script = _step(flows, "run", "The run id must be of this attempt")
    for attempt, ok in (("2", True), ("3", False)):
        r = subprocess.run(["bash", "-ec", script], check=False, capture_output=True, env={
            **os.environ, **IDS, "GITHUB_RUN_ATTEMPT": attempt, "LDBENCH_RUN_ID": "gh-1296269-9876543210-2"})
        assert (r.returncode == 0) is ok


@pytest.mark.parametrize(("failures", "ok", "calls"), [(0, True, 3), (1, True, 6), (9, False, 9)])
def test_the_teardown_does_every_step_and_tries_again(flows, tmp_path, failures, ok, calls):
    """A load generator that cannot be stopped must not save the Trino servers."""
    where = tmp_path / "deploy" / "aws-ec2-k3s"
    where.mkdir(parents=True)
    log = tmp_path / "log"
    for name in ("loadgen.sh", "teardown.sh", "verify.sh"):
        fail = f'[ "$(grep -c loadgen {log})" -gt {failures} ]' if name == "loadgen.sh" else "true"
        (where / name).write_text(f'#!/bin/bash\necho "{name} $*" >> {log}\n{fail}\n')
        (where / name).chmod(0o755)
    (tmp_path / "sleep").write_text("#!/bin/sh\n")
    (tmp_path / "sleep").chmod(0o755)
    r = subprocess.run(["bash", "-eo", "pipefail", "-c", _step(flows, "teardown", "Remove the servers")], cwd=tmp_path,
                       env={"PATH": f"{tmp_path}:{os.environ['PATH']}", "LDBENCH_RUN_ID": "x"}, check=False)
    lines = log.read_text().splitlines()
    assert (r.returncode == 0) is ok and len(lines) == calls
    assert lines[:3] == ["loadgen.sh stop", "teardown.sh ", "verify.sh "]


@pytest.mark.parametrize(("code", "written", "run_id"), [
    (0, "run_id=20261223T000000Z-abcdef\n", "20261223T000000Z-abcdef"), (3, "run_id=20261223T000000Z-abcdef\n",
                                                                         "20261223T000000Z-abcdef"),
    (0, "run_id=a b;$(id)\n", None), (0, "run_id=../../x\n", None), (1, None, None)])
def test_the_run_step_passes_on_the_exit_code_and_a_checked_id(flows, tmp_path, code, written, run_id):
    where = tmp_path / "deploy" / "aws-ec2-k3s"
    where.mkdir(parents=True)
    save = "mkdir out; cp written out/output" if written else "true"
    (tmp_path / "written").write_text(written or "")
    (where / "loadgen.sh").write_text(f'#!/bin/bash\necho "$1 $LDBENCH_EXPIRES_AT" >> calls\n[ "$1" = start ] || {{ {save}; exit {code}; }}\n')
    (where / "loadgen.sh").chmod(0o755)
    (tmp_path / "gh").write_text("")
    r = subprocess.run(["bash", "-eo", "pipefail", "-c", _step(flows, "run", "Run")], cwd=tmp_path, check=False, env={
        **os.environ, "REQUEST": '{"a": "$(id)"}', "MINUTES": "345", "GITHUB_OUTPUT": str(tmp_path / "gh")})
    assert r.returncode == code
    assert (tmp_path / "request.json").read_text() == '{"a": "$(id)"}'
    assert (tmp_path / "gh").read_text() == (f"run_id={run_id}\n" if run_id else "")
    assert re.fullmatch(r"start 20\S+Z\nrun 20\S+Z\n", (tmp_path / "calls").read_text())


@pytest.mark.parametrize("args", [["--aws", "--host", "https://trino.example.com"], ["--aws", "--kubernetes-namespace", "x"], [],
                                  ["--aws", "--image-registry", "registry.example.com"], ["--aws", "--provider", "gitlab"]])
def test_one_kind_of_cluster(tmp_path, args):
    assert _init(tmp_path / "repo", *args).exit_code != 0 and not (tmp_path / "repo").exists()


def test_other_installs_have_no_part_of_it(tmp_path):
    for i, args in enumerate((["--host", "https://trino.example.com"], ["--kubernetes-namespace", "bench"])):
        assert _init(tmp_path / str(i), *args).exit_code == 0
        files = [p for p in (tmp_path / str(i)).rglob("*") if p.is_file()]
        assert len(files) == 5 and "id-token" not in "".join(p.read_text() for p in files)
        assert "LDBENCH_AWS" not in "".join(p.read_text() for p in files)


def test_the_image_has_the_scripts():
    assert f"COPY {private_site.AWS_DIR} /opt/lakedive/aws-ec2-k3s" in \
        (private_site.REPO_ROOT / "Dockerfile").read_text()
