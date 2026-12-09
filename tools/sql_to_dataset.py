"""Convert an instructor's Oracle scripts (CREATE TABLE + INSERT) into a dataset YAML.

    python tools/sql_to_dataset.py revision/Revision-DossierEtudiant-creationTable_V1.sql \
        revision/Revision-DossierEtudiant-insertion_V1.sql \
        --out backend/sqltutor/content/datasets/universite.yaml

Scripts are read in order. CREATE TABLE gives the columns, NOT NULL, primary keys and foreign keys
(a key without a column list references the target's primary key); INSERT gives the rows. Dates are
read with the script's `ALTER SESSION SET NLS_DATE_FORMAT` (or `--date-format`) and written ISO.
DROP, SELECT, COMMIT and other statements are skipped and counted.

If --out exists, its id, title, description, diagram and per-table descriptions are kept: only the
tables and their rows are replaced, so re-importing a new version of the script is one command.
Anything the converter does not understand stops it with the statement in question, rather than
writing a dataset that differs from the script.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import re
import sys
from pathlib import Path

import sqlglot
import yaml
from sqlglot import exp

TEXT = {exp.DataType.Type.VARCHAR, exp.DataType.Type.CHAR, exp.DataType.Type.NVARCHAR,
        exp.DataType.Type.NCHAR, exp.DataType.Type.TEXT}
INT = {exp.DataType.Type.INT, exp.DataType.Type.BIGINT, exp.DataType.Type.SMALLINT,
       exp.DataType.Type.TINYINT}
REAL = {exp.DataType.Type.FLOAT, exp.DataType.Type.DOUBLE}
DATE = {exp.DataType.Type.DATE, exp.DataType.Type.DATETIME, exp.DataType.Type.TIMESTAMP}
NUMERIC = {exp.DataType.Type.DECIMAL}

FORMAT_TOKENS = [("YYYY", "%Y"), ("YY", "%y"), ("MM", "%m"), ("DD", "%d"), ("MON", "%b"),
                 ("HH24", "%H"), ("MI", "%M"), ("SS", "%S")]


class ScriptError(Exception):
    pass


def split_statements(text: str) -> list[str]:
    """Split on ';' outside string literals, dropping -- comments and SQL*Plus PROMPT lines."""
    out, buf, i, quoted = [], [], 0, False
    while i < len(text):
        c = text[i]
        if quoted:
            buf.append(c)
            if c == "'":
                if text[i + 1:i + 2] == "'":
                    buf.append("'")
                    i += 1
                else:
                    quoted = False
        elif c == "'":
            quoted = True
            buf.append(c)
        elif text.startswith("--", i):
            while i < len(text) and text[i] != "\n":
                i += 1
            continue
        elif c == ";":
            out.append("".join(buf))
            buf = []
        else:
            buf.append(c)
        i += 1
    out.append("".join(buf))
    stmts = []
    for s in out:
        s = "\n".join(line for line in s.splitlines() if not re.match(r"\s*PROMPT\b", line, re.I)).strip()
        if s and s != "/":
            stmts.append(s)
    return stmts


def oracle_format(fmt: str) -> str:
    out, i, f = "", 0, fmt.upper()
    while i < len(f):
        for tok, py in FORMAT_TOKENS:
            if f.startswith(tok, i):
                out += py
                i += len(tok)
                break
        else:
            if f[i].isalnum():
                raise ScriptError(f"date format {fmt!r}: element at {fmt[i:]!r} not supported")
            out += fmt[i]
            i += 1
    return out


def parse_date(value: str, fmt: str) -> str:
    try:
        # sqlglot hands TO_DATE formats over already translated to strftime ('%Y-%m-%d')
        d = dt.datetime.strptime(value.strip(), fmt if "%" in fmt else oracle_format(fmt))
    except ValueError as e:
        raise ScriptError(f"date {value!r} does not match the format {fmt!r}") from e
    return d.date().isoformat() if (d.hour, d.minute, d.second) == (0, 0, 0) else d.isoformat(sep=" ")


def column_type(kind: exp.DataType, where: str) -> tuple[str, int | None]:
    t = kind.this
    params = [p.this.this for p in kind.expressions if isinstance(p, exp.DataTypeParam) and p.this]
    if t in TEXT:
        return "text", int(params[0]) if params else None
    if t in INT:
        return "int", None
    if t in REAL:
        return "real", None
    if t in DATE:
        return "date", None
    if t in NUMERIC:  # NUMBER(p) / NUMBER(p, 0) are integers, NUMBER(p, s>0) and NUMBER are not
        return ("int", None) if len(params) >= 1 and (len(params) == 1 or int(params[1]) == 0) else ("real", None)
    raise ScriptError(f"{where}: type {kind.sql('oracle')} not supported")


def names(nodes) -> list[str]:
    return [n.name for n in nodes]


def read_create(stmt: exp.Create) -> dict:
    schema = stmt.this
    table = schema.this.name
    cols, pk, fks = [], [], []
    for e in schema.expressions:
        if isinstance(e, exp.ColumnDef):
            typ, size = column_type(e.args["kind"], f"{table}.{e.name}")
            col = {"name": e.name, "type": typ}
            if size:
                col["size"] = size
            for c in e.args.get("constraints") or []:
                k = c.args.get("kind")
                if isinstance(k, exp.NotNullColumnConstraint):
                    col["nullable"] = bool(k.args.get("allow_null"))
                elif isinstance(k, exp.PrimaryKeyColumnConstraint):
                    pk.append(e.name)
                elif isinstance(k, exp.Reference):
                    fks.append(([e.name], *reference(k, table)))
                elif k is not None and not isinstance(k, (exp.DefaultColumnConstraint, exp.CheckColumnConstraint)):
                    raise ScriptError(f"{table}.{e.name}: constraint {c.sql('oracle')} not supported")
            cols.append(col)
        elif isinstance(e, exp.Constraint) or isinstance(e, (exp.PrimaryKey, exp.ForeignKey)):
            for k in (e.expressions if isinstance(e, exp.Constraint) else [e]):
                if isinstance(k, exp.PrimaryKey):
                    pk += names(k.expressions)
                elif isinstance(k, exp.ForeignKey):
                    fks.append((names(k.expressions), *reference(k.args["reference"], table)))
                elif not isinstance(k, (exp.CheckColumnConstraint, exp.UniqueColumnConstraint)):
                    raise ScriptError(f"{table}: table constraint {k.sql('oracle')} not supported")
        else:
            raise ScriptError(f"{table}: {e.sql('oracle')} not supported")
    return {"name": table, "columns": cols, "pk": pk, "fks": fks, "rows": []}


def reference(ref: exp.Reference, table: str) -> tuple[str, list[str]]:
    target = ref.this
    if isinstance(target, exp.Schema):
        return target.this.name, names(target.expressions)
    if isinstance(target, exp.Table):
        return target.name, []  # the target's primary key, resolved once every table is read
    raise ScriptError(f"{table}: reference {ref.sql('oracle')} not supported")


def value(node: exp.Expression, col: dict, date_fmt: str | None, where: str):
    if isinstance(node, exp.Null):
        return None
    if isinstance(node, exp.Neg):
        v = value(node.this, col, date_fmt, where)
        return -v
    if isinstance(node, exp.Literal):
        if node.is_string:
            if col["type"] == "date":
                if not date_fmt:
                    raise ScriptError(f"{where}: date {node.this!r} with no NLS_DATE_FORMAT (use --date-format)")
                return parse_date(node.this, date_fmt)
            return node.this
        return int(node.this) if re.fullmatch(r"-?\d+", node.this) else float(node.this)
    if isinstance(node, (exp.StrToTime, exp.StrToDate, exp.Anonymous)) and node.sql("oracle").upper().startswith("TO_DATE"):
        args = [a for a in node.args.values() if isinstance(a, exp.Expression)]
        text, fmt = node.this, node.args.get("format")
        if isinstance(text, exp.Literal) and isinstance(fmt, exp.Literal):
            return parse_date(text.this, fmt.this)
        raise ScriptError(f"{where}: {node.sql('oracle')} not supported ({len(args)} arguments)")
    raise ScriptError(f"{where}: value {node.sql('oracle')} not supported")


def read_insert(stmt: exp.Insert, tables: dict, date_fmt: str | None):
    target = stmt.this
    cols_given = None
    if isinstance(target, exp.Schema):
        cols_given = names(target.expressions)
        target = target.this
    t = tables.get(target.name.lower())
    if t is None:
        raise ScriptError(f"INSERT into {target.name}: table not created by the scripts")
    values = stmt.expression
    if not isinstance(values, exp.Values):
        raise ScriptError(f"INSERT into {target.name}: only VALUES is supported")
    colnames = [c["name"].lower() for c in t["columns"]]
    for tup in values.expressions:
        vals = tup.expressions
        order = [c.lower() for c in cols_given] if cols_given else colnames
        if len(vals) != len(order):
            raise ScriptError(f"INSERT into {t['name']}: {len(vals)} values for {len(order)} columns: {tup.sql('oracle')}")
        row = [None] * len(colnames)
        for name, v in zip(order, vals):
            if name not in colnames:
                raise ScriptError(f"INSERT into {t['name']}: unknown column {name}")
            i = colnames.index(name)
            row[i] = value(v, t["columns"][i], date_fmt, f"{t['name']}.{t['columns'][i]['name']}")
        t["rows"].append(row)


def read_scripts(paths: list[Path], date_fmt: str | None) -> tuple[list[dict], dict]:
    tables: dict[str, dict] = {}
    skipped: dict[str, int] = {}
    for path in paths:
        for s in split_statements(path.read_text(encoding="utf-8-sig")):
            head = " ".join(s.split()[:2]).upper()
            m = re.match(r"ALTER\s+SESSION\s+SET\s+NLS_DATE_FORMAT\s*=\s*'([^']+)'", s, re.I)
            if m:
                date_fmt = m.group(1)
                continue
            if head.startswith("CREATE TABLE") or head.startswith("INSERT INTO"):
                try:
                    stmt = sqlglot.parse_one(s, read="oracle")
                except sqlglot.errors.ParseError as e:
                    raise ScriptError(f"{path.name}: cannot parse:\n{s}\n{e}") from e
                if isinstance(stmt, exp.Create):
                    t = read_create(stmt)
                    if t["name"].lower() in tables:
                        raise ScriptError(f"table {t['name']} created twice")
                    tables[t["name"].lower()] = t
                else:
                    read_insert(stmt, tables, date_fmt)
            else:
                kind = s.split()[0].upper()
                skipped[kind] = skipped.get(kind, 0) + 1
    return list(tables.values()), skipped


def to_dataset_tables(tables: list[dict], old: dict | None) -> list[dict]:
    by = {t["name"].lower(): t for t in tables}
    old_tables = {t["name"].lower(): t for t in (old or {}).get("tables", [])}
    out = []
    for t in tables:
        cols = [dict(c) for c in t["columns"]]
        cmap = {c["name"].lower(): c for c in cols}
        for name in t["pk"]:
            if name.lower() not in cmap:
                raise ScriptError(f"{t['name']}: primary key column {name} does not exist")
            cmap[name.lower()]["pk"] = True
        multi = []
        for fcols, target, tcols in t["fks"]:
            tt = by.get(target.lower())
            if tt is None:
                raise ScriptError(f"{t['name']}: foreign key to unknown table {target}")
            tcols = tcols or tt["pk"]
            if len(tcols) != len(fcols):
                raise ScriptError(f"{t['name']}: foreign key {fcols} -> {target}{tcols}: arity differs")
            tnames = {c["name"].lower(): c["name"] for c in tt["columns"]}
            tcols = [tnames[c.lower()] for c in tcols]
            if len(fcols) == 1:
                cmap[fcols[0].lower()]["references"] = f"{tt['name']}.{tcols[0]}"
            else:
                multi.append({"columns": [cmap[c.lower()]["name"] for c in fcols], "references": tt["name"],
                              "ref_columns": tcols})
        for c in cols:  # field order of the existing datasets
            c_sorted = {k: c[k] for k in ("name", "type", "size", "pk", "nullable", "references") if k in c}
            c.clear()
            c.update(c_sorted)
        entry = {"name": t["name"]}
        desc = old_tables.get(t["name"].lower(), {}).get("description")
        if desc:
            entry["description"] = desc
        entry["columns"] = cols
        if multi:
            entry["foreign_keys"] = multi
        entry["rows"] = t["rows"]
        out.append(entry)
    return out


def flow(v) -> str:
    s = yaml.safe_dump(v, default_flow_style=True, allow_unicode=True, sort_keys=False, width=10**6).strip()
    return s[:-3].strip() if s.endswith("\n...") else s  # a bare scalar ends with a document-end marker


def render(header_comment: str, head: dict, tables: list[dict]) -> str:
    lines = [f"# {l}" if l else "#" for l in header_comment.splitlines()]
    lines.append(yaml.safe_dump(head, allow_unicode=True, sort_keys=False, width=110).rstrip())
    lines.append("tables:")
    for t in tables:
        lines.append(f"  - name: {flow(t['name'])}")
        if "description" in t:
            lines.append(f"    description: {flow(t['description'])}")
        lines.append("    columns:")
        lines += [f"      - {flow(c)}" for c in t["columns"]]
        if "foreign_keys" in t:
            lines.append("    foreign_keys:")
            lines += [f"      - {flow(fk)}" for fk in t["foreign_keys"]]
        lines.append("    rows:" if t["rows"] else "    rows: []")
        lines += [f"      - {flow(r)}" for r in t["rows"]]
        lines.append("")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("scripts", nargs="+", type=Path, help="SQL scripts, in execution order")
    ap.add_argument("--out", required=True, type=Path, help="dataset YAML to write (header kept if it exists)")
    ap.add_argument("--id", help="dataset id (default: kept, or the file name)")
    ap.add_argument("--date-format", help="Oracle date format when the scripts do not set NLS_DATE_FORMAT")
    ap.add_argument("--note", default="", help="extra lines for the header comment")
    a = ap.parse_args(argv)

    try:
        tables, skipped = read_scripts(a.scripts, a.date_format)
        old = yaml.safe_load(a.out.read_text(encoding="utf-8")) if a.out.exists() else None
        out_tables = to_dataset_tables(tables, old)
    except ScriptError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    head = {k: v for k, v in (old or {}).items() if k in ("id", "title", "description", "source", "diagram")}
    head.setdefault("id", a.id or a.out.stem)
    if a.id:
        head["id"] = a.id
    head.setdefault("title", {"fr": a.out.stem, "en": a.out.stem})
    head = {k: head[k] for k in ("id", "title", "description", "source", "diagram") if k in head}
    digest = hashlib.sha256(b"".join(p.read_bytes() for p in a.scripts)).hexdigest()[:12]
    comment = "\n".join([
        "GENERATED by tools/sql_to_dataset.py from the instructor's scripts; do not edit the tables by hand:",
        *[f"  {p.as_posix()}" for p in a.scripts],
        f"scripts sha256: {digest}",
        "Re-run the tool after changing the scripts. Header fields (title, description, diagram, table",
        "descriptions) are kept from the previous version of this file and may be edited.",
        *([""] + a.note.splitlines() if a.note else []),
    ])
    a.out.write_text(render(comment, head, out_tables) + "\n", encoding="utf-8")
    n = sum(len(t["rows"]) for t in out_tables)
    skip = ", ".join(f"{k} x{v}" for k, v in sorted(skipped.items())) or "none"
    print(f"{a.out}: {len(out_tables)} tables, {n} rows (skipped: {skip})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
