"""Application database (SQLAlchemy 2). SQLite for development, Postgres in production.

The event log is append-only and is the primary source for analysis; the state
tables (exercise_states, kc_states, ...) exist for speed and are reconstructible.
"""
from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import (JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text,
                        UniqueConstraint, create_engine, event, text)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def new_id() -> str:
    return uuid.uuid4().hex


class Base(DeclarativeBase):
    type_annotation_map = {dict: JSON, list: JSON}


class Learner(Base):
    __tablename__ = "learners"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    course_id: Mapped[str] = mapped_column(String(64), index=True)
    pseudonym: Mapped[str] = mapped_column(String(64))
    lang: Mapped[str] = mapped_column(String(8), default="fr")
    subgroup: Mapped[str] = mapped_column(String(64), default="")
    consent: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    __table_args__ = (UniqueConstraint("course_id", "pseudonym"),)


class AuthToken(Base):
    __tablename__ = "auth_tokens"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    role: Mapped[str] = mapped_column(String(16))           # learner | teacher
    learner_id: Mapped[str | None] = mapped_column(ForeignKey("learners.id"), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))


class ParticipantCode(Base):
    __tablename__ = "participant_codes"
    code_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    label: Mapped[str] = mapped_column(String(64), default="")
    subgroup: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    used_by: Mapped[str | None] = mapped_column(ForeignKey("learners.id"), nullable=True)


class ExerciseState(Base):
    __tablename__ = "exercise_states"
    learner_id: Mapped[str] = mapped_column(ForeignKey("learners.id"), primary_key=True)
    exercise_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    status: Mapped[str] = mapped_column(String(16), default="new")    # new | attempted | solved | skipped
    submissions: Mapped[int] = mapped_column(Integer, default=0)
    failures: Mapped[int] = mapped_column(Integer, default=0)
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)
    runs: Mapped[int] = mapped_column(Integer, default=0)
    help_count: Mapped[int] = mapped_column(Integer, default=0)
    last_help_level: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_help_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    submissions_at_last_help: Mapped[int] = mapped_column(Integer, default=0)
    bottom_out: Mapped[bool] = mapped_column(Boolean, default=False)
    policy_id: Mapped[str | None] = mapped_column(String(64), nullable=True)   # policy in force
    policy_source: Mapped[str | None] = mapped_column(String(128), nullable=True)
    switches: Mapped[int] = mapped_column(Integer, default=0)
    last_switch_submission: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_finding: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    last_sql: Mapped[str | None] = mapped_column(Text, nullable=True)
    window: Mapped[dict | None] = mapped_column(JSON, nullable=True)   # open micro-randomized window
    started_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    solved_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class KCState(Base):
    __tablename__ = "kc_states"
    learner_id: Mapped[str] = mapped_column(ForeignKey("learners.id"), primary_key=True)
    kc: Mapped[str] = mapped_column(String(32), primary_key=True)
    p_mastery: Mapped[float] = mapped_column(Float)
    n_obs: Mapped[int] = mapped_column(Integer, default=0)
    contingent_level: Mapped[int | None] = mapped_column(Integer, nullable=True)


class Allocation(Base):
    """Next position in a permuted-block sequence, per experiment and stratum."""
    __tablename__ = "allocations"
    experiment_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    stratum: Mapped[str] = mapped_column(String(128), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, default=0)


class Assignment(Base):
    __tablename__ = "assignments"
    experiment_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    learner_id: Mapped[str] = mapped_column(ForeignKey("learners.id"), primary_key=True)
    arm: Mapped[str] = mapped_column(String(64))
    stratum: Mapped[str] = mapped_column(String(128), default="all")
    position: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class DecisionPoint(Base):
    __tablename__ = "decision_points"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    experiment_id: Mapped[str] = mapped_column(String(64), index=True)
    learner_id: Mapped[str] = mapped_column(ForeignKey("learners.id"), index=True)
    exercise_id: Mapped[str] = mapped_column(String(32))
    kc: Mapped[str] = mapped_column(String(32))
    stratum: Mapped[str] = mapped_column(String(128))
    position: Mapped[int] = mapped_column(Integer)
    arm: Mapped[str] = mapped_column(String(64))
    policy_before: Mapped[str] = mapped_column(String(64))
    policy_after: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)
    closed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    recovered: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    submissions_after: Mapped[int] = mapped_column(Integer, default=0)


