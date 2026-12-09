"""Diagnose a wrong submission: name the most likely beginner error.

Evidence comes from two places, kept separate in the output:
  * execution  — the result difference (missing / extra rows, order, columns),
                 which is certain;
  * structure  — features of the student's query compared with the reference
                 (sqlglot AST), which make a cause likely.

The primary finding drives help and blame assignment in the learner model.
An LLM may later refine the diagnosis, but never replaces this layer: it is
deterministic, testable, and checked against execution.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

import sqlglot
import sqlglot.expressions as exp

from ..content.models import Dataset
from ..sandbox.base import QueryResult
from ..sandbox.oracle_rules import table_alias_as_violation
from .compare import Comparison
from .findings import ERROR_TO_FINDING, SPECS


@dataclass
class Finding:
    code: str
    kc: str | None
    clause: str
    evidence: str                    # execution | structure | error
    facts: dict = field(default_factory=dict)


@dataclass
class Diagnosis:
    findings: list[Finding] = field(default_factory=list)

    @property
    def primary(self) -> Finding | None:
        return self.findings[0] if self.findings else None

    def to_dict(self):
        return {"findings": [asdict(f) for f in self.findings],
                "primary": asdict(self.primary) if self.primary else None}


# ------------------------------------------------------------------ features

@dataclass
class Features:
    parsed: bool = False
    tables: list[str] = field(default_factory=list)
    aliases: dict = field(default_factory=dict)          # alias -> table
    joins: list[str] = field(default_factory=list)       # inner | left | right | full | cross | comma
    outer_on_extra: bool = False     # an outer join has a non-equi-join condition in ON
    outer_tables: set = field(default_factory=set)      # tables on the optional side of an outer join
    connected: bool = True           # all tables connected by equality predicates
    has_where: bool = False
    where_literals: list = field(default_factory=list)   # (column, string literal)
    where_cols: set = field(default_factory=set)
    has_group: bool = False
    group_cols: set = field(default_factory=set)
    has_having: bool = False
    aggs: list[str] = field(default_factory=list)        # COUNT(*), COUNT(col), SUM, ...
    has_distinct: bool = False
    has_order: bool = False
    has_subquery: bool = False
    null_equality: bool = False
    select_aliases: list[str] = field(default_factory=list)
    eq_pairs: list = field(default_factory=list)          # (alias, col, alias, col) equalities in ON/WHERE


def _agg_name(a: exp.AggFunc) -> str:
    n = a.key.upper()
    if isinstance(a, exp.Count):
        return "COUNT(*)" if isinstance(a.this, exp.Star) or a.this is None else "COUNT(col)"
    return n


def features(sql: str, dialect: str = "oracle") -> Features:
    f = Features()
    try:
        tree = sqlglot.parse_one(sql, read=dialect)
    except Exception:
        return f
    if tree is None:
        return f
    f.parsed = True
    sel = tree if isinstance(tree, exp.Select) else tree.find(exp.Select)
    f.has_subquery = any(True for _ in tree.find_all(exp.Subquery)) or (
        sel is not None and any(isinstance(n, exp.Select) and n is not sel for n in tree.find_all(exp.Select)))
    f.has_distinct = bool(sel and sel.args.get("distinct"))
    f.has_order = bool(tree.args.get("order") or (sel and sel.args.get("order")))
    if sel is None:
        return f

    for t in sel.find_all(exp.Table):
        if t.find_ancestor(exp.Subquery):
            continue
        f.tables.append(t.name.lower())
        f.aliases[(t.alias or t.name).lower()] = t.name.lower()

    from_ = sel.args.get("from_") or sel.args.get("from")
    joins = sel.args.get("joins") or []
    edges = []
    for j in joins:
        side = (j.args.get("side") or "").lower()
        kind = (j.args.get("kind") or "").lower()
        on = j.args.get("on")
        if side in ("left", "right", "full"):
            f.joins.append(side)
            tname = j.this.name.lower() if isinstance(j.this, exp.Table) else ""
            if side == "left":
                f.outer_tables.add((j.this.alias or tname).lower() if isinstance(j.this, exp.Table) else "")
            if on is not None:
                conds = list(on.flatten()) if isinstance(on, exp.And) else [on]
                if any(not (isinstance(c, exp.EQ) and isinstance(c.left, exp.Column) and isinstance(c.right, exp.Column))
                       for c in conds):
                    f.outer_on_extra = True
        elif kind == "cross":
            f.joins.append("cross")
        elif on is None and not j.args.get("using"):
            f.joins.append("comma")
        else:
            f.joins.append("inner")
        if on is not None:
            edges += _eq_edges(on)
            f.eq_pairs += _eq_pairs(on)
        if j.args.get("using"):
            edges.append(("*using*", "*using*"))

    where = sel.args.get("where")
    if where is not None:
        f.has_where = True
        edges += _eq_edges(where.this)
        f.eq_pairs += _eq_pairs(where.this)
        for c in where.find_all(exp.Column):
            if not c.find_ancestor(exp.Subquery):
                f.where_cols.add((c.table.lower(), c.name.lower()))
        for cmp in where.find_all(exp.EQ, exp.NEQ):
            if isinstance(cmp.right, exp.Null) or isinstance(cmp.left, exp.Null):
                f.null_equality = True
            col, lit = (cmp.left, cmp.right) if isinstance(cmp.left, exp.Column) else (cmp.right, cmp.left)
            if isinstance(col, exp.Column) and isinstance(lit, exp.Literal) and lit.is_string:
                f.where_literals.append((col.table.lower(), col.name.lower(), lit.this))
        for cmp in where.find_all(exp.EQ, exp.GT, exp.GTE, exp.LT, exp.LTE, exp.NEQ, exp.Is):
            pass

    f.connected = _connected(list(f.aliases), edges)

    group = sel.args.get("group")
    if group:
        f.has_group = True
        f.group_cols = {g.name.lower() if isinstance(g, exp.Column) else g.sql().lower()
                        for g in group.expressions}
    f.has_having = sel.args.get("having") is not None
    for e in sel.expressions:
        for a in e.find_all(exp.AggFunc):
            f.aggs.append(_agg_name(a))
        if isinstance(e, exp.Alias):
            f.select_aliases.append(e.alias.lower())
    return f


def _eq_edges(node) -> list[tuple[str, str]]:
    out = []
    for eq in node.find_all(exp.EQ):
        l, r = eq.left, eq.right
        if isinstance(l, exp.Column) and isinstance(r, exp.Column):
            out.append(((l.table or "?").lower(), (r.table or "?").lower()))
    return out


def _eq_pairs(node) -> list[tuple[str, str, str, str]]:
    out = []
    for eq in node.find_all(exp.EQ):
        if eq.find_ancestor(exp.Subquery):
            continue
        l, r = eq.left, eq.right
        if isinstance(l, exp.Column) and isinstance(r, exp.Column) and l.table and r.table:
            out.append((l.table.lower(), l.name.lower(), r.table.lower(), r.name.lower()))
    return out


def partial_key_joins(f: Features, dataset: Dataset) -> list[dict]:
    """Joins along a composite foreign key that equate only some of its columns
    (e.g. Inscription to GroupeCours on sigle alone, when the key is
    (sigle, no_groupe, code_session)): every row then pairs with several rows."""
    out = []
    eqs = set()
    for a1, c1, a2, c2 in f.eq_pairs:
        eqs.add((a1, c1, a2, c2))
        eqs.add((a2, c2, a1, c1))
    for t in dataset.tables:
        for fk in t.fks():
            if len(fk.columns) < 2:
                continue
            child, parent = t.name.lower(), fk.references.lower()
            for ca, ct in f.aliases.items():
                for pa, pt in f.aliases.items():
                    if ca == pa or ct != child or pt != parent:
                        continue
                    pairs = list(zip([c.lower() for c in fk.columns], [c.lower() for c in fk.ref_columns]))
                    linked = [c for c, rc in pairs if (ca, c, pa, rc) in eqs]
                    if 0 < len(linked) < len(pairs):
                        out.append({"child": t.name, "parent": fk.references,
                                    "joined_on": ", ".join(linked),
                                    "key_columns": ", ".join(fk.columns),
                                    "n_key_columns": len(pairs), "n_joined": len(linked)})
    return out


def _connected(nodes: list[str], edges) -> bool:
    if len(nodes) <= 1:
        return True
    if any(a == "*using*" for a, _ in edges):
        return True
    # unqualified equality between two columns: assume it links something
    unq = sum(1 for a, b in edges if a == "?" or b == "?")
    parent = {n: n for n in nodes}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for a, b in edges:
        if a in parent and b in parent:
            parent[find(a)] = find(b)
    groups = len({find(n) for n in nodes})
    return groups - unq <= 1


# ------------------------------------------------------------------ diagnosis

def _fmt_row(r) -> str:
    return "(" + ", ".join("NULL" if v is None else str(v) for v in r) + ")"


def _base_facts(cmp: Comparison | None) -> dict:
    if cmp is None:
        return {}
    return {
        "n_expected": cmp.n_expected_rows, "n_got": cmp.n_got_rows,
        "n_expected_cols": cmp.n_expected_cols, "n_got_cols": cmp.n_got_cols,
        "missing_example": _fmt_row(cmp.missing[0]) if cmp.missing else "",
        "extra_example": _fmt_row(cmp.extra[0]) if cmp.extra else "",
        "missing_rows": cmp.missing, "extra_rows": cmp.extra,
    }


def _finding(code: str, evidence: str, facts: dict, kc_fallback: str | None = None) -> Finding:
    s = SPECS[code]
    return Finding(code=code, kc=s.kc or kc_fallback, clause=s.clause, evidence=evidence, facts=facts)


def _text_values(ds: Dataset) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for t in ds.tables:
        for i, c in enumerate(t.columns):
            if c.type == "text":
                out.setdefault(c.name.lower(), set()).update(r[i] for r in t.rows if r[i] is not None)
    return out


def diagnose(student_sql: str, result: QueryResult, cmp: Comparison | None, reference_sql: str,
             dataset: Dataset, exercise_kcs: list[str], dialect: str = "oracle",
             reads_tables: bool = True) -> Diagnosis:
    d = Diagnosis()
    primary_kc = exercise_kcs[0] if exercise_kcs else None
    facts = _base_facts(cmp)

    if not result.ok:
        code = ERROR_TO_FINDING.get(result.error_category or "")
        if result.error_code == "ORA-00933" and table_alias_as_violation(student_sql, dialect):
            code = "table_alias_as"
        if code:
            d.findings.append(_finding(code, "error", {"error_code": result.error_code,
                                                       "error_message": result.error_message},
                                       primary_kc))
        return d
    if not reads_tables:
        d.findings.append(_finding("hardcoded_values", "structure", facts, primary_kc))
        return d
    if cmp is None or cmp.correct:
        return d

    s, r = features(student_sql, dialect), features(reference_sql, dialect)
    add = lambda code, ev="structure": d.findings.append(_finding(code, ev, facts, primary_kc))

    if cmp.reason == "column_count":
        schema_cols = {c.name.lower() for t in dataset.tables for c in t.columns}
        if cmp.n_got_cols < cmp.n_expected_cols and any(a in schema_cols for a in s.select_aliases):
            add("missing_comma")
        else:
            add("wrong_columns", "execution")
        return d

    if s.null_equality:
        add("null_equality")
    if cmp.n_got_rows > cmp.n_expected_rows:
        for pk in partial_key_joins(s, dataset)[:1]:
            d.findings.append(_finding("partial_key_join", "structure", {**facts, **pk}, primary_kc))
    if len(s.aliases) >= 2 and not s.connected and cmp.n_got_rows > cmp.n_expected_rows:
        add("missing_join_condition")
    r_outer = any(j in ("left", "right", "full") for j in r.joins)
    s_outer = any(j in ("left", "right", "full") for j in s.joins)
    if r_outer and not s_outer and cmp.missing and not s.has_subquery:
        add("needs_outer_join")
    if r_outer and s_outer and r.outer_on_extra and not s.outer_on_extra and cmp.missing:
        add("outer_condition_in_where")
    if r_outer and "COUNT(col)" in r.aggs and "COUNT(*)" in s.aggs and "COUNT(col)" not in s.aggs:
        add("count_star_outer")
    if r.has_group and not s.has_group and cmp.n_got_rows < cmp.n_expected_rows:
        add("missing_group_by")
    elif r.has_group and s.has_group and s.group_cols != r.group_cols \
            and cmp.n_got_rows != cmp.n_expected_rows:
        add("wrong_group_by")
    if r.has_having and not s.has_having and cmp.extra and cmp.n_got_rows > cmp.n_expected_rows:
        add("missing_having")
    if (r.aggs and s.aggs and sorted(set(r.aggs)) != sorted(set(s.aggs))
            and cmp.n_got_rows == cmp.n_expected_rows and not any(f.code == "count_star_outer" for f in d.findings)):
        add("aggregate_mismatch")
    if cmp.same_set and not cmp.same_multiset:
        add("missing_distinct" if cmp.n_got_rows > cmp.n_expected_rows else "unwanted_distinct", "execution")
    if cmp.reason == "order":
        add("wrong_order", "execution")

    if not d.findings and s.where_literals:
        values = _text_values(dataset)
        for _tbl, col, lit in s.where_literals:
            vals = {str(v) for v in values.get(col, set())}
            if not vals or lit in vals:
                continue
            if any(lit.lower() == v.lower() for v in vals):
                add("literal_case")
            else:
                d.findings.append(_finding("literal_not_in_data", "structure",
                                           {**facts, "literal": lit, "column": col}, primary_kc))
            break
    if not d.findings:
        if cmp.extra and not cmp.missing:
            add("filter_too_loose", "execution")
        elif cmp.missing and not cmp.extra:
            add("filter_too_strict", "execution")
        elif cmp.n_got_rows == cmp.n_expected_rows:
            add("wrong_values", "execution")
        else:
            add("result_differs", "execution")
    # findings whose KC the exercise does not train are kept but demoted
    d.findings.sort(key=lambda f: 0 if (f.kc in exercise_kcs or f.kc is None) else 1)
    return d


# ------------------------------------------------------------------ completion problems

# The clause of the reference query that holds the fix for each finding. The
# completion problem blanks THAT clause; blanking another one would show the fix.
COMPLETION_CLAUSE = {
    "outer_condition_in_where": "join", "needs_outer_join": "join", "missing_join_condition": "join",
    "partial_key_join": "join", "table_alias_as": "from",
    "ambiguous_column": "select", "count_star_outer": "select", "aggregate_mismatch": "select",
    "wrong_columns": "select", "missing_comma": "select", "unknown_column": "select",
    "missing_having": "having", "group_fn_not_allowed": "having",
    "missing_group_by": "group", "not_group_by": "group", "not_single_group": "group", "wrong_group_by": "group",
    "wrong_order": "order", "missing_distinct": "distinct", "unwanted_distinct": "select",
    "filter_too_loose": "where", "filter_too_strict": "where", "literal_case": "where", "literal_not_in_data": "where",
    "null_equality": "where", "date_format": "where", "type_mismatch": "where",
    "subquery_multiple_rows": "where", "unknown_table": "from",
}


def completion_clause(finding_code: str | None, reference_sql: str, dialect: str = "oracle") -> str:
    """Choose the clause to blank, falling back to one that exists in the reference."""
    want = COMPLETION_CLAUSE.get(finding_code or "", "where")
    try:
        sel = sqlglot.parse_one(reference_sql, read=dialect)
        sel = sel if isinstance(sel, exp.Select) else sel.find(exp.Select)
    except Exception:
        return "select"
    present = {"select": True, "from": True, "where": bool(sel.args.get("where")),
               "group": bool(sel.args.get("group")), "having": bool(sel.args.get("having")),
               "order": bool(sel.args.get("order")), "join": bool(sel.args.get("joins")),
               "distinct": bool(sel.args.get("distinct"))}
    if present.get(want):
        return want
    for alt in ("where", "join", "group", "having", "select"):
        if present.get(alt):
            return alt
    return "select"


def completion_problem(reference_sql: str, clause: str, dialect: str = "oracle") -> str:
    """The reference query with one clause blanked out (bottom-out help that
    still leaves something to produce)."""
    try:
        tree = sqlglot.parse_one(reference_sql, read=dialect)
    except Exception:
        return "SELECT ____ FROM ____"
    sel = tree if isinstance(tree, exp.Select) else tree.find(exp.Select)
    blank = exp.var("____")
    if sel is None:
        return "____"
    if clause == "from":
        sel.set("from_", exp.From(this=exp.to_table("____")))
        sel.set("joins", None)
        return tree.sql(dialect=dialect, pretty=True)
    if clause in ("where",) and sel.args.get("where"):
        sel.set("where", exp.Where(this=blank))
    elif clause == "group" and sel.args.get("group"):
        sel.set("group", exp.Group(expressions=[blank]))
    elif clause == "having" and sel.args.get("having"):
        sel.set("having", exp.Having(this=blank))
    elif clause == "order" and sel.args.get("order"):
        sel.set("order", exp.Order(expressions=[exp.Ordered(this=blank)]))
    elif clause == "join" and sel.args.get("joins"):
        for j in sel.args["joins"]:
            if j.args.get("on") is not None:
                j.set("on", blank.copy())
        out = sel.sql(dialect=dialect, pretty=True)
        return out.replace("LEFT JOIN", "____ JOIN")
    elif clause == "distinct" and sel.args.get("distinct"):
        out = sel.sql(dialect=dialect, pretty=True)
        return out.replace("SELECT DISTINCT", "SELECT ____", 1)
    else:
        sel.set("expressions", [blank])
    return tree.sql(dialect=dialect, pretty=True)
