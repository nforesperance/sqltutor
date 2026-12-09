"""Oracle-dialect front end: parse, guard, Oracle-strict checks, transpile.

SQLite accepts several queries that Oracle rejects, and these are exactly the
errors beginners make (`SELECT ville, COUNT(*) FROM client` without GROUP BY,
double-quoted string literals, ambiguous column names). When the course
dialect is Oracle and the practice engine is SQLite, every query goes through
`prepare()`: it is parsed as Oracle SQL, refused with the error Oracle would
raise (same ORA- code), and otherwise transpiled to SQLite.

On a real Oracle connection only `guard()` is applied; Oracle itself raises
the errors.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import sqlglot
import sqlglot.expressions as exp
from sqlglot.errors import ErrorLevel, OptimizeError, ParseError, UnsupportedError
from sqlglot.optimizer.qualify import qualify

from .base import QueryResult, error

_FORBIDDEN_NODES = (exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create, exp.Drop,
                    exp.Alter, exp.Command, exp.Lock, exp.TruncateTable, exp.Grant)


@dataclass
class Prepared:
    tree: exp.Expression | None = None
    target_sql: str | None = None          # SQL to execute on the target engine
    failure: QueryResult | None = None     # set when the query must not run
    headers: list[str] | None = None       # Oracle-style column headers
    notes: list[str] = field(default_factory=list)


def _strip(sql: str) -> str:
    s = (sql or "").strip()
    while s.endswith(";"):
        s = s[:-1].rstrip()
    return s


def _parse_error_message(e: ParseError) -> str:
    try:
        d = e.errors[0]
        line, col = d.get("line"), d.get("col")
        hint = d.get("highlight") or ""
        where = f" (ligne {line}, colonne {col})" if line else ""
        return f"Erreur de syntaxe{where}" + (f" près de « {hint} »" if hint else "")
    except Exception:
        return "Erreur de syntaxe"


def guard(sql: str, dialect: str = "oracle") -> tuple[str, exp.Expression | None, QueryResult | None]:
    """Refuse anything that is not exactly one read-only query.

    Returns (clean_sql, tree_or_None, failure_or_None). A tree of None with no
    failure means sqlglot could not parse it but it starts like a query; the
    real database will judge the syntax.
    """
    s = _strip(sql)
    if not s:
        return s, None, error("syntax", "Requête vide.")
    head = re.sub(r"^(\s*(--[^\n]*\n|/\*.*?\*/))*\s*", "", s, flags=re.S).lower()
    if not (head.startswith("select") or head.startswith("with") or head.startswith("(")):
        return s, None, error("forbidden", "Seules les requêtes de lecture (SELECT) sont acceptées ici.")
    if re.match(r"with\s+(function|procedure)\b", head):
        return s, None, error("forbidden", "Les fonctions PL/SQL dans WITH ne sont pas acceptées ici.")
    try:
        trees = [t for t in sqlglot.parse(s, read=dialect, error_level=ErrorLevel.RAISE) if t is not None]
    except ParseError as e:
        return s, None, error("syntax", _parse_error_message(e))
    except Exception:
        return s, None, None
    if len(trees) != 1:
        return s, None, error("forbidden", "Une seule requête à la fois, s'il vous plaît.")
    tree = trees[0]
    if not isinstance(tree, exp.Query) or any(tree.find_all(*_FORBIDDEN_NODES)):
        return s, None, error("forbidden", "Seules les requêtes de lecture (SELECT) sont acceptées ici.")
    if tree.find(exp.Lock) or re.search(r"\bfor\s+update\b", head):
        return s, None, error("forbidden", "SELECT ... FOR UPDATE n'est pas accepté ici.")
    return s, tree, None


# ------------------------------------------------------------------ scoping

def _scope_nodes(node: exp.Expression):
    """Yield nodes of `node` without descending into nested queries."""
    stack = [node]
    while stack:
        n = stack.pop()
        yield n
        for child in n.iter_expressions():
            if isinstance(child, (exp.Subquery, exp.Select, exp.Union, exp.Except, exp.Intersect)):
                continue
            stack.append(child)


def _is_agg(n: exp.Expression) -> bool:
    return isinstance(n, exp.AggFunc) and not isinstance(n.parent, exp.Window)


def _contains_agg(node: exp.Expression) -> bool:
    return any(_is_agg(n) for n in _scope_nodes(node))


def _columns_outside_agg(node: exp.Expression) -> list[exp.Column]:
    out, stack = [], [node]
    while stack:
        n = stack.pop()
        if _is_agg(n) or isinstance(n, (exp.Window, exp.Subquery, exp.Select)):
            continue
        if isinstance(n, exp.Column) and not isinstance(n.this, exp.Star):
            out.append(n)
            continue
        stack.extend(n.iter_expressions())
    return out


def _key(e: exp.Expression) -> str:
    return e.sql(dialect="oracle", normalize=True).lower()


def _col_matches(col: exp.Column, group_exprs: list[exp.Expression]) -> bool:
    for g in group_exprs:
        if isinstance(g, exp.Column):
            if g.name.lower() == col.name.lower() and (not g.table or not col.table
                                                         or g.table.lower() == col.table.lower()):
                return True
    return False


def group_violation(tree: exp.Expression) -> QueryResult | None:
    """Oracle's GROUP BY rules (ORA-00934, ORA-00937, ORA-00979)."""
    for sel in tree.find_all(exp.Select):
        where = sel.args.get("where")
        if where is not None and _contains_agg(where):
            return error("group_fn_not_allowed",
                         "ORA-00934: group function is not allowed here", "ORA-00934")
        group = sel.args.get("group")
        group_exprs = list(group.expressions) if group else []
        having = sel.args.get("having")
        selects = list(sel.expressions)
        has_agg = any(_contains_agg(e) for e in selects) or (having is not None and _contains_agg(having))
        if not group and not has_agg:
            continue
        gkeys = {_key(g) for g in group_exprs}
        aliases = {e.alias_or_name.lower() for e in selects if isinstance(e, exp.Alias)}
        for e in selects:
            inner = e.this if isinstance(e, exp.Alias) else e
            if isinstance(inner, exp.Star) or _key(inner) in gkeys:
                continue
            for col in _columns_outside_agg(inner):
                if _key(col) in gkeys or _col_matches(col, group_exprs):
                    continue
                if group:
                    return error("not_group_by", "ORA-00979: not a GROUP BY expression", "ORA-00979")
                return error("not_single_group",
                             "ORA-00937: not a single-group group function", "ORA-00937")
        checks = [having] if having is not None else []
        order = sel.args.get("order")
        if order is not None:
            checks += [o.this for o in order.expressions]
        for node in checks:
            if node is None or _key(node) in gkeys:
                continue
            for col in _columns_outside_agg(node):
                if (_key(col) in gkeys or _col_matches(col, group_exprs)
                        or (not col.table and col.name.lower() in aliases)):
                    continue
                return error("not_group_by", "ORA-00979: not a GROUP BY expression", "ORA-00979")
    return None


