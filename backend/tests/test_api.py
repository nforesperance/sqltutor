"""End-to-end through HTTP: learner session, teacher console, experiments, export."""
import io
import threading
import zipfile

import pytest
from fastapi.testclient import TestClient

from sqltutor.api import main as api
from sqltutor.service import Runtime

from .conftest import make_settings


def client_for(settings):
    api.STATE.clear()
    api.STATE["rt"] = Runtime(settings)
    return TestClient(api.app)


@pytest.fixture
def client(tmp_path):
    with client_for(make_settings(tmp_path)) as c:
        yield c
    api.STATE.clear()


def join(c, name="alice", **kw):
    kw.setdefault("consent", True)
    r = c.post("/api/join", json={"pseudonym": name, "lang": "fr", **kw})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def teacher(c):
    return {"Authorization": "Bearer " + c.post("/api/teacher/login", json={"password": "change-me"}).json()["token"]}


def test_requires_auth(client):
    assert client.get("/api/course").status_code == 401
    assert client.get("/api/teacher/overview", headers=join(client)).status_code == 401
    assert client.post("/api/teacher/login", json={"password": "nope"}).status_code == 401


def test_learner_session(client):
    H = join(client)
    course = client.get("/api/course", headers=H).json()
    assert course["next"] == "P1" and course["assessment"]["enabled"]
    ex = client.get("/api/exercises/P2", headers=H).json()
    assert ex["expected"]["rows"] == [["Aline"], ["Chloe"], ["Farid"]]
    r = client.post("/api/exercises/P2/run", headers=H, json={"sql": "SELECT nom FROM client"}).json()
    assert r["ok"] and len(r["rows"]) == 8
    r = client.post("/api/exercises/P2/submit", headers=H,
                    json={"sql": "SELECT nom FROM client WHERE ville = 'montreal' ORDER BY nom"}).json()
    assert not r["correct"]
    h = client.post("/api/exercises/P2/help", headers=H).json()
    assert h["tutor"]["level"] == 1
    assert client.post("/api/exercises/P2/help", headers=H).json()["refused"]      # submit between levels
    r = client.post("/api/exercises/P2/submit", headers=H,
                    json={"sql": "SELECT nom FROM client WHERE ville = 'Montreal' ORDER BY nom"}).json()
    assert r["correct"] and r["status"] == "solved"
    c = client.post("/api/exercises/P2/chat", headers=H, json={"message": "pourquoi ?"}).json()
    assert c["tutor"]["text"]


def test_hardcoded_answer_is_not_accepted(client):
    H = join(client)
    r = client.post("/api/exercises/A1/submit", headers=H, json={"sql": "SELECT 12 FROM dual"}).json()
    assert not r["correct"]


def test_r1_switch_and_event_log(client):
    H = join(client)
    bad = "SELECT c.nom, k.id FROM client c JOIN commande k ON k.client_id = c.id ORDER BY c.nom, k.id"
    for _ in range(2):
        client.post("/api/exercises/L1/submit", headers=H, json={"sql": bad})
    T = teacher(client)
    types = [e["type"] for e in client.get("/api/teacher/events", headers=T).json()["events"]]
    assert "POLICY_SWITCH" in types
    ov = client.get("/api/teacher/overview", headers=T).json()["learners"][0]
    assert "guided" in ov["policies"]


def test_teacher_assignment_applies_immediately(client):
    H, T = join(client), teacher(client)
    assert client.put("/api/teacher/settings", headers=T,
                      json={"key": "assign:unit:U1", "value": {"policy": "nope"}}).status_code == 400
    client.put("/api/teacher/settings", headers=T, json={"key": "assign:unit:U1", "value": {"policy": "minimal"}})
    h = client.post("/api/exercises/P1/help", headers=H).json()
    assert h["refused"]                       # productive failure: help opens after one attempt


def test_teacher_bounds_suspend_help(client):
    H, T = join(client), teacher(client)
    client.put("/api/teacher/settings", headers=T, json={"key": "bounds:exercise:P1", "value": {"help_suspended": True}})
    client.post("/api/exercises/P1/submit", headers=H, json={"sql": "SELECT nom FROM client"})
    assert "suspendue" in client.post("/api/exercises/P1/help", headers=H).json()["refused"]


