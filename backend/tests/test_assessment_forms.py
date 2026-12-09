"""The revision study's pre/post tests (inf3080_revision/assessments.yaml on the
centre_sportif dataset): each item separates the usual mistake from a right answer,
accepts the usual correct variants, and forms A and B are parallel."""
import pytest

from sqltutor.config import PACKAGE_DIR
from sqltutor.service import Runtime

from .conftest import make_settings

REVISION = PACKAGE_DIR / "content" / "courses" / "inf3080_revision"


@pytest.fixture(scope="module")
def rt(tmp_path_factory):
    return Runtime(make_settings(tmp_path_factory.mktemp("forms"), course_dir=REVISION))


def item(rt, iid):
    form = rt.course.form(iid[0])
    return form, next(i for i in form.items if i.id == iid)


def graded(rt, iid, sql):
    form, it = item(rt, iid)
    r, cmp, correct, reads, matched = rt.grade(rt.sqlite, f"assessment:{form.id}", it, sql, form.dataset)
    return r, correct


JOIN_NAT = ("SELECT M.no_membre, M.nom, M.prenom, I.no_groupe, I.code_saison, G.code_moniteur FROM Inscription I "
            "JOIN Groupe G ON {on} JOIN Membre M ON M.no_membre = I.no_membre WHERE I.code_activite = 'NAT'")
JOIN_GAG = ("SELECT G.code_activite, G.no_groupe, M.no_membre, M.nom, M.prenom FROM Groupe G JOIN Inscription I "
            "ON {on} JOIN Membre M ON M.no_membre = I.no_membre WHERE G.code_moniteur = 'GAGP1' AND G.code_saison = 12026")
IN_ROY = ("SELECT {d} M.no_membre, M.nom, M.prenom FROM Membre M JOIN Inscription I ON I.no_membre = M.no_membre "
          "WHERE I.code_activite IN (SELECT I2.code_activite FROM Inscription I2 JOIN Membre M2 "
          "ON M2.no_membre = I2.no_membre WHERE M2.nom = 'Roy' AND M2.prenom = 'Julie') AND {excl}")
IN_GAG = ("SELECT {d} Mo.code_moniteur, Mo.nom, Mo.prenom FROM Moniteur Mo JOIN Groupe G ON G.code_moniteur = Mo.code_moniteur "
          "WHERE G.code_activite IN (SELECT G2.code_activite FROM Groupe G2 JOIN Moniteur M2 "
          "ON M2.code_moniteur = G2.code_moniteur WHERE M2.nom = 'Gagnon' AND M2.prenom = 'Paul') AND {excl}")

WRONG = [
    # 1: part of the composite key
    ("A1", JOIN_NAT.format(on="G.code_activite = I.code_activite")),
    ("A1", JOIN_NAT.format(on="G.code_activite = I.code_activite AND G.no_groupe = I.no_groupe")),
    ("A1", JOIN_NAT.format(on="G.code_activite = I.code_activite AND G.code_saison = I.code_saison")),
    ("B1", JOIN_GAG.format(on="I.code_activite = G.code_activite")),
    ("B1", JOIN_GAG.format(on="I.code_activite = G.code_activite AND I.no_groupe = G.no_groupe")),
    ("B1", JOIN_GAG.format(on="I.code_activite = G.code_activite AND I.code_saison = G.code_saison")),
    # 2: the zeros
    ("A2", "SELECT M.no_membre, M.nom, M.prenom, COUNT(I.no_membre) FROM Membre M LEFT JOIN Inscription I "
           "ON I.no_membre = M.no_membre WHERE I.date_abandon IS NULL GROUP BY M.no_membre, M.nom, M.prenom "
           "ORDER BY M.no_membre"),
    ("A2", "SELECT M.no_membre, M.nom, M.prenom, COUNT(*) FROM Membre M LEFT JOIN Inscription I "
           "ON I.no_membre = M.no_membre AND I.date_abandon IS NULL GROUP BY M.no_membre, M.nom, M.prenom "
           "ORDER BY M.no_membre"),
    ("A2", "SELECT M.no_membre, M.nom, M.prenom, COUNT(I.no_membre) FROM Membre M JOIN Inscription I "
           "ON I.no_membre = M.no_membre AND I.date_abandon IS NULL GROUP BY M.no_membre, M.nom, M.prenom "
           "ORDER BY M.no_membre"),
    ("B2", "SELECT Mo.code_moniteur, Mo.nom, Mo.prenom, COUNT(G.code_moniteur) FROM Moniteur Mo LEFT JOIN Groupe G "
           "ON G.code_moniteur = Mo.code_moniteur WHERE G.code_saison = 32025 "
           "GROUP BY Mo.code_moniteur, Mo.nom, Mo.prenom ORDER BY Mo.code_moniteur"),
    ("B2", "SELECT Mo.code_moniteur, Mo.nom, Mo.prenom, COUNT(*) FROM Moniteur Mo LEFT JOIN Groupe G "
           "ON G.code_moniteur = Mo.code_moniteur AND G.code_saison = 32025 "
           "GROUP BY Mo.code_moniteur, Mo.nom, Mo.prenom ORDER BY Mo.code_moniteur"),
    ("B2", "SELECT Mo.code_moniteur, Mo.nom, Mo.prenom, COUNT(G.code_moniteur) FROM Moniteur Mo JOIN Groupe G "
           "ON G.code_moniteur = Mo.code_moniteur AND G.code_saison = 32025 "
           "GROUP BY Mo.code_moniteur, Mo.nom, Mo.prenom ORDER BY Mo.code_moniteur"),
    # 3: De Morgan, DISTINCT, no exclusion
    ("A3", IN_ROY.format(d="DISTINCT", excl="M.nom <> 'Roy' AND M.prenom <> 'Julie'")),
    ("A3", IN_ROY.format(d="", excl="NOT (M.nom = 'Roy' AND M.prenom = 'Julie')")),
    ("A3", IN_ROY.format(d="DISTINCT", excl="1 = 1")),
    ("B3", IN_GAG.format(d="DISTINCT", excl="Mo.nom <> 'Gagnon' AND Mo.prenom <> 'Paul'")),
    ("B3", IN_GAG.format(d="", excl="NOT (Mo.nom = 'Gagnon' AND Mo.prenom = 'Paul')")),
    ("B3", IN_GAG.format(d="DISTINCT", excl="1 = 1")),
    # 4: the average is over groups of rows, not rows
    ("A4", "SELECT code_activite, COUNT(*) FROM Inscription GROUP BY code_activite "
           "HAVING COUNT(*) > (SELECT COUNT(*) FROM Inscription) / (SELECT COUNT(*) FROM Membre)"),
    ("B4", "SELECT code_moniteur, COUNT(*) FROM Groupe GROUP BY code_moniteur "
           "HAVING COUNT(*) > (SELECT AVG(max_places) FROM Groupe) / 10"),
]

