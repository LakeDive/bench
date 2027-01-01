"""Benchmark definitions: tables, canonical queries, official answers, validated layouts.

Canonical queries are the official generator output (see scripts/generate-queries) and are
the source of truth. An engine whose ``sql_dialect`` is not Trino's gets them translated by SQLGlot. An engine
may override a query only through a file in ``benchmarks/<name>/overrides/<engine>/[sf<N>/]<query>.sql`` that
states its reason in a ``-- reason:`` header line; every override and translation is recorded in the results.
A file with a ``-- not supported: <why>`` line instead, and no SQL, says that the engine cannot answer the query
correctly in any form: the query is reported as an error with that text and never runs.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import cache
from importlib.metadata import EntryPoint, entry_points
from pathlib import Path

import sqlglot
import yaml
from sqlglot import exp
from sqlglot.optimizer.annotate_types import annotate_types
from sqlglot.optimizer.qualify import qualify

BENCH_DIR = Path(__file__).resolve().parent
CANONICAL_DIALECT = "trino"
GROUP = "ldbench.benchmarks"
_NAME = re.compile(r"[a-z][a-z0-9_-]{0,39}")   # used in paths and reports
_QUERY_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")   # single-segment query id (no slashes, no leading dot)


def _valid_query_id(qid: object, label: str) -> str:
    if not isinstance(qid, str) or ".." in qid or not _QUERY_ID.fullmatch(qid):
        raise ValueError(f"{label}: invalid query id {qid!r}")
    return qid


def _safe_relpath(root: Path, rel: object, label: str) -> Path:
    """Resolve `rel` under `root` and refuse absolute paths or any traversal/symlink outside `root`."""
    if not isinstance(rel, str) or not rel.strip():
        raise ValueError(f"{label}: path must be a non-empty relative string")
    p = Path(rel)
    if p.is_absolute():
        raise ValueError(f"{label}: path must be relative to the benchmark directory")
    root_res = root.resolve()
    target = (root_res / p).resolve()
    if not target.is_relative_to(root_res):
        raise ValueError(f"{label}: path escapes the benchmark directory")
    return target


@dataclass(frozen=True)
class TableLayout:
    partitioning: tuple[str, ...] = ()
    sorted_by: tuple[str, ...] = ()
    bloom_filter_columns: tuple[str, ...] = ()
    # maximum rows per Parquet row group when writing (Trino session property
    # parquet_writer_row_group_max_row_count); smaller row groups give min/max and bloom filters
    # something to skip
    row_group_rows: int | None = None
    analyze: bool = False   # ANALYZE this table after loading even if the layout does not analyze every table

    def as_dict(self) -> dict:
        return {k: (list(v) if isinstance(v, tuple) else v) for k, v in self.__dict__.items() if v}


@dataclass(frozen=True)
class Layout:
    name: str
    description: str
    validated: bool
    sources: tuple[dict, ...]
    analyze: bool
    tables: dict[str, TableLayout]
    basis: str = ""   # why a layout that is not a published setup exists

    def table(self, name: str) -> TableLayout:
        return self.tables.get(name, TableLayout())

    def as_dict(self) -> dict:
        return {
            "name": self.name, "description": " ".join(self.description.split()), "validated": self.validated,
            "basis": " ".join(self.basis.split()),
            "sources": list(self.sources), "analyze": self.analyze,
            "tables": {t: tl.as_dict() for t, tl in self.tables.items()},
        }


@dataclass(frozen=True)
class Query:
    id: str
    benchmark: str
    scale_factor: str
    canonical_sql: str
    sql: str
    override: dict | None = None
    translated: dict | None = None   # {"from", "to", "by"}: `sql` was translated from the canonical SQL
    statements: tuple[str, ...] = field(default=())
    # user the query runs as (None: the harness user). With access control the policy decides per user which row
    # filters and column masks apply, so one SQL file can run as several users (see `user_queries`).
    user: str | None = None
    # access control mode the query needs (e.g. "opa"); it is skipped by runs without it
    requires: str | None = None


def _split_statements(sql: str) -> tuple[str, ...]:
    body = "\n".join(line for line in sql.splitlines() if not line.lstrip().startswith("--"))
    parts = [p.strip() for p in re.split(r";\s*(?:\n|$)", body)]
    return tuple(p for p in parts if p)


class TranslationError(ValueError):
    """A canonical query that SQLGlot cannot express in an engine's dialect: it needs an override."""


class NotSupported(TranslationError):
    """An engine cannot answer the query in any form, as its override or its `access_rules` say."""


@cache
def _yaml(path: Path) -> dict:
    return yaml.safe_load(path.read_text())


def rule_kinds(rules: dict, user: str) -> set[str]:
    """What an engine must enforce for this user (`access_rules` in engines/base.py)."""
    ours = (rules.get("users") or {}).get(user) or {}
    kinds = {f"mask:{m['kind']}" for m in ((rules.get("column_masks") or {}).get(ours.get("column_masks")) or {}).values()}
    if row_filter := (rules.get("row_filters") or {}).get(ours.get("row_filter")):
        kinds.add("filter:column" if "column" in row_filter else
                  "filter:user-lookup" if row_filter.get("user_column") else "filter:lookup")
    return kinds


@cache
def column_types(benchmark: str) -> dict[str, dict[str, str]]:
    """Table -> column -> Trino type, from the benchmark's schema.yaml (or its dataset's schema.yaml)."""
    path = load(benchmark).schema_path()
    if not path.exists():
        return {}
    tables = yaml.safe_load(path.read_text())["tables"]
    return {t: dict(cols) for t, cols in tables.items()}


