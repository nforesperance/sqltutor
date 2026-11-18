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


class Table(BaseModel):
    name: str
    columns: list[Column]
    rows: list[list] = Field(default_factory=list)
    description: Text | None = None

    @model_validator(mode="after")
    def _rows_match(self):
        n = len(self.columns)
        for r in self.rows:
            if len(r) != n:
                raise ValueError(f"table {self.name}: row {r} has {len(r)} values, expected {n}")
        return self


class Dataset(BaseModel):
    id: str
    title: Text
    tables: list[Table]

    def table(self, name: str) -> Table | None:
        name = name.lower()
        return next((t for t in self.tables if t.name.lower() == name), None)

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
    starter: str = "SELECT ...\n"
    ordered: bool = False              # row order matters (the prompt must say so)
    difficulty: int = 1


class Unit(BaseModel):
    id: str
    title: Text


class AssessmentItem(BaseModel):
    id: str
    kcs: list[str]
    prompt: Text
    solution: str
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
