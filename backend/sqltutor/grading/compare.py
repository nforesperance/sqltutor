"""Compare a learner's result with the expected result.

Rules (each is a decision a teacher would make, and each is tested):
  * rows are compared as multisets unless the exercise is `ordered`;
  * values are compared after engine-neutral normalization (33 == 33.0);
  * column names never matter; column *order* does not matter either
    (the learner gets a note), because the prompt describes content, not layout;
  * column count must match.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field
from itertools import permutations

from ..sandbox.base import QueryResult


def _t(row):
    return tuple(row)


@dataclass
class Comparison:
    correct: bool
    reason: str                      # match | error | column_count | order | rows
    n_expected_rows: int = 0
    n_got_rows: int = 0
    n_expected_cols: int = 0
    n_got_cols: int = 0
    missing: list[list] = field(default_factory=list)     # expected rows absent from the result
    extra: list[list] = field(default_factory=list)       # result rows not expected
    same_set: bool = False           # equal as sets (differ only in duplicates)
    same_multiset: bool = False      # equal ignoring order
    column_permutation: list[int] | None = None
    notes: list[str] = field(default_factory=list)

    def to_dict(self):
        return asdict(self)


def _multiset_diff(got, exp_rows):
    g, e = Counter(map(_t, got)), Counter(map(_t, exp_rows))
    missing = list((e - g).elements())
    extra = list((g - e).elements())
    return [list(r) for r in missing], [list(r) for r in extra]


def compare(got: QueryResult, expected: QueryResult, ordered: bool, max_examples: int = 5) -> Comparison:
    if not expected.ok:
        raise RuntimeError(f"reference solution failed: {expected.error_message}")
    c = Comparison(correct=False, reason="error", n_expected_rows=len(expected.rows),
                   n_expected_cols=len(expected.columns))
    if not got.ok:
        return c
    c.n_got_rows, c.n_got_cols = len(got.rows), len(got.columns)
    if c.n_got_cols != c.n_expected_cols:
        c.reason = "column_count"
        return c

    rows = got.rows
    perm = None
    if Counter(map(_t, rows)) != Counter(map(_t, expected.rows)) and 1 < c.n_got_cols <= 6:
        target = Counter(map(_t, expected.rows))
        for p in permutations(range(c.n_got_cols)):
            if list(p) == list(range(c.n_got_cols)):
                continue
            cand = [[r[i] for i in p] for r in rows]
            if Counter(map(_t, cand)) == target:
                perm, rows = list(p), cand
                break
    if perm:
        c.column_permutation = perm
        c.notes.append("columns_reordered")

    c.same_multiset = Counter(map(_t, rows)) == Counter(map(_t, expected.rows))
    c.same_set = set(map(_t, rows)) == set(map(_t, expected.rows))
    missing, extra = _multiset_diff(rows, expected.rows)
    c.missing, c.extra = missing[:max_examples], extra[:max_examples]

    if c.same_multiset and (not ordered or [list(r) for r in rows] == [list(r) for r in expected.rows]):
        c.correct, c.reason = True, "match"
    elif c.same_multiset:
        c.reason = "order"
    else:
        c.reason = "rows"
    if got.truncated:
        c.notes.append("result_truncated")
    return c
