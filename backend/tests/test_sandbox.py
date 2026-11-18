"""The practice engine: Oracle-strict emulation, safety, isolation."""
import sqlite3

import pytest

from sqltutor.sandbox.sqlite_engine import _authorizer

ORACLE_ERRORS = [
    ("SELECT ville, COUNT(*) FROM client", "ORA-00937"),
    ("SELECT ville, nom, COUNT(*) FROM client GROUP BY ville", "ORA-00979"),
    ("SELECT ville, COUNT(*) FROM client GROUP BY ville ORDER BY nom", "ORA-00979"),
    ("SELECT produit_id, SUM(quantite) FROM ligne WHERE SUM(quantite) > 2 GROUP BY produit_id", "ORA-00934"),
    ('SELECT nom FROM client WHERE ville = "Montreal"', "ORA-00904"),
    ("SELECT nmo FROM client", "ORA-00904"),
    ("SELECT nom FROM clients", "ORA-00942"),
    ("SELECT id, nom FROM client JOIN commande ON client.id = commande.client_id", "ORA-00918"),
    ("SELECT * FROM client LIMIT 2", "ORA-00933"),
    ("SELECT nom FROM client WHERE date_inscription >= '2025-06-01'", "ORA-01861"),
]


@pytest.mark.parametrize("sql,code", ORACLE_ERRORS)
def test_sqlite_engine_raises_the_oracle_error(engine, sql, code):
    r = engine.run(sql, "boutique")
    assert not r.ok and r.error_code == code, (r.error_code, r.error_message)
    assert r.emulated


VALID_ORACLE = [
    "SELECT nom FROM client ORDER BY nom FETCH FIRST 2 ROWS ONLY",
    "SELECT nom FROM client WHERE ROWNUM <= 3",
    "SELECT nom, NVL(ville, '?') FROM client",
    "SELECT TO_CHAR(date_cmd, 'DD/MM/YYYY'), EXTRACT(YEAR FROM date_cmd) FROM commande",
    "SELECT nom FROM client WHERE date_inscription >= TO_DATE('01/06/2025', 'DD/MM/YYYY')",
    "SELECT nom FROM client WHERE date_inscription >= DATE '2025-06-01'",
    "SELECT nom FROM client WHERE date_inscription >= '01-JUN-25'",
    "SELECT SUBSTR(nom, 1, 2) || '-' || UPPER(ville) FROM client",
    "SELECT DECODE(statut, 'livree', 1, 0) FROM commande",
    "SELECT nom FROM client MINUS SELECT nom FROM client WHERE ville = 'Laval'",
    "WITH r(n) AS (SELECT 1 FROM dual UNION ALL SELECT n + 1 FROM r WHERE n < 5) SELECT COUNT(*) FROM r",
    "SELECT statut, COUNT(*) AS n FROM commande GROUP BY statut ORDER BY n DESC",
    "SELECT c.nom FROM client c WHERE EXISTS (SELECT 1 FROM commande k WHERE k.client_id = c.id)",
    "SELECT 1 FROM dual",
]


@pytest.mark.parametrize("sql", VALID_ORACLE)
def test_valid_oracle_queries_run(engine, sql):
    r = engine.run(sql, "boutique")
    assert r.ok, r.error_message


def test_nls_date_literal_is_compared_as_a_date(engine):
    a = engine.run("SELECT nom FROM client WHERE date_inscription >= '01-JUN-25' ORDER BY nom", "boutique")
    b = engine.run("SELECT nom FROM client WHERE date_inscription >= DATE '2025-06-01' ORDER BY nom", "boutique")
    assert a.rows == b.rows


@pytest.mark.parametrize("sql", [
    "DELETE FROM client", "DROP TABLE client", "UPDATE client SET nom = 'x'",
    "INSERT INTO client VALUES (9, 'x', 'y', NULL)", "SELECT 1 FROM dual; DROP TABLE client",
    "CREATE TABLE t (a INT)", "SELECT nom FROM client FOR UPDATE", "PRAGMA table_info(client)",
    "ATTACH DATABASE '/tmp/x.db' AS x",
])
def test_writes_are_refused(engine, sql):
    r = engine.run(sql, "boutique")
    assert not r.ok and r.error_category in ("forbidden", "syntax")


def test_authorizer_denies_writes_even_if_the_guard_is_bypassed():
    cx = sqlite3.connect(":memory:")
    cx.execute("CREATE TABLE t (a INT)")
    cx.set_authorizer(_authorizer)
    with pytest.raises(sqlite3.DatabaseError):
        cx.execute("INSERT INTO t VALUES (1)")
    with pytest.raises(sqlite3.DatabaseError):
        cx.execute("DROP TABLE t")
    assert cx.execute("SELECT COUNT(*) FROM t").fetchone() == (0,)


def test_runaway_query_times_out(content):
    from sqltutor.sandbox.sqlite_engine import SQLiteEngine
    eng = SQLiteEngine(content.datasets, timeout_ms=200)
    r = eng.run("WITH r(n) AS (SELECT 1 FROM dual UNION ALL SELECT n + 1 FROM r) "
                "SELECT COUNT(*) FROM r", "boutique")
    assert not r.ok and r.error_category == "timeout"


def test_rows_are_limited(content):
    from sqltutor.sandbox.sqlite_engine import SQLiteEngine
    eng = SQLiteEngine(content.datasets, max_rows=5)
    r = eng.run("SELECT * FROM ligne", "boutique")
    assert r.ok and len(r.rows) == 5 and r.truncated


def test_each_query_sees_pristine_data(engine):
    before = engine.run("SELECT COUNT(*) FROM client", "boutique").rows
    engine.run("DELETE FROM client", "boutique")
    assert engine.run("SELECT COUNT(*) FROM client", "boutique").rows == before


def test_oracle_style_headers(engine):
    r = engine.run("SELECT nom, ville AS v, COUNT(*) FROM client GROUP BY nom, ville", "boutique")
    assert r.columns[:2] == ["NOM", "V"]