class ChatMessage(Base):
    __tablename__ = "chat_messages"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    learner_id: Mapped[str] = mapped_column(ForeignKey("learners.id"), index=True)
    exercise_id: Mapped[str] = mapped_column(String(32), index=True)
    role: Mapped[str] = mapped_column(String(16))      # learner | tutor
    text: Mapped[str] = mapped_column(Text)
    turn_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class AssessmentResponse(Base):
    __tablename__ = "assessment_responses"
    learner_id: Mapped[str] = mapped_column(ForeignKey("learners.id"), primary_key=True)
    phase: Mapped[str] = mapped_column(String(8), primary_key=True)        # pre | post
    item_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    form_id: Mapped[str] = mapped_column(String(8))
    sql: Mapped[str] = mapped_column(Text)
    correct: Mapped[bool] = mapped_column(Boolean)
    finding: Mapped[str | None] = mapped_column(String(64), nullable=True)
    submitted_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class QuestionnaireResponse(Base):
    """Answers to a study questionnaire. scope = "" for start/end questionnaires,
    the exercise id for after_exercise ones. The event log keeps every submission;
    this table holds the last one, to know what is done."""
    __tablename__ = "questionnaire_responses"
    learner_id: Mapped[str] = mapped_column(ForeignKey("learners.id"), primary_key=True)
    questionnaire_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    scope: Mapped[str] = mapped_column(String(64), primary_key=True, default="")
    answers: Mapped[dict] = mapped_column(JSON)
    submitted_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class TurnRating(Base):
    """A learner's rating of one tutor message (last rating kept; all are logged)."""
    __tablename__ = "turn_ratings"
    learner_id: Mapped[str] = mapped_column(ForeignKey("learners.id"), primary_key=True)
    turn_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    exercise_id: Mapped[str] = mapped_column(String(32))
    value: Mapped[int] = mapped_column(Integer)                 # +1 helpful, -1 not helpful
    reasons: Mapped[list] = mapped_column(JSON, default=list)
    rated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class Setting(Base):
    """Live, teacher-editable settings (assignments, bounds, availability)."""
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON)
    author: Mapped[str] = mapped_column(String(64), default="")
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now)


class Event(Base):
    __tablename__ = "events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    course_id: Mapped[str] = mapped_column(String(64))
    learner_id: Mapped[str | None] = mapped_column(String(32), index=True, nullable=True)
    type: Mapped[str] = mapped_column(String(40), index=True)
    exercise_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    schema_version: Mapped[int] = mapped_column(Integer, default=1)
    __table_args__ = (
        Index("ix_events_course_learner_ex_type", "course_id", "learner_id", "exercise_id", "type"),
    )


def make_engine(url: str, pool_size: int = 15, max_overflow: int = 25):
    kw: dict = {}
    if url.startswith("sqlite"):
        kw["connect_args"] = {"check_same_thread": False, "timeout": 30}
    else:
        kw.update(pool_size=pool_size, max_overflow=max_overflow, pool_timeout=30, pool_recycle=1800)
    eng = create_engine(url, pool_pre_ping=True, **kw)
    if url.startswith("sqlite"):
        @event.listens_for(eng, "connect")
        def _pragmas(dbapi_conn, _):
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.execute("PRAGMA busy_timeout=30000")
            cur.close()
    return eng


def make_sessionmaker(url: str, pool_size: int = 15, max_overflow: int = 25):
    eng = make_engine(url, pool_size=pool_size, max_overflow=max_overflow)
    if url.startswith("postgresql"):
        # Serialize schema creation across parallel Uvicorn workers starting on a fresh DB.
        with eng.begin() as conn:
            conn.execute(text("SELECT pg_advisory_lock(883080)"))
            try:
                Base.metadata.create_all(conn)
            finally:
                conn.execute(text("SELECT pg_advisory_unlock(883080)"))
    else:
        Base.metadata.create_all(eng)
    return eng, sessionmaker(eng, expire_on_commit=False)
