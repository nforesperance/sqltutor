"""Practice engine on SQLite, with Oracle-dialect emulation.

Each query runs on a fresh in-memory copy of the dataset (sqlite3 backup API),
under an authorizer that allows reading only, with a VM-step timeout and a row
limit. Nothing a learner submits can change the data seen by anyone else.
"""
from __future__ import annotations

import calendar
import datetime as dt
import re
import sqlite3
import threading
import time

from ..content.models import Dataset
from .base import QueryResult, error, norm_value
from .oracle_rules import prepare

_ALLOWED = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION,
            getattr(sqlite3, "SQLITE_RECURSIVE", 33)}


def _authorizer(action, *_):
    return sqlite3.SQLITE_OK if action in _ALLOWED else sqlite3.SQLITE_DENY


def ddl_sqlite(ds: Dataset) -> str:
    tmap = {"int": "INTEGER", "text": "TEXT", "real": "REAL", "date": "TEXT"}
    out = []
    for t in ds.tables:
        cols = [f"{c.name} {tmap[c.type]}{'' if c.nullable else ' NOT NULL'}" for c in t.columns]
        pks = [c.name for c in t.columns if c.pk]
        if pks:
            cols.append(f"PRIMARY KEY ({', '.join(pks)})")
        for fk in t.fks():
            cols.append(f"FOREIGN KEY ({', '.join(fk.columns)}) REFERENCES {fk.references}({', '.join(fk.ref_columns)})")
        out.append(f"CREATE TABLE {t.name} (\n  " + ",\n  ".join(cols) + "\n);")
    out.append("CREATE TABLE dual (dummy TEXT); INSERT INTO dual VALUES ('X');")
    return "\n".join(out)


# --------------------------------------------------------------- Oracle UDFs
_MON = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
_DAY = ["MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY"]


def _as_date(v):
    if v is None:
        return None
    if isinstance(v, str):
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                return dt.datetime.strptime(v[:19], fmt)
            except ValueError:
                pass
    return None


