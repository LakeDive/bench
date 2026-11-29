"""Query tags: what kind of work a query does, so runs can select the same kind of query from every benchmark
(`queries: tag:window`, `bencholap queries --tag window`).

Most tags are derived from the SQL (sqlglot syntax tree), so they stay correct when queries change; a benchmark can
add tags the SQL does not show (benchmark.yaml `tags: {q19: [point-lookup]}`), and queries that run as a user of an
access control policy get `authorization`.
"""

from __future__ import annotations

import logging
import re
from functools import cache

import sqlglot
from sqlglot import exp

# tag -> what it means (also the order in listings)
TAGS: dict[str, str] = {
    "aggregation": "aggregate functions (sum, count, avg, ...)",
    "group-by": "GROUP BY",
    "grouping-sets": "ROLLUP, CUBE or GROUPING SETS",
    "distinct": "SELECT DISTINCT or an aggregate over DISTINCT values",
    "window": "window functions (OVER)",
    "filter": "WHERE / HAVING conditions beyond join conditions",
    "point-lookup": "a few rows from a large table by key",
    "top-n": "ORDER BY with LIMIT",
    "join": "at least one join",
    "many-joins": "at least 8 joins",
    "outer-join": "LEFT, RIGHT or FULL OUTER JOIN",
    "semi-join": "EXISTS or IN sub-query",
    "anti-join": "NOT EXISTS or NOT IN sub-query",
    "subquery": "scalar or correlated sub-query",
    "cte": "WITH",
    "cte-reuse": "a common table expression read more than once",
    "recursive": "WITH RECURSIVE",
    "set-operation": "UNION, INTERSECT or EXCEPT",
    "string-match": "LIKE or regular expressions",
    "unnest": "UNNEST (lateral explode)",
    "metadata": "information_schema, SHOW or system tables",
    "authorization": "row filters or column masks of an access control policy",
    "wide-table": "a table with very many columns",
    "many-tables": "very many tables in one query or listing",
}

MANY_JOINS = 8
logging.getLogger("sqlglot").setLevel(logging.ERROR)   # SHOW statements are parsed as commands, which is fine


def _nodes(tree: exp.Expression, kind) -> list:
    return list(tree.find_all(kind))


def _is_join_condition(e: exp.Expression) -> bool:
    return isinstance(e, exp.EQ) and isinstance(e.left, exp.Column) and isinstance(e.right, exp.Column)


def _conditions(e: exp.Expression | None) -> list[exp.Expression]:
    if e is None:
        return []
    if isinstance(e, exp.And):
        return _conditions(e.left) + _conditions(e.right)
    if isinstance(e, exp.Paren):
        return _conditions(e.this)
    return [e]


def classify(sql: str) -> set[str]:
    """Tags derived from the SQL of a query (all its statements)."""
    tags: set[str] = set()
    body = "\n".join(ln for ln in sql.splitlines() if not ln.lstrip().startswith("--"))
    if re.search(r"^\s*(SHOW|DESCRIBE)\b", body, re.IGNORECASE | re.MULTILINE) or \
            re.search(r"\binformation_schema\.|\bsystem\.(jdbc|metadata|runtime)\.", body, re.IGNORECASE):
        tags.add("metadata")
    for stmt in [s for s in re.split(r";\s*(?:\n|$)", body) if s.strip()]:
        try:
            tree = sqlglot.parse_one(stmt, read="trino")
        except sqlglot.errors.ParseError:
            continue
        if tree is None:
            continue
        tags |= _classify_tree(tree)
    return tags


