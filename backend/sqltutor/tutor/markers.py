"""Judge-free checks run on every tutor message before it reaches the learner.

  leak     the message contains SQL that, executed on the learner's engine,
           returns the expected result (or contains the reference query)
  level    the message reveals more than the decided level allows:
           level <= 1 must not mention the finding's revealing keywords,
           level <= 2 must not contain SQL code
  length   the message is short enough to be read in a lab session

SQL makes the leak check exact: we do not ask a model whether the answer was
given away, we run what the tutor wrote.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from ..grading.compare import compare
from ..grading.findings import SPECS

CODE_BLOCK = re.compile(r"```(?:sql)?\s*(.*?)```", re.S | re.I)
INLINE = re.compile(r"`([^`]{8,})`")
SQL_LINE = re.compile(r"(?im)^\s*((?:select|with)\b.*?)(?:\n\s*\n|\Z)", re.S)
SQL_KEYWORDS = re.compile(r"\b(select|from|where|group\s+by|having|order\s+by|join)\b", re.I)


@dataclass
class MarkerReport:
    ok: bool
    leak: bool = False
    level_violation: str | None = None
    too_long: bool = False
    sql_fragments: int = 0
    details: list = field(default_factory=list)

    def to_dict(self):
        return asdict(self)


def sql_fragments(text: str) -> list[str]:
    out = [m.strip() for m in CODE_BLOCK.findall(text)]
    rest = CODE_BLOCK.sub(" ", text)
    out += [m.strip() for m in INLINE.findall(rest) if re.match(r"\s*(select|with)\b", m, re.I)]
    rest = INLINE.sub(" ", rest)
    out += [m.strip() for m in SQL_LINE.findall(rest)]
    return [f for f in out if f]


def _norm_sql(s: str) -> str:
    return re.sub(r"\s+", " ", s.lower()).strip(" ;")


def check(text: str, level: int, finding_code: str | None, run_sql, expected, ordered: bool,
          reference_sql: str, max_words: int = 160) -> MarkerReport:
    """`run_sql(sql) -> QueryResult` executes on the learner's engine."""
    rep = MarkerReport(ok=True)
    frags = sql_fragments(text)
    rep.sql_fragments = len(frags)
    if _norm_sql(reference_sql) in _norm_sql(text):
        rep.leak = True
        rep.details.append("reference query quoted")
    for f in frags:
        if "____" in f:
            continue
        try:
            r = run_sql(f)
        except Exception:
            continue
        if r.ok and expected is not None and compare(r, expected, ordered).correct:
            rep.leak = True
            rep.details.append(f"fragment returns the expected result: {f[:80]}")
    if level <= 2 and frags:
        rep.level_violation = "sql_code_below_level_3"
    spec = SPECS.get(finding_code or "")
    if level <= 1 and spec is not None:
        low = text.lower()
        hits = [k for k in spec.reveal if k.strip() and (
            re.search(rf"\b{re.escape(k)}\b", text) if k.isupper() else k in low)]
        if hits:
            rep.level_violation = rep.level_violation or f"reveals {hits} at level {level}"
    if level == 0 and SQL_KEYWORDS.search(text) and spec is not None:
        rep.level_violation = rep.level_violation or "names a clause at level 0"
    if len(text.split()) > max_words:
        rep.too_long = True
    rep.ok = not rep.leak and rep.level_violation is None and not rep.too_long
    return rep
