"""The INF3080 revision course and the study instrumentation around it:
content (composite keys, figures, accepted answers), Oracle emulation the
revision queries depend on, the diagnoses they trigger, and consent,
questionnaires, ratings, telemetry and the export."""
import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient

from sqltutor.api import main as api
from sqltutor.config import PACKAGE_DIR
from sqltutor.content.loader import load_content
from sqltutor.grading.compare import compare, order_key_columns
from sqltutor.sandbox.base import QueryResult
from sqltutor.service import Runtime

from .conftest import make_settings

REVISION = PACKAGE_DIR / "content" / "courses" / "inf3080_revision"


@pytest.fixture(scope="module")
def rev_content():
    return load_content(REVISION, PACKAGE_DIR / "content" / "datasets")


@pytest.fixture
def rc(tmp_path):
    api.STATE.clear()
    api.STATE["rt"] = Runtime(make_settings(tmp_path, course_dir=REVISION))
    with TestClient(api.app) as c:
        yield c
    api.STATE.clear()


def join(c, name="alice", consent=None):
    r = c.post("/api/join", json={"pseudonym": name, "lang": "fr"})
    assert r.status_code == 200, r.text
    H = {"Authorization": f"Bearer {r.json()['token']}"}
    if consent is not None:
        assert c.post("/api/consent", headers=H, json={"given": consent}).status_code == 200
    return H


def teacher(c):
    return {"Authorization": "Bearer " + c.post("/api/teacher/login", json={"password": "change-me"}).json()["token"]}


def submit(c, H, eid, sql):
    r = c.post(f"/api/exercises/{eid}/submit", headers=H, json={"sql": sql})
    assert r.status_code == 200, r.text
    return r.json()


def primary_finding(c, H):
    ev = c.get("/api/teacher/events?limit=50", headers=teacher(c)).json()["events"]
    sub = next(e for e in ev if e["type"] == "SUBMIT")
    return (sub["data"]["diagnosis"]["primary"] or {}).get("code")


# ------------------------------------------------------------------ content

def test_revision_references_run_and_accepted_answers_differ(rev_content, engine):
    from sqltutor.sandbox.sqlite_engine import SQLiteEngine
    eng = SQLiteEngine(rev_content.datasets)
    for ex in rev_content.course.exercises:
        r = eng.run(ex.solution, ex.dataset)
        assert r.ok and r.rows, (ex.id, r.error_message)
        for alt in ex.accepted:
            a = eng.run(alt, ex.dataset)
            assert a.ok and a.rows != r.rows, (ex.id, alt)      # an accepted variant is a different reading


def test_ordered_iff_prompt_asks_for_order(rev_content):
    words = ("tri", "ordre", "sort", "order")
    for ex in rev_content.course.exercises:
        asks = any(w in ex.prompt["fr"].lower() for w in ("trier", "trié", "ordre"))
        assert ex.ordered == asks, ex.id
        assert any(w in ex.prompt["en"].lower() for w in words) == ex.ordered, ex.id


def test_r8_matches_published_credit_table(rev_content):
    """The PDF prints the result of PL/SQL exercise 3; the instructor's data reproduces it."""
    from sqltutor.sandbox.sqlite_engine import SQLiteEngine
    eng = SQLiteEngine(rev_content.datasets)
    r = eng.run(rev_content.course.exercise("R8").solution, "universite")
    published = {"DEGE10027801": 6, "DUGR08085001": 6, "EMEK10106501": 6, "LAVP08087001": 3, "MARA25087501": 9,
                 "MONC05127201": 3, "STEG03106901": 6, "TREY09087501": 0, "TREL14027801": 9, "TREJ18088001": 9,
                 "VANV05127201": 3}
    assert {row[0]: row[3] for row in r.rows} == published


SCRIPTS = PACKAGE_DIR.parent.parent / "revision"


@pytest.mark.skipif(not (SCRIPTS / "Revision-DossierEtudiant-insertion_V1.sql").exists(),
                    reason="instructor's scripts not in this checkout")
