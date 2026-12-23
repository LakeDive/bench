"""Plan records: the text, a hash that tells "plan changed", and the joins. How a plan is normalized is the
engine's business (normalize_plan)."""

from __future__ import annotations

from .engines.base import Engine
from .util import sha256_text


def plan_record(engine: Engine, text: str) -> dict:
    normalize, joins = getattr(engine, "normalize_plan", None), getattr(engine, "plan_joins", None)
    out = {"hash": sha256_text(normalize(text) if normalize else text)[:16], "text": text}
    if joins:
        out["joins"] = joins(text)
    if engine.name != "trino":
        out["engine"] = engine.name
    return out


def query_plan_hash(q: dict) -> str | None:
    """Hash of a result record's plan. Trino plans are hashed again from the text when it is available, so that old
    results follow the current normalization; other engines' plans keep the hash of the run (the plugin that wrote
    them need not be installed where the report is made)."""
    plan = q.get("plan") or {}
    if plan.get("text") and not plan.get("engine"):
        from .engines.trino.plans import normalize_plan

        return sha256_text(normalize_plan(plan["text"]))[:16]
    return plan.get("hash")