def test_participant_codes(tmp_path):
    with client_for(make_settings(tmp_path, open_enrollment=False)) as c:
        assert c.post("/api/join", json={"pseudonym": "x"}).status_code == 403
        assert c.post("/api/join", json={"code": "TREJ18088001"}).status_code == 403
        codes = c.post("/api/teacher/codes", headers=teacher(c), json={"n": 2, "subgroup": "g1"}).json()["codes"]
        H = join(c, name=None, code=codes[0])
        assert c.get("/api/course", headers=H).status_code == 200
        H2 = join(c, name=None, code=codes[0])           # same code logs back into the same learner
        assert c.get("/api/course", headers=H2).json()["learner"] == c.get("/api/course", headers=H).json()["learner"]


def test_student_own_code_without_pregeneration(client):
    H1 = join(client, name=None, code="TREJ18088001")
    u1 = client.get("/api/course", headers=H1).json()["learner"]
    assert u1["pseudonym"] == "TREJ18088001"
    H2 = join(client, name=None, code="  trej18088001 ")   # case/whitespace-insensitive resume
    u2 = client.get("/api/course", headers=H2).json()["learner"]
    assert u2 == u1


def test_assessment_flow(client):
    H = join(client)
    course = client.get("/api/course", headers=H).json()
    v = client.get("/api/assessment/pre", headers=H).json()
    assert v["form"] in ("A", "B") and len(v["items"]) == 6 and "expected" not in v
    item = v["items"][0]["id"]
    client.post("/api/assessment/pre/answer", headers=H, json={"item_id": item, "sql": "SELECT titre FROM livre"})
    client.post("/api/assessment/pre/finish", headers=H)
    assert client.post("/api/assessment/pre/answer", headers=H,
                       json={"item_id": item, "sql": "SELECT 1 FROM dual"}).status_code == 403
    post = client.get("/api/assessment/post", headers=H).json()
    assert post["form"] != v["form"]          # counterbalanced: the other form


def test_micro_randomized_experiment(tmp_path, course_copy):
    def activate(exps):
        for e in exps:
            if e["id"] == "S1-switch":
                e["active"] = True
    course_copy.edit("experiments.yaml", activate)
    course_copy.edit("switching.yaml", lambda d: {**d, "rules": []})
    with client_for(make_settings(tmp_path, course_dir=course_copy.path)) as c:
        bad = "SELECT c.nom, k.id FROM client c JOIN commande k ON k.client_id = c.id ORDER BY c.nom, k.id"
        arms = []
        for i in range(8):
            H = join(c, name=f"s{i}")
            for _ in range(2):
                r = c.post("/api/exercises/L1/submit", headers=H, json={"sql": bad}).json()
            assert r["tutor"] is not None          # both arms deliver a tutor turn at the decision point
            arms.append(r)
        z = zipfile.ZipFile(io.BytesIO(c.get("/api/teacher/export", headers=teacher(c)).content))
        dps = z.read("decision_points.csv").decode().strip().splitlines()[1:]
        assert len(dps) == 8
        got = sorted(line.split(",")[7] for line in dps)
        assert got == ["stay"] * 4 + ["switch"] * 4


def test_concurrent_allocations_never_collide(tmp_path, course_copy):
    def activate(exps):
        for e in exps:
            if e["id"] == "C1-info-vs-policy":
                e["active"] = True
    course_copy.edit("experiments.yaml", activate)
    with client_for(make_settings(tmp_path, course_dir=course_copy.path)) as c:
        heads = [join(c, name=f"u{i}") for i in range(16)]
        errors = []

        def go(h):
            r = c.get("/api/exercises/P1", headers=h)
            if r.status_code != 200:
                errors.append(r.text)
        ts = [threading.Thread(target=go, args=(h,)) for h in heads]
        [t.start() for t in ts]
        [t.join() for t in ts]
        assert not errors
        rt = api.STATE["rt"]
        from sqlalchemy import select
        from sqltutor.db import Assignment
        with rt.Session() as db:
            rows = db.scalars(select(Assignment).where(Assignment.experiment_id == "C1-info-vs-policy")).all()
        assert sorted(r.position for r in rows) == list(range(16))
        assert sum(r.arm == "policy" for r in rows) == 8


def test_export_contents(client):
    H = join(client)
    client.post("/api/exercises/P1/submit", headers=H, json={"sql": "SELECT nom FROM client"})
    client.post("/api/exercises/P1/help", headers=H)
    z = zipfile.ZipFile(io.BytesIO(client.get("/api/teacher/export", headers=teacher(client)).content))
    assert {"events.jsonl", "attempts.csv", "tutor_turns.csv", "decision_points.csv", "assessments.csv",
            "kc_trajectories.csv", "switches.csv", "manifest.json"} <= set(z.namelist())
    assert len(z.read("attempts.csv").decode().strip().splitlines()) == 2
