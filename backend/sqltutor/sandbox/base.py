"""Shared types for practice engines: query results, error categories, value normalization."""
from __future__ import annotations

import datetime as dt
import math
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from typing import Protocol

# Error categories shared by all engines. The Oracle code (when known) is kept
# separately; categories are what diagnosis, help and analysis use.
ERROR_CATEGORIES = {
    "syntax", "unknown_table", "unknown_column", "ambiguous_column",
    "not_group_by", "not_single_group", "group_fn_not_allowed",
    "type_mismatch", "date_format", "divide_by_zero", "subquery_multiple_rows",
    "forbidden", "timeout", "unsupported_feature", "connection", "other_error",
}


@dataclass
class QueryResult:
    ok: bool
    columns: list[str] = field(default_factory=list)
    rows: list[list] = field(default_factory=list)       # normalized values
    truncated: bool = False
    error_category: str | None = None
    error_code: str | None = None      # e.g. "ORA-00979"
    error_message: str | None = None
    engine: str = ""
    emulated: bool = False             # True when Oracle behaviour is emulated on SQLite
    notes: list[str] = field(default_factory=list)
    elapsed_ms: int = 0

    def to_dict(self) -> dict:
        return asdict(self)


def error(category: str, message: str, code: str | None = None, **kw) -> QueryResult:
    assert category in ERROR_CATEGORIES, category
    return QueryResult(ok=False, error_category=category, error_message=message, error_code=code, **kw)


def norm_value(v):
    """Make values comparable across engines: 33 == 33.0 == Decimal('33.00'),
    dates rendered as ISO strings, floats rounded to absorb binary noise."""
    if v is None:
        return None
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, (int,)):
        return v
    if isinstance(v, (float, Decimal)):
        f = float(v)
        if math.isnan(f) or math.isinf(f):
            return str(f)
        r = round(f, 6)
        return int(r) if r == int(r) else r
    if isinstance(v, dt.datetime):
        if v.time() == dt.time(0, 0):
            return v.date().isoformat()
        return v.isoformat(sep=" ", timespec="seconds")
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, (bytes, bytearray, memoryview)):
        return bytes(v).hex()
    if hasattr(v, "read"):   # Oracle LOB
        return str(v.read())
    return str(v)


class Engine(Protocol):
    key: str          # identifies the engine instance (cache key for expected results)
    label: str

    def run(self, sql: str, dataset_id: str) -> QueryResult: ...
