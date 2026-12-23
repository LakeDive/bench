"""`lakedive-bench setup` against a fake GitLab: it creates what is missing and changes nothing that exists."""

from __future__ import annotations

import io
import tarfile
from urllib.parse import unquote

import yaml

from ldbench import onprem


class FakeGitLab:
    def __init__(self, project_exists: bool = False, files: dict[str, str] | None = None):
        self.project = {"id": 7, "web_url": "https://gitlab.example/data/bench", "default_branch": "main"} \
            if project_exists else None
        self.files = dict(files or {})
        self.labels: set[str] = set()
        self.variables: dict[str, dict] = {}
        self.schedules: list[dict] = []
        self.calls: list[tuple[str, str]] = []

    def req(self, method, path, ok404=False, json=None, params=None, **kw):
        path = unquote(path)
        self.calls.append((method, path))
        if path == "/projects/data/bench" and method == "GET":
            return self.project
        if path == "/namespaces/data":
            return {"id": 3}
        if path == "/projects" and method == "POST":
            assert json["namespace_id"] == 3 and json["path"] == "bench"
            self.project = {"id": 7, "web_url": "https://gitlab.example/data/bench", "default_branch": "main"}
            return self.project
        if path.startswith("/projects/7/repository/files/"):
            return {"x": 1} if path.removeprefix("/projects/7/repository/files/") in self.files else None
        if path == "/projects/7/repository/commits":
            for a in json["actions"]:
                assert a["action"] == "create"
                self.files[a["file_path"]] = a["content"]
            return {}
        if path == "/projects/7/labels":
            if method == "POST":
                self.labels.add(json["name"])
                return {}
            return [{"name": n} for n in self.labels]
        if path.startswith("/projects/7/variables"):
            key = path.rsplit("/", 1)[-1]
            if method == "GET":
                return self.variables.get(key)
            if method == "POST":
                self.variables[json["key"]] = json
            else:
                self.variables[key].update(json)
            return {}
        if path == "/projects/7/pipeline_schedules":
            if method == "POST":
                self.schedules.append({**json, "id": len(self.schedules) + 1, "vars": {}})
                return self.schedules[-1]
            return self.schedules
        if path.startswith("/projects/7/pipeline_schedules/"):
            sid = int(path.split("/")[4])
            self.schedules[sid - 1]["vars"][json["key"]] = json["value"]
            return {}
        raise AssertionError(f"unexpected {method} {path}")


def _run(monkeypatch, fake, **kw):
    monkeypatch.setattr(onprem.GitLab, "req", lambda self, *a, **k: fake.req(*a, **k))
    args = {"image": "registry.internal/lakedive/bench:v9", "site_url": "https://bench.example",
                "trino_url": "https://trino.example:8443", "progress": True}
    args.update(kw)
    return onprem.setup_gitlab("https://gitlab.example", "data/bench", "glpat-x", **args)


def test_setup_creates_project_files_labels_variables_and_schedule(monkeypatch):
    fake = FakeGitLab()
    done = _run(monkeypatch, fake)
    assert fake.project and "project data/bench" in done["created"]
    assert set(fake.files) == {".gitlab-ci.yml", ".gitlab/issue_templates/benchmark.md", "profiles/clusters/trino.yaml"}
    prof = yaml.safe_load(fake.files["profiles/clusters/trino.yaml"])
    assert prof["cluster"]["url"] == "https://trino.example:8443" and prof["cluster"]["password_env"] == "TRINO_PASSWORD"
    assert fake.labels == set(onprem.LABELS)
    assert fake.variables["LAKEDIVE_IMAGE"]["value"] == "registry.internal/lakedive/bench:v9"
    assert fake.variables["GITLAB_TOKEN"]["masked"] is True
    assert fake.variables["LDBENCH_PROGRESS_SERVER"]["value"] == "https://bench.example"
    assert [s["description"] for s in fake.schedules] == [onprem.BOT_SCHEDULE]
    assert done["todo"] and "TRINO_PASSWORD" in done["todo"][0]


def test_setup_again_keeps_files_and_updates_the_image(monkeypatch):
    fake = FakeGitLab(project_exists=True, files={".gitlab-ci.yml": "mine"})
    _run(monkeypatch, fake)
    _run(monkeypatch, fake, image="registry.internal/lakedive/bench:v10", trino_password="pw")
    assert fake.files[".gitlab-ci.yml"] == "mine"
    assert fake.variables["LAKEDIVE_IMAGE"]["value"] == "registry.internal/lakedive/bench:v10"
    assert fake.variables["TRINO_PASSWORD"]["masked"] is True
    assert len(fake.schedules) == 1
    assert ("POST", "/projects") not in fake.calls


def test_setup_with_a_token_login(monkeypatch):
    fake = FakeGitLab()
    done = _run(monkeypatch, fake, trino_login="token")
    cluster = yaml.safe_load(fake.files["profiles/clusters/trino.yaml"])["cluster"]
    assert cluster["token_env"] == "TRINO_TOKEN" and "password_env" not in cluster
    assert "TRINO_TOKEN" in done["todo"][0]
    fake.variables["TRINO_TOKEN"] = {"value": "t"}
    assert _run(monkeypatch, fake, trino_login="token")["todo"] == []


def test_setup_pages_adds_the_site_schedule(monkeypatch):
    fake = FakeGitLab(project_exists=True)
    _run(monkeypatch, fake, pages=True, progress=False)
    site = [s for s in fake.schedules if s["description"] == onprem.SITE_SCHEDULE]
    assert site and site[0]["vars"] == {"LAKEDIVE_JOB": "site"}
    assert "LDBENCH_PROGRESS_SERVER" not in fake.variables


def test_chart_and_compose_carry_this_release():
    from ldbench import __version__

    with tarfile.open(fileobj=io.BytesIO(onprem.chart_tgz())) as tar:
        chart = yaml.safe_load(tar.extractfile("lakedive-bench/Chart.yaml"))
    assert chart["version"] == chart["appVersion"] == __version__
    compose = yaml.safe_load(onprem.compose_file())
    assert compose["services"]["bench"]["command"] == ["serve"]
    assert f"ghcr.io/lakedive/bench:v{__version__}" in onprem.compose_file()


def test_results_repo_url_hides_nothing_but_encodes_the_token():
    assert onprem.results_repo_url("https://gitlab.example/", "data/bench", "a/b") == \
        "https://oauth2:a%2Fb@gitlab.example/data/bench.git"


def test_docs_use_this_release():
    """The install and upgrade docs name the image of this release (bump them with the version)."""
    from pathlib import Path

    from ldbench import __version__

    docs = Path(__file__).resolve().parents[1] / "docs"
    for name in ("install.md", "upgrade.md", "profiles.md"):
        text = (docs / name).read_text()
        assert f"ghcr.io/lakedive/bench:v{__version__}" in text, name
        assert "lakedive/bench:v0." not in text.replace(f"bench:v{__version__}", ""), name
