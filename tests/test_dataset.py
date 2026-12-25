"""Unit tests for dataset loader memory validation."""

from __future__ import annotations

import pytest
from click.testing import CliRunner

from ldbench import dataset, stack
from ldbench.cli import main


@pytest.mark.parametrize("mem", ["4g", "6g", "8g", "8192m", "6Gi", "5120Mi"])
def test_small_loader_memory_is_refused(mem):
    with pytest.raises(ValueError, match=r"too small.*at least 9g"):
        dataset.check_loader_memory({"memory": mem})


@pytest.mark.parametrize("mem", ["9g", "10g", "10Gi", "10240m", "16GB"])
def test_sufficient_loader_memory_is_accepted(mem):
    dataset.check_loader_memory({"memory": mem})


def test_default_loader_memory_is_accepted():
    dataset.check_loader_memory(None)
    dataset.check_loader_memory({})


@pytest.mark.parametrize("bad", ["0g", "not-a-size", "", 0, "10ib", "10bi", "10bib"])
def test_invalid_loader_memory_is_refused(bad):
    with pytest.raises(ValueError, match="loader memory must be a size"):
        dataset.check_loader_memory({"memory": bad})


def test_empty_cluster_loader_memory_is_refused():
    with pytest.raises(ValueError, match="loader memory must be a size"):
        dataset.check_loader_memory(None, {"type": "kubernetes", "loader": {"memory": ""}})


def test_cli_dataset_build_refuses_empty_loader_memory(monkeypatch):
    monkeypatch.setattr(stack, "ensure_up", lambda: (_ for _ in ()).throw(AssertionError("stack started")))
    res = CliRunner().invoke(main, ["dataset", "build", "-b", "tpch", "--sf", "1", "--loader-memory", ""])
    assert res.exit_code == 1
    assert "loader memory must be a size" in res.output


def test_cluster_loader_memory_is_validated():
    with pytest.raises(ValueError, match=r"6Gi.*too small.*at least 9g"):
        dataset.check_loader_memory(None, {"type": "kubernetes", "loader": {"memory": "6Gi"}})
    dataset.check_loader_memory(None, {"type": "kubernetes", "loader": {"memory": "10Gi"}})


def test_dataset_build_fails_fast_on_small_loader_memory(monkeypatch):
    monkeypatch.setattr(stack, "ensure_up", lambda: (_ for _ in ()).throw(AssertionError("stack started")))
    with pytest.raises(ValueError, match=r"6g.*too small.*at least 9g"):
        dataset.build("tpch", "1", resources={"memory": "6g"})
    with pytest.raises(ValueError, match=r"4g.*too small.*at least 9g"):
        dataset.build_many("tpch", "1", ["unpartitioned"], resources={"memory": "4g"})


def test_cli_dataset_build_refuses_small_loader_memory(monkeypatch):
    monkeypatch.setattr(stack, "ensure_up", lambda: (_ for _ in ()).throw(AssertionError("stack started")))
    res = CliRunner().invoke(main, ["dataset", "build", "-b", "tpch", "--sf", "1", "--loader-memory", "6g"])
    assert res.exit_code == 1
    assert "6g" in res.output and "9g" in res.output
