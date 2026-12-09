"""HTTP API (FastAPI). Learner routes under /api, teacher routes under /api/teacher.

Authentication is a bearer token: learners get one by joining (pseudonym or
participant code), teachers by logging in with the deployment password.
"""
from __future__ import annotations

import hmac
from contextlib import asynccontextmanager
from pathlib import Path

import anyio
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from ..config import get_settings
from ..db import Learner
from ..export import build_export
from ..service import Forbidden, NotFound, Runtime

STATE: dict = {}


def runtime() -> Runtime:
    return STATE["rt"]


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    limiter = anyio.to_thread.current_default_thread_limiter()
    if limiter.total_tokens < s.threadpool_tokens:
        limiter.total_tokens = s.threadpool_tokens
    if "rt" not in STATE:
        STATE["rt"] = Runtime(s)
    yield


app = FastAPI(title="SQL Tutor", version="0.2.0", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=1000)


@app.exception_handler(NotFound)
async def _nf(_, e):
    return JSONResponse({"detail": str(e)}, status_code=404)


@app.exception_handler(Forbidden)
async def _fb(_, e):
    return JSONResponse({"detail": str(e)}, status_code=403)


def get_db():
    db = runtime().Session()
    try:
        yield db
    finally:
        db.close()


def _token(authorization: str | None) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "missing token")
    return authorization.split(" ", 1)[1]


def current_learner(authorization: str | None = Header(None), db=Depends(get_db)) -> Learner:
    t = runtime().resolve_token(db, _token(authorization))
    if t is None or t.role != "learner":
        raise HTTPException(401, "invalid token")
    return db.get(Learner, t.learner_id)


def current_teacher(authorization: str | None = Header(None), db=Depends(get_db)) -> str:
    t = runtime().resolve_token(db, _token(authorization))
    if t is None or t.role != "teacher":
        raise HTTPException(401, "invalid token")
    return "teacher"


# ------------------------------------------------------------------ schemas
class JoinIn(BaseModel):
    pseudonym: str | None = Field(None, max_length=64)
    code: str | None = Field(None, max_length=32)
    lang: str = "fr"
    consent: bool = False


class SqlIn(BaseModel):
    sql: str = Field(..., max_length=20000)


class ChatIn(BaseModel):
    message: str = Field(..., max_length=2000)


class LangIn(BaseModel):
    lang: str


class OracleIn(BaseModel):
    dsn: str = Field(..., max_length=256)
    user: str = Field(..., max_length=128)
    password: str = Field(..., max_length=256)


class InstallIn(BaseModel):
    replace: bool = False


class TeacherLogin(BaseModel):
    password: str


class SettingIn(BaseModel):
    key: str = Field(..., pattern=r"^(assign|bounds|available|assessment):[A-Za-z0-9_:\-]+$")
    value: dict


class CodesIn(BaseModel):
    n: int = Field(10, ge=1, le=500)
    subgroup: str = ""


class ConsentIn(BaseModel):
    given: bool


class QuestionnaireIn(BaseModel):
    scope: str = Field("", max_length=64)
    answers: dict


class RatingIn(BaseModel):
    turn_id: str = Field(..., max_length=64)
    value: int
    reasons: list[str] = Field(default_factory=list, max_length=10)


class TelemetryIn(BaseModel):
    events: list[dict] = Field(..., max_length=100)


class AnswerIn(BaseModel):
    item_id: str
    sql: str = Field(..., max_length=20000)


# ------------------------------------------------------------------ learner routes
@app.get("/api/health")
def health():
    rt = runtime()
    return {"ok": True, "course": rt.course.id, "engine": rt.server_engine.label,
            "llm": rt.llm.enabled, "exercises": len(rt.course.exercises), "versions": rt.versions}


@app.post("/api/join")
def join(body: JoinIn, db=Depends(get_db)):
    learner, tok = runtime().enroll(db, body.pseudonym, body.code, body.lang, body.consent)
    db.commit()
    return {"token": tok, "pseudonym": learner.pseudonym, "lang": learner.lang}


@app.get("/api/course")
def course(learner=Depends(current_learner), db=Depends(get_db)):
    v = runtime().course_view(db, learner)
    db.commit()
    return v


@app.post("/api/lang")
def set_lang(body: LangIn, learner=Depends(current_learner), db=Depends(get_db)):
    runtime().set_lang(db, learner, body.lang)
    return {"lang": learner.lang}


@app.get("/api/exercises/{eid}")
def exercise(eid: str, learner=Depends(current_learner), db=Depends(get_db)):
    return runtime().exercise_view(db, learner, eid)


@app.post("/api/exercises/{eid}/run")
def run(eid: str, body: SqlIn, learner=Depends(current_learner), db=Depends(get_db)):
    return runtime().run(db, learner, eid, body.sql)


@app.post("/api/exercises/{eid}/submit")
def submit(eid: str, body: SqlIn, learner=Depends(current_learner), db=Depends(get_db)):
    return runtime().submit(db, learner, eid, body.sql)


@app.post("/api/exercises/{eid}/help")
def help_(eid: str, learner=Depends(current_learner), db=Depends(get_db)):
    return runtime().help(db, learner, eid)


@app.post("/api/exercises/{eid}/chat")
def chat(eid: str, body: ChatIn, learner=Depends(current_learner), db=Depends(get_db)):
    return runtime().chat(db, learner, eid, body.message)


@app.post("/api/exercises/{eid}/skip")
def skip(eid: str, learner=Depends(current_learner), db=Depends(get_db)):
    return runtime().skip(db, learner, eid)


@app.get("/api/assessment/{phase}")
def assessment(phase: str, learner=Depends(current_learner), db=Depends(get_db)):
    return runtime().assessment_view(db, learner, phase)