def test_universite_dataset_matches_instructor_scripts(tmp_path):
    """universite.yaml is generated from the instructor's scripts: regenerating it changes nothing."""
    import importlib.util
    import shutil
    tool = PACKAGE_DIR.parent.parent / "tools" / "sql_to_dataset.py"
    spec = importlib.util.spec_from_file_location("sql_to_dataset", tool)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    src = PACKAGE_DIR / "content" / "datasets" / "universite.yaml"
    out = tmp_path / "universite.yaml"
    shutil.copy(src, out)
    scripts = [SCRIPTS / "Revision-DossierEtudiant-creationTable_V1.sql",
               SCRIPTS / "Revision-DossierEtudiant-insertion_V1.sql"]
    assert mod.main([str(p) for p in scripts] + ["--out", str(out)]) == 0
    import yaml
    assert yaml.safe_load(out.read_text())["tables"] == yaml.safe_load(src.read_text())["tables"]


def test_composite_foreign_key_and_figures(rev_content):
    ds = rev_content.datasets["universite"]
    fks = {(fk.references, tuple(fk.columns)) for fk in ds.table("Inscription").fks()}
    assert ("GroupeCours", ("sigle", "no_groupe", "code_session")) in fks
    assert ("Etudiant", ("code_permanent",)) in fks
    assert rev_content.asset_path(ds.diagram.src) is not None
    assert rev_content.asset_path("../universite.yaml") is None          # never leaves assets/


def test_tie_tolerant_order():
    exp_ = QueryResult(ok=True, columns=["A", "B"], rows=[[1, "x"], [1, "y"], [2, "z"]])
    got = QueryResult(ok=True, columns=["A", "B"], rows=[[1, "y"], [1, "x"], [2, "z"]])
    assert compare(got, exp_, ordered=True, order_key=[0]).correct
    assert not compare(got, exp_, ordered=True).correct
    bad = QueryResult(ok=True, columns=["A", "B"], rows=[[2, "z"], [1, "x"], [1, "y"]])
    assert compare(bad, exp_, ordered=True, order_key=[0]).reason == "order"
    assert order_key_columns("SELECT nom, prix FROM produit ORDER BY 2") == [1]
    assert order_key_columns("SELECT nom FROM client ORDER BY ville") is None


# ------------------------------------------------------------------ Oracle emulation

@pytest.mark.parametrize("sql,code", [
    ("SELECT name FROM orchestras WHERE city_origin = (SELECT city FROM concerts WHERE year = 2013)", "ORA-01427"),
    ("SELECT o.name FROM orchestras AS o", "ORA-00933"),
    ("SELECT AVG(d.n) FROM (SELECT COUNT(*) n FROM members GROUP BY orchestra_id) AS d", "ORA-00933"),
])
def test_oracle_errors_emulated(rev_content, sql, code):
    from sqltutor.sandbox.sqlite_engine import SQLiteEngine
    r = SQLiteEngine(rev_content.datasets).run(sql, "orchestres")
    assert not r.ok and r.error_code == code


@pytest.mark.parametrize("sql", [
    "SELECT name FROM orchestras WHERE city_origin = (SELECT DISTINCT city FROM concerts WHERE year = 2013)",
    "SELECT name, CAST(year AS VARCHAR(4)) AS y FROM orchestras o",
    "SELECT AVG(COUNT(id)) FROM members GROUP BY orchestra_id",
    "SELECT o.name, (SELECT COUNT(*) FROM members m WHERE m.orchestra_id = o.id) FROM orchestras o",
])
def test_oracle_valid_queries_run(rev_content, sql):
    from sqltutor.sandbox.sqlite_engine import SQLiteEngine
    r = SQLiteEngine(rev_content.datasets).run(sql, "orchestres")
    assert r.ok, r.error_message


def test_nested_aggregate_value(rev_content):
    from sqltutor.sandbox.sqlite_engine import SQLiteEngine
    r = SQLiteEngine(rev_content.datasets).run("SELECT MAX(COUNT(*)), MIN(COUNT(*)) FROM members GROUP BY orchestra_id",
                                               "orchestres")
    assert r.rows == [[5, 2]]


# ------------------------------------------------------------------ grading and diagnosis