def ora_to_char(v, fmt=None):
    if v is None:
        return None
    d = _as_date(v) if isinstance(v, str) else None
    if fmt is None:
        if isinstance(v, float) and v == int(v):
            return str(int(v))
        return str(v)
    if d is None:
        if isinstance(v, (int, float)):
            m = re.search(r"\.([09]+)", fmt)
            return f"{v:.{len(m.group(1))}f}" if m else str(int(v) if float(v) == int(v) else v)
        return str(v)
    tokens = [("YYYY", f"{d.year:04d}"), ("MONTH", _MON_FULL[d.month - 1]), ("MON", _MON[d.month - 1]),
              ("HH24", f"{d.hour:02d}"), ("DAY", _DAY[d.weekday()]), ("DY", _DAY[d.weekday()][:3]),
              ("YY", f"{d.year % 100:02d}"), ("MM", f"{d.month:02d}"), ("MI", f"{d.minute:02d}"),
              ("DD", f"{d.day:02d}"), ("SS", f"{d.second:02d}"), ("Q", str((d.month - 1) // 3 + 1))]
    out, i, f = [], 0, fmt.upper()
    while i < len(f):
        for tok, val in tokens:
            if f.startswith(tok, i):
                out.append(val)
                i += len(tok)
                break
        else:
            out.append(fmt[i])
            i += 1
    return "".join(out)


_MON_FULL = [calendar.month_name[i].upper() for i in range(1, 13)]


def ora_trunc(v, n=None):
    if v is None:
        return None
    d = _as_date(v) if isinstance(v, str) else None
    if d is not None:
        return d.date().isoformat()
    n = int(n or 0)
    f = 10 ** n
    r = int(float(v) * f) / f
    return int(r) if n <= 0 else r


def ora_to_date(s, fmt=None):
    """TO_DATE; `fmt` arrives in strftime notation (sqlglot converts Oracle's)."""
    if s is None:
        return None
    try:
        d = dt.datetime.strptime(str(s), fmt or "%Y-%m-%d")
    except ValueError as e:
        raise ValueError(f"ORA-01861: literal does not match format string ({e})") from None
    return d.date().isoformat() if d.time() == dt.time(0) else d.isoformat(sep=" ")


def ora_add_months(v, n):
    d = _as_date(v)
    if d is None or n is None:
        return None
    m = d.month - 1 + int(n)
    y, m = d.year + m // 12, m % 12 + 1
    day = min(d.day, calendar.monthrange(y, m)[1])
    return dt.date(y, m, day).isoformat()


def ora_months_between(a, b):
    da, db = _as_date(a), _as_date(b)
    if da is None or db is None:
        return None
    return (da.year - db.year) * 12 + (da.month - db.month) + (da.day - db.day) / 31.0


def ora_pad(left):
    def pad(s, n, c=" "):
        if s is None or n is None:
            return None
        s, n, c = str(s), int(n), str(c or " ")
        if len(s) >= n:
            return s[:n]
        fill = (c * n)[: n - len(s)]
        return fill + s if left else s + fill
    return pad


class _Single:
    """ORA_SCALAR(): the value of a subquery that must return one row. A second
    row sets a flag on the connection's state and fails the statement."""
    state: dict = {}

    def __init__(self):
        self.n, self.v = 0, None

    def step(self, v):
        self.n += 1
        if self.n > 1:
            self.state["ora_01427"] = True
            raise ValueError("ORA-01427")
        self.v = v

    def finalize(self):
        return self.v


def _register(cx: sqlite3.Connection) -> dict:
    """Register Oracle UDFs; returns the connection's state (flags set by UDFs)."""
    state: dict = {}
    cx.create_aggregate("ORA_SCALAR", 1, type("_SingleBound", (_Single,), {"state": state}))
    cx.create_function("ORA_TO_CHAR", -1, ora_to_char, deterministic=True)
    cx.create_function("ORA_TO_DATE", -1, ora_to_date, deterministic=True)
    cx.create_function("TRUNC", -1, ora_trunc, deterministic=True)
    cx.create_function("ADD_MONTHS", 2, ora_add_months, deterministic=True)
    cx.create_function("MONTHS_BETWEEN", 2, ora_months_between, deterministic=True)
    cx.create_function("LPAD", -1, ora_pad(True), deterministic=True)
    cx.create_function("RPAD", -1, ora_pad(False), deterministic=True)
    cx.create_function("INITCAP", 1, lambda s: None if s is None else str(s).title(), deterministic=True)
    return state


# --------------------------------------------------------------- engine

def _sqlite_category(msg: str) -> str:
    m = msg.lower()
    if "no such table" in m:
        return "unknown_table"
    if "no such column" in m:
        return "unknown_column"
    if "ambiguous" in m:
        return "ambiguous_column"
    if "misuse of aggregate" in m:
        return "group_fn_not_allowed"
    if "interrupted" in m:
        return "timeout"
    if "ora-01861" in m:
        return "date_format"
    if "not authorized" in m or "prohibited" in m:
        return "forbidden"
    if "syntax error" in m or "incomplete input" in m or "unrecognized token" in m:
        return "syntax"
    return "other_error"


class SQLiteEngine:
    key = "sqlite"
    label = "SQLite (émulation Oracle)"

    def __init__(self, datasets: dict[str, Dataset], dialect: str = "oracle",
                 timeout_ms: int = 3000, max_rows: int = 200, strict: bool = True):
        self.datasets = datasets
        self.dialect = dialect
        self.timeout_ms = timeout_ms
        self.max_rows = max_rows
        self.strict = strict
        self._masters: dict[str, sqlite3.Connection] = {}
        self._locks: dict[str, threading.Lock] = {}
        for ds in datasets.values():
            self._masters[ds.id] = self._build(ds)
            self._locks[ds.id] = threading.Lock()

    @staticmethod
    def _build(ds: Dataset) -> sqlite3.Connection:
        cx = sqlite3.connect(":memory:", check_same_thread=False)
        cx.executescript(ddl_sqlite(ds))
        for t in ds.tables:
            marks = ", ".join("?" * len(t.columns))
            cx.executemany(f"INSERT INTO {t.name} VALUES ({marks})", t.rows)
        cx.commit()
        return cx

    def _fresh(self, dataset_id: str) -> tuple[sqlite3.Connection, dict]:
        cx = sqlite3.connect(":memory:")
        with self._locks[dataset_id]:
            self._masters[dataset_id].backup(cx)
        state = _register(cx)
        cx.set_authorizer(_authorizer)
        return cx, state

    def run(self, sql: str, dataset_id: str) -> QueryResult:
        t0 = time.perf_counter()
        ds = self.datasets[dataset_id]
        prep = prepare(sql, ds.schema_map(), self.dialect, strict=self.strict)
        emulated = self.dialect == "oracle"
        if prep.failure:
            r = prep.failure
            r.engine, r.emulated = self.key, emulated
            r.notes = prep.notes + r.notes
            r.elapsed_ms = int((time.perf_counter() - t0) * 1000)
            return r
        cx, state = self._fresh(dataset_id)
        deadline = time.perf_counter() + self.timeout_ms / 1000
        cx.set_progress_handler(lambda: 1 if time.perf_counter() > deadline else 0, 2000)
        try:
            cur = cx.execute(prep.target_sql)
            cols = [d[0] for d in (cur.description or [])]
            raw = cur.fetchmany(self.max_rows + 1)
            rows = [[norm_value(v) for v in r] for r in raw[: self.max_rows]]
            headers = prep.headers if prep.headers and len(prep.headers) == len(cols) else [c.upper() for c in cols]
            return QueryResult(ok=True, columns=headers, rows=rows, truncated=len(raw) > self.max_rows,
                               engine=self.key, emulated=emulated, notes=prep.notes,
                               elapsed_ms=int((time.perf_counter() - t0) * 1000))
        except sqlite3.Error as e:
            if state.get("ora_01427"):
                return error("subquery_multiple_rows", "ORA-01427: single-row subquery returns more than one row",
                             "ORA-01427", engine=self.key, emulated=emulated,
                             elapsed_ms=int((time.perf_counter() - t0) * 1000))
            cat = _sqlite_category(str(e))
            msg = ("Délai dépassé : la requête a été interrompue." if cat == "timeout" else str(e))
            return error(cat, msg, engine=self.key, emulated=emulated,
                         elapsed_ms=int((time.perf_counter() - t0) * 1000))
        finally:
            cx.close()
