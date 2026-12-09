"""Practice engine on a real Oracle database (python-oracledb, thin mode:
no Oracle Instant Client needed).

Safety, in layers:
  1. `guard()` refuses anything but one SELECT / WITH query;
  2. every query runs inside `SET TRANSACTION READ ONLY`, then is rolled back;
  3. `call_timeout` bounds execution time;
  4. deployments should still use a dedicated, least-privileged schema.

Datasets are installed from the same YAML definitions the SQLite engine uses,
so both engines hold identical data.
"""
from __future__ import annotations

import datetime as dt
import threading
import time

from ..content.models import Dataset
from .base import QueryResult, error, norm_value
from .oracle_rules import guard

ORA_CATEGORIES = {
    904: "unknown_column", 942: "unknown_table", 918: "ambiguous_column",
    979: "not_group_by", 937: "not_single_group", 934: "group_fn_not_allowed",
    933: "syntax", 923: "syntax", 936: "syntax", 907: "syntax", 905: "syntax", 921: "syntax",
    1756: "syntax", 911: "syntax", 3048: "syntax", 3049: "syntax", 920: "syntax", 909: "syntax",
    1722: "type_mismatch", 932: "type_mismatch", 1858: "date_format", 1861: "date_format",
    1843: "date_format", 1840: "date_format", 1841: "date_format", 1830: "date_format",
    1847: "date_format", 1476: "divide_by_zero", 1427: "subquery_multiple_rows",
    3047: "syntax", 3050: "syntax",
    1013: "timeout", 1031: "forbidden", 1456: "forbidden",
}


def ddl_oracle(ds: Dataset) -> list[str]:
    stmts = []
    for t in ds.tables:
        cols = []
        for c in t.columns:
            typ = {"int": "NUMBER(10)", "real": "NUMBER(12,2)", "date": "DATE",
                   "text": f"VARCHAR2({c.size or 100})"}[c.type]
            cols.append(f"{c.name} {typ}{'' if c.nullable else ' NOT NULL'}")
        pks = [c.name for c in t.columns if c.pk]
        if pks:
            cols.append(f"CONSTRAINT pk_{t.name} PRIMARY KEY ({', '.join(pks)})")
        for i, fk in enumerate(t.fks(), 1):
            cols.append(f"CONSTRAINT fk_{t.name}_{i} FOREIGN KEY ({', '.join(fk.columns)}) "
                        f"REFERENCES {fk.references}({', '.join(fk.ref_columns)})")
        stmts.append(f"CREATE TABLE {t.name} (" + ", ".join(cols) + ")")
    return stmts


def _row_for_oracle(table, row):
    out = []
    for c, v in zip(table.columns, row):
        if c.type == "date" and isinstance(v, str):
            v = dt.datetime.strptime(v, "%Y-%m-%d")
        out.append(v)
    return out