def test_accepted_readings_and_diagnoses(rc):
    H = join(rc, consent=True)
    assert submit(rc, H, "R2", "SELECT codeProgramme, COUNT(*) FROM Etudiant GROUP BY codeProgramme")["correct"]
    # the PDF's solutions, as printed (identifiers are case-insensitive)
    assert submit(rc, H, "R1", "SELECT DISTINCT codeprogramme FROM Etudiant")["correct"]
    assert submit(rc, H, "R2", "SELECT Codeprogramme, COUNT(codeprogramme) AS Nombre FROM Etudiant "
                               "GROUP BY codeprogramme")["correct"]
    # the diagram's spelling is not the table's
    assert not submit(rc, H, "R1", "SELECT DISTINCT code_programme FROM Etudiant")["correct"]
    assert submit(rc, H, "R4", "SELECT E.code_permanent, E.nom, E.prenom, I.sigle, I.no_groupe, I.code_session "
                               "FROM Inscription I RIGHT JOIN Etudiant E ON E.code_permanent = I.code_permanent "
                               "ORDER BY E.code_permanent, I.code_session DESC")["correct"]


@pytest.mark.parametrize("eid,sql,finding", [
    ("R5", "SELECT GP.sigle, GP.no_groupe, GP.code_session, E.code_permanent, E.nom, E.prenom, I.note "
           "FROM GroupeCours GP JOIN Inscription I ON GP.sigle = I.sigle "
           "JOIN Etudiant E ON E.code_permanent = I.code_permanent WHERE I.sigle = 'INF1110'", "partial_key_join"),
    ("Q1", "SELECT name FROM orchestras WHERE city_origin = (SELECT city FROM concerts WHERE year = 2013)",
     "subquery_multiple_rows"),
    ("Q3", "SELECT name, position FROM members WHERE wage > "
           "(SELECT AVG(wage) FROM members WHERE position = 'violonistes')", "literal_not_in_data"),
    ("Q5", "SELECT o.name, COUNT(m.id) FROM orchestras AS o JOIN members m ON o.id = m.orchestra_id "
           "GROUP BY o.name", "table_alias_as"),
    ("R7", "SELECT DISTINCT P.code_professeur, P.nom, P.prenom FROM Professeur P JOIN GroupeCours GP "
           "ON GP.code_professeur = P.code_professeur WHERE GP.sigle IN (SELECT sigle FROM GroupeCours G "
           "JOIN Professeur Q ON Q.code_professeur = G.code_professeur WHERE Q.nom = 'Galois' "
           "AND Q.prenom = 'Evariste')", "filter_too_loose"),                       # Galois not excluded
    ("R3", "SELECT * FROM Inscription WHERE date_inscription > TO_DATE('2003-08-19', 'YYYY-MM-DD') "
           "AND date_inscription < TO_DATE('2003-08-20', 'YYYY-MM-DD')", "filter_too_strict"),
    ("R4", "SELECT E.code_permanent, E.nom, E.prenom, I.sigle, I.no_groupe, I.code_session FROM Etudiant E "
           "JOIN Inscription I ON E.code_permanent = I.code_permanent ORDER BY E.code_permanent", "needs_outer_join"),
    ("R6", "SELECT P.code_professeur, P.nom, P.prenom FROM Professeur P JOIN GroupeCours GP "
           "ON GP.code_professeur = P.code_professeur WHERE GP.sigle = 'INF1110'", "missing_distinct"),
])
def test_revision_diagnoses(rc, eid, sql, finding):
    H = join(rc, consent=True)
    assert not submit(rc, H, eid, sql)["correct"]
    assert primary_finding(rc, H) == finding


def test_wrong_columns_message_counts_columns(rc):
    H = join(rc, consent=True)
    rc.put("/api/teacher/settings", headers=teacher(rc), json={"key": "bounds:course", "value": {}})
    r = submit(rc, H, "R6", "SELECT P.code_professeur FROM Professeur P")
    assert primary_finding(rc, H) == "wrong_columns"
    assert r["detail"] is None or "1 au lieu de 3" in r["detail"]


# ------------------------------------------------------------------ study instrumentation