# Engines whose answers were compared with Trino's, expression by expression. What only some engines do is
# refused for these; other dialects may be right.
CHECKED = {"duckdb", "datafusion"}
# Their documentation says that greatest() and least() ignore a NULL. In Trino the result is NULL.
IGNORE_NULL = CHECKED | {"postgres", "redshift", "spark", "databricks"}


def _dialect_name(dialect: str) -> str:
    return type(sqlglot.Dialect.get_or_raise(dialect)).__name__.lower()


def _refuse_other_functions(tree: exp.Expression, dialect: str) -> None:
    """Functions that SQLGlot passes on by name although other engines answer something else."""
    name = _dialect_name(dialect)
    if name in IGNORE_NULL and tree.find(exp.Greatest, exp.Least):
        raise TranslationError("greatest and least with a NULL are NULL in Trino, elsewhere they ignore it")
    if name in CHECKED:
        if tree.find(exp.Repeat):
            raise TranslationError("repeat makes an array in Trino, elsewhere a text")
        if tree.find(exp.ArrayPosition):
            raise TranslationError("array_position of a value that is missing is 0 in Trino, elsewhere NULL")
        if any(o.args.get("with_ties") for o in tree.find_all(exp.LimitOptions)):
            raise TranslationError("FETCH FIRST ... WITH TIES would lose the ties")
    if name == "duckdb" and tree.find(exp.Corr):
        raise TranslationError("corr of a column that is always the same is NULL in Trino, elsewhere NaN")
    for f in tree.find_all(exp.RegexpReplace, exp.RegexpExtract, exp.SplitPart, exp.DateDiff, exp.Substring):
        new, start = f.args.get("replacement"), f.args.get("start")
        if isinstance(f, exp.RegexpReplace):
            if new is None or isinstance(new, exp.Literal) and not re.search(r"[$\\]", new.name):
                continue
            why = "the replacement of regexp_replace may refer to a group (`$1`), which dialects write differently"
        elif isinstance(f, exp.RegexpExtract):
            why = "regexp_extract without a match is NULL in Trino, elsewhere an empty text"
        elif isinstance(f, exp.SplitPart):
            why = "split_part after the last part is NULL in Trino, elsewhere an empty text"
        elif isinstance(f, exp.DateDiff):
            why = "date_diff counts complete units in Trino, elsewhere the boundaries between two dates"
        elif isinstance(start, exp.Literal) and re.fullmatch(r"0*[1-9]\d*", start.name):
            continue
        else:
            why = "substr that may start at 0 or before the text is empty in Trino, elsewhere not"
        raise TranslationError(why)


def _refuse_by_type(tree: exp.Expression, dialect: str, benchmark: str | None) -> None:
    """Operations that depend on the types of their operands:

    - `/` of two integers truncates in Trino, in many other dialects not. SQLGlot would add a cast that rounds. Where
      Trino itself has an override for that (TPC-DS answers assume exact division), truncating is wrong too, so only a
      person can say what the engine should run.
    - A cast of a DOUBLE to an integer rounds half up in Trino, in DuckDB half to even. A DECIMAL is rounded alike,
      so its casts are translated. What is left is TPC-DS q54, cast(revenue / 50 as int): DuckDB divides DECIMALs as
      DOUBLE, so a revenue of 125.00 gives 2 instead of 3. Only quotients of exactly n.5 differ. An engine that cuts a
      DECIMAL off says so in its dialect: ROUNDS_TO_INTEGER = False.
    - A difference of two dates is an interval in Trino, elsewhere a number of days.
    - A text of a DOUBLE or a TIMESTAMP looks different in every engine (Trino: 7.0E0), and VARCHAR(n) and
      CHAR(n) only shorten and fill up in some (not in the CHECKED ones).
      In DuckDB a DATE and an interval make a TIMESTAMP, so the text of such a date has a time.
    - sum() and avg() of a REAL are a REAL in Trino, elsewhere a DOUBLE. In DataFusion sqrt() and the like are
      a REAL, in Trino a DOUBLE.
    - INTERVAL '1' DAY is not INTERVAL '24' HOUR in DataFusion. Where a DECIMAL meets a DOUBLE or a REAL, in a
      comparison or the branches of a CASE, it makes a DECIMAL of both, with few digits after the point; Trino
      makes a DOUBLE or a REAL. A constant gets that type here."""
    target, name = sqlglot.Dialect.get_or_raise(dialect), _dialect_name(dialect)
    if name != "datafusion" and not any(isinstance(n, (exp.Div, exp.Sub, exp.Cast)) for n in tree.walk()):
        return
    schema = column_types(benchmark) if benchmark else {}
    constants = list(tree.find_all(exp.Literal))
    for i, n in enumerate(constants):
        n.meta["constant"] = i   # to find it in the copy
    typed = qualify(tree.copy(), schema=schema, dialect=CANONICAL_DIALECT, validate_qualify_columns=False)
    # SQLGlot takes 0.3 and the avg() of a DECIMAL for a DOUBLE; in Trino they are none
    exact = {exp.Literal: {"annotator": _type_of_literal}, exp.Avg: {"annotator": _type_of_avg}}
    metadata = {**sqlglot.Dialect.get_or_raise(CANONICAL_DIALECT).EXPRESSION_METADATA, **exact}
    typed = annotate_types(typed, schema=schema, dialect=CANONICAL_DIALECT,
                           expression_metadata=metadata if name in CHECKED else None)
    fractions = exp.DataType.NUMERIC_TYPES - exp.DataType.INTEGER_TYPES
    for n in typed.walk():
        sides = [side.type.this if side.type else None for side in (n.this, n.args.get("expression"))
                 if isinstance(side, exp.Expression)]
        text = f"`{n.sql(CANONICAL_DIALECT)[:100]}`"
        if isinstance(n, exp.Div) and not target.TYPED_DIVISION \
                and not any(t in fractions for t in sides):
            known = all(t in exp.DataType.INTEGER_TYPES for t in sides)
            raise TranslationError(f"{text} {'divides' if known else 'may divide'} integers, which truncates in Trino")
        # any DOUBLE in it, because SQLGlot takes DECIMAL * DOUBLE for a DECIMAL
        if _to_integer(n) and any(x.type and x.type.this in exp.DataType.FLOAT_TYPES for x in n.this.walk()):
            raise TranslationError(f"{text} makes a DOUBLE an integer, which rounds half up in Trino")
        if _to_integer(n) and not getattr(target, "ROUNDS_TO_INTEGER", True) and not isinstance(n.this, exp.Null) \
                and (n.this.type is None or n.this.type.this in {exp.DataType.Type.UNKNOWN, *fractions}):
            raise TranslationError(f"{text} may make a DECIMAL an integer, which rounds half up in Trino")
        if isinstance(n, exp.Sub) and all(t in exp.DataType.TEMPORAL_TYPES for t in sides):
            raise TranslationError(f"{text} is an interval in Trino, elsewhere a number of days")
        if name in CHECKED and isinstance(n, exp.Cast) and n.to.this in exp.DataType.TEXT_TYPES:
            if n.to.expressions or n.to.this == exp.DataType.Type.CHAR:
                raise TranslationError(f"{text} shortens the text or fills it up in Trino, elsewhere not")
            looks_different = {exp.DataType.Type.UNKNOWN, *exp.DataType.FLOAT_TYPES, *TIMESTAMPS}
            if not n.this.type or n.this.type.this in looks_different:
                raise TranslationError(f"{text} may be another text in Trino than elsewhere, e.g. 7.0E0")
            if name == "duckdb" and any(map(_becomes_timestamp, typed.find_all(exp.Interval, exp.DateAdd))):
                raise TranslationError(f"{text} may be the text of a TIMESTAMP in DuckDB, in Trino of a DATE")
        if name in CHECKED and _changes_real(n, name):
            raise TranslationError(f"{text} of a REAL has another type in Trino than elsewhere")
        if name == "datafusion" and isinstance(n, COMPARISONS) \
                and all(t == exp.DataType.Type.INTERVAL for t in sides):
            raise TranslationError(f"{text} compares intervals; a day is not 24 hours in DataFusion")
        for group in _with_one_type(n) if name == "datafusion" else []:
            kinds = set().union(*map(_floats, group))
            for x in group:
                if not kinds or _floats(x) or not _types(x) & fractions:
                    continue
                if "constant" not in x.meta or len(kinds) > 1:
                    raise TranslationError(
                        f"{text} makes a DOUBLE or REAL a DECIMAL in DataFusion, in Trino the other way")
                kind = "DOUBLE" if DOUBLE in kinds else "REAL"
                constants[x.meta["constant"]].replace(exp.cast(exp.Literal.string(x.name), kind))


