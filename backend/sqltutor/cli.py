"""Operations CLI.

    python -m sqltutor.cli check                 validate content, run every reference solution
    python -m sqltutor.cli install-oracle [--replace]   install datasets in the configured Oracle schema
    python -m sqltutor.cli export out.zip [--all]   write the analysis export (consenting learners only)
"""
from __future__ import annotations

import argparse
import sys

from .config import get_settings


def cmd_check(_):
    from .content.loader import load_content
    from .pedagogy.policy import PolicyBook
    from .sandbox.sqlite_engine import SQLiteEngine
    s = get_settings()
    c = load_content(s.course_dir, s.datasets_dir)
    book = PolicyBook.load(s.theories_dir, s.course_dir / "policies.yaml")
    eng = SQLiteEngine(c.datasets, dialect=c.course.dialect)
    bad = 0
    for e in c.course.exercises:
        r = eng.run(e.solution, e.dataset)
        if not r.ok or not r.rows:
            bad += 1
            print(f"FAIL {e.id}: {r.error_message or 'no rows'}")
    for f in c.course.assessments:
        for it in f.items:
            r = eng.run(it.solution, f.dataset)
            if not r.ok or not r.rows:
                bad += 1
                print(f"FAIL {it.id}: {r.error_message or 'no rows'}")
    print(f"{len(c.course.exercises)} exercises, {sum(len(f.items) for f in c.course.assessments)} assessment items, "
          f"{len(book.theories)} theories, {len(book.specs)} policies; {bad} failures")
    return 1 if bad else 0


def cmd_install_oracle(a):
    from .content.loader import load_content
    from .sandbox.oracle_engine import try_connect
    s = get_settings()
    c = load_content(s.course_dir, s.datasets_dir)
    eng, msg = try_connect(s.oracle_dsn, s.oracle_user, s.oracle_password, c.datasets)
    if eng is None:
        print(f"cannot connect: {msg}")
        return 1
    for ds in c.datasets.values():
        print(ds.id, eng.install_dataset(ds, replace=a.replace))
    return 0


def cmd_export(a):
    from .db import make_sessionmaker
    from .content.loader import load_course
    from .export import build_export
    s = get_settings()
    _, Session = make_sessionmaker(s.database_url)
    with Session() as db:
        data = build_export(db, load_course(s.course_dir).id, consented_only=not a.all)
    with open(a.path, "wb") as f:
        f.write(data)
    print(f"wrote {a.path} ({len(data)} bytes)")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="sqltutor")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check").set_defaults(fn=cmd_check)
    io = sub.add_parser("install-oracle")
    io.add_argument("--replace", action="store_true")
    io.set_defaults(fn=cmd_install_oracle)
    ex = sub.add_parser("export")
    ex.add_argument("path")
    ex.add_argument("--all", action="store_true", help="include learners who did not consent")
    ex.set_defaults(fn=cmd_export)
    a = p.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
