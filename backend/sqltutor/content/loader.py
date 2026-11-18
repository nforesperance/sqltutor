"""Load and validate course content from YAML files."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml

from ..config import get_settings
from .models import AssessmentForm, Course, Dataset, Exercise


def _yaml(path: Path):
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_dataset(path: Path) -> Dataset:
    return Dataset.model_validate(_yaml(path))


def load_course(course_dir: Path) -> Course:
    data = _yaml(course_dir / "course.yaml")
    ex_file = course_dir / "exercises.yaml"
    if ex_file.exists():
        data["exercises"] = [Exercise.model_validate(x) for x in _yaml(ex_file)]
    as_file = course_dir / "assessments.yaml"
    if as_file.exists():
        data["assessments"] = [AssessmentForm.model_validate(x) for x in _yaml(as_file)]
    return Course.model_validate(data)


class Content:
    """Everything a running server needs to know about the course."""

    def __init__(self, course: Course, datasets: dict[str, Dataset]):
        self.course = course
        self.datasets = datasets
        used = {e.dataset for e in course.exercises} | {f.dataset for f in course.assessments}
        missing = used - set(datasets)
        if missing:
            raise ValueError(f"course references unknown datasets: {sorted(missing)}")

    def dataset_for(self, exercise_or_form) -> Dataset:
        return self.datasets[exercise_or_form.dataset]


def load_content(course_dir: Path | None = None, datasets_dir: Path | None = None) -> Content:
    s = get_settings()
    course_dir = course_dir or s.course_dir
    datasets_dir = datasets_dir or s.datasets_dir
    datasets = {}
    for p in sorted(Path(datasets_dir).glob("*.yaml")):
        d = load_dataset(p)
        datasets[d.id] = d
    return Content(load_course(Path(course_dir)), datasets)


@lru_cache
def get_content() -> Content:
    return load_content()