DOUBLE = exp.DataType.Type.DOUBLE
COMPARISONS = (exp.EQ, exp.NEQ, exp.GT, exp.GTE, exp.LT, exp.LTE)
TIMESTAMPS = exp.DataType.TEMPORAL_TYPES - {exp.DataType.Type.DATE, exp.DataType.Type.DATE32}


def _type_of_literal(annotator, e: exp.Literal) -> exp.Expression:
    e.type = ("VARCHAR" if e.is_string else "DOUBLE" if "e" in e.name.lower() else
              "DECIMAL" if "." in e.name else "INT")
    return e


def _type_of_avg(annotator, e: exp.Avg) -> exp.Expression:
    e.type = "DECIMAL" if e.this.is_type(exp.DataType.Type.DECIMAL) and not _floats(e.this) else "DOUBLE"
    return e


def _floats(e: exp.Expression) -> set:
    """DOUBLE and FLOAT (that is REAL), if a value has or is made of them: SQLGlot takes DECIMAL * DOUBLE for
    a DECIMAL. What only decides which value it is does not count."""
    if isinstance(e, exp.Case):
        parts = [i.args["true"] for i in e.args["ifs"]] + [e.args.get("default")]
    elif isinstance(e, exp.If):
        parts = [e.args.get("true"), e.args.get("false")]
    elif isinstance(e, exp.Window):
        parts = [e.this]
    elif isinstance(e, (exp.Cast, exp.Column)):
        parts = []
    elif isinstance(e, exp.Query):
        parts = _returned(e)
    else:
        parts = e.iter_expressions()
    return (_types(e) & exp.DataType.FLOAT_TYPES).union(*(_floats(x) for x in parts if x))


def _types(e: exp.Expression) -> set:
    """The type of a value, with those of the elements of an array."""
    return {t.this for t in e.type.find_all(exp.DataType)} if e.type else set()


def _returned(e: exp.Expression) -> list[exp.Expression]:
    """The value, or what is in the first column of a query."""
    e = e.this if isinstance(e, (exp.All, exp.Any)) else e
    return [s.selects[0] for s in _selects(e)] if isinstance(e, exp.Query) else [e]


def _selects(query: exp.Expression) -> list[exp.Expression]:
    query = query.unnest()
    if isinstance(query, exp.SetOperation):
        return [*_selects(query.left), *_selects(query.right)]
    return [query]


def _changes_real(n: exp.Expression, name: str) -> bool:
    total = isinstance(n, (exp.Sum, exp.Avg))
    if not total and (name == "duckdb" or isinstance(n, exp.Cast) or not isinstance(n, exp.Func)
                      or _groups(n)):
        return False
    of_real = isinstance(n.this, exp.Expression) and _floats(n.this) == {exp.DataType.Type.FLOAT}
    return of_real and (total or n.is_type(DOUBLE))