# ------------------------------------------------------------------ names

def _cte_and_alias_names(tree: exp.Expression) -> set[str]:
    names = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    return names


def _defined_names(tree: exp.Expression) -> set[str]:
    """Names the query itself defines (select aliases, CTE / derived-table column
    lists). An unresolved column with one of these names is never reported:
    the checker must not block a valid query it does not fully understand."""
    out = {a.alias.lower() for a in tree.find_all(exp.Alias) if a.alias}
    for ta in tree.find_all(exp.TableAlias):
        out |= {c.name.lower() for c in ta.columns}
    return out


def name_violation(tree: exp.Expression, schema: dict[str, dict[str, str]]) -> QueryResult | None:
    """ORA-00942 (unknown table), ORA-00904 (invalid identifier), ORA-00918 (ambiguous)."""
    tables_lower = {t.lower(): t for t in schema}
    ctes = _cte_and_alias_names(tree)
    used_tables = []
    for t in tree.find_all(exp.Table):
        name = t.name.lower()
        if not name or name in ctes or name == "dual":
            continue
        if name not in tables_lower:
            return error("unknown_table", "ORA-00942: table or view does not exist", "ORA-00942")
        used_tables.append(tables_lower[name])
    full_schema = dict(schema)
    full_schema.setdefault("dual", {"dummy": "VARCHAR"})
    try:
        qualify(tree.copy(), schema=full_schema, dialect="oracle",
                validate_qualify_columns=True, identify=False)
    except OptimizeError as e:
        m = re.search(r"Column '([^']+)' could not be resolved", str(e))
        if not m:
            return None
        bad = m.group(1)
        if bad.lower() in _defined_names(tree):
            return None
        owners = [t for t in set(used_tables) if bad.lower() in {c.lower() for c in schema[t]}]
        if len(owners) >= 2:
            return error("ambiguous_column", "ORA-00918: column ambiguously defined", "ORA-00918")
        shown = bad.upper() if bad.isupper() or bad.islower() else bad
        # keep the original spelling for double-quoted identifiers ("Montreal")
        for col in tree.find_all(exp.Column):
            if col.name.lower() == bad.lower():
                shown = col.name if col.this.args.get("quoted") else col.name.upper()
                break
        return error("unknown_column", f'ORA-00904: "{shown}": invalid identifier', "ORA-00904")
    except Exception:
        return None
    return None


