import shutil
from pathlib import Path

import pytest
import yaml

from sqltutor.config import PACKAGE_DIR, Settings
from sqltutor.content.loader import load_content
from sqltutor.sandbox.sqlite_engine import SQLiteEngine

COURSE = PACKAGE_DIR / "content" / "courses" / "intro_sql"


@pytest.fixture(scope="session")
def content():
    return load_content()


@pytest.fixture(scope="session")
def engine(content):
    return SQLiteEngine(content.datasets)


def make_settings(tmp_path: Path, course_dir: Path = COURSE, **kw) -> Settings:
    kw.setdefault("llm_provider", "none")
    return Settings(_env_file=None, database_url=f"sqlite:///{tmp_path / 'app.db'}", course_dir=course_dir, **kw)


@pytest.fixture
def course_copy(tmp_path):
    """A writable copy of the course, to switch experiments on in a test."""
    dst = tmp_path / "course"
    shutil.copytree(COURSE, dst)

    class CourseCopy:
        path = dst

        @staticmethod
        def edit(filename, fn):
            p = dst / filename
            data = yaml.safe_load(p.read_text(encoding="utf-8"))
            data = fn(data) or data
            p.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return CourseCopy