def _becomes_timestamp(calculation: exp.Expression) -> bool:
    """Whether a date that DuckDB calculates can reach another part of the query: not one that is only
    compared in a WHERE or ON, or that is made a DATE again."""
    used = calculation.find_ancestor(exp.Where, exp.Having, exp.Join, exp.Cast, exp.Select, exp.Values)
    return not isinstance(used, (exp.Where, exp.Having, exp.Join)) and not (
        isinstance(used, exp.Cast) and used.is_type(exp.DataType.Type.DATE))


def _with_one_type(n: exp.Expression) -> list[list[exp.Expression]]:
    """The groups of values in `n` that an engine gives one type."""
    out = []
    for group in _groups(n):
        group = [v for x in group for v in _returned(x)]
        if all(isinstance(x, exp.Tuple) for x in group):
            out += zip(*(x.expressions for x in group))
        elif all(isinstance(x, exp.Array) for x in group):
            out.append([v for x in group for v in x.expressions])
        else:
            out.append(group)
    return out


def _groups(n: exp.Expression) -> list[list[exp.Expression]]:
    if isinstance(n, exp.SetOperation):
        return [list(column) for column in zip(*(s.selects for s in _selects(n)))]
    if isinstance(n, exp.Values):
        return [list(column) for column in zip(*(row.expressions or [row] for row in n.expressions))]
    if isinstance(n, (exp.Array, exp.Concat)):
        return [n.expressions]
    if isinstance(n, exp.ArrayConcat):
        return [[n.this, *n.expressions]]
    if isinstance(n, (exp.Lag, exp.Lead)):
        return [[n.this, *filter(None, [n.args.get("default")])]]
    if isinstance(n, exp.Case):
        return [[*(i.args["true"] for i in n.args["ifs"]), *filter(None, [n.args.get("default")])],
                *([[n.this, *(i.this for i in n.args["ifs"])]] if n.this else [])]
    if isinstance(n, exp.If):
        return [[x for x in (n.args.get("true"), n.args.get("false")) if x]]
    if isinstance(n, exp.In):
        return [[n.this, *n.expressions, *filter(None, [n.args.get("query")])]]
    if isinstance(n, exp.Between):
        return [[n.this, n.args["low"], n.args["high"]]]
    if isinstance(n, exp.Coalesce):
        return [[n.this, *n.expressions]]
    if isinstance(n, (*COMPARISONS, exp.NullSafeEQ, exp.NullSafeNEQ, exp.Nullif, exp.DPipe)):
        return [[n.this, n.expression]]
    return []


def _day_of_week(n: exp.Expression) -> exp.Expression:
    """EXTRACT(DOW ...) as day_of_week(...): Sunday is 7 in Trino, but 0 in what others call DOW."""
    if isinstance(n, exp.Extract) and n.name.upper() in ("DOW", "DAY_OF_WEEK"):
        return exp.DayOfWeekIso(this=n.expression)
    return n


def _to_integer(n: exp.Expression) -> bool:
    return isinstance(n, exp.Cast) and n.to.this in exp.DataType.INTEGER_TYPES


@cache
def translate(sql: str, dialect: str, benchmark: str | None = None) -> str:
    """Canonical SQL (read as Trino SQL) in another SQLGlot dialect; `benchmark` gives the types of its columns.

    Refuses (TranslationError, "write an override") what is known to change a query: statements and functions
    SQLGlot does not know, what it cannot express in the dialect, and what _refuse_other_functions and _refuse_by_type
    list. Other differences between engines are not seen here: the scale of a DECIMAL division or avg(), NaN,
    approx_percentile, the syntax of regular expressions, and what is an error in Trino but not elsewhere (an
    integer that overflows in DataFusion, a DECIMAL divided by 0 in DuckDB). Comparing the results is what
    finds them."""
    out = []
    for stmt in _split_statements(sql):
        try:
            tree = sqlglot.parse_one(stmt, read=CANONICAL_DIALECT)
            if isinstance(tree, exp.Command):
                raise TranslationError(f"SQLGlot does not parse `{stmt.split()[0]}` statements")
            if unknown := sorted({f.name.lower() for f in tree.find_all(exp.Anonymous)}):
                raise TranslationError(f"SQLGlot does not know the function {', '.join(unknown)}")
            if _dialect_name(dialect) in CHECKED:
                tree = tree.transform(_day_of_week)
            _refuse_other_functions(tree, dialect)
            _refuse_by_type(tree, dialect, benchmark)
            out.append(tree.sql(dialect=dialect, pretty=True, unsupported_level=sqlglot.ErrorLevel.RAISE))
        except (sqlglot.errors.SqlglotError, ValueError) as e:
            raise TranslationError(f"cannot translate to {dialect}, write an override: {str(e)[:500]}") from e
    return "".join(f"{s};\n\n" for s in out)


def format_sf(sf: float | str) -> str:
    f = float(sf)
    return str(int(f)) if f.is_integer() else str(f)


