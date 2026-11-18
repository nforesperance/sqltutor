"""Grading and diagnosis."""
import pytest

from sqltutor.grading.compare import compare
from sqltutor.grading.diagnose import COMPLETION_CLAUSE, completion_clause, completion_problem, diagnose
from sqltutor.grading.findings import SPECS
from sqltutor.sandbox.base import QueryResult, norm_value


def qr(rows, ncols=None):
    ncols = ncols or (len(rows[0]) if rows else 1)
    return QueryResult(ok=True, columns=[f"C{i}" for i in range(ncols)], rows=rows)


def test_numbers_and_dates_normalize_across_engines():
    import datetime as dt
    from decimal import Decimal
    assert norm_value(33.0) == norm_value(33) == norm_value(Decimal("33.00")) == 33
    assert norm_value(0.1 + 0.2) == 0.3
    assert norm_value(dt.datetime(2026, 9, 1)) == "2026-09-01"


def test_unordered_comparison_ignores_row_order():
    assert compare(qr([[2], [1]]), qr([[1], [2]]), ordered=False).correct


def test_ordered_comparison_requires_order():
    c = compare(qr([[2], [1]]), qr([[1], [2]]), ordered=True)
    assert not c.correct and c.reason == "order"


def test_column_order_is_accepted_with_a_note():
    c = compare(qr([["Montreal", "Aline"]]), qr([["Aline", "Montreal"]]), ordered=True)
    assert c.correct and c.column_permutation == [1, 0]


def test_duplicates_matter():
    c = compare(qr([[1], [1], [2]]), qr([[1], [2]]), ordered=False)
    assert not c.correct and c.same_set and not c.same_multiset


def test_column_count_must_match():
    assert compare(qr([[1, 2]]), qr([[1]]), ordered=False).reason == "column_count"


CASES = [
    ("P1", "SELECT nom ville FROM client ORDER BY nom", "missing_comma"),
    ("P2", "SELECT nom FROM client WHERE ville = 'montreal' ORDER BY nom", "literal_case"),
    ("P2", "SELECT nom FROM client ORDER BY nom", "filter_too_loose"),
    ("P4", "SELECT id, date_cmd FROM commande WHERE statut = 'livree' AND date_cmd > DATE '2026-09-10' "
           "ORDER BY date_cmd", "filter_too_strict"),
    ("P5", "SELECT ville FROM client WHERE ville IS NOT NULL ORDER BY ville", "missing_distinct"),
    ("P6", "SELECT nom FROM client WHERE ville = NULL", "null_equality"),
    ("G1", "SELECT statut, COUNT(*) FROM commande", "not_single_group"),
    ("G1", "SELECT statut, COUNT(*) FROM commande GROUP BY statut ORDER BY statut DESC", "wrong_order"),
    ("H1", "SELECT produit_id, SUM(quantite) FROM ligne GROUP BY produit_id ORDER BY produit_id", "missing_having"),
    ("H1", "SELECT produit_id, SUM(quantite) FROM ligne WHERE SUM(quantite) >= 5 GROUP BY produit_id",
     "group_fn_not_allowed"),
    ("J1", "SELECT c.nom, k.date_cmd FROM client c, commande k ORDER BY c.nom, k.date_cmd", "missing_join_condition"),
    ("L1", "SELECT c.nom, k.id FROM client c JOIN commande k ON k.client_id = c.id ORDER BY c.nom, k.id",
     "needs_outer_join"),
    ("L2", "SELECT c.nom, COUNT(k.id) FROM client c LEFT JOIN commande k ON k.client_id = c.id "
           "WHERE k.statut = 'annulee' GROUP BY c.nom ORDER BY c.nom", "outer_condition_in_where"),
    ("L2", "SELECT c.nom, COUNT(*) FROM client c LEFT JOIN commande k ON k.client_id = c.id "
           "AND k.statut = 'annulee' GROUP BY c.nom ORDER BY c.nom", "count_star_outer"),
    ("G3", "SELECT produit_id, COUNT(quantite) FROM ligne GROUP BY produit_id ORDER BY produit_id",
     "aggregate_mismatch"),
    ("J5", "SELECT c.nom FROM client c JOIN commande k ON k.client_id = c.id JOIN ligne l ON l.commande_id = k.id "
           "JOIN produit p ON p.id = l.produit_id WHERE p.categorie = 'peripherique' ORDER BY c.nom",
     "missing_distinct"),
    ("A1", "SELECT COUNT(*) FROM commande WHERE statut = 'livree'", "wrong_values"),
]


@pytest.mark.parametrize("eid,sql,code", CASES)
def test_diagnosis_names_the_beginner_error(content, engine, eid, sql, code):
    ex = content.course.exercise(eid)
    ds = content.datasets[ex.dataset]
    r = engine.run(sql, ex.dataset)
    expected = engine.run(ex.solution, ex.dataset)
    cmp = compare(r, expected, ex.ordered) if r.ok else None
    d = diagnose(sql, r, cmp, ex.solution, ds, ex.kcs)
    assert d.primary is not None and d.primary.code == code, [f.code for f in d.findings]


def test_every_finding_has_all_ladder_texts_in_both_languages():
    for code, s in SPECS.items():
        for field in (s.symptom, s.locate, s.rule):
            assert field.get("fr") and field.get("en"), code


@pytest.mark.parametrize("eid", ["L2", "H1", "G1", "J1", "P5", "S1", "J3"])
def test_completion_problem_never_runs_and_hides_the_fix_clause(content, engine, eid):
    ex = content.course.exercise(eid)
    for code in COMPLETION_CLAUSE:
        clause = completion_clause(code, ex.solution)
        cp = completion_problem(ex.solution, clause)
        assert "____" in cp
        assert not engine.run(cp, ex.dataset).ok


def test_completion_for_outer_condition_blanks_the_on_clause(content):
    ex = content.course.exercise("L2")
    cp = completion_problem(ex.solution, completion_clause("outer_condition_in_where", ex.solution))
    assert "annulee" not in cp
