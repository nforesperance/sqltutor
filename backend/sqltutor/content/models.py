"""Typed content model: datasets, knowledge components, exercises, assessments.

Expected results are never stored in the content files. They are computed by
running the reference solution on the same engine as the student's query, so a
change of dialect (SQLite emulation vs. real Oracle) cannot make a correct
answer fail because of number or date formatting.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

Text = dict[str, str]  # {"fr": ..., "en": ...}


def tr(text: Text | str | None, lang: str) -> str:
    if text is None:
        return ""
    if isinstance(text, str):
        return text
    return text.get(lang) or text.get("fr") or next(iter(text.values()), "")


ColType = Literal["int", "text", "real", "date"]


class Column(BaseModel):
    name: str
    type: ColType
    size: int | None = None          # for text
    nullable: bool = True
    pk: bool = False
    references: str | None = None    # "table.column"


class ForeignKey(BaseModel):
    """A table-level foreign key, for composite keys (single-column keys may use
    `Column.references` instead)."""
    columns: list[str]
    references: str                  # referenced table
    ref_columns: list[str]

    @model_validator(mode="after")
    def _arity(self):
        if len(self.columns) != len(self.ref_columns) or not self.columns:
            raise ValueError(f"foreign key {self.columns} -> {self.references}{self.ref_columns}: arity mismatch")
        return self


class Table(BaseModel):
    name: str
    columns: list[Column]
    rows: list[list] = Field(default_factory=list)
    description: Text | None = None
    foreign_keys: list[ForeignKey] = Field(default_factory=list)

    @model_validator(mode="after")
    def _rows_match(self):
        n = len(self.columns)
        for r in self.rows:
            if len(r) != n:
                raise ValueError(f"table {self.name}: row {r} has {len(r)} values, expected {n}")
        names = {c.name.lower() for c in self.columns}
        for fk in self.foreign_keys:
            if any(c.lower() not in names for c in fk.columns):
                raise ValueError(f"table {self.name}: foreign key on unknown column {fk.columns}")
        return self

    def fks(self) -> list[ForeignKey]:
        """Every foreign key of the table, column-level ones included."""
        out = list(self.foreign_keys)
        for c in self.columns:
            if c.references:
                rt, rc = c.references.split(".")
                out.append(ForeignKey(columns=[c.name], references=rt, ref_columns=[rc]))
        return out


class Figure(BaseModel):
    """An image shown with a prompt or a dataset (ER diagram, expected output,
    index structure...). `src` is a path relative to the course's assets/ folder."""
    src: str
    caption: Text | None = None
    alt: Text | None = None


class Dataset(BaseModel):
    id: str
    title: Text
    tables: list[Table]
    description: Text | None = None
    diagram: Figure | None = None      # relational model as drawn in the course material
    source: str | None = None          # provenance of the schema and data

    def table(self, name: str) -> Table | None:
        name = name.lower()
        return next((t for t in self.tables if t.name.lower() == name), None)

    @model_validator(mode="after")
    def _fk_targets(self):
        by_name = {t.name.lower(): t for t in self.tables}
        for t in self.tables:
            for fk in t.fks():
                ref = by_name.get(fk.references.lower())
                if ref is None:
                    raise ValueError(f"table {t.name}: foreign key to unknown table {fk.references}")
                cols = {c.name.lower() for c in ref.columns}
                if any(c.lower() not in cols for c in fk.ref_columns):
                    raise ValueError(f"table {t.name}: foreign key to unknown column {fk.references}{fk.ref_columns}")
        return self

    def schema_map(self) -> dict[str, dict[str, str]]:
        """{table: {column: type}} as sqlglot expects."""
        tmap = {"int": "INT", "text": "VARCHAR", "real": "DOUBLE", "date": "DATE"}
        return {t.name: {c.name: tmap[c.type] for c in t.columns} for t in self.tables}


class KC(BaseModel):
    id: str
    name: Text
    prereqs: list[str] = Field(default_factory=list)
    # BKT parameters (optional per-KC override of course defaults)
    p_init: float | None = None
    p_learn: float | None = None
    p_guess: float | None = None
    p_slip: float | None = None