@dataclass(frozen=True)
class Benchmark:
    name: str
    title: str
    tables: tuple[str, ...]
    queries: tuple[str, ...]
    answers_sf: str | None
    answers_format: str | None
    default_layout: str
    layouts: dict[str, Layout]
    generator: dict
    supported_sf: tuple[str, ...] = ()
    answer_exceptions: dict | None = None
    staging: dict | None = None   # custom raw table DDL / load SELECT files
    subsets: dict | None = None   # named query subsets, e.g. "quick"
    # Trino settings every query of the benchmark needs (config / session / catalog, same shape as a variant),
    # applied to every target below the target's and variant's own settings; recorded in the results
    overrides: dict = field(default_factory=dict)
    # access control modes the benchmark has policies for, e.g. {"opa": {"engines": ["trino"], "policy": "..."}}
    access_control: dict = field(default_factory=dict)
    # query id -> {"sql": canonical query file, "user": ..., "requires": ...} for queries that run another file
    # as another user
    user_queries: dict = field(default_factory=dict)
    disclaimer: str = ""   # results notice shown in reports
    spec: str | None = None   # link to the specification or publication, shown on the site
    extra_tags: dict = field(default_factory=dict)   # query id -> tags the SQL does not show (see tags.py)
    root: Path | None = None   # directory with benchmark.yaml, queries/, ... (None: BENCH_DIR / name)
    dataset: str | None = None   # another benchmark whose tables, layouts and data this benchmark reuses
    builtin: bool = True   # True for benchmarks shipped in this repository, False for installed plugins

    @property
    def dir(self) -> Path:
        return self.root if self.root is not None else BENCH_DIR / self.name

    @property
    def dataset_name(self) -> str:
        """The benchmark whose dataset (tables, Iceberg schema, generator) this benchmark reads."""
        return self.dataset or self.name

    def schema_path(self) -> Path:
        """schema.yaml for this benchmark, falling back to the reused dataset's schema.yaml."""
        own = self.dir / "schema.yaml"
        if own.exists() or not self.dataset:
            return own
        return load(self.dataset_name).dir / "schema.yaml"

    def resolve_file(self, rel: str, label: str = "path") -> Path:
        """Resolve a relative path from benchmark.yaml inside this benchmark's directory."""
        return _safe_relpath(self.dir, rel, f"{self.name}: {label}")

    def descriptions(self) -> dict[str, str]:
        p = self.dir / "descriptions.yaml"
        if not p.exists():
            return {}
        try:
            data = yaml.safe_load(p.read_text())
        except (OSError, yaml.YAMLError) as e:
            raise ValueError(f"{self.name}: unreadable descriptions.yaml: {e}") from e
        if data is None:
            return {}
        if not isinstance(data, dict):
            raise ValueError(f"{self.name}: descriptions.yaml must be a mapping")  # noqa: TRY004
        return {str(k): str(v) for k, v in data.items() if v is not None}

    def scale_factors(self) -> list[str]:
        return list(self.supported_sf)

    def layout(self, name: str | None) -> Layout:
        name = name or self.default_layout
        if name not in self.layouts:
            raise ValueError(f"unknown layout {name!r} for {self.name}; available: {sorted(self.layouts)}")
        return self.layouts[name]

    def engine_overrides(self, engine: str) -> dict:
        """The settings of `overrides:`; they are Trino properties, so other engines get none."""
        return self.overrides if engine == "trino" else {}

    def _override_files(self, engine, sf: str, qid: str):
        """(directory the override belongs to, file, name to record), first match wins: the plugin's own directory,
        overrides/<engine>/, then the overrides written for the engine's dialect (overrides/trino/ for another
        engine that speaks Trino SQL)."""
        own = getattr(engine, "overrides_dir", None)
        dirs = [(engine.name, Path(own) / self.name, engine.name + ":")] if own else []
        dirs += [(n, self.dir / "overrides" / n, "") for n in dict.fromkeys((engine.name, engine.sql_dialect))]
        root_res = self.dir.resolve()
        for name, root, prefix in dirs:
            for cand in (root / f"sf{sf}" / f"{qid}.sql", root / f"{qid}.sql"):
                if not prefix and not cand.resolve().is_relative_to(root_res):
                    raise ValueError(f"{self.name}: override path for {qid!r} escapes the benchmark directory")
                if prefix:
                    shown = prefix + str(cand.relative_to(Path(own)))
                elif self.builtin:
                    shown = str(cand.relative_to(BENCH_DIR))
                else:
                    shown = f"{self.name}/{cand.relative_to(self.dir)}"
                yield name, cand, shown

    def query(self, qid: str, sf: str | float, engine: str | None = None) -> Query:
        """`engine`: the SQL this engine runs: its override, else the canonical SQL in the engine's dialect."""
        sf = format_sf(sf)
        if sf not in self.supported_sf:
            raise ValueError(f"{self.name} supports scale factors {list(self.supported_sf)}, not {sf}")
        uq = self.user_queries.get(qid) or {}
        qid_sql = _valid_query_id(uq.get("sql", qid), self.name)
        path = self.resolve_file(f"queries/sf{sf}/{qid_sql}.sql", f"query {qid_sql}")
        if not path.exists():
            path = self.resolve_file(f"queries/any/{qid_sql}.sql", f"query {qid_sql}")
        canonical = path.read_text()
        sql, override, translated = canonical, None, None
        if engine:
            from ..engines import get as get_engine

            plugin = get_engine(engine)
            if uq.get("requires"):
                self._check_rules(plugin, uq.get("user"), uq["requires"])
            for name, cand, shown in self._override_files(plugin, sf, qid_sql):
                if cand.exists():
                    sql = cand.read_text()
                    if why := re.findall(r"^--\s*not supported:\s*(.+)$", sql, re.MULTILINE):
                        if _split_statements(sql):
                            raise ValueError(f"override {shown} says `not supported` and must not have SQL")
                        raise NotSupported(f"not supported by {name}: {' '.join(why)}")
                    reason = re.findall(r"^--\s*reason:\s*(.+)$", sql, re.MULTILINE)
                    if not reason:
                        raise ValueError(f"override {shown} must state a '-- reason:' header")
                    override = {"engine": name, "file": shown, "reason": " ".join(reason)}
                    break
            else:
                if plugin.sql_dialect != CANONICAL_DIALECT:
                    sql = translate(canonical, plugin.sql_dialect, self.name)
                    translated = {"from": CANONICAL_DIALECT, "to": plugin.sql_dialect,
                                  "by": f"sqlglot {sqlglot.__version__}"}
        return Query(qid, self.name, sf, canonical, sql, override, translated, _split_statements(sql),
                     uq.get("user"), uq.get("requires"))

    def rules(self, family: str) -> dict | None:
        """The benchmark's access rules in neutral form (rules.yaml, see engines/base.py); None: it has none."""
        ours = (self.access_control.get(family) or {}).get("rules")
        return _yaml(self.resolve_file(ours, f"access_control.{family}.rules")) if ours else None

    def _check_rules(self, engine, user: str, family: str) -> None:
        """NotSupported when the user has a rule of a kind that the engine says it does not enforce."""
        enforced = getattr(engine, "access_rules", None)
        rules = self.rules(family) if enforced is not None else None
        if rules and (missing := sorted(rule_kinds(rules, user) - set(enforced))):
            raise NotSupported(f"not supported by {engine.name}: the access rules of {user} need {', '.join(missing)}")

    def queries_for(self, access_control: str | None) -> list[str]:
        """The benchmark's queries that can run with the given access control mode (None: no access control)."""
        return [q for q in self.queries if (self.user_queries.get(q) or {}).get("requires") in (None, access_control)]

    def answer_file(self, qid: str, sf: str | float) -> list[Path]:
        """Official answer files for a query (TPC-DS may have NULLS FIRST/LAST variants)."""
        if self.answers_sf is None or format_sf(sf) != self.answers_sf:
            return []
        adir = self.dir / "answers"
        if self.answers_format == "tpch":
            p = adir / f"{qid}.out"
            return [p] if p.exists() else []
        n = int(qid[1:])
        exact = adir / f"{n}.ans"
        if exact.exists():
            return [exact]
        return sorted(adir.glob(f"{n}_NULLS_*.ans"))