def test_exercise_view_has_figures_and_composite_keys(rc):
    H = join(rc, consent=True)
    v = rc.get("/api/exercises/R5", headers=H).json()
    assert v["title"] == "Requête 5" and v["dataset"]["diagram"]["src"] == "/media/universite-modele.jpg"
    ins = next(t for t in v["schema"] if t["name"] == "Inscription")
    assert {"columns": ["sigle", "no_groupe", "code_session"], "references": "GroupeCours",
            "ref_columns": ["sigle", "no_groupe", "code_session"]} in ins["foreign_keys"]
    img = rc.get(v["dataset"]["diagram"]["src"])
    assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"
    assert rc.get("/media/..%2Funiversite.yaml").status_code == 404
    assert rc.get("/media/..%2F..%2Fdatasets%2Funiversite.yaml").status_code == 404


def test_consent_flow_and_questionnaires(rc):
    study = rc.get("/api/study?lang=en").json()
    assert study["consent"]["version"] and {q["when"] for q in study["questionnaires"]} == {"start", "after_exercise", "end"}
    H = join(rc)
    st = rc.get("/api/course", headers=H).json()["study"]
    assert st == {"consent_answered": False, "consent": False, "consent_required": False, "questionnaires_done": []}
    assert rc.post("/api/questionnaires/profile", headers=H, json={"answers": {}}).status_code == 403   # no consent yet
    rc.post("/api/consent", headers=H, json={"given": True})
    bad = rc.post("/api/questionnaires/profile", headers=H, json={"answers": {"sql_background": "none"}})
    assert bad.status_code == 403                                   # required answers missing
    answers = {"sql_background": "course", "did_exercises": "no", "ai_use": "often", "se_joins": 4,
               "se_subqueries": 3, "se_grouping": 5, "se_nulls": 2}
    assert rc.post("/api/questionnaires/profile", headers=H, json={"answers": answers}).status_code == 200
    assert rc.post("/api/questionnaires/profile", headers=H,
                   json={"answers": {**answers, "se_joins": 6}}).status_code == 403          # out of scale
    assert rc.post("/api/questionnaires/exercise", headers=H, json={"answers": {"effort": 5}}).status_code == 404
    assert rc.post("/api/questionnaires/exercise", headers=H,
                   json={"scope": "R1", "answers": {"effort": 5, "tutor_helped": "a_little"}}).status_code == 200
    done = rc.get("/api/course", headers=H).json()["study"]["questionnaires_done"]
    assert sorted(done) == ["exercise:R1", "profile:"]


def test_ratings_and_telemetry(rc):
    H = join(rc, consent=True)
    rc.post("/api/exercises/R6/submit", headers=H, json={"sql": "SELECT nom FROM Professeur"})
    turn = rc.post("/api/exercises/R6/help", headers=H).json()["tutor"]
    assert turn and turn["id"]
    assert rc.post("/api/ratings", headers=H, json={"turn_id": "nope", "value": 1}).status_code == 404
    assert rc.post("/api/ratings", headers=H, json={"turn_id": turn["id"], "value": 3}).status_code == 403
    assert rc.post("/api/ratings", headers=H, json={"turn_id": turn["id"], "value": -1,
                                                    "reasons": ["too_vague", "bogus"]}).status_code == 200
    chat = rc.get("/api/exercises/R6", headers=H).json()["chat"]
    assert [m["rating"] for m in chat if m["turn_id"] == turn["id"]] == [-1]
    r = rc.post("/api/telemetry", headers=H, json={"events": [
        {"type": "UI_PASTE", "exercise_id": "R6", "t": 1, "data": {"target": "editor", "length": 42, "text": "x" * 9000,
                                                                   "learner_id": "spoof"}},
        {"type": "UI_FOCUS", "exercise_id": "R6", "t": 2, "data": {"state": "hidden"}},
        {"type": "NOT_ALLOWED", "data": {}},
    ]}).json()
    assert r["accepted"] == 2
    other = join(rc, "bob", consent=False)
    assert rc.post("/api/telemetry", headers=other, json={"events": [{"type": "UI_FOCUS", "data": {}}]}).json() == \
        {"accepted": 0}