_NLS_DATE = re.compile(r"^(\d{1,2})-([A-Za-z]{3})-(\d{2}|\d{4})$")
_MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]


def date_literal_violation(tree: exp.Expression, schema: dict[str, dict[str, str]]) -> QueryResult | None:
    """Oracle compares a DATE with a string only through NLS_DATE_FORMAT
    (default DD-MON-RR); '2025-06-01' raises ORA-01861. Strings in the NLS
    format are rewritten to ISO so SQLite compares them correctly."""
    date_cols = {c.lower() for t in schema.values() for c, typ in t.items() if typ == "DATE"}
    cmp_types = (exp.EQ, exp.NEQ, exp.GT, exp.GTE, exp.LT, exp.LTE)
    for node in tree.find_all(*cmp_types, exp.Between):
        sides = ([node.this, node.args.get("low"), node.args.get("high")] if isinstance(node, exp.Between)
                 else [node.left, node.right])
        if not any(isinstance(s, exp.Column) and s.name.lower() in date_cols for s in sides):
            continue
        for s in sides:
            if isinstance(s, exp.Literal) and s.is_string:
                m = _NLS_DATE.match(s.this)
                if m and m.group(2).upper() in _MONTHS:
                    y = int(m.group(3))
                    y = y + 2000 if y < 50 else (y + 1900 if y < 100 else y)
                    s.replace(exp.Literal.string(
                        f"{y:04d}-{_MONTHS.index(m.group(2).upper()) + 1:02d}-{int(m.group(1)):02d}"))
                    continue
                r = error("date_format", "ORA-01861: literal does not match format string", "ORA-01861")
                r.notes.append("Pour comparer une date, écrivez DATE 'AAAA-MM-JJ' ou TO_DATE('…', 'format').")
                return r
    return None


# ------------------------------------------------------------------ table aliases

_TABLE_CTX = {"FROM", "JOIN"}
_OTHER_CTX = {"SELECT", "WHERE", "GROUP_BY", "HAVING", "ORDER_BY", "ON", "USING", "UNION", "EXCEPT",
              "INTERSECT", "FETCH", "OFFSET", "CONNECT_BY", "START_WITH", "WINDOW", "QUALIFY"}


def table_alias_as_violation(sql: str, dialect: str = "oracle") -> QueryResult | None:
    """Oracle accepts `FROM client c` but not `FROM client AS c` (ORA-00933),
    a habit learners bring from PostgreSQL, MySQL or SQLite material."""
    try:
        tokens = sqlglot.tokenize(sql, read=dialect)
    except Exception:
        return None
    ctx = ["other"]                      # one context per parenthesis depth
    for tok in tokens:
        name = tok.token_type.name
        if name == "L_PAREN":
            ctx.append("other")
        elif name == "R_PAREN":
            if len(ctx) > 1:
                ctx.pop()
        elif name in _TABLE_CTX:
            ctx[-1] = "table"
        elif name in _OTHER_CTX:
            ctx[-1] = "other"
        elif name == "ALIAS" and ctx[-1] == "table":
            r = error("syntax", "ORA-00933: SQL command not properly ended", "ORA-00933")
            r.notes.append("Oracle n'accepte pas AS devant l'alias d'une table : écris FROM client c, "
                           "pas FROM client AS c (AS reste permis pour les colonnes).")
            return r
    return None


# ------------------------------------------------------------------ transforms

_NOT_SCALAR = (exp.In, exp.Exists, exp.Any, exp.All, exp.From, exp.Join, exp.CTE, exp.Lateral, exp.Union,
               exp.Except, exp.Intersect)


