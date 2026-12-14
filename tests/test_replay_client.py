from ldbench import replay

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


def test_unknown_mode_is_rejected():
    for key in ("source_from", "client_tags_from"):
        try:
            _spec(**{key: "none"})
        except replay.ReplayError as e:
            assert key in str(e)
        else:
            raise AssertionError(key)