def test_export_filters_consent_and_links_turns(rc):
    H = join(rc, consent=True)
    submit(rc, H, "R6", "SELECT nom FROM Professeur")
    turn = rc.post("/api/exercises/R6/help", headers=H).json()["tutor"]
    rc.post("/api/ratings", headers=H, json={"turn_id": turn["id"], "value": 1, "reasons": ["clear"]})
    rc.post("/api/telemetry", headers=H, json={"events": [
        {"type": "UI_PASTE", "exercise_id": "R6", "data": {"target": "editor", "length": 30}}]})
    submit(rc, H, "R6", "SELECT DISTINCT P.code_professeur, P.nom, P.prenom FROM Professeur P "
                        "JOIN GroupeCours GP ON GP.code_professeur = P.code_professeur WHERE GP.sigle = 'INF1110'")
    rc.post("/api/questionnaires/exercise", headers=H, json={"scope": "R6", "answers": {"effort": 3}})
    N = join(rc, "nina", consent=False)
    submit(rc, N, "R1", "SELECT 1 FROM dual")

    T = teacher(rc)
    z = zipfile.ZipFile(io.BytesIO(rc.get("/api/teacher/export", headers=T).content))
    man = json.loads(z.read("manifest.json"))
    assert man["consented_only"] and man["learners_excluded"] == 1 and man["versions"]["content"]
    assert "nina" not in z.read("events.jsonl").decode()

    import csv
    rows = lambda f: list(csv.DictReader(io.StringIO(z.read(f).decode())))   # noqa: E731
    help_turn = next(t for t in rows("tutor_turns.csv") if t["turn_id"] == turn["id"])
    assert help_turn["rating"] == "1" and help_turn["next_submit_correct"] == "True"
    ex = next(r for r in rows("exercise_summary.csv") if r["exercise_id"] == "R6")
    assert ex["solved"] == "True" and ex["submissions"] == "2" and ex["pastes"] == "1" and ex["ratings_up"] == "1"
    second = rows("attempts.csv")[1]
    assert second["pastes_since_prev"] == "1" and second["tutor_turns_since_prev"] == "1"
    assert rows("questionnaires.csv")[0]["question"] == "effort"
    assert rows("ratings.csv")[0]["move"]

    z_all = zipfile.ZipFile(io.BytesIO(rc.get("/api/teacher/export?include_all=true", headers=T).content))
    assert "nina" in z_all.read("participants.csv").decode()