def _scalar_subqueries(tree: exp.Expression) -> exp.Expression:
    """Oracle raises ORA-01427 when a subquery used as a single value returns
    several rows; SQLite silently takes the first one. Route each scalar subquery's
    value through ORA_SCALAR(), an aggregate that fails on a second row (the
    engine turns that failure into ORA-01427)."""
    for sq in list(tree.find_all(exp.Subquery)):
        inner = sq.this
        if isinstance(sq.parent, _NOT_SCALAR) or sq.alias or not isinstance(inner, exp.Select):
            continue
        if len(inner.expressions) != 1:
            continue
        e = inner.expressions[0]
        value = e.this if isinstance(e, exp.Alias) else e
        has_agg = any(_is_agg(n) for n in _scope_nodes(value))
        if has_agg and not inner.args.get("group"):
            continue                       # one row by construction
        if inner.args.get("group") or inner.args.get("limit") or inner.args.get("order") \
                or inner.args.get("having") or has_agg:
            continue                       # rare in learner queries; left to the engine
        arg = exp.Distinct(expressions=[value.copy()]) if inner.args.get("distinct") else value.copy()
        inner.set("distinct", None)
        inner.set("expressions", [exp.Anonymous(this="ORA_SCALAR", expressions=[arg])])
    return tree


def _nested_aggregates(tree: exp.Expression) -> exp.Expression:
    """Oracle evaluates `SELECT AVG(COUNT(x)) FROM t GROUP BY g` as an aggregate
    over the groups; SQLite rejects nested aggregates. Rewrite each such SELECT
    as SELECT AVG(n1) FROM (SELECT COUNT(x) AS n1 FROM t GROUP BY g)."""
    for sel in reversed(list(tree.find_all(exp.Select))):
        if not sel.args.get("group"):
            continue
        def is_nested(a):     # an aggregate inside another aggregate of the same SELECT
            return isinstance(a.find_ancestor(exp.AggFunc, exp.Select), exp.AggFunc)
        if not any(is_nested(a) for e in sel.expressions for a in e.find_all(exp.AggFunc)):
            continue
        inner = sel.copy()
        inner_aggs, outer_exprs, n = [], [], 0
        for e in sel.expressions:
            e2 = e.copy()
            for a in list(e2.find_all(exp.AggFunc)):
                if is_nested(a):
                    n += 1
                    inner_aggs.append(exp.alias_(a.copy(), f"ora_n{n}"))
                    a.replace(exp.column(f"ora_n{n}"))
            outer_exprs.append(e2)
        inner.set("expressions", inner_aggs)
        inner.set("order", None)
        new = exp.Select(expressions=outer_exprs).from_(exp.Subquery(this=inner, alias=exp.TableAlias(
            this=exp.to_identifier("ora_g"))))
        if sel.args.get("order"):
            new.set("order", sel.args["order"])
        sel.replace(new)
        if sel is tree:
            tree = new
    return tree


def _rownum_to_limit(tree: exp.Expression) -> QueryResult | None:
    """Rewrite the common `WHERE ROWNUM <= n` idiom; refuse other ROWNUM uses."""
    cols = [c for c in tree.find_all(exp.Column) if c.name.lower() == "rownum" and not c.table]
    if not cols:
        return None
    sel = tree if isinstance(tree, exp.Select) else None
    where = sel.args.get("where") if sel else None
    if sel is not None and where is not None and len(cols) == 1:
        cond = where.this
        parts = list(cond.flatten()) if isinstance(cond, exp.And) else [cond]
        for p in parts:
            if isinstance(p, (exp.LTE, exp.LT)) and isinstance(p.left, exp.Column) \
                    and p.left.name.lower() == "rownum" and isinstance(p.right, exp.Literal) \
                    and p.right.is_int and not sel.args.get("order"):
                n = int(p.right.this) - (1 if isinstance(p, exp.LT) else 0)
                rest = [q for q in parts if q is not p]
                if rest:
                    where.set("this", exp.and_(*rest))
                else:
                    sel.set("where", None)
                sel.set("limit", exp.Limit(expression=exp.Literal.number(max(n, 0))))
                return None
    return error("unsupported_feature",
                 "ROWNUM n'est émulé ici que sous la forme WHERE ROWNUM <= n (sans ORDER BY). "
                 "Utilisez FETCH FIRST n ROWS ONLY, ou une vraie connexion Oracle.")