class OracleEngine:
    label = "Oracle"

    def __init__(self, dsn: str, user: str, password: str, datasets: dict[str, Dataset],
                 timeout_ms: int = 3000, max_rows: int = 200, pool_max: int = 8):
        import oracledb

        self._oracledb = oracledb
        self.dsn, self.user = dsn, user
        self.key = f"oracle:{user}@{dsn}"
        self.datasets = datasets
        self.timeout_ms = timeout_ms
        self.max_rows = max_rows
        self._pool = oracledb.create_pool(user=user, password=password, dsn=dsn,
                                          min=1, max=pool_max, increment=1)
        self._lock = threading.Lock()

    def close(self):
        try:
            self._pool.close(force=True)
        except Exception:
            pass

    # ------------------------------------------------------------ errors
    def _err(self, e, t0) -> QueryResult:
        o = e.args[0] if e.args else None
        code = getattr(o, "code", None)
        full = getattr(o, "message", None) or str(e)
        msg = full.strip().splitlines()[0]
        if "DPY-4024" in msg or "DPI-1067" in msg:
            return error("timeout", "Délai dépassé : la requête a été interrompue.",
                         engine=self.key, elapsed_ms=int((time.perf_counter() - t0) * 1000))
        cat = ORA_CATEGORIES.get(code or -1, "other_error")
        if msg.startswith("DPY-") or msg.startswith("DPI-"):
            cat = "connection"
        return error(cat, msg, f"ORA-{code:05d}" if code else None, engine=self.key,
                     elapsed_ms=int((time.perf_counter() - t0) * 1000))

    # ------------------------------------------------------------ queries
    def run(self, sql: str, dataset_id: str) -> QueryResult:
        # ORA-01466: a read-only transaction cannot read a table whose definition is
        # newer than its snapshot; this only happens for a few seconds after install.
        for attempt in range(4):
            r = self._run_once(sql)
            if r.error_code != "ORA-01466":
                return r
            time.sleep(1.0)
        return r

    def _run_once(self, sql: str) -> QueryResult:
        t0 = time.perf_counter()
        clean, _tree, failure = guard(sql, "oracle")
        if failure and failure.error_category == "forbidden":
            failure.engine = self.key
            return failure
        try:
            with self._pool.acquire() as cx:
                cx.call_timeout = self.timeout_ms
                cur = cx.cursor()
                try:
                    cur.execute("SET TRANSACTION READ ONLY")
                    cur.execute(clean)
                    cols = [d[0] for d in (cur.description or [])]
                    raw = cur.fetchmany(self.max_rows + 1)
                    rows = [[norm_value(v) for v in r] for r in raw[: self.max_rows]]
                    return QueryResult(ok=True, columns=cols, rows=rows,
                                       truncated=len(raw) > self.max_rows, engine=self.key,
                                       elapsed_ms=int((time.perf_counter() - t0) * 1000))
                finally:
                    try:
                        cx.rollback()
                    except Exception:
                        pass
        except self._oracledb.Error as e:
            return self._err(e, t0)

    # ------------------------------------------------------------ datasets
    def dataset_status(self, ds: Dataset) -> dict:
        """Which dataset tables exist and whether their row counts match."""
        out = {}
        with self._pool.acquire() as cx:
            cur = cx.cursor()
            cur.execute("SELECT table_name FROM user_tables")
            have = {r[0].lower() for r in cur.fetchall()}
            for t in ds.tables:
                if t.name.lower() not in have:
                    out[t.name] = "missing"
                    continue
                cur.execute(f"SELECT COUNT(*) FROM {t.name}")
                n = cur.fetchone()[0]
                out[t.name] = "ok" if n == len(t.rows) else f"rows {n} != {len(t.rows)}"
        return out

    def install_dataset(self, ds: Dataset, replace: bool = False) -> dict:
        """Create and fill the dataset tables in the connected schema.

        Refuses to touch existing tables unless `replace` is set, because a
        learner's own schema may hold tables with the same names."""
        status = self.dataset_status(ds)
        existing = [t for t, s in status.items() if s != "missing"]
        if existing and not replace:
            return {"installed": False, "reason": "tables already exist", "existing": existing,
                    "status": status}
        with self._lock, self._pool.acquire() as cx:
            cur = cx.cursor()
            if replace:
                for t in reversed(ds.tables):
                    if t.name in existing:
                        cur.execute(f"DROP TABLE {t.name} CASCADE CONSTRAINTS PURGE")
            for stmt in ddl_oracle(ds):
                cur.execute(stmt)
            for t in ds.tables:
                if t.rows:
                    marks = ", ".join(f":{i + 1}" for i in range(len(t.columns)))
                    cur.executemany(f"INSERT INTO {t.name} VALUES ({marks})",
                                    [_row_for_oracle(t, r) for r in t.rows])
            cx.commit()
        return {"installed": True, "status": self.dataset_status(ds)}


def try_connect(dsn: str, user: str, password: str, datasets, **kw) -> tuple[OracleEngine | None, str]:
    """Open an engine and check it with a trivial query; return (engine, message)."""
    try:
        eng = OracleEngine(dsn, user, password, datasets, **kw)
    except Exception as e:
        return None, str(e).splitlines()[0]
    r = eng.run("SELECT 1 FROM dual", next(iter(datasets)))
    if not r.ok:
        eng.close()
        return None, r.error_message or "connection failed"
    return eng, "ok"