def builtin() -> list[str]:
    """Benchmarks shipped in this repository (the only ones requests and public publishing allow)."""
    return sorted(p.parent.name for p in BENCH_DIR.glob("*/benchmark.yaml"))


def is_builtin(name: str) -> bool:
    return bool(_NAME.fullmatch(name)) and (BENCH_DIR / name / "benchmark.yaml").is_file()


def _plugins(name: str | None = None) -> list[EntryPoint]:
    return sorted(entry_points(group=GROUP, **({"name": name} if name else {})), key=lambda ep: (ep.name, ep.value))


def origin(ep: EntryPoint) -> str:
    return f"{ep.dist.name} {ep.dist.version}" if ep.dist else ep.value


def _plugin_dir(name: str) -> tuple[Path, str]:
    found = _plugins(name) if _NAME.fullmatch(name) else []
    if not found:
        known = sorted({*builtin(), *(ep.name for ep in _plugins() if _NAME.fullmatch(ep.name))})
        raise ValueError(f"unknown benchmark {name!r}; available: {known}")
    if len(found) > 1:
        raise ValueError(f"benchmark {name!r} is announced by several packages: {', '.join(map(origin, found))}")
    ep = found[0]
    where = origin(ep)
    try:
        raw = ep.load()
        if callable(raw):
            raw = raw()
    except Exception as e:
        raise ValueError(f"benchmark {name!r} ({where}) cannot be loaded: {type(e).__name__}: {e}") from e
    try:
        root = Path(raw).resolve()
    except TypeError as e:
        raise ValueError(f"benchmark {name!r} ({where}) must expose a directory path, not {type(raw).__name__}") from e
    if not (root / "benchmark.yaml").is_file():
        raise ValueError(f"benchmark {name!r} ({where}) has no benchmark.yaml in {root}")
    return root, where


def _parse_layouts(name: str, raw_layouts: object, valid_tables: tuple[str, ...]) -> dict[str, Layout]:
    if not isinstance(raw_layouts, dict):
        raise ValueError(f"{name}: 'layouts' must be a mapping")  # noqa: TRY004
    layouts = {}
    for lname, ld in raw_layouts.items():
        if not isinstance(ld, dict):
            raise ValueError(f"{name}: layout {lname!r} must be a mapping")  # noqa: TRY004
        raw_tables = ld.get("tables") or {}
        if not isinstance(raw_tables, dict):
            raise ValueError(f"{name}: layout {lname!r} 'tables' must be a mapping")  # noqa: TRY004
        tables = {}
        for t, spec in raw_tables.items():
            if spec is not None and not isinstance(spec, dict):
                raise ValueError(f"{name}: layout {lname!r} table {t!r} must be a mapping")
            tables[t] = TableLayout(**{k: (v if isinstance(v, (str, int)) else tuple(v))
                                       for k, v in (spec or {}).items()})
        unknown = set(tables) - set(valid_tables)
        if unknown:
            raise ValueError(f"layout {lname} references unknown tables {unknown}")
        if not ld.get("validated") and not ld.get("basis"):
            raise ValueError(f"{name} layout {lname}: a layout that is not a published setup needs a 'basis'")
        sources = ld.get("sources") or []
        if not isinstance(sources, list):
            raise ValueError(f"{name}: layout {lname!r} 'sources' must be a list")  # noqa: TRY004
        layouts[lname] = Layout(lname, ld.get("description", ""), bool(ld.get("validated")),
                                tuple(sources), bool(ld.get("analyze", True)), tables,
                                ld.get("basis", ""))
    return layouts