_EXTRACT_FMT = {"YEAR": "%Y", "MONTH": "%m", "DAY": "%d", "HOUR": "%H", "MINUTE": "%M", "SECOND": "%S"}


def _oracle_functions(tree: exp.Expression) -> exp.Expression:
    """Route Oracle functions that sqlglot would lose to SQLite UDFs."""
    def tf(n):
        if isinstance(n, exp.ToChar):
            args = [n.this] + ([n.args["format"]] if n.args.get("format") else [])
            return exp.Anonymous(this="ORA_TO_CHAR", expressions=args)
        if isinstance(n, exp.StrToDate):
            # sqlglot has already converted the Oracle format to strftime notation
            args = [n.this] + ([n.args["format"]] if n.args.get("format") else [])
            return exp.Anonymous(this="ORA_TO_DATE", expressions=args)
        if isinstance(n, exp.Extract):
            unit = n.this.name.upper() if n.this is not None else ""
            if unit in _EXTRACT_FMT:
                return exp.Cast(this=exp.Anonymous(this="STRFTIME", expressions=[
                    exp.Literal.string(_EXTRACT_FMT[unit]), n.expression]), to=exp.DataType.build("INT"))
        return n
    return tree.transform(tf)


def oracle_headers(tree: exp.Expression) -> list[str] | None:
    """Column headers as Oracle shows them (unquoted names upper-cased)."""
    sel = tree if isinstance(tree, exp.Select) else tree.find(exp.Select)
    if sel is None or any(isinstance(e, exp.Star) or (isinstance(e, exp.Column) and isinstance(e.this, exp.Star))
                          for e in sel.expressions):
        return None
    out = []
    for e in sel.expressions:
        if isinstance(e, exp.Alias):
            ident = e.args.get("alias")
            out.append(e.alias if ident is not None and ident.args.get("quoted") else e.alias.upper())
        elif isinstance(e, exp.Column):
            out.append(e.name if e.this.args.get("quoted") else e.name.upper())
        else:
            out.append(e.sql(dialect="oracle").upper())
    return out


def prepare(sql: str, schema: dict[str, dict[str, str]], dialect: str = "oracle",
            strict: bool = True) -> Prepared:
    """Full pipeline for the SQLite engine."""
    clean, tree, failure = guard(sql, dialect)
    if failure:
        return Prepared(failure=failure)
    if tree is None:
        return Prepared(failure=error("syntax", "Erreur de syntaxe"))
    p = Prepared(tree=tree)
    if dialect == "oracle":
        if tree.find(exp.Limit):
            p.failure = error("syntax", "ORA-00933: SQL command not properly ended", "ORA-00933")
            p.notes.append("Oracle n'a pas de LIMIT : utilisez FETCH FIRST n ROWS ONLY.")
            return p
        if any(n.args.get("join_mark") for n in tree.find_all(exp.Column)):
            p.failure = error("unsupported_feature",
                              "La notation (+) d'Oracle n'est pas émulée ici : écrivez LEFT JOIN ... ON ... "
                              "(elle fonctionne sur une vraie connexion Oracle).")
            return p
    if dialect == "oracle":
        p.failure = table_alias_as_violation(clean, dialect)
        if p.failure:
            p.notes, p.failure.notes = p.failure.notes, []
            return p
    if strict:
        p.failure = name_violation(tree, schema) or group_violation(tree)
        if not p.failure and dialect == "oracle":
            p.failure = date_literal_violation(tree, schema)
        if p.failure:
            return p
    work = tree.copy()
    if dialect == "oracle":
        p.failure = _rownum_to_limit(work)
        if p.failure:
            return p
        work = _oracle_functions(work)
        work = _nested_aggregates(work)
        work = _scalar_subqueries(work)
        p.headers = oracle_headers(tree)
    try:
        p.target_sql = work.sql(dialect="sqlite", unsupported_level=ErrorLevel.RAISE)
    except UnsupportedError as e:
        p.failure = error("unsupported_feature",
                          f"Fonction non émulée dans le moteur d'entraînement : {str(e).splitlines()[0]}. "
                          "Elle fonctionne sur une vraie connexion Oracle.")
    return p