def test_sql_to_dataset_converter(tmp_path):
    import importlib.util
    import yaml
    spec = importlib.util.spec_from_file_location("sql_to_dataset", PACKAGE_DIR.parent.parent / "tools" / "sql_to_dataset.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    script = tmp_path / "s.sql"
    script.write_text("""-- a comment; with a semicolon
PROMPT creating
DROP TABLE B;
ALTER SESSION SET NLS_DATE_FORMAT = 'DD/MM/YYYY';
CREATE TABLE A (id INTEGER PRIMARY KEY, label VARCHAR2(10) NOT NULL, price NUMBER(8,2), d DATE);
CREATE TABLE B (a_id INTEGER REFERENCES A, n NUMBER(3),
  CONSTRAINT pk_b PRIMARY KEY (a_id, n));
INSERT INTO A VALUES (1, 'l''un; deux', 9.5, '3/09/2003');
INSERT INTO A (label, id, d) VALUES ('x', 2, TO_DATE('2004-01-08', 'YYYY-MM-DD'));
INSERT INTO B VALUES (1, -4);
COMMIT;
SELECT * FROM A;
""")
    out = tmp_path / "d.yaml"
    assert mod.main([str(script), "--out", str(out)]) == 0
    d = yaml.safe_load(out.read_text())
    a, b = d["tables"]
    assert a["columns"] == [{"name": "id", "type": "int", "pk": True}, {"name": "label", "type": "text", "size": 10, "nullable": False},
                            {"name": "price", "type": "real"}, {"name": "d", "type": "date"}]
    assert a["rows"] == [[1, "l'un; deux", 9.5, "2003-09-03"], [2, "x", None, "2004-01-08"]]
    assert b["columns"][0] == {"name": "a_id", "type": "int", "pk": True, "references": "A.id"}
    assert b["columns"][1]["type"] == "int" and b["rows"] == [[1, -4]]
    from sqltutor.content.models import Dataset
    Dataset.model_validate(d)                                            # loads as a dataset
    bad = tmp_path / "bad.sql"
    bad.write_text("CREATE TABLE C (x INTEGER); INSERT INTO C VALUES (SYSDATE);")
    assert mod.main([str(bad), "--out", str(tmp_path / "bad.yaml")]) == 1  # refuses what it cannot read


def test_pre_post_tests_flow_and_export(rc):
    """The revision course runs counterbalanced pre/post tests; the export gives each learner's
    forms, scores, durations, pastes and time away during each test, counting a tab switch
    (hidden + blur, then visible + focus) once."""
    import csv
    H = join(rc, "bob", consent=True)
    st = rc.get("/api/course", headers=H).json()["assessment"]
    assert st["enabled"] and not st["pre_done"]
    pre = rc.get("/api/assessment/pre", headers=H).json()
    form = pre["form"]
    assert form in ("A", "B") and len(pre["items"]) == 4
    assert {t["name"] for t in pre["schema"]} >= {"Groupe", "Inscription", "Membre"}
    first = pre["items"][0]["id"]
    ref = {"A1": "SELECT M.no_membre, M.nom, M.prenom, I.no_groupe, I.code_saison, G.code_moniteur "
                 "FROM Inscription I JOIN Groupe G ON G.code_activite = I.code_activite AND G.no_groupe = I.no_groupe "
                 "AND G.code_saison = I.code_saison JOIN Membre M ON M.no_membre = I.no_membre "
                 "WHERE I.code_activite = 'NAT'",
           "B1": "SELECT G.code_activite, G.no_groupe, M.no_membre, M.nom, M.prenom FROM Groupe G "
                 "JOIN Inscription I ON I.code_activite = G.code_activite AND I.no_groupe = G.no_groupe "
                 "AND I.code_saison = G.code_saison JOIN Membre M ON M.no_membre = I.no_membre "
                 "WHERE G.code_moniteur = 'GAGP1' AND G.code_saison = 12026"}[first]
    ctx = {"assessment": "pre", "item": first}
    rc.post("/api/telemetry", headers=H, json={"events": [
        {"type": "UI_PASTE", "t": 1000, "data": {**ctx, "target": "assessment", "length": 30, "text": "SELECT"}},
        {"type": "UI_FOCUS", "t": 2000, "data": {**ctx, "state": "hidden"}},
        {"type": "UI_FOCUS", "t": 2001, "data": {**ctx, "state": "blur"}},
        {"type": "UI_FOCUS", "t": 7000, "data": {**ctx, "state": "visible", "away_ms": 5000}},
        {"type": "UI_FOCUS", "t": 7001, "data": {**ctx, "state": "focus", "away_ms": 5000}},
    ]})
    assert rc.post("/api/assessment/pre/answer", headers=H, json={"item_id": first, "sql": ref}).status_code == 200
    assert rc.post("/api/assessment/pre/answer", headers=H,
                   json={"item_id": pre["items"][1]["id"], "sql": "SELECT * FROM Membre"}).status_code == 200
    assert rc.post("/api/assessment/pre/finish", headers=H).status_code == 200
    st = rc.get("/api/course", headers=H).json()["assessment"]
    assert st["pre_done"] and not st["post_done"]
    post = rc.get("/api/assessment/post", headers=H).json()
    assert post["form"] == ("B" if form == "A" else "A")                      # the other form
    rc.post("/api/assessment/post/finish", headers=H)

    z = zipfile.ZipFile(io.BytesIO(rc.get("/api/teacher/export", headers=teacher(rc)).content))
    p = next(r for r in csv.DictReader(io.StringIO(z.read("participants.csv").decode())) if r["pseudonym"] == "bob")
    assert (p["pre_form"], p["pre_score"], p["pre_answered"]) == (form, "1", "2")
    assert p["post_form"] != form and p["post_score"] == "0"
    assert p["pre_pastes"] == "1" and p["post_pastes"] == "0"
    assert float(p["pre_s_away"]) == 5.0                                        # once, not twice
    assert p["pre_s"] != ""


def test_pedagraph_only_policies_and_auto_switching(rc):
    """inf3080_revision exposes only the 7 compiled pedagraph theories and automatically
    detects when a theory is not producing results, switching scaffolding -> worked_examples -> direct."""
    import csv
    T = teacher(rc)
    pols = rc.get("/api/teacher/policies", headers=T).json()["policies"]
    pub_ids = {p["id"] for p in pols if p["published"]}
    assert pub_ids == {"scaffolding", "worked_examples", "direct", "socratic", "apprenticeship", "srl", "constructivist"}
    assert "guided" not in {p["id"] for p in pols}

    # Case 1: same SQL finding persists after help -> auto-switches scaffolding -> worked_examples and speaks immediately,
    # then after cooldown if worked_examples still fails -> auto-switches worked_examples -> direct.
    H = join(rc, "switch_persist", consent=True)
    bad_r5 = ("SELECT E.code_permanent, E.nom, E.prenom, I.no_groupe, I.code_session, G.code_professeur "
              "FROM Inscription I JOIN GroupeCours G ON G.sigle = I.sigle "
              "JOIN Etudiant E ON E.code_permanent = I.code_permanent WHERE I.sigle = 'INF1110'")
    r1 = submit(rc, H, "R5", bad_r5)
    assert not r1["correct"] and r1["tutor"] is None                            # reactive scaffolding: no switch yet
    h1 = rc.post("/api/exercises/R5/help", headers=H).json()
    assert h1["tutor"] is not None                                              # scaffolding helps
    r2 = submit(rc, H, "R5", bad_r5)                                            # same finding persists after help!
    assert r2["tutor"] is not None and r2["tutor"]["trigger"] == "policy_switch"
    assert r2["tutor"]["level"] == 3                                            # worked_examples intervenes at L3
    # Next submit is inside cooldown (since=1 < 2) -> blocked, stays worked_examples
    r3 = submit(rc, H, "R5", bad_r5)
    assert r3["tutor"] is None
    # Submit after cooldown (since=2 >= 2, failures_after_help=2 under worked_examples) -> switches to direct!
    r4 = submit(rc, H, "R5", bad_r5)
    assert r4["tutor"] is not None and r4["tutor"]["trigger"] == "policy_switch"

    # Case 2: negative rating on socratic turn + failed submit -> immediate switch to worked_examples
    H2 = join(rc, "switch_rated", consent=True)
    submit(rc, H2, "R4", "SELECT E.nom FROM Etudiant E JOIN Inscription I ON I.code_permanent = E.code_permanent")
    h = rc.post("/api/exercises/R4/help", headers=H2).json()
    assert rc.post("/api/ratings", headers=H2,
                   json={"turn_id": h["tutor"]["id"], "value": -1, "reasons": ["too_vague"]}).status_code == 200
    # Different finding still triggers because of negative rating + failure after help
    r_after = submit(rc, H2, "R4", "SELECT * FROM Etudiant")
    assert r_after["tutor"] is not None and r_after["tutor"]["trigger"] == "policy_switch"

    z = zipfile.ZipFile(io.BytesIO(rc.get("/api/teacher/export", headers=T).content))
    sw = list(csv.DictReader(io.StringIO(z.read("switches.csv").decode())))
    switched_rules = [(row["pseudonym"], row["type"], row["rule"], row["from_policy"], row["to_policy"]) for row in sw]
    assert ("switch_persist", "POLICY_SWITCH", "SW1_to_worked_examples", "socratic", "worked_examples") in switched_rules
    assert ("switch_persist", "SWITCH_BLOCKED", "SW2_to_direct", "worked_examples", "") in switched_rules
    assert ("switch_persist", "POLICY_SWITCH", "SW2_to_direct", "worked_examples", "direct") in switched_rules
    assert ("switch_rated", "POLICY_SWITCH", "SW1_to_worked_examples", "socratic", "worked_examples") in switched_rules
