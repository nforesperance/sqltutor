"""Content checks: the bugs found in PSQLTutor (unstated row order, a post-test
item identical to a practice item) must be impossible to reintroduce."""
import re

import pytest


def test_every_reference_solution_runs_and_returns_rows(content, engine):
    items = [(e.id, e.dataset, e.solution) for e in content.course.exercises] + \
            [(i.id, f.dataset, i.solution) for f in content.course.assessments for i in f.items]
    for iid, ds, sql in items:
        r = engine.run(sql, ds)
        assert r.ok, (iid, r.error_message)
        assert r.rows, f"{iid} returns no rows"


@pytest.mark.parametrize("kind", ["exercises", "assessments"])
def test_ordered_iff_solution_orders_and_prompt_says_so(content, kind):
    items = content.course.exercises if kind == "exercises" else \
        [i for f in content.course.assessments for i in f.items]
    order_words = re.compile(r"\b(sort|sorted|by|order|from cheapest|from most|shown last)\b", re.I)
    for it in items:
        has_order_by = "order by" in it.solution.lower()
        assert it.ordered == has_order_by, f"{it.id}: ordered={it.ordered} but ORDER BY={has_order_by}"
        if it.ordered:
            assert order_words.search(it.prompt["en"]), f"{it.id}: prompt does not state the order"


def test_assessments_use_a_dataset_never_used_in_practice(content):
    practice = {e.dataset for e in content.course.exercises}
    for f in content.course.assessments:
        assert f.dataset not in practice


def test_no_assessment_item_duplicates_a_practice_prompt(content):
    practice = {e.prompt["fr"].lower() for e in content.course.exercises}
    for f in content.course.assessments:
        for it in f.items:
            assert it.prompt["fr"].lower() not in practice


def test_parallel_forms_cover_the_same_kcs(content):
    a, b = content.course.form("A"), content.course.form("B")
    assert len(a.items) == len(b.items)
    for x, y in zip(a.items, b.items):
        assert set(x.kcs) & set(y.kcs), (x.id, y.id)


def test_every_kc_is_practised(content):
    used = {k for e in content.course.exercises for k in e.kcs}
    assert used == {k.id for k in content.course.kcs}