def _load(name: str, seen: frozenset[str]) -> Benchmark:
    if is_builtin(name):
        root, is_built_in, where = BENCH_DIR / name, True, "built-in"
    else:
        root, where = _plugin_dir(name)
        is_built_in = False
    path = root / "benchmark.yaml"
    try:
        d = yaml.safe_load(path.read_text())
    except (OSError, yaml.YAMLError) as e:
        raise ValueError(f"benchmark {name!r} ({where}) has unreadable benchmark.yaml: {e}") from e
    if not isinstance(d, dict):
        raise ValueError(f"benchmark {name!r} ({where}) benchmark.yaml must be a mapping")  # noqa: TRY004
    if d.get("name") != name:
        raise ValueError(f"benchmark {name!r} ({where}) calls itself {d.get('name')!r}; "
                         "the entry point and benchmark.yaml need the same name")

    base: Benchmark | None = None
    dataset_ref = d.get("dataset")
    if dataset_ref is not None:
        if not isinstance(dataset_ref, str) or not dataset_ref.strip():
            raise ValueError(f"{name}: 'dataset' must name another benchmark")
        if dataset_ref in seen:
            raise ValueError(f"{name}: cyclic dataset reference ({dataset_ref!r})")
        try:
            base = _load(dataset_ref, seen | {dataset_ref})
        except ValueError as e:
            raise ValueError(f"{name}: dataset {dataset_ref!r} cannot be loaded: {e}") from e

    if not isinstance(d.get("title"), str) or not d["title"].strip():
        raise ValueError(f"{name}: benchmark.yaml must define 'title'")
    raw_queries = d.get("queries")
    if not isinstance(raw_queries, list) or not raw_queries:
        raise ValueError(f"{name}: benchmark.yaml must define a non-empty 'queries' list")
    base_queries = [_valid_query_id(q, f"{name}: queries") for q in raw_queries]

    if base is not None:
        if d.get("generator") is not None:
            raise ValueError(f"{name}: cannot define 'generator' when reusing dataset {base.dataset_name!r}")
        if d.get("staging") is not None:
            raise ValueError(f"{name}: cannot define 'staging' when reusing dataset {base.dataset_name!r}")
        raw_tables = d.get("tables")
        if raw_tables is not None:
            if not isinstance(raw_tables, list) or not all(isinstance(t, str) for t in raw_tables):
                raise ValueError(f"{name}: 'tables' must be a list of table names")
            tables = tuple(raw_tables)
        else:
            tables = base.tables
        if extra := set(tables) - set(base.tables):
            raise ValueError(f"{name}: tables {sorted(extra)} are not in dataset {base.dataset_name!r}")
        raw_sf = d.get("scale_factors")
        if raw_sf is not None:
            if not isinstance(raw_sf, list):
                raise ValueError(f"{name}: 'scale_factors' must be a list")
            supported_sf = tuple(format_sf(x) for x in raw_sf)
        else:
            supported_sf = base.supported_sf
        if extra_sf := set(supported_sf) - set(base.supported_sf):
            raise ValueError(f"{name}: scale factors {sorted(extra_sf)} are not in dataset {base.dataset_name!r}")
        raw_layouts = d.get("layouts")
        if raw_layouts is None:
            layouts = base.layouts
        elif isinstance(raw_layouts, list) and raw_layouts and all(isinstance(x, str) for x in raw_layouts):
            if unknown_lay := [x for x in raw_layouts if x not in base.layouts]:
                raise ValueError(f"{name}: layouts {unknown_lay} are not in dataset {base.dataset_name!r}")
            layouts = {x: base.layouts[x] for x in dict.fromkeys(raw_layouts)}
        else:
            raise ValueError(
                f"{name}: cannot define custom 'layouts' when reusing dataset {base.dataset_name!r}; "
                f"omit 'layouts' or list layout names from {sorted(base.layouts)}"
            )
        default_layout = d.get("default_layout") or (
            base.default_layout if base.default_layout in layouts else next(iter(layouts))
        )
        if not isinstance(default_layout, str) or default_layout not in layouts:
            raise ValueError(f"{name}: default_layout {default_layout!r} is not in layouts {sorted(layouts)}")
        generator = base.generator
        staging = base.staging
        dataset_name: str | None = base.dataset_name
    else:
        for req in ("tables", "scale_factors", "layouts", "default_layout"):
            if not d.get(req):
                raise ValueError(f"{name}: benchmark.yaml must define {req!r}")
        if not isinstance(d["tables"], list) or not all(isinstance(t, str) for t in d["tables"]):
            raise ValueError(f"{name}: 'tables' must be a list of table names")
        if not isinstance(d["scale_factors"], list):
            raise ValueError(f"{name}: 'scale_factors' must be a list")
        tables = tuple(d["tables"])
        supported_sf = tuple(format_sf(x) for x in d["scale_factors"])
        layouts = _parse_layouts(name, d["layouts"], tables)
        default_layout = d["default_layout"]
        if not isinstance(default_layout, str) or default_layout not in layouts:
            raise ValueError(f"{name}: default_layout {default_layout!r} is not in layouts {sorted(layouts)}")
        generator = d.get("generator") or {}
        if not isinstance(generator, dict):
            raise ValueError(f"{name}: 'generator' must be a mapping")
        staging = d.get("staging")
        if staging is not None:
            if not isinstance(staging, dict):
                raise ValueError(f"{name}: 'staging' must be a mapping")
            for key in ("ddl", "select"):
                if key in staging:
                    _safe_relpath(root, staging[key], f"{name}: staging.{key}")
        dataset_name = None

    answers = d.get("answers") or {}
    if not isinstance(answers, dict):
        raise ValueError(f"{name}: 'answers' must be a mapping")  # noqa: TRY004
    subsets = d.get("subsets") or {}
    if not isinstance(subsets, dict):
        raise ValueError(f"{name}: 'subsets' must be a mapping")  # noqa: TRY004
    overrides = d.get("overrides") or {}
    if not isinstance(overrides, dict):
        raise ValueError(f"{name}: 'overrides' must be a mapping")  # noqa: TRY004
    raw_tags = d.get("tags") or {}
    if not isinstance(raw_tags, dict) or not all(isinstance(v, list) for v in raw_tags.values()):
        raise ValueError(f"{name}: 'tags' must map query ids to lists of tag names")

    queries = list(base_queries)
    user_queries = {}
    raw_uq = d.get("user_queries") or []
    if not isinstance(raw_uq, list):
        raise ValueError(f"{name}: 'user_queries' must be a list")  # noqa: TRY004
    # user_queries: [{queries: [j05, ...], users: [bench_exists, ...], requires: opa}] adds j05_exists, ...: the
    # canonical query j05 run as user bench_exists ("bench_" is dropped from the id)
    for group in raw_uq:
        if not isinstance(group, dict):
            raise ValueError(f"{name}: each user_queries entry must be a mapping")  # noqa: TRY004
        for base_q in group.get("queries") or []:
            if base_q not in base_queries:
                raise ValueError(f"{name}: user_queries references unknown query {base_q}")
            for user in group.get("users") or []:
                qid = _valid_query_id(f"{base_q}_{str(user).removeprefix('bench_')}", f"{name}: user_queries")
                user_queries[qid] = {"sql": base_q, "user": user, "requires": group.get("requires")}
                queries.append(qid)
    access = d.get("access_control") or {}
    if not isinstance(access, dict):
        raise ValueError(f"{name}: 'access_control' must be a mapping")  # noqa: TRY004
    for mode, cfg in access.items():
        if not isinstance(cfg, dict):
            raise ValueError(f"{name}: access_control.{mode} must be a mapping")  # noqa: TRY004
        for key in ("policy", "rules"):
            if cfg.get(key) is not None:
                _safe_relpath(root, cfg[key], f"{name}: access_control.{mode}.{key}")
    for group in user_queries.values():
        if group["requires"] and group["requires"] not in access:
            raise ValueError(f"{name}: queries require access control {group['requires']!r} without a policy for it")
    return Benchmark(
        name=d["name"], title=d["title"], tables=tables, queries=tuple(queries),
        answers_sf=format_sf(answers["scale_factor"]) if answers else None,
        answers_format=answers.get("format"), default_layout=default_layout, layouts=layouts,
        generator=generator,
        supported_sf=supported_sf,
        answer_exceptions=answers.get("exceptions"),
        staging=staging,
        subsets=subsets,
        overrides=dict(overrides),
        access_control=dict(access),
        user_queries=user_queries,
        disclaimer=" ".join(str(d.get("disclaimer") or "").split()),
        spec=d.get("spec"),
        extra_tags={str(k): list(v) for k, v in raw_tags.items()},
        root=None if is_built_in else root,
        dataset=dataset_name,
        builtin=is_built_in,
    )


