"""Load and validate course content from YAML files."""
from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path

import yaml

from ..config import get_settings
from .models import AssessmentForm, Course, Dataset, Exercise, Study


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
    st_file = course_dir / "study.yaml"
    if st_file.exists():
        data["study"] = Study.model_validate(_yaml(st_file))
    return Course.model_validate(data)


def content_fingerprint(course_dir: Path, datasets_dir: Path) -> str:
    """A short hash of every content file, logged with sessions and exports so an
    analysis can tell which version of the exercises a learner saw."""
    h = hashlib.sha256()
    for root in (Path(course_dir), Path(datasets_dir)):
        for p in sorted(root.rglob("*")):
            if p.is_file():
                h.update(str(p.relative_to(root)).encode())
                h.update(p.read_bytes())
    return h.hexdigest()[:12]


class Content:
    """Everything a running server needs to know about the course."""

    def __init__(self, course: Course, datasets: dict[str, Dataset], asset_dirs: list[Path] | None = None,
                 fingerprint: str = ""):
        self.course = course
        self.datasets = datasets
        self.asset_dirs = [Path(p) for p in (asset_dirs or [])]
        self.fingerprint = fingerprint
        used = {e.dataset for e in course.exercises} | {f.dataset for f in course.assessments}
        missing = used - set(datasets)
        if missing:
            raise ValueError(f"course references unknown datasets: {sorted(missing)}")

    def asset_path(self, src: str) -> Path | None:
        """Resolve an image path: the course's assets/ first, then the datasets' assets/.
        Never leaves those folders."""
        for root in self.asset_dirs:
            root = root.resolve()
            f = (root / src).resolve()
            if root in f.parents and f.is_file():
                return f
        return None

    def missing_assets(self) -> list[str]:
        refs = [f.src for e in self.course.exercises for f in e.figures]
        refs += [d.diagram.src for d in self.datasets.values() if d.diagram]
        return sorted({r for r in refs if self.asset_path(r) is None})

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
    content = Content(load_course(Path(course_dir)), datasets,
                      asset_dirs=[Path(course_dir) / "assets", Path(datasets_dir) / "assets"],
                      fingerprint=content_fingerprint(course_dir, datasets_dir))
    missing = content.missing_assets()
    if missing:
        raise ValueError(f"content references missing images: {missing}")
    return content


@lru_cache
def get_content() -> Content:
    return load_content()
