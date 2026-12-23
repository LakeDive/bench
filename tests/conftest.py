"""Fixtures of more than one test file."""

import subprocess
import sys
from pathlib import Path

import pytest

from ldbench import engines

PLUGIN = Path(__file__).parent / "plugins" / "acme-engine"


@pytest.fixture(scope="session")
def site_packages(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("plugin") / "site"
    subprocess.run(["uv", "pip", "install", "--quiet", "--no-deps", "--target", str(out), str(PLUGIN)], check=True)
    return out


@pytest.fixture
def acme(site_packages, monkeypatch):
    monkeypatch.syspath_prepend(str(site_packages))
    yield engines.get("acme")
    for name in [n for n in sys.modules if n.startswith("acme_engine")]:
        del sys.modules[name]