@cache
def load(name: str) -> Benchmark:
    return _load(name, frozenset({name}))


def clear_cache() -> None:
    """Drop cached benchmark definitions and column types (used after plugins change in tests)."""
    from .. import tags

    load.cache_clear()
    column_types.cache_clear()
    tags.query_tags.cache_clear()


def available() -> list[str]:
    """Built-in benchmarks plus loadable plugin benchmarks (broken plugins are skipped here; see listing())."""
    built = set(builtin())
    names = set(built)
    for ep in _plugins():
        if ep.name in built or not _NAME.fullmatch(ep.name):
            continue
        try:
            load(ep.name)
            names.add(ep.name)
        except (ValueError, KeyError, TypeError, AttributeError, OSError):
            continue
    return sorted(names)


def listing() -> list[dict]:
    """Every built-in benchmark and every announced plugin, also those that cannot be used (`error` says why)."""
    built = set(builtin())
    out = []
    entries = [(n, "built-in", None) for n in sorted(built)] + [
        (ep.name, origin(ep),
         "ignored: the name of a built-in benchmark" if ep.name in built else
         None if _NAME.fullmatch(ep.name) else "ignored: not a valid benchmark name")
        for ep in _plugins()
    ]
    for name, where, ignored in entries:
        row: dict = {"name": name, "origin": where, "error": ignored}
        if not ignored:
            try:
                b = load(name)
                row.update(title=b.title, queries=len(b.queries), scale_factors=b.scale_factors(),
                           dataset=b.dataset)
            except (ValueError, KeyError, TypeError, AttributeError, OSError) as e:
                row["error"] = str(e)
        out.append(row)
    return out


def result_metadata(bench: Benchmark, scale_factor: str, layouts: Sequence[str],
                    queries: Sequence[str] | None = None) -> dict:
    """The `benchmark` section of result.json. Plugin benchmarks also record their descriptions, tags and
    disclaimer so reports and private sites build on machines where the plugin package is not installed."""
    meta: dict = {
        "name": bench.name,
        "title": bench.title,
        "scale_factor": scale_factor,
        "layout": ", ".join(layouts),
        "layouts": list(layouts),
    }
    if not bench.builtin:
        from .. import tags

        meta["plugin"] = True
        if bench.dataset:
            meta["dataset"] = bench.dataset_name
        if bench.disclaimer:
            meta["disclaimer"] = bench.disclaimer
        if bench.spec:
            meta["spec"] = bench.spec
        meta["tables"] = list(bench.tables)
        qids = list(queries) if queries is not None else list(bench.queries)
        descs = bench.descriptions()
        recorded_descs = {q: str(descs[q]) for q in qids if descs.get(q)}
        if recorded_descs:
            meta["descriptions"] = recorded_descs
        recorded_tags = {}
        for q in qids:
            try:
                qtags = list(tags.query_tags(bench.name, q))
                if qtags:
                    recorded_tags[q] = qtags
            except (ValueError, KeyError, OSError):
                pass
        if recorded_tags:
            meta["query_tags"] = recorded_tags
    return meta