RIGHT = [
    ("A1", "SELECT M.no_membre, M.nom, M.prenom, G.no_groupe, G.code_saison, G.code_moniteur "
           "FROM Membre M, Inscription I, Groupe G WHERE M.no_membre = I.no_membre AND G.code_activite = I.code_activite "
           "AND G.no_groupe = I.no_groupe AND G.code_saison = I.code_saison AND G.code_activite = 'NAT'"),
    ("B1", "SELECT I.code_activite, I.no_groupe, M.no_membre, M.nom, M.prenom FROM Inscription I "
           "NATURAL JOIN Groupe G JOIN Membre M ON M.no_membre = I.no_membre "
           "WHERE G.code_moniteur = 'GAGP1' AND I.code_saison = 12026"),
    ("A2", "SELECT M.no_membre, M.nom, M.prenom, (SELECT COUNT(*) FROM Inscription I WHERE I.no_membre = M.no_membre "
           "AND I.date_abandon IS NULL) FROM Membre M ORDER BY M.no_membre"),
    ("B2", "SELECT Mo.code_moniteur, Mo.nom, Mo.prenom, (SELECT COUNT(*) FROM Groupe G WHERE G.code_moniteur = "
           "Mo.code_moniteur AND G.code_saison = 32025) FROM Moniteur Mo ORDER BY 1"),
    ("A3", "SELECT M.no_membre, M.nom, M.prenom FROM Membre M WHERE NOT (M.nom = 'Roy' AND M.prenom = 'Julie') "
           "AND EXISTS (SELECT 1 FROM Inscription I WHERE I.no_membre = M.no_membre AND I.code_activite IN "
           "(SELECT I2.code_activite FROM Inscription I2 JOIN Membre M2 ON M2.no_membre = I2.no_membre "
           "WHERE M2.nom = 'Roy' AND M2.prenom = 'Julie'))"),
    ("B3", IN_GAG.format(d="DISTINCT", excl="(Mo.nom <> 'Gagnon' OR Mo.prenom <> 'Paul')")),
    ("A4", "SELECT code_activite, COUNT(*) AS n FROM Inscription GROUP BY code_activite HAVING COUNT(*) > "
           "(SELECT AVG(n) FROM (SELECT COUNT(*) n FROM Inscription GROUP BY code_activite))"),
    ("B4", "SELECT code_moniteur, COUNT(*) FROM Groupe GROUP BY code_moniteur HAVING COUNT(*) > "
           "(SELECT AVG(COUNT(*)) FROM Groupe GROUP BY code_moniteur)"),
]


def test_forms_are_parallel(rt):
    a, b = rt.course.form("A"), rt.course.form("B")
    assert len(a.items) == len(b.items) == 4
    for x, y in zip(a.items, b.items):
        assert (x.kcs, x.ordered) == (y.kcs, y.ordered), (x.id, y.id)
    used = {e.dataset for e in rt.course.exercises}
    assert a.dataset == b.dataset == "centre_sportif" and a.dataset not in used     # never seen in practice


def test_references_run_and_return_rows(rt):
    for form in rt.course.assessments:
        for it in form.items:
            r = rt.sqlite.run(it.solution, form.dataset)
            assert r.ok and r.rows, (it.id, r.error_message)
            asks = any(w in it.prompt["fr"].lower() for w in ("trier", "trié", "ordre"))
            assert it.ordered == asks, it.id


@pytest.mark.parametrize("iid,sql", WRONG)
def test_usual_mistake_is_wrong(rt, iid, sql):
    r, correct = graded(rt, iid, sql)
    assert not correct, (iid, r.rows if r.ok else r.error_code)


@pytest.mark.parametrize("iid,sql", RIGHT)
def test_correct_variant_is_right(rt, iid, sql):
    r, correct = graded(rt, iid, sql)
    assert correct, (iid, r.error_message if not r.ok else r.rows)


def test_every_item_has_a_mistake_and_a_variant():
    ids = {f"{f}{k}" for f in "AB" for k in range(1, 5)}
    assert {i for i, _ in WRONG} == ids and {i for i, _ in RIGHT} == ids
