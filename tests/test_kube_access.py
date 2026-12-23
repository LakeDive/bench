"""deploy/kubernetes/access: what the cluster admin applies, and what grant.sh does when a rule cannot be applied."""

import os
import subprocess
from pathlib import Path

import pytest
import yaml

ACCESS = Path(__file__).parent.parent / "deploy" / "kubernetes" / "access"

# answers the reads of grant.sh and keeps what it applies. The policy is the first line of more than a pipe holds
KUBECTL = """#!/usr/bin/env bash
echo "$*" >> "$LOG"
case "$*" in
  *api-resources*) [ -z "$OLD" ] && echo validatingadmissionpolicies.admissionregistration.k8s.io
                   yes other.admissionregistration.k8s.io | head -n 5000 ;;
  *"apply"*) cat "${@: -1}" >> "$LOG" 2>/dev/null || cat >> "$LOG" ;;
  *"create token"*) echo token ;;
  *"config view"*) echo eA== ;;
esac
"""


@pytest.fixture
def grant(tmp_path):
    (tmp_path / "kubectl").write_text(KUBECTL)
    (tmp_path / "kubectl").chmod(0o755)

    def run(*args, old=""):
        log = tmp_path / "log"
        log.write_text("")
        r = subprocess.run([str(ACCESS / "grant.sh"), "-n", "bench", "-o", str(tmp_path / "out"), *args], check=False,
                           capture_output=True, text=True,
                           env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "LOG": str(log), "OLD": old})
        return r, log.read_text()
    return run


def test_the_admission_policy_is_never_skipped_silently(grant):
    r, _ = grant()
    assert r.returncode == 0, r.stderr
    r, log = grant(old="1")   # a cluster without ValidatingAdmissionPolicy: nothing is created
    assert r.returncode != 0 and "--without-admission-policy" in r.stderr
    assert "create" not in log and "apply" not in log
    r, log = grant("--without-admission-policy", old="1")
    assert r.returncode == 0 and "create token" in log


def test_the_policy_is_applied_for_the_namespace(grant, tmp_path):
    for args in ((), ("--without-admission-policy",)):   # the option skips nothing the cluster can do
        r, log = grant(*args)
        assert r.returncode == 0, r.stderr
        assert "kind: ValidatingAdmissionPolicyBinding" in log and "metadata.name: bench}" in log


def test_egress_is_restricted_on_request(grant):
    assert "network-egress.yaml" not in grant()[1]
    r, log = grant("--restrict-egress", "--cpu", "4")
    assert r.returncode == 0 and "network-egress.yaml" in log and "kind: ResourceQuota" in log
    spec = yaml.safe_load((ACCESS / "network-egress.yaml").read_text())["spec"]
    assert spec["policyTypes"] == ["Egress"] and {"podSelector": {}} in spec["egress"][0]["to"]
    assert all(rule["to"] for rule in spec["egress"])   # a rule without `to` would allow everything


def test_the_policy_covers_what_the_role_may_create():
    policy, _ = yaml.safe_load_all((ACCESS / "policy.yaml").read_text())
    [rule] = policy["spec"]["matchConstraints"]["resourceRules"]
    assert set(rule["resources"]) == {"secrets", "pods", "services"} and rule["operations"] == ["CREATE", "UPDATE"]
    [services] = [v["expression"] for v in policy["spec"]["validations"] if "'services'" in v["expression"]]
    assert "object.spec.type == 'ClusterIP'" in services and "object.spec.externalIPs.size() == 0" in services