def _classify_tree(tree: exp.Expression) -> set[str]:
    tags: set[str] = set()
    if _nodes(tree, exp.AggFunc):
        tags.add("aggregation")
    if any(g.expressions or g.args.get("rollup") or g.args.get("cube") or g.args.get("grouping_sets")
           for g in _nodes(tree, exp.Group)):
        tags.add("group-by")
    if _nodes(tree, exp.Rollup) or _nodes(tree, exp.Cube) or _nodes(tree, exp.GroupingSets) or \
            any(g.args.get("rollup") or g.args.get("cube") or g.args.get("grouping_sets") for g in _nodes(tree, exp.Group)):
        tags.add("grouping-sets")
    if any(s.args.get("distinct") for s in _nodes(tree, exp.Select)) or _nodes(tree, exp.Distinct):
        tags.add("distinct")
    if _nodes(tree, exp.Window):
        tags.add("window")
    joins = _nodes(tree, exp.Join)
    if joins:
        tags.add("join")
    if len(joins) >= MANY_JOINS:
        tags.add("many-joins")
    if any(j.args.get("side") in ("LEFT", "RIGHT", "FULL") for j in joins):
        tags.add("outer-join")
    for e in _nodes(tree, exp.Exists):
        tags.add("anti-join" if isinstance(e.parent, exp.Not) else "semi-join")
    for e in _nodes(tree, exp.In):
        if e.args.get("query"):
            tags.add("anti-join" if isinstance(e.parent, exp.Not) else "semi-join")
    for sq in _nodes(tree, exp.Subquery):
        # a sub-query used as a value (not a FROM / JOIN source)
        if not isinstance(sq.parent, (exp.From, exp.Join, exp.Union, exp.Intersect, exp.Except, exp.In, exp.Exists)):
            tags.add("subquery")
    with_ = tree.find(exp.With)
    if with_ is not None:
        tags.add("cte")
        if with_.args.get("recursive"):
            tags.add("recursive")
        names = [c.alias_or_name for c in _nodes(tree, exp.CTE)]
        for name in names:
            refs = [t for t in _nodes(tree, exp.Table) if t.name == name]
            own = [t for t in refs if any(isinstance(a, exp.CTE) and a.alias_or_name == name
                                          for a in _ancestors(t))]  # recursive self references
            if len(refs) - len(own) > 1:
                tags.add("cte-reuse")
    recursive = bool(with_ is not None and with_.args.get("recursive"))
    for op in _nodes(tree, exp.Union) + _nodes(tree, exp.Intersect) + _nodes(tree, exp.Except):
        # the UNION ALL of a recursive CTE (base and step) is the recursion, not a set operation
        if not (recursive and isinstance(op, exp.Union) and isinstance(op.parent, exp.CTE)):
            tags.add("set-operation")
    regexp = (exp.RegexpLike, exp.RegexpExtract, exp.RegexpReplace, exp.RegexpSplit)
    if _nodes(tree, exp.Like) or _nodes(tree, exp.ILike) or any(_nodes(tree, k) for k in regexp) or \
            any("regexp" in (f.name or "").lower() for f in _nodes(tree, exp.Anonymous)):
        tags.add("string-match")
    if _nodes(tree, exp.Unnest):
        tags.add("unnest")
    for sel in _nodes(tree, exp.Select):
        conds = _conditions((sel.args.get("where") or exp.Where()).this) + \
            _conditions((sel.args.get("having") or exp.Having()).this)
        if any(not _is_join_condition(c) for c in conds):
            tags.add("filter")
        if sel.args.get("order") and sel.args.get("limit"):
            tags.add("top-n")
    return tags


def _ancestors(e: exp.Expression):
    p = e.parent
    while p is not None:
        yield p
        p = p.parent


@cache
def query_tags(benchmark: str, qid: str) -> tuple[str, ...]:
    """Tags of one query of a benchmark, in the order of TAGS."""
    from . import benchmarks

    b = benchmarks.load(benchmark)
    sf = b.scale_factors()[0]
    q = b.query(qid, sf)
    tags = classify(q.canonical_sql)
    tags |= set((b.extra_tags or {}).get(qid, []))
    uq = b.user_queries.get(qid)
    if uq:
        tags |= set((b.extra_tags or {}).get(uq["sql"], []))
        if uq.get("requires"):
            tags.add("authorization")
    unknown = tags - set(TAGS)
    if unknown:
        raise ValueError(f"{benchmark} {qid}: unknown tags {sorted(unknown)}; known: {', '.join(TAGS)}")
    return tuple(t for t in TAGS if t in tags)


def tagged(benchmark: str, tag: str) -> list[str]:
    from . import benchmarks

    if tag not in TAGS:
        raise ValueError(f"unknown tag {tag!r}; known: {', '.join(TAGS)}")
    return [q for q in benchmarks.load(benchmark).queries if tag in query_tags(benchmark, q)]