@app.post("/api/assessment/{phase}/run")
def assessment_run(phase: str, body: SqlIn, learner=Depends(current_learner), db=Depends(get_db)):
    return runtime().assessment_run(db, learner, phase, body.sql)


@app.post("/api/assessment/{phase}/answer")
def assessment_answer(phase: str, body: AnswerIn, learner=Depends(current_learner), db=Depends(get_db)):
    return runtime().assessment_answer(db, learner, phase, body.item_id, body.sql)


@app.post("/api/assessment/{phase}/finish")
def assessment_finish(phase: str, learner=Depends(current_learner), db=Depends(get_db)):
    return runtime().assessment_finish(db, learner, phase)


@app.get("/api/study")
def study(lang: str = "fr"):
    return runtime().study_view(lang)


@app.post("/api/consent")
def consent(body: ConsentIn, learner=Depends(current_learner), db=Depends(get_db)):
    return runtime().set_consent(db, learner, body.given)


@app.post("/api/questionnaires/{qid}")
def questionnaire(qid: str, body: QuestionnaireIn, learner=Depends(current_learner), db=Depends(get_db)):
    return runtime().answer_questionnaire(db, learner, qid, body.scope, body.answers)


@app.post("/api/ratings")
def rate(body: RatingIn, learner=Depends(current_learner), db=Depends(get_db)):
    return runtime().rate_turn(db, learner, body.turn_id, body.value, body.reasons)


@app.post("/api/telemetry")
def telemetry(body: TelemetryIn, learner=Depends(current_learner), db=Depends(get_db)):
    return runtime().telemetry(db, learner, body.events)


@app.post("/api/oracle/connect")
def oracle_connect(body: OracleIn, learner=Depends(current_learner), db=Depends(get_db)):
    return runtime().connect_oracle(db, learner, body.dsn, body.user, body.password)


@app.get("/api/oracle/status")
def oracle_status(learner=Depends(current_learner)):
    rt = runtime()
    return {"engine": rt.engine_info(learner.id), "datasets": rt.oracle_status(learner)}


@app.post("/api/oracle/install")
def oracle_install(body: InstallIn, learner=Depends(current_learner), db=Depends(get_db)):
    return runtime().install_oracle_datasets(db, learner, body.replace)


@app.post("/api/oracle/disconnect")
def oracle_disconnect(learner=Depends(current_learner), db=Depends(get_db)):
    runtime().disconnect_oracle(db, learner)
    return {"engine": runtime().engine_info(learner.id)}


# ------------------------------------------------------------------ teacher routes
@app.post("/api/teacher/login")
def teacher_login(body: TeacherLogin, db=Depends(get_db)):
    if not hmac.compare_digest(body.password.encode(), runtime().s.teacher_password.encode()):
        raise HTTPException(401, "wrong password")
    tok = runtime().issue_token(db, "teacher")
    runtime().log(db, "TEACHER_LOGIN")
    db.commit()
    return {"token": tok}


@app.get("/api/teacher/overview")
def t_overview(_=Depends(current_teacher), db=Depends(get_db)):
    return runtime().overview(db)


@app.get("/api/teacher/policies")
def t_policies(_=Depends(current_teacher)):
    return runtime().policies_view()


@app.get("/api/teacher/settings")
def t_settings(_=Depends(current_teacher), db=Depends(get_db)):
    rt = runtime()
    c = rt.course
    return {"settings": rt.settings_view(db),
            "units": [{"id": u.id, "title": u.title} for u in c.units],
            "kcs": [{"id": k.id, "name": k.name} for k in c.kcs],
            "exercises": [{"id": e.id, "unit": e.unit, "kcs": e.kcs} for e in c.exercises]}


@app.put("/api/teacher/settings")
def t_set(body: SettingIn, who=Depends(current_teacher), db=Depends(get_db)):
    rt = runtime()
    if body.key.startswith("assign:") and body.value.get("policy"):
        if body.value["policy"] not in rt.book.specs:
            raise HTTPException(400, "unknown policy")
    rt.set_setting(db, body.key, body.value, who)
    db.commit()
    return {"ok": True}


@app.post("/api/teacher/codes")
def t_codes(body: CodesIn, who=Depends(current_teacher), db=Depends(get_db)):
    codes = runtime().make_codes(db, body.n, body.subgroup, who)
    db.commit()
    return {"codes": codes}


@app.get("/api/teacher/events")
def t_events(limit: int = 100, _=Depends(current_teacher), db=Depends(get_db)):
    return {"events": runtime().recent_events(db, min(limit, 1000))}


@app.get("/api/teacher/export")
def t_export(include_all: bool = False, _=Depends(current_teacher), db=Depends(get_db)):
    """Research export: learners who consented only, unless include_all."""
    rt = runtime()
    data = build_export(db, rt.course.id, consented_only=not include_all, versions=rt.versions)
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="sqltutor-export.zip"'})


# ------------------------------------------------------------------ course images
@app.get("/media/{path:path}")
def media(path: str):
    """Images referenced by the content (ER diagrams, figures). Public: <img> cannot
    send a bearer token, and these are course material shown to every learner."""
    f = runtime().content.asset_path(path)
    if f is None or f.suffix.lower() not in (".png", ".jpg", ".jpeg", ".svg", ".gif", ".webp"):
        raise HTTPException(404, "not found")
    return FileResponse(f, headers={"Cache-Control": "public, max-age=3600"})


# ------------------------------------------------------------------ frontend
_static = get_settings().static_dir
if Path(_static).is_dir():
    app.mount("/assets", StaticFiles(directory=Path(_static) / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str, request: Request):
        root = Path(_static).resolve()
        f = (root / path).resolve()
        if path and f.is_file() and root in f.parents:
            return FileResponse(f)
        return FileResponse(Path(_static) / "index.html")
