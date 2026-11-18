"""Integration tests against a real Oracle database. Skipped unless
SQLTUTOR_TEST_ORACLE_DSN, _USER and _PASSWORD are set, e.g. with the compose
profile:  docker compose --profile oracle up -d oracle"""
import os

import pytest

DSN = os.environ.get("SQLTUTOR_TEST_ORACLE_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="no Oracle test database configured")


@pytest.fixture(scope="module")
def oracle(content):
    from sqltutor.sandbox.oracle_engine import try_connect
    eng, msg = try_connect(DSN, os.environ["SQLTUTOR_TEST_ORACLE_USER"], os.environ["SQLTUTOR_TEST_ORACLE_PASSWORD"],
                           content.datasets)
    assert eng, msg
    for ds in content.datasets.values():
        eng.install_dataset(ds, replace=True)
    yield eng
    eng.close()


def test_reference_solutions_identical_on_both_engines(content, engine, oracle):
    items = [(e.id, e.dataset, e.solution) for e in content.course.exercises] + \
            [(i.id, f.dataset, i.solution) for f in content.course.assessments for i in f.items]
    for iid, ds, sql in items:
        a, b = engine.run(sql, ds), oracle.run(sql, ds)
        assert b.ok, (iid, b.error_message)
        assert a.rows == b.rows, iid


@pytest.mark.parametrize("sql,code", [
    ("SELECT ville, COUNT(*) FROM client", "ORA-00937"),
    ("SELECT ville, nom, COUNT(*) FROM client GROUP BY ville", "ORA-00979"),
    ('SELECT nom FROM client WHERE ville = "Montreal"', "ORA-00904"),
    ("SELECT id, nom FROM client JOIN commande ON client.id = commande.client_id", "ORA-00918"),
    ("SELECT nom FROM clients", "ORA-00942"),
    ("SELECT nom FROM client WHERE date_inscription >= '2025-06-01'", "ORA-01861"),
])
def test_emulation_matches_real_oracle_errors(engine, oracle, sql, code):
    assert engine.run(sql, "boutique").error_code == code
    assert oracle.run(sql, "boutique").error_code == code


def test_oracle_refuses_writes(oracle):
    for sql in ["DELETE FROM client", "SELECT 1 FROM dual; DROP TABLE client"]:
        assert not oracle.run(sql, "boutique").ok
    assert oracle.run("SELECT COUNT(*) FROM client", "boutique").rows == [[8]]


def test_install_refuses_to_overwrite(content, oracle):
    r = oracle.install_dataset(content.datasets["boutique"], replace=False)
    assert not r["installed"] and r["existing"]
