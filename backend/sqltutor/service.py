"""The tutor's core: one object that owns content, engines, policies and the
database, and implements every learner and teacher action.

Order of operations on a submission (each step is logged):
  1. execute on the learner's engine, grade against the reference run on the same engine
  2. diagnose (execution evidence + query structure)
  3. update exercise state and the learner model (blame-assigned BKT evidence)
  4. close or open a micro-randomized decision window (experiments)
  5. evaluate switching rules under the safety envelope (theory switching)
  6. decide whether the tutor speaks, with which move and level, and render the turn
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import secrets
import subprocess
import threading
from dataclasses import asdict

import sqlglot
import sqlglot.expressions as exp
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from . import __version__
from .config import REPO_DIR, Settings
from .content.loader import Content, load_content
from .content.models import tr
from .db import (Allocation, Assignment, AssessmentResponse, AuthToken, ChatMessage, DecisionPoint,
                 Event, ExerciseState, KCState, Learner, ParticipantCode, QuestionnaireResponse, Setting,
                 TurnRating, make_sessionmaker, now)
from .grading.compare import compare, order_key_columns
from .grading.diagnose import completion_clause, completion_problem, diagnose
from .grading.findings import SPECS, text
from .learner.tracer import evidence_targets, tracer_for_course
from .pedagogy.moves import KC_PRIMER_FINDING
from .pedagogy.policy import PolicyBook, TurnContext, decide, next_contingent_level
from .pedagogy.rules import Switching, block_arm, load_experiments, test
from .sandbox.oracle_engine import try_connect
from .sandbox.sqlite_engine import SQLiteEngine
from .tutor.llm import LLM
from .tutor.pipeline import TurnInput, run_turn

MSG = {
    "correct": {"fr": "Le résultat correspond à ce qui est demandé.", "en": "The result matches what is asked."},
    "wrong": {"fr": "La requête s'exécute, mais le résultat ne correspond pas.",
              "en": "The query runs, but the result does not match."},
    "error": {"fr": "Le serveur refuse la requête.", "en": "The server rejects the query."},
    "hardcoded": {"fr": "Ta réponse donne le bon résultat, mais elle ne lit pas les tables : elle ne peut pas servir de solution.",
                  "en": "Your answer gives the right result, but it does not read the tables: it cannot count as a solution."},
    "reordered": {"fr": "(Tes colonnes sont dans un autre ordre que celui de l'énoncé ; c'est accepté.)",
                  "en": "(Your columns are in a different order from the statement; that is accepted.)"},
    "refused_suspended": {"fr": "L'aide est suspendue pour cette activité.", "en": "Help is suspended for this activity."},
    "refused_gate": {"fr": "Essaie d'abord : l'aide s'ouvre après {n} soumission(s).",
                     "en": "Try first: help opens after {n} submission(s)."},
    "refused_submit_first": {"fr": "Soumets une nouvelle version avant de demander l'aide suivante.",
                             "en": "Submit a new version before asking for more help."},
    "refused_wait": {"fr": "Encore {n} secondes avant l'aide suivante.", "en": "{n} more seconds before the next help."},
    "refused_exhausted": {"fr": "Tu as reçu toute l'aide prévue pour cet exercice. Tu peux en discuter dans le chat, ou passer à l'exercice suivant.",
                          "en": "You have received all the help planned for this exercise. You can discuss it in the chat, or move on."},
}


# Client-side interaction events accepted by /api/telemetry (stored only for
# learners who consented). Keys are event types; values document the payload.
TELEMETRY_TYPES = {
    "UI_SESSION": "page loaded: viewport, screen, user_agent, tz_offset_min",
    "UI_EDIT": "editor content after a typing pause: sql, chars_added, chars_removed, typing_ms",
    "UI_PASTE": "paste: target (editor, chat), length, text (first 2000 characters)",
    "UI_COPY": "copy from the page: source (prompt, tutor, expected, result, schema), length",
    "UI_FOCUS": "page hidden or shown, window blurred or focused: state, away_ms",
    "UI_VIEW": "a panel shown: panel (expected, result, schema, diagram, figure, tutor, tutor_from_feedback), src",
    "UI_SUGGESTION": "an example question put in the empty chat's box (the learner may edit it before sending): text",
    "UI_NAV": "moving between test questions (the answer on screen is saved first): how (number, prev, next, save_next), from, to",
}
RATING_REASONS = {"clear", "unclear", "too_revealing", "too_vague", "wrong", "off_topic"}
_MAX_TELEMETRY_BATCH = 100
_MAX_TEXT = 2000


def _clip(v, depth=0):
    """Bound the size of client-sent payloads."""
    if isinstance(v, str):
        return v[:_MAX_TEXT * 2]
    if isinstance(v, (int, float, bool)) or v is None:
        return v
    if depth > 2:
        return None
    if isinstance(v, list):
        return [_clip(x, depth + 1) for x in v[:50]]
    if isinstance(v, dict):
        return {str(k)[:40]: _clip(x, depth + 1) for k, x in list(v.items())[:30]}
    return str(v)[:200]


def _build_id(settings) -> str:
    if settings.build:
        return settings.build
    try:
        out = subprocess.run(["git", "-C", str(REPO_DIR), "rev-parse", "--short", "HEAD"],
                             capture_output=True, text=True, timeout=2)
        dirty = subprocess.run(["git", "-C", str(REPO_DIR), "status", "--porcelain", "--untracked-files=no"],
                               capture_output=True, text=True, timeout=2)
        return out.stdout.strip() + ("-dirty" if dirty.stdout.strip() else "") if out.returncode == 0 else ""
    except Exception:
        return ""


def _m(key, lang, **kw):
    s = MSG[key].get(lang) or MSG[key]["fr"]
    return s.format(**kw) if kw else s


def _hash(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


class NotFound(Exception):
    pass


class Forbidden(Exception):
    pass


class Runtime:
    def __init__(self, settings: Settings, content: Content | None = None):
        self.s = settings
        self.content = content or load_content(settings.course_dir, settings.datasets_dir)
        self.course = self.content.course
        cd = settings.course_dir
        self.book = PolicyBook.load(settings.theories_dir, cd / "policies.yaml")
        self.switching = Switching.load(cd / "switching.yaml")
        self.experiments = load_experiments(cd / "experiments.yaml")
        self._validate_references()
        self.tracer = tracer_for_course(self.course)
        self.sqlite = SQLiteEngine(self.content.datasets, dialect=self.course.dialect,
                                   timeout_ms=settings.query_timeout_ms, max_rows=settings.max_rows)
        self.server_engine = self.sqlite
        if settings.engine == "oracle":
            eng, msg = try_connect(settings.oracle_dsn, settings.oracle_user, settings.oracle_password,
                                   self.content.datasets, timeout_ms=settings.query_timeout_ms,
                                   max_rows=settings.max_rows)
            if eng is None:
                raise RuntimeError(f"cannot connect to Oracle: {msg}")
            self.server_engine = eng
        self.learner_engines: dict[str, object] = {}
        self.llm = LLM(settings)
        self.db_engine, self.Session = make_sessionmaker(
            settings.database_url, pool_size=settings.db_pool_size, max_overflow=settings.db_max_overflow
        )
        self._expected: dict[tuple, object] = {}
        self._lock = threading.Lock()
        self.versions = {"app": __version__, "build": _build_id(settings), "content": self.content.fingerprint}
        self._prewarm_expected()

    def _prewarm_expected(self):
        """Populate expected-result cache at startup so burst logins never hit cold cache."""
        for ex in self.course.exercises:
            self.expected(self.server_engine, "exercise", ex, ex.dataset)
            for i in range(len(ex.accepted)):
                self.expected(self.server_engine, "exercise", ex, ex.dataset, variant=i)
        for form in self.course.assessments:
            for it in form.items:
                self.expected(self.server_engine, f"assessment:{form.id}", it, form.dataset)
                for i in range(len(it.accepted)):
                    self.expected(self.server_engine, f"assessment:{form.id}", it, form.dataset, variant=i)

    def _validate_references(self):
        if self.course.default_policy not in self.book.specs:
            raise ValueError(f"default policy {self.course.default_policy} not defined")
        for r in self.switching.rules:
            if r.to not in self.book.specs:
                raise ValueError(f"switching rule {r.id}: unknown policy {r.to}")
        for e in self.experiments:
            for a in e.arms:
                if a.get("policy") and a["policy"] not in self.book.specs:
                    raise ValueError(f"experiment {e.id}: unknown policy {a['policy']}")
            if e.kind == "form_order":
                for a in e.arms:
                    if not (self.course.form(a["pre"]) and self.course.form(a["post"])):
                        raise ValueError(f"experiment {e.id}: unknown form")

    # ---------------------------------------------------------------- utilities
    def log(self, db, type_: str, learner_id: str | None = None, exercise_id: str | None = None, **data):
        db.add(Event(course_id=self.course.id, learner_id=learner_id, type=type_,
                     exercise_id=exercise_id, data=data))

    def exercise(self, eid: str):
        ex = self.course.exercise(eid)
        if ex is None:
            raise NotFound(f"exercise {eid}")
        return ex

    def engine_for(self, learner_id: str):
        return self.learner_engines.get(learner_id) or self.server_engine

    def expected(self, engine, kind: str, item, dataset: str | None = None, variant: int = -1):
        """Result of the reference solution (variant -1) or of accepted[variant],
        run on the same engine as the learner's query, cached per engine."""
        key = (engine.key, kind, item.id, variant)
        r = self._expected.get(key)
        if r is not None:
            return r
        ds = dataset or getattr(item, "dataset", None)
        sql = item.solution if variant < 0 else item.accepted[variant]
        res = engine.run(sql, ds)
        if not res.ok:
            raise RuntimeError(f"reference solution of {item.id} (variant {variant}) failed on "
                               f"{engine.key}: {res.error_message}")
        with self._lock:
            self._expected[key] = res
        return res

    def grade(self, engine, kind: str, item, sql: str, dataset_id: str):
        """Run and grade a query. Returns (result, comparison, correct, reads_tables, matched).
        The comparison is against the reference unless an accepted variant matched;
        `matched` is "reference", "accepted:<i>" or None."""
        ds = self.content.datasets[dataset_id]
        r = engine.run(sql, dataset_id)
        reads = self.reads_tables(sql, ds)
        if not r.ok:
            return r, None, False, reads, None
        dialect = self.course.dialect
        cmp = compare(r, self.expected(engine, kind, item, dataset_id), item.ordered,
                      order_key=order_key_columns(item.solution, dialect) if item.ordered else None)
        matched = "reference" if cmp.correct else None
        if not cmp.correct:
            for i, alt_sql in enumerate(item.accepted):
                alt = compare(r, self.expected(engine, kind, item, dataset_id, i), item.ordered,
                              order_key=order_key_columns(alt_sql, dialect) if item.ordered else None)
                if alt.correct:
                    cmp, matched = alt, f"accepted:{i}"
                    break
        return r, cmp, bool(matched and reads), reads, matched

    def reads_tables(self, sql: str, dataset) -> bool:
        names = {t.name.lower() for t in dataset.tables}
        try:
            tree = sqlglot.parse_one(sql, read=self.course.dialect)
        except Exception:
            return True   # let the engine and comparison decide
        return any(t.name.lower() in names for t in tree.find_all(exp.Table))

    @staticmethod
    def schema_text(dataset) -> str:
        lines = []
        for t in dataset.tables:
            cols = ", ".join(c.name + (" PK" if c.pk else "") + ("" if c.nullable else " NOT NULL")
                             for c in t.columns)
            fks = "; ".join(f"({', '.join(fk.columns)}) -> {fk.references}({', '.join(fk.ref_columns)})"
                            for fk in t.fks())
            lines.append(f"{t.name}({cols})" + (f"  FK: {fks}" if fks else ""))
        return "\n".join(lines)

    @staticmethod
    def figure_view(fig, lang: str) -> dict:
        return {"src": f"/media/{fig.src}", "caption": tr(fig.caption, lang), "alt": tr(fig.alt or fig.caption, lang)}

    @classmethod
    def schema_view(cls, dataset, lang: str) -> list[dict]:
        return [{"name": t.name, "description": tr(t.description, lang),
                 "columns": [{"name": c.name, "type": c.type, "pk": c.pk, "references": c.references,
                              "nullable": c.nullable} for c in t.columns],
                 "foreign_keys": [{"columns": fk.columns, "references": fk.references,
                                   "ref_columns": fk.ref_columns} for fk in t.fks()]}
                for t in dataset.tables]

    @classmethod
    def dataset_view(cls, dataset, lang: str) -> dict:
        return {"id": dataset.id, "title": tr(dataset.title, lang), "description": tr(dataset.description, lang),
                "diagram": cls.figure_view(dataset.diagram, lang) if dataset.diagram else None}

    def setting(self, db, key: str, default=None):
        row = db.get(Setting, key)
        return row.value if row else default

    def set_setting(self, db, key: str, value, author: str):
        row = db.get(Setting, key)
        if row is None:
            db.add(Setting(key=key, value=value, author=author))
        else:
            row.value, row.author, row.updated_at = value, author, now()
        self.log(db, "TEACHER_SETTING", key=key, value=value, author=author)

    # ---------------------------------------------------------------- auth
    def issue_token(self, db, role: str, learner_id: str | None = None) -> str:
        tok = secrets.token_urlsafe(32)
        db.add(AuthToken(token_hash=_hash(tok), role=role, learner_id=learner_id,
                         expires_at=now() + dt.timedelta(hours=self.s.token_ttl_hours)))
        return tok

    def resolve_token(self, db, tok: str) -> AuthToken | None:
        row = db.get(AuthToken, _hash(tok or ""))
        if row is None:
            return None
        exp_at = row.expires_at if row.expires_at.tzinfo else row.expires_at.replace(tzinfo=dt.timezone.utc)
        return row if exp_at > now() else None

    def enroll(self, db, pseudonym: str | None, code: str | None, lang: str, consent: bool):
        subgroup = ""
        pc = None
        clean_code = (code or "").strip().upper()
        if clean_code:
            pc = db.get(ParticipantCode, _hash(clean_code))
            if pc is not None:
                if pc.used_by:
                    learner = db.get(Learner, pc.used_by)
                    self.log(db, "LOGIN", learner.id, versions=self.versions)
                    return learner, self.issue_token(db, "learner", learner.id)
                subgroup = pc.subgroup
                pseudonym = pseudonym or pc.label or clean_code
            elif self.s.open_enrollment:
                # Allow students to sign in directly with their own student code (no pre-generation needed).
                pseudonym = pseudonym or clean_code
            else:
                raise Forbidden("unknown participant code")
        elif not self.s.open_enrollment:
            raise Forbidden("a participant code is required")
        pseudonym = (pseudonym or "").strip()[:64]
        if not pseudonym:
            raise Forbidden("pseudonym required")
        learner = db.scalar(select(Learner).where(Learner.course_id == self.course.id,
                                                  Learner.pseudonym == pseudonym))
        if learner is None:
            learner = Learner(course_id=self.course.id, pseudonym=pseudonym,
                              lang=lang if lang in self.course.languages else "fr",
                              subgroup=subgroup, consent=consent)
            db.add(learner)
            db.flush()
            self.log(db, "ENROLL", learner.id, subgroup=subgroup, lang=learner.lang, consent=consent,
                     via_code=bool(clean_code), versions=self.versions)
        else:
            self.log(db, "LOGIN", learner.id, versions=self.versions)
        if pc is not None:
            pc.used_by = learner.id
        return learner, self.issue_token(db, "learner", learner.id)

    def make_codes(self, db, n: int, subgroup: str, author: str) -> list[str]:
        alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
        codes = []
        for _ in range(max(1, min(n, 500))):
            c = "".join(secrets.choice(alphabet) for _ in range(4)) + "-" + \
                "".join(secrets.choice(alphabet) for _ in range(4))
            db.add(ParticipantCode(code_hash=_hash(c), label=c, subgroup=subgroup))
            codes.append(c)
        self.log(db, "CODES_CREATED", n=len(codes), subgroup=subgroup, author=author)
        return codes

    # ---------------------------------------------------------------- state
    def ex_state(self, db, learner_id: str, eid: str) -> ExerciseState:
        st = db.get(ExerciseState, (learner_id, eid))
        if st is None:
            st = ExerciseState(learner_id=learner_id, exercise_id=eid)
            db.add(st)
            db.flush()
            self.log(db, "EXERCISE_START", learner_id, eid)
        return st

    def kc_state(self, db, learner_id: str, kc: str) -> KCState:
        k = db.get(KCState, (learner_id, kc))
        if k is None:
            k = KCState(learner_id=learner_id, kc=kc, p_mastery=self.tracer.initial(kc), n_obs=0)
            db.add(k)
            db.flush()
        return k

    def mastery(self, db, learner_id: str) -> dict[str, float]:
        rows = db.scalars(select(KCState).where(KCState.learner_id == learner_id)).all()
        have = {r.kc: r.p_mastery for r in rows}
        return {k.id: round(have.get(k.id, self.tracer.initial(k.id)), 3) for k in self.course.kcs}

    def focus_kc(self, ex, st: ExerciseState) -> str:
        f = (st.last_finding or {})
        if f.get("kc") in ex.kcs:
            return f["kc"]
        return ex.kcs[0]

    # ---------------------------------------------------------------- experiments
    def allocate(self, db, exp_obj, stratum: str) -> tuple[str, int]:
        """Take the next position atomically (UPDATE ... RETURNING), so concurrent
        requests can never receive the same slot of a randomization block."""
        if db.get(Allocation, (exp_obj.id, stratum)) is None:
            try:
                with db.begin_nested():
                    db.add(Allocation(experiment_id=exp_obj.id, stratum=stratum, position=0))
            except IntegrityError:
                pass
        new_pos = db.execute(update(Allocation).where(Allocation.experiment_id == exp_obj.id,
                                                      Allocation.stratum == stratum)
                             .values(position=Allocation.position + 1)
                             .returning(Allocation.position)).scalar_one()
        pos = new_pos - 1
        return block_arm(exp_obj.id, stratum, pos, exp_obj.arm_ids, exp_obj.block_size), pos

    def assignment(self, db, exp_obj, learner_id: str) -> str:
        a = db.get(Assignment, (exp_obj.id, learner_id))
        if a is None:
            learner = db.get(Learner, learner_id)
            stratum = learner.subgroup or "all"
            arm, pos = self.allocate(db, exp_obj, stratum)
            a = Assignment(experiment_id=exp_obj.id, learner_id=learner_id, arm=arm, stratum=stratum, position=pos)
            db.add(a)
            db.flush()
            self.log(db, "RANDOMIZATION", learner_id, experiment=exp_obj.id, arm=arm, stratum=stratum,
                     position=pos, algorithm="permuted_block", block_size=exp_obj.block_size)
        return a.arm

    # ---------------------------------------------------------------- policy resolution
    def base_policy(self, db, learner_id: str, ex) -> tuple[str, str]:
        for e in self.experiments:
            if e.active and e.kind == "between_subjects" and e.in_scope(ex):
                arm = self.assignment(db, e, learner_id)
                pid = e.arm(arm).get("policy")
                if pid:
                    return pid, f"experiment:{e.id}:{arm}"
        for key in (f"assign:exercise:{ex.id}", f"assign:unit:{ex.unit}", f"assign:kc:{ex.kcs[0]}"):
            v = self.setting(db, key)
            if v and v.get("policy"):
                return v["policy"], f"teacher:{key}"
        return self.course.default_policy, "default"

    def policy(self, db, learner_id: str, ex, st: ExerciseState):
        if st.policy_id and (st.policy_source or "").startswith(("switch:", "mrt:")):
            return self.book.effective(st.policy_id), st.policy_source
        pid, src = self.base_policy(db, learner_id, ex)
        if pid != st.policy_id or src != st.policy_source:
            self.log(db, "POLICY_RESOLVED", learner_id, ex.id, policy=pid, source=src,
                     theory=self.book.effective(pid).theory)
            st.policy_id, st.policy_source = pid, src
        return self.book.effective(pid), src

    def bounds(self, db, ex) -> dict:
        b = {}
        for key in ("bounds:course", f"bounds:unit:{ex.unit}", f"bounds:exercise:{ex.id}"):
            b.update({k: v for k, v in (self.setting(db, key) or {}).items() if v is not None})
        return b

    def facts(self, db, learner_id: str, ex, st: ExerciseState, pol) -> dict:
        db.flush()
        kc = self.focus_kc(ex, st)
        f = st.last_finding or {}
        learner = db.get(Learner, learner_id)
        solved = db.scalar(select(func.count()).select_from(ExerciseState).where(
            ExerciseState.learner_id == learner_id, ExerciseState.status == "solved")) or 0
        tried = db.scalar(select(func.count()).select_from(ExerciseState).where(
            ExerciseState.learner_id == learner_id, ExerciseState.submissions > 0)) or 0
        started = st.started_at if st.started_at.tzinfo else st.started_at.replace(tzinfo=dt.timezone.utc)
        # Compute in-policy effectiveness signals from this exercise's event log:
        # whether help from the current theory actually led to progress, whether the same
        # SQL finding persists, and whether the learner rated turns under this policy down.
        ev_rows = db.scalars(select(Event).where(
            Event.course_id == self.course.id, Event.learner_id == learner_id,
            Event.exercise_id == ex.id, Event.type.in_(("SUBMIT", "TUTOR_TURN", "POLICY_SWITCH"))
        ).order_by(Event.id)).all()
        help_turns_in_policy = 0
        failures_in_policy = 0
        failures_after_help = 0
        same_finding_streak = 0
        prev_finding = None
        policy_turn_ids: set[str] = set()
        for ev in ev_rows:
            d = ev.data or {}
            if ev.type == "POLICY_SWITCH":
                help_turns_in_policy = 0
                failures_in_policy = 0
                failures_after_help = 0
                policy_turn_ids.clear()
            elif ev.type == "TUTOR_TURN" and d.get("trigger") != "submit_success":
                help_turns_in_policy += 1
                if d.get("turn_id"):
                    policy_turn_ids.add(d["turn_id"])
            elif ev.type == "SUBMIT":
                if d.get("correct"):
                    same_finding_streak = 0
                    prev_finding = None
                else:
                    failures_in_policy += 1
                    if help_turns_in_policy > 0:
                        failures_after_help += 1
                    code = ((d.get("diagnosis") or {}).get("primary") or {}).get("code")
                    if code and code == prev_finding:
                        same_finding_streak += 1
                    elif code:
                        same_finding_streak = 1
                        prev_finding = code
                    else:
                        same_finding_streak = 0
                        prev_finding = None
        negative_ratings_in_policy = 0
        if policy_turn_ids:
            negative_ratings_in_policy = db.scalar(select(func.count()).select_from(TurnRating).where(
                TurnRating.learner_id == learner_id, TurnRating.exercise_id == ex.id,
                TurnRating.turn_id.in_(policy_turn_ids), TurnRating.value < 0)) or 0
        return {"consecutive_failures": st.consecutive_failures, "failures": st.failures,
                "submissions": st.submissions, "help_count": st.help_count,
                "last_help_level": st.last_help_level, "last_finding": f.get("code"),
                "last_finding_kc": f.get("kc"), "last_error_category": f.get("error_category"),
                "mastery": self.kc_state(db, learner_id, kc).p_mastery,
                "time_on_task_s": int((now() - started).total_seconds()),
                "subgroup": learner.subgroup, "exercise": ex.id, "unit": ex.unit, "kc": kc,
                "difficulty": ex.difficulty, "policy": pol.id, "theory": pol.theory,
                "success_rate": round(solved / tried, 3) if tried else 0.0,
                "help_turns_in_policy": help_turns_in_policy,
                "failures_in_policy": failures_in_policy,
                "failures_after_help": failures_after_help,
                "same_finding_streak": same_finding_streak,
                "negative_ratings_in_policy": negative_ratings_in_policy}

    def turn_context(self, db, learner_id, ex, st, trigger) -> TurnContext:
        kc = self.focus_kc(ex, st)
        ks = self.kc_state(db, learner_id, kc)
        last_help = st.last_help_at
        secs = None
        if last_help is not None:
            lh = last_help if last_help.tzinfo else last_help.replace(tzinfo=dt.timezone.utc)
            secs = (now() - lh).total_seconds()
        return TurnContext(trigger=trigger, submissions=st.submissions,
                           consecutive_failures=st.consecutive_failures, help_count=st.help_count,
                           last_help_level=st.last_help_level,
                           submissions_since_help=st.submissions - st.submissions_at_last_help,
                           seconds_since_help=secs, mastery=ks.p_mastery, difficulty=ex.difficulty,
                           contingent_level=ks.contingent_level,
                           has_diagnosis=bool(st.last_finding and st.last_finding.get("code")),
                           bounds=self.bounds(db, ex))

    # ---------------------------------------------------------------- tutor turns
    def _turn(self, db, learner: Learner, ex, st, pol, decision, trigger, student_message=None,
              counts_as_help=True):
        eng = self.engine_for(learner.id)
        ds = self.content.datasets[ex.dataset]
        f = st.last_finding or {}
        code = f.get("code")
        if not code and decision.level and decision.level >= 3:
            code = KC_PRIMER_FINDING.get(ex.kcs[0])
        expected = self.expected(eng, "exercise", ex)
        completion = completion_problem(ex.solution, completion_clause(code, ex.solution, self.course.dialect),
                                        self.course.dialect) if decision.level == 4 else None
        history = [{"role": m.role, "text": m.text} for m in db.scalars(
            select(ChatMessage).where(ChatMessage.learner_id == learner.id, ChatMessage.exercise_id == ex.id)
            .order_by(ChatMessage.id)).all()]
        lang = learner.lang
        summary = None
        if st.last_sql is not None:
            summary = f.get("summary")
        ti = TurnInput(lang=lang, decision=decision, policy=pol, theory=self.book.theories[pol.theory],
                       exercise_prompt=tr(ex.prompt, lang), schema_text=self.schema_text(ds),
                       student_sql=st.last_sql, result_summary=summary, finding_code=code,
                       facts=f.get("facts", {}), completion=completion, history=history,
                       student_message=student_message, learner_state={
                           "mastery": self.mastery(db, learner.id), "submissions": st.submissions,
                           "consecutive_failures": st.consecutive_failures, "help_count": st.help_count,
                           "exercise_difficulty": ex.difficulty},
                       has_submission=st.submissions > 0, trigger=trigger,
                       switched_theory=(st.policy_source or "").startswith("switch:"))
        turn = run_turn(ti, self.llm, lambda q: eng.run(q, ex.dataset), expected, ex.ordered, ex.solution,
                        self.s.llm_max_regenerations)
        db.add(ChatMessage(learner_id=learner.id, exercise_id=ex.id, role="tutor", text=turn.text, turn_id=turn.id))
        if counts_as_help and decision.level is not None:
            st.help_count += 1
            st.last_help_level = decision.level
            st.last_help_at = now()
            st.submissions_at_last_help = st.submissions
            if decision.level >= 4:
                st.bottom_out = True
        self.log(db, "TUTOR_TURN", learner.id, ex.id, trigger=trigger, turn_id=turn.id, policy=pol.id,
                 theory=pol.theory, decision_mode=pol.params["decision_mode"], decision=decision.to_dict(),
                 finding=code, renderer=turn.renderer, markers=turn.markers, regenerations=turn.regenerations,
                 fallback_reason=turn.fallback_reason, llm=turn.llm, text=turn.text, counts_as_help=counts_as_help,
                 cited_principles=turn.cited_principles, draft_violations=turn.draft_violations)
        return {"id": turn.id, "text": turn.text, "level": decision.level, "trigger": trigger}

    # ---------------------------------------------------------------- learner actions
    def course_view(self, db, learner: Learner) -> dict:
        lang = learner.lang
        states = {s.exercise_id: s for s in db.scalars(
            select(ExerciseState).where(ExerciseState.learner_id == learner.id)).all()}
        units = []
        for u in self.course.units:
            avail = self.setting(db, f"available:unit:{u.id}", {"available": True}).get("available", True)
            exs = [{"id": e.id, "kcs": e.kcs, "difficulty": e.difficulty,
                    "status": states[e.id].status if e.id in states else "new",
                    "title": tr(e.prompt, lang)[:80]} for e in self.course.exercises if e.unit == u.id]
            units.append({"id": u.id, "title": tr(u.title, lang), "available": avail, "exercises": exs})
        nxt = next((e["id"] for u in units if u["available"] for e in u["exercises"]
                    if e["status"] not in ("solved", "skipped")), None)
        return {"course": {"id": self.course.id, "title": tr(self.course.title, lang), "dialect": self.course.dialect},
                "learner": {"pseudonym": learner.pseudonym, "lang": lang},
                "kcs": [{"id": k.id, "name": tr(k.name, lang)} for k in self.course.kcs],
                "mastery": self.mastery(db, learner.id), "units": units, "next": nxt,
                "assessment": self.assessment_status(db, learner),
                "study": self.study_status(db, learner),
                "engine": self.engine_info(learner.id)}

    def engine_info(self, learner_id: str) -> dict:
        eng = self.engine_for(learner_id)
        return {"key": eng.key if eng is not self.sqlite else "sqlite", "label": eng.label,
                "personal": learner_id in self.learner_engines,
                "learner_oracle_allowed": self.s.allow_learner_oracle}

    def exercise_view(self, db, learner: Learner, eid: str) -> dict:
        ex = self.exercise(eid)
        lang = learner.lang
        ds = self.content.datasets[ex.dataset]
        st = self.ex_state(db, learner.id, eid)
        pol, _ = self.policy(db, learner.id, ex, st)
        exp_r = self.expected(self.engine_for(learner.id), "exercise", ex) if self.course.show_expected else None
        ratings = {r.turn_id: r.value for r in db.scalars(select(TurnRating).where(
            TurnRating.learner_id == learner.id, TurnRating.exercise_id == eid)).all()}
        chat = [{"role": m.role, "text": m.text, "ts": m.created_at.isoformat(), "turn_id": m.turn_id,
                 "rating": ratings.get(m.turn_id) if m.turn_id else None} for m in db.scalars(
            select(ChatMessage).where(ChatMessage.learner_id == learner.id, ChatMessage.exercise_id == eid)
            .order_by(ChatMessage.id)).all()]
        probe = decide(self.book, pol, self.turn_context(db, learner.id, ex, st, "help_request"))
        db.commit()
        return {"id": ex.id, "unit": ex.unit, "kcs": ex.kcs, "prompt": tr(ex.prompt, lang),
                "title": tr(ex.title, lang), "source": ex.source,
                "figures": [self.figure_view(f, lang) for f in ex.figures],
                "dataset": self.dataset_view(ds, lang),
                "starter": st.last_sql or ex.starter, "ordered": ex.ordered,
                "schema": self.schema_view(ds, lang),
                "expected": {"columns": exp_r.columns, "rows": exp_r.rows} if exp_r else None,
                "status": st.status, "submissions": st.submissions, "chat": chat,
                "help": {"available": probe.refused is None, "reason": self._refusal(probe.refused, lang)}}

    def _refusal(self, code: str | None, lang: str) -> str | None:
        if not code:
            return None
        kind, _, arg = code.partition(":")
        if kind == "gate":
            return _m("refused_gate", lang, n=arg)
        if kind == "wait":
            return _m("refused_wait", lang, n=arg)
        return _m(f"refused_{kind}", lang)

    def run(self, db, learner: Learner, eid: str, sql: str) -> dict:
        ex = self.exercise(eid)
        st = self.ex_state(db, learner.id, eid)
        r = self.engine_for(learner.id).run(sql, ex.dataset)
        st.runs += 1
        self.log(db, "QUERY_RUN", learner.id, eid, sql=sql, ok=r.ok, error_code=r.error_code,
                 error_category=r.error_category, rows=len(r.rows), engine=r.engine, emulated=r.emulated)
        db.commit()
        return r.to_dict()

    def submit(self, db, learner: Learner, eid: str, sql: str) -> dict:
        ex = self.exercise(eid)
        ds = self.content.datasets[ex.dataset]
        lang = learner.lang
        eng = self.engine_for(learner.id)
        st = self.ex_state(db, learner.id, eid)
        was_solved, was_bottom_out = st.status == "solved", st.bottom_out
        pol_before, _ = self.policy(db, learner.id, ex, st)

        # 1-2. execute, grade, diagnose
        r, cmp, correct, reads, matched = self.grade(eng, "exercise", ex, sql, ex.dataset)
        diag = diagnose(sql, r, cmp, ex.solution, ds, ex.kcs, self.course.dialect, reads)
        primary = diag.primary

        # 3. exercise state + learner model
        st.submissions += 1
        st.last_sql = sql
        had_help = st.help_count > 0
        if correct:
            st.consecutive_failures = 0
            if not was_solved:
                st.status, st.solved_at = "solved", now()
        else:
            st.failures += 1
            st.consecutive_failures += 1
            if st.status == "new":
                st.status = "attempted"
        summary = (f"error {r.error_code or r.error_category}: {r.error_message}" if not r.ok else
                   f"{cmp.n_got_rows} rows x {cmp.n_got_cols} columns (expected {cmp.n_expected_rows} x "
                   f"{cmp.n_expected_cols}); missing e.g. {cmp.missing[:2]}; extra e.g. {cmp.extra[:2]}")
        st.last_finding = ({"code": primary.code, "kc": primary.kc, "clause": primary.clause,
                            "evidence": primary.evidence, "error_category": r.error_category,
                            "facts": {k: v for k, v in primary.facts.items() if not k.endswith("_rows")},
                            "summary": summary}
                           if primary and not correct else {"summary": summary} if not correct else None)
        kc_updates = []
        if not was_solved and not was_bottom_out and r.error_category not in ("forbidden", "timeout",
                                                                             "unsupported_feature", "connection"):
            for kc in evidence_targets(ex.kcs, correct, primary.kc if primary else None):
                ks = self.kc_state(db, learner.id, kc)
                rec = self.tracer.update(kc, ks.p_mastery, correct)
                ks.p_mastery, ks.n_obs = rec.posterior, ks.n_obs + 1
                kc_updates.append(rec.to_dict())
        for kc in ex.kcs:
            ks = self.kc_state(db, learner.id, kc)
            ks.contingent_level = next_contingent_level(
                ks.contingent_level, pol_before.params["start_level"], pol_before.params["max_level"],
                "success" if correct else "failure", had_help)
        self.log(db, "SUBMIT", learner.id, eid, sql=sql, correct=correct, reads_tables=reads, matched=matched,
                 difficulty=ex.difficulty, engine=r.engine, emulated=r.emulated, error_code=r.error_code,
                 error_category=r.error_category, comparison=cmp.to_dict() if cmp else None,
                 diagnosis=diag.to_dict(), policy=pol_before.id, theory=pol_before.theory,
                 submission=st.submissions, bottom_out_before=was_bottom_out, kc_updates=kc_updates)

        # 4. micro-randomized decision windows
        dp_turn_trigger = None
        if st.window:
            w = dict(st.window)
            w["after"] = w.get("after", 0) + 1
            dp = db.get(DecisionPoint, w["dp_id"])
            if correct or w["after"] >= w["size"]:
                dp.closed_at, dp.recovered, dp.submissions_after = now(), correct, w["after"]
                self.log(db, "WINDOW_END", learner.id, eid, decision_point=dp.id, experiment=dp.experiment_id,
                         arm=dp.arm, recovered=correct, submissions_after=w["after"])
                st.window = None
                if (st.policy_source or "").startswith("mrt:"):
                    st.policy_id, st.policy_source = None, None
            else:
                st.window = w
        elif not correct:
            dp_turn_trigger = self._maybe_decision_point(db, learner, ex, st, pol_before)

        # 5. theory switching (not while an experiment window is open)
        pol, src = self.policy(db, learner.id, ex, st)
        switch_speak = False
        if not correct and not st.window and not dp_turn_trigger:
            facts = self.facts(db, learner.id, ex, st, pol)
            since = None if st.last_switch_submission is None else st.submissions - st.last_switch_submission
            out = self.switching.evaluate(facts, pol.support_rank(),
                                          lambda pid: self.book.effective(pid).support_rank(),
                                          st.switches, since, pol.id)
            for rid, why in out.blocked:
                self.log(db, "SWITCH_BLOCKED", learner.id, eid, rule=rid, reason=why, policy=pol.id, facts=facts)
            if out.to:
                self.log(db, "POLICY_SWITCH", learner.id, eid, rule=out.rule.id, note=out.rule.note,
                         from_policy=pol.id, to_policy=out.to, facts=facts)
                st.policy_id, st.policy_source = out.to, f"switch:{out.rule.id}"
                st.switches += 1
                st.last_switch_submission = st.submissions
                pol, src = self.book.effective(out.to), st.policy_source
                switch_speak = bool(out.rule.speak)

        # 6. tutor turn
        db.flush()
        trigger = ("submit_success" if correct else
                   dp_turn_trigger or ("policy_switch" if switch_speak else "submit_failed"))
        decision = decide(self.book, pol, self.turn_context(db, learner.id, ex, st, trigger))
        turn = None
        if decision.speak:
            turn = self._turn(db, learner, ex, st, pol, decision, trigger,
                              counts_as_help=trigger != "submit_success")
        else:
            self.log(db, "TUTOR_SILENT", learner.id, eid, trigger=trigger, policy=pol.id, reasons=decision.reasons)

        # feedback shown with the result, as the policy allows
        if correct:
            msg = _m("correct", lang) + (" " + _m("reordered", lang) if cmp and cmp.column_permutation else "")
        elif r.ok and not reads and cmp and cmp.correct:
            msg = _m("hardcoded", lang)
        else:
            msg = _m("wrong", lang) if r.ok else _m("error", lang)
        detail = None
        if not correct and primary and primary.code in SPECS:
            fd = pol.params["feedback_detail"]
            spec, facts_ = SPECS[primary.code], primary.facts
            if fd == "symptom":
                detail = text(spec.symptom, lang, facts_)
            elif fd == "diagnosis":
                detail = text(spec.symptom, lang, facts_) + " " + text(spec.locate, lang, facts_)
        db.commit()
        return {"correct": correct, "message": msg, "detail": detail, "result": r.to_dict(),
                "status": st.status, "mastery": self.mastery(db, learner.id), "tutor": turn,
                "help": self._help_probe(db, learner, ex, st)}

    def _help_probe(self, db, learner, ex, st) -> dict:
        pol, _ = self.policy(db, learner.id, ex, st)
        probe = decide(self.book, pol, self.turn_context(db, learner.id, ex, st, "help_request"))
        return {"available": probe.refused is None, "reason": self._refusal(probe.refused, learner.lang)}

    def _maybe_decision_point(self, db, learner, ex, st, pol) -> str | None:
        for e in self.experiments:
            if not (e.active and e.kind == "micro_randomized"):
                continue
            facts = self.facts(db, learner.id, ex, st, pol)
            if not test(e.trigger, facts):
                continue
            lim = e.limits or {}
            q = select(func.count()).select_from(DecisionPoint).where(
                DecisionPoint.experiment_id == e.id, DecisionPoint.learner_id == learner.id)
            n_learner = db.scalar(q) or 0
            n_kc = db.scalar(q.where(DecisionPoint.kc == facts["kc"])) or 0
            n_ex = db.scalar(q.where(DecisionPoint.exercise_id == ex.id)) or 0
            reasons = [n for n, bad in (("per_learner", n_learner >= lim.get("per_learner", 99)),
                                        ("per_kc", n_kc >= lim.get("per_kc", 99)),
                                        ("per_exercise", n_ex >= lim.get("per_exercise", 99)),
                                        ("bottom_out", st.bottom_out),
                                        ("switched", (st.policy_source or "").startswith("switch:"))) if bad]
            if reasons:
                self.log(db, "DECISION_POINT_SKIPPED", learner.id, ex.id, experiment=e.id, reasons=reasons)
                continue
            parts = {"kc": facts["kc"], "policy": pol.id, "exercise": ex.id, "unit": ex.unit}
            stratum = "|".join(str(parts.get(s, "")) for s in e.strata) or "all"
            arm, pos = self.allocate(db, e, stratum)
            target = e.arm(arm).get("policy") or pol.id
            dp = DecisionPoint(experiment_id=e.id, learner_id=learner.id, exercise_id=ex.id, kc=facts["kc"],
                               stratum=stratum, position=pos, arm=arm, policy_before=pol.id, policy_after=target)
            db.add(dp)
            db.flush()
            st.window = {"dp_id": dp.id, "size": e.window_submissions, "after": 0}
            if target != pol.id:
                st.policy_id, st.policy_source = target, f"mrt:{e.id}:{arm}"
            self.log(db, "DECISION_POINT", learner.id, ex.id, experiment=e.id, decision_point=dp.id, arm=arm,
                     stratum=stratum, position=pos, policy_before=pol.id, policy_after=target, facts=facts)
            return "decision_point"
        return None

    def help(self, db, learner: Learner, eid: str) -> dict:
        ex = self.exercise(eid)
        st = self.ex_state(db, learner.id, eid)
        pol, _ = self.policy(db, learner.id, ex, st)
        decision = decide(self.book, pol, self.turn_context(db, learner.id, ex, st, "help_request"))
        self.log(db, "HELP_REQUEST", learner.id, eid, policy=pol.id, refused=decision.refused,
                 reasons=decision.reasons)
        if decision.refused:
            db.commit()
            return {"tutor": None, "refused": self._refusal(decision.refused, learner.lang),
                    "help": self._help_probe(db, learner, ex, st)}
        turn = self._turn(db, learner, ex, st, pol, decision, "help_request")
        db.commit()
        return {"tutor": turn, "refused": None, "help": self._help_probe(db, learner, ex, st)}

    def chat(self, db, learner: Learner, eid: str, message: str) -> dict:
        ex = self.exercise(eid)
        message = (message or "").strip()[:2000]
        if not message:
            raise Forbidden("empty message")
        st = self.ex_state(db, learner.id, eid)
        pol, _ = self.policy(db, learner.id, ex, st)
        db.add(ChatMessage(learner_id=learner.id, exercise_id=eid, role="learner", text=message))
        self.log(db, "CHAT_MESSAGE", learner.id, eid, text=message)
        decision = decide(self.book, pol, self.turn_context(db, learner.id, ex, st, "chat"))
        turn = self._turn(db, learner, ex, st, pol, decision, "chat", student_message=message, counts_as_help=False)
        db.commit()
        return {"tutor": turn}

    def skip(self, db, learner: Learner, eid: str) -> dict:
        ex = self.exercise(eid)
        st = self.ex_state(db, learner.id, eid)
        if st.status != "solved":
            st.status = "skipped"
        self.log(db, "EXERCISE_SKIP", learner.id, ex.id, submissions=st.submissions)
        db.commit()
        return {"status": st.status}

    def set_lang(self, db, learner: Learner, lang: str):
        if lang in self.course.languages:
            learner.lang = lang
            self.log(db, "LANG", learner.id, lang=lang)
            db.commit()

    # ---------------------------------------------------------------- assessments
    def forms_for(self, db, learner_id: str) -> dict | None:
        e = next((x for x in self.experiments if x.active and x.kind == "form_order"), None)
        if e is None:
            return None
        arm = self.assignment(db, e, learner_id)
        a = e.arm(arm)
        return {"pre": a["pre"], "post": a["post"], "arm": arm}

    def assessment_status(self, db, learner: Learner) -> dict:
        forms = self.forms_for(db, learner.id)
        if not forms:
            return {"enabled": False}
        done = {p: bool(db.scalar(select(func.count()).select_from(Event).where(
            Event.learner_id == learner.id, Event.type == "ASSESSMENT_FINISHED",
            Event.data["phase"].as_string() == p))) for p in ("pre", "post")}
        post_open = self.setting(db, "assessment:post_open", {"open": True}).get("open", True)
        return {"enabled": True, "pre_done": done["pre"], "post_done": done["post"], "post_open": post_open}

    def assessment_view(self, db, learner: Learner, phase: str) -> dict:
        forms = self.forms_for(db, learner.id)
        if not forms or phase not in ("pre", "post"):
            raise NotFound("assessment")
        form = self.course.form(forms[phase])
        ds = self.content.datasets[form.dataset]
        answers = {a.item_id: a for a in db.scalars(select(AssessmentResponse).where(
            AssessmentResponse.learner_id == learner.id, AssessmentResponse.phase == phase)).all()}
        self.log(db, "ASSESSMENT_VIEW", learner.id, phase=phase, form=form.id)
        db.commit()
        return {"phase": phase, "form": form.id, "schema": self.schema_view(ds, learner.lang),
                "dataset": self.dataset_view(ds, learner.lang),
                "done": self.assessment_status(db, learner).get(f"{phase}_done"),
                "items": [{"id": it.id, "prompt": tr(it.prompt, learner.lang),
                           "answer": answers[it.id].sql if it.id in answers else ""} for it in form.items]}

    def assessment_run(self, db, learner: Learner, phase: str, sql: str) -> dict:
        forms = self.forms_for(db, learner.id)
        form = self.course.form(forms[phase])
        r = self.engine_for(learner.id).run(sql, form.dataset)
        self.log(db, "ASSESSMENT_RUN", learner.id, phase=phase, sql=sql, ok=r.ok, error_code=r.error_code)
        db.commit()
        return r.to_dict()

    def assessment_answer(self, db, learner: Learner, phase: str, item_id: str, sql: str) -> dict:
        forms = self.forms_for(db, learner.id)
        form = self.course.form(forms[phase])
        item = next((i for i in form.items if i.id == item_id), None)
        if item is None:
            raise NotFound(item_id)
        if self.assessment_status(db, learner).get(f"{phase}_done"):
            raise Forbidden("assessment already finished")
        eng = self.engine_for(learner.id)
        ds = self.content.datasets[form.dataset]
        r, cmp, correct, reads, matched = self.grade(eng, f"assessment:{form.id}", item, sql, form.dataset)
        diag = diagnose(sql, r, cmp, item.solution, ds, item.kcs, self.course.dialect, reads)
        row = db.get(AssessmentResponse, (learner.id, phase, item_id))
        if row is None:
            row = AssessmentResponse(learner_id=learner.id, phase=phase, item_id=item_id, form_id=form.id,
                                     sql=sql, correct=correct)
            db.add(row)
        row.sql, row.correct, row.submitted_at = sql, correct, now()
        row.finding = diag.primary.code if diag.primary else None
        self.log(db, "ASSESSMENT_ANSWER", learner.id, phase=phase, form=form.id, item=item_id, kcs=item.kcs,
                 sql=sql, correct=correct, matched=matched, finding=row.finding, error_code=r.error_code)
        db.commit()
        return {"saved": True}

    def assessment_finish(self, db, learner: Learner, phase: str) -> dict:
        forms = self.forms_for(db, learner.id)
        rows = db.scalars(select(AssessmentResponse).where(AssessmentResponse.learner_id == learner.id,
                                                           AssessmentResponse.phase == phase)).all()
        self.log(db, "ASSESSMENT_FINISHED", learner.id, phase=phase, form=forms[phase],
                 answered=len(rows), correct=sum(r.correct for r in rows))
        db.commit()
        return {"finished": True}

    # ---------------------------------------------------------------- learner Oracle connection
    def connect_oracle(self, db, learner: Learner, dsn: str, user: str, password: str) -> dict:
        if not self.s.allow_learner_oracle:
            raise Forbidden("personal Oracle connections are disabled")
        eng, msg = try_connect(dsn, user, password, self.content.datasets,
                               timeout_ms=self.s.query_timeout_ms, max_rows=self.s.max_rows, pool_max=2)
        self.log(db, "ORACLE_CONNECT", learner.id, dsn=dsn, user=user, ok=eng is not None, message=msg)
        db.commit()
        if eng is None:
            return {"connected": False, "message": msg}
        old = self.learner_engines.pop(learner.id, None)
        if old is not None:
            old.close()
        self.learner_engines[learner.id] = eng
        return {"connected": True, "datasets": self.oracle_status(learner)}

    def oracle_status(self, learner: Learner) -> dict:
        eng = self.learner_engines.get(learner.id)
        if eng is None:
            return {}
        return {ds.id: eng.dataset_status(ds) for ds in self.content.datasets.values()}

    def install_oracle_datasets(self, db, learner: Learner, replace: bool) -> dict:
        eng = self.learner_engines.get(learner.id)
        if eng is None:
            raise Forbidden("not connected")
        out = {ds.id: eng.install_dataset(ds, replace=replace) for ds in self.content.datasets.values()}
        self._expected = {k: v for k, v in self._expected.items() if k[0] != eng.key}
        self.log(db, "ORACLE_INSTALL", learner.id, replace=replace,
                 result={k: v.get("installed") for k, v in out.items()})
        db.commit()
        return out

    def disconnect_oracle(self, db, learner: Learner):
        eng = self.learner_engines.pop(learner.id, None)
        if eng is not None:
            eng.close()
            self.log(db, "ORACLE_DISCONNECT", learner.id)
            db.commit()

    # ---------------------------------------------------------------- study: consent, questionnaires, ratings
    def study_view(self, lang: str) -> dict:
        """The study configuration, localized (public: shown before and after joining)."""
        st = self.course.study
        lang = lang if lang in self.course.languages else "fr"
        return {"consent": {"text": tr(st.consent, lang), "version": st.consent_version,
                            "required": st.require_consent} if st.consent else None,
                "rate_tutor_turns": st.rate_tutor_turns,
                "rating_reasons": sorted(RATING_REASONS),
                "questionnaires": [{
                    "id": q.id, "when": q.when, "title": tr(q.title, lang), "intro": tr(q.intro, lang),
                    "questions": [{"id": x.id, "kind": x.kind, "prompt": tr(x.prompt, lang), "scale": x.scale,
                                   "anchors": [tr(a, lang) for a in x.anchors], "multiple": x.multiple,
                                   "required": x.required,
                                   "options": [{"id": o.id, "label": tr(o.label, lang)} for o in x.options]}
                                  for x in q.questions]} for q in st.questionnaires]}

    def consent_answered(self, db, learner: Learner) -> bool:
        if not self.course.study.consent:
            return True        # no study text: the join checkbox is the answer
        return bool(db.scalar(select(func.count()).select_from(Event).where(
            Event.learner_id == learner.id, Event.type == "CONSENT")))

    def study_status(self, db, learner: Learner) -> dict:
        done = [f"{r.questionnaire_id}:{r.scope}" for r in db.scalars(select(QuestionnaireResponse).where(
            QuestionnaireResponse.learner_id == learner.id)).all()]
        return {"consent_answered": self.consent_answered(db, learner), "consent": learner.consent,
                "consent_required": self.course.study.require_consent, "questionnaires_done": done}

    def set_consent(self, db, learner: Learner, given: bool) -> dict:
        learner.consent = bool(given)
        self.log(db, "CONSENT", learner.id, given=bool(given), version=self.course.study.consent_version,
                 versions=self.versions)
        db.commit()
        return self.study_status(db, learner)

    def answer_questionnaire(self, db, learner: Learner, qid: str, scope: str, answers: dict) -> dict:
        q = self.course.study.questionnaire(qid)
        if q is None:
            raise NotFound(f"questionnaire {qid}")
        if not learner.consent:
            raise Forbidden("questionnaires are for study participants")
        scope = scope or ""
        if q.when == "after_exercise":
            self.exercise(scope)
        elif scope:
            raise Forbidden("this questionnaire has no scope")
        clean = {}
        for x in q.questions:
            v = answers.get(x.id)
            if v in (None, "", []):
                if x.required:
                    raise Forbidden(f"answer required: {x.id}")
                continue
            if x.kind == "likert":
                if not isinstance(v, int) or isinstance(v, bool) or not 1 <= v <= x.scale:
                    raise Forbidden(f"{x.id}: expected 1..{x.scale}")
            elif x.kind == "choice":
                ids = {o.id for o in x.options}
                vals = v if isinstance(v, list) else [v]
                if not vals or any(not isinstance(i, str) or i not in ids for i in vals) or \
                        (isinstance(v, list) and not x.multiple):
                    raise Forbidden(f"{x.id}: unknown option")
            elif x.kind == "number":
                if not isinstance(v, (int, float)) or isinstance(v, bool):
                    raise Forbidden(f"{x.id}: expected a number")
            else:
                if not isinstance(v, str):
                    raise Forbidden(f"{x.id}: expected text")
                v = v.strip()[:_MAX_TEXT]
            clean[x.id] = v
        row = db.get(QuestionnaireResponse, (learner.id, qid, scope))
        if row is None:
            db.add(QuestionnaireResponse(learner_id=learner.id, questionnaire_id=qid, scope=scope, answers=clean))
        else:
            row.answers, row.submitted_at = clean, now()
        self.log(db, "QUESTIONNAIRE_ANSWER", learner.id, scope if q.when == "after_exercise" else None,
                 questionnaire=qid, when=q.when, scope=scope, answers=clean)
        db.commit()
        return {"saved": True}

    def rate_turn(self, db, learner: Learner, turn_id: str, value: int, reasons: list[str]) -> dict:
        msg = db.scalar(select(ChatMessage).where(ChatMessage.learner_id == learner.id,
                                                  ChatMessage.turn_id == turn_id))
        if msg is None:
            raise NotFound("turn")
        if value not in (1, -1):
            raise Forbidden("rating must be 1 or -1")
        reasons = sorted({r for r in reasons or [] if r in RATING_REASONS})
        row = db.get(TurnRating, (learner.id, turn_id))
        if row is None:
            db.add(TurnRating(learner_id=learner.id, turn_id=turn_id, exercise_id=msg.exercise_id,
                              value=value, reasons=reasons))
        else:
            row.value, row.reasons, row.rated_at = value, reasons, now()
        self.log(db, "TURN_RATING", learner.id, msg.exercise_id, turn_id=turn_id, value=value, reasons=reasons)
        db.commit()
        return {"saved": True}

    def telemetry(self, db, learner: Learner, events: list[dict]) -> dict:
        """Client interaction events. Dropped unless the learner consented."""
        if not learner.consent:
            return {"accepted": 0}
        n = 0
        known = {e.id for e in self.course.exercises}
        for ev in events[:_MAX_TELEMETRY_BATCH]:
            typ = ev.get("type")
            if typ not in TELEMETRY_TYPES:
                continue
            eid = ev.get("exercise_id")
            data = _clip(ev.get("data") or {})
            if not isinstance(data, dict) or len(json.dumps(data)) > 12000:
                continue
            data = {k: v for k, v in data.items() if k not in ("db", "type_", "learner_id", "exercise_id",
                                                                "client_ts", "versions")}
            if typ == "UI_SESSION":
                data["versions"] = self.versions
            self.log(db, typ, learner.id, eid if eid in known else None, client_ts=ev.get("t"), **data)
            n += 1
        db.commit()
        return {"accepted": n}

    # ---------------------------------------------------------------- teacher views
    def overview(self, db) -> dict:
        learners = db.scalars(select(Learner).where(Learner.course_id == self.course.id)
                              .order_by(Learner.created_at)).all()
        lids = [l.id for l in learners]
        states_by: dict[str, list] = {lid: [] for lid in lids}
        assess_by: dict[str, list] = {lid: [] for lid in lids}
        arms_by: dict[str, dict] = {lid: {} for lid in lids}
        kc_by: dict[str, dict] = {lid: {} for lid in lids}
        if lids:
            for s in db.scalars(select(ExerciseState).where(ExerciseState.learner_id.in_(lids))).all():
                states_by[s.learner_id].append(s)
            for a in db.scalars(select(AssessmentResponse).where(AssessmentResponse.learner_id.in_(lids))).all():
                assess_by[a.learner_id].append(a)
            for asgn in db.scalars(select(Assignment).where(Assignment.learner_id.in_(lids))).all():
                arms_by[asgn.learner_id][asgn.experiment_id] = asgn.arm
            for k in db.scalars(select(KCState).where(KCState.learner_id.in_(lids))).all():
                kc_by[k.learner_id][k.kc] = k.p_mastery
        out = []
        for l in learners:
            states = states_by[l.id]
            pre = assess_by[l.id]
            have = kc_by[l.id]
            mastery = {k.id: round(have.get(k.id, self.tracer.initial(k.id)), 3) for k in self.course.kcs}
            out.append({"id": l.id, "pseudonym": l.pseudonym, "subgroup": l.subgroup, "lang": l.lang,
                        "consent": l.consent,
                        "solved": sum(s.status == "solved" for s in states),
                        "attempted": sum(s.submissions > 0 for s in states),
                        "help_turns": sum(s.help_count for s in states),
                        "bottom_outs": sum(s.bottom_out for s in states),
                        "policies": sorted({s.policy_id for s in states if s.policy_id}),
                        "mastery": mastery, "arms": arms_by[l.id],
                        "pre": sum(r.correct for r in pre if r.phase == "pre"),
                        "post": sum(r.correct for r in pre if r.phase == "post")})
        return {"learners": out, "kcs": [{"id": k.id, "name": tr(k.name, "fr")} for k in self.course.kcs]}

    def policies_view(self) -> dict:
        out = []
        for pid, spec in self.book.specs.items():
            eff = self.book.effective(pid)
            th = self.book.theories[eff.theory]
            out.append({"id": pid, "name": spec.name, "published": spec.published, "theory": eff.theory,
                        "theory_name": th.name, "params": eff.params, "lineage": eff.lineage,
                        "moves": {lvl: self.book.move_for(eff, lvl) for lvl in range(5)},
                        "on_success": self.book.success_move(eff), "sources": th.sources})
        return {"policies": out,
                "rules": [asdict(r) for r in self.switching.rules],
                "envelope": asdict(self.switching.envelope),
                "experiments": [asdict(e) for e in self.experiments]}

    def settings_view(self, db) -> dict:
        return {s.key: {"value": s.value, "author": s.author, "updated_at": s.updated_at.isoformat()}
                for s in db.scalars(select(Setting)).all()}

    def recent_events(self, db, limit: int = 100) -> list[dict]:
        rows = db.scalars(select(Event).order_by(Event.id.desc()).limit(limit)).all()
        return [{"id": e.id, "ts": e.ts.isoformat(), "learner_id": e.learner_id, "type": e.type,
                 "exercise_id": e.exercise_id, "data": e.data} for e in rows]
