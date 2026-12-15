import pytest

from ldbench import replay
from ldbench import request as rq

ROW = {"query_id": "q1", "create_time": "2026-11-29T10:00:05Z", "user": "u", "source": "superset",
       "client_tags": ["a", "b"]}


def _spec(**extra) -> replay.ReplaySpec:
    return replay.ReplaySpec.from_dict({"source": {"table": "lake.audit.trino_events"}, "from": "2026-11-29T10:00:00Z",
                                        "to": "2026-11-29T10:30:00Z", **extra})


def test_source_and_client_tags_come_from_the_audit_table_by_default():
    ident = replay._job(ROW, "SELECT 1", "g", _spec()).identity
    assert (ident.user, ident.source, ident.client_tags) == ("u", "superset", ("a", "b"))


def test_ignore_leaves_source_and_client_tags_to_the_client():
    spec = _spec(source_from="ignore", client_tags_from="ignore")
    ident = replay._job(ROW, "SELECT 1", "g", spec).identity
    assert (ident.user, ident.source, ident.client_tags) == ("u", None, ())


def test_source_and_client_tags_are_chosen_separately():
    ident = replay._job(ROW, "SELECT 1", "g", _spec(client_tags_from="ignore")).identity
    assert (ident.source, ident.client_tags) == ("superset", ())


@pytest.mark.parametrize("key", ["source_from", "client_tags_from"])
def test_unknown_mode_is_rejected(key):
    with pytest.raises(replay.ReplayError, match=key):
        _spec(**{key: "none"})


def test_request_with_unknown_modes_is_rejected_when_it_comes_in():
    req = rq.validate(rq.Request(
        targets=["external"], profile="external-example", replay_table="lake.audit.trino_events",
        replay_from="2026-11-29T10:00:00Z", replay_to="2026-11-29T10:30:00Z",
        replay_source_from="bogus", replay_client_tags_from="none"))
    assert any("Replay source from must be audit or ignore, not `bogus`" in e for e in req.errors)
    assert any("Replay client tags from must be audit or ignore, not `none`" in e for e in req.errors)


def test_issue_form_fields_reach_the_run_config():
    body = ("### Replay audit table\n\nlake.audit.trino_events\n\n### Replay source from\n\nignore\n\n"
            "### Replay client tags from\n\naudit\n")
    req = rq.parse_issue(body)
    assert (req.replay_source_from, req.replay_client_tags_from) == ("ignore", "audit")
    section = rq.replay_section(req)
    assert (section["source_from"], section["client_tags_from"]) == ("ignore", "audit")