class Exercise(BaseModel):
    id: str
    unit: str
    kcs: list[str]
    dataset: str
    prompt: Text
    solution: str                      # reference query, Oracle dialect
    # Other readings of the prompt that are graded correct (each is run like the
    # reference). The reference stays the one shown, diagnosed against and used
    # for completion problems.
    accepted: list[str] = Field(default_factory=list)
    starter: str = "SELECT ...\n"
    ordered: bool = False              # row order matters (the prompt must say so)
    difficulty: int = 1
    title: Text | None = None          # short label, e.g. "Requête 5"
    source: str | None = None          # provenance, e.g. "INF3080 révision série 2, requête 5"
    figures: list[Figure] = Field(default_factory=list)
    note: str | None = None            # for authors only: why the reference differs from the source


class Unit(BaseModel):
    id: str
    title: Text


class AssessmentItem(BaseModel):
    id: str
    kcs: list[str]
    prompt: Text
    solution: str
    accepted: list[str] = Field(default_factory=list)
    ordered: bool = False


class AssessmentForm(BaseModel):
    id: str
    dataset: str
    items: list[AssessmentItem]


class BKTDefaults(BaseModel):
    p_init: float = 0.2
    p_learn: float = 0.15
    p_guess: float = 0.2
    p_slip: float = 0.1


class Option(BaseModel):
    id: str
    label: Text


class Question(BaseModel):
    id: str
    kind: Literal["likert", "choice", "text", "number"]
    prompt: Text
    scale: int = 5                     # likert: number of points (1..scale)
    anchors: list[Text] = Field(default_factory=list)   # likert: labels of the lowest and highest point
    options: list[Option] = Field(default_factory=list)  # choice
    multiple: bool = False             # choice: several options may be ticked
    required: bool = True


class Questionnaire(BaseModel):
    id: str
    # start: after joining, before the pre-test; end: after the post-test (or when the
    # learner finishes); after_exercise: after each solved or skipped exercise.
    when: Literal["start", "end", "after_exercise"]
    title: Text
    intro: Text | None = None
    questions: list[Question]

    @model_validator(mode="after")
    def _ids(self):
        ids = [q.id for q in self.questions]
        if len(ids) != len(set(ids)):
            raise ValueError(f"questionnaire {self.id}: duplicate question ids")
        for q in self.questions:
            if q.kind == "choice" and not q.options:
                raise ValueError(f"questionnaire {self.id}/{q.id}: a choice question needs options")
        return self


class Study(BaseModel):
    """Research-study settings: informed consent and questionnaires."""
    consent_version: str = "unversioned"
    consent: Text | None = None        # information shown before the consent checkbox
    require_consent: bool = False      # True: no access to the tutor without consent
    questionnaires: list[Questionnaire] = Field(default_factory=list)
    rate_tutor_turns: bool = True      # learners can rate each tutor message

    def questionnaire(self, qid: str) -> Questionnaire | None:
        return next((q for q in self.questionnaires if q.id == qid), None)


class Course(BaseModel):
    id: str
    title: Text
    dialect: Literal["oracle", "sqlite"] = "oracle"
    languages: list[str] = ["fr", "en"]
    show_expected: bool = True          # show the expected result table to learners
    bkt: BKTDefaults = BKTDefaults()
    kcs: list[KC]
    units: list[Unit]
    exercises: list[Exercise] = Field(default_factory=list)
    assessments: list[AssessmentForm] = Field(default_factory=list)
    default_policy: str = "base"
    study: Study = Study()

    def exercise(self, eid: str) -> Exercise | None:
        return next((e for e in self.exercises if e.id == eid), None)

    def kc(self, kid: str) -> KC | None:
        return next((k for k in self.kcs if k.id == kid), None)

    def form(self, fid: str) -> AssessmentForm | None:
        return next((f for f in self.assessments if f.id == fid), None)

    @model_validator(mode="after")
    def _references(self):
        kc_ids = {k.id for k in self.kcs}
        unit_ids = {u.id for u in self.units}
        seen = set()
        for e in self.exercises:
            if e.id in seen:
                raise ValueError(f"duplicate exercise id {e.id}")
            seen.add(e.id)
            if e.unit not in unit_ids:
                raise ValueError(f"exercise {e.id}: unknown unit {e.unit}")
            for k in e.kcs:
                if k not in kc_ids:
                    raise ValueError(f"exercise {e.id}: unknown KC {k}")
        for f in self.assessments:
            for it in f.items:
                for k in it.kcs:
                    if k not in kc_ids:
                        raise ValueError(f"assessment {f.id}/{it.id}: unknown KC {k}")
        return self
