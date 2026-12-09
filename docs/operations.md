# Operations

## Configuration

All settings are environment variables with the prefix `SQLTUTOR_` (see `.env.example`); defaults run with no
configuration at all.

| Variable | Default | Meaning |
|---|---|---|
| `DATABASE_URL` | `sqlite:///./sqltutor.db` | application database; `postgresql+psycopg://…` in production |
| `ENGINE` | `sqlite` | `sqlite` (Oracle emulated) or `oracle` (shared course schema) |
| `ORACLE_DSN`, `ORACLE_USER`, `ORACLE_PASSWORD` | empty | shared Oracle schema, when `ENGINE=oracle` |
| `ALLOW_LEARNER_ORACLE` | `true` | learners may connect their own Oracle |
| `QUERY_TIMEOUT_MS`, `MAX_ROWS` | 3000, 200 | per-query limits on both engines |
| `LLM_PROVIDER` | `none` | `none` (templates) or `openai` (any OpenAI-compatible endpoint) |
| `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` | empty, empty, `gpt-4.1-mini` | LLM endpoint |
| `LLM_MAX_TOKENS`, `LLM_TIMEOUT_S`, `LLM_MAX_REGENERATIONS` | 400, 20, 2 | LLM limits |
| `TEACHER_PASSWORD` | `change-me` | teacher console password |
| `OPEN_ENROLLMENT` | `true` | `false`: participant codes required (study mode) |
| `COURSE_DIR` | bundled `intro_sql` (`inf3080_revision` in Compose) | course content directory or bundled short name (`inf3080_revision`, `intro_sql`) |
| `WORKERS` | `4` (in Docker) | Uvicorn worker processes (set `1` only if `ALLOW_LEARNER_ORACLE=true`) |
| `DB_POOL_SIZE`, `DB_MAX_OVERFLOW` | `15`, `25` | SQLAlchemy Postgres connection pool per worker (Postgres `max_connections=250`) |
| `THREADPOOL_TOKENS` | `100` | AnyIO worker threads per Uvicorn worker |
| `BUILD` | git commit | build id recorded in the log when git is not available (e.g. in a container) |

## Running

```bash
docker compose up -d --build                 # app + Postgres
docker compose --profile oracle up -d        # + Oracle Free 23ai
docker compose exec app python -m sqltutor.cli check            # validate content
docker compose exec app python -m sqltutor.cli install-oracle   # shared Oracle schema
docker compose exec app python -m sqltutor.cli export /data/export.zip
```

Put a TLS reverse proxy in front for a class. Back up the Postgres volume; the event log is what matters.

## Running a study course

Use one database per course and per study, so logs never mix:

```bash
cd backend
SQLTUTOR_COURSE_DIR=sqltutor/content/courses/inf3080_revision \
SQLTUTOR_DATABASE_URL=sqlite:///./revision.db \
SQLTUTOR_OPEN_ENROLLMENT=false SQLTUTOR_TEACHER_PASSWORD=… \
../.venv/bin/uvicorn sqltutor.api.main:app --host 0.0.0.0 --port 8000
python -m sqltutor.cli check                         # same variables: validates content and figure files
python -m sqltutor.cli export revision.zip           # consenting learners only; --all for everyone
```

Images referenced by exercises and datasets live in the course's `assets/` folder or in `content/datasets/assets/`
and are served at `/media/…`; `check` fails if one is missing. See `docs/revision-study.md` for the protocol.

## Oracle

- Shared schema: create a dedicated user with `CREATE SESSION` and `CREATE TABLE` (for the one-time install), then
  set `ENGINE=oracle`. Learners only read; every query runs in a read-only transaction and is rolled back.
- Personal connections: the server opens them (python-oracledb thin mode, no Oracle client needed), so the
  learner's database must be reachable from the server. The password stays in server memory for the session and is
  never written to the database or the log. Installing the course tables refuses to touch existing tables unless
  the learner ticks "replace".
- The SQLite emulation reproduces Oracle's errors for the usual beginner mistakes and supports common functions
  (`NVL`, `DECODE`, `TO_CHAR`, `TO_DATE`, `EXTRACT`, `TRUNC`, `ADD_MONTHS`, `ROWNUM <= n`, `FETCH FIRST`). It does
  not emulate the `(+)` join notation; that works on a real connection.

## Security model

- Learner input reaches a database only as one parsed read-only query: anything else is refused before execution;
  on SQLite an authorizer additionally denies every write, and each query runs on a throwaway copy.
- Tokens are random, stored as SHA-256 hashes, and expire (`TOKEN_TTL_HOURS`).
- The SPA fallback route refuses paths outside the built client directory.
- Teacher access is one shared password in v0.1.

## Tests

```bash
cd backend && ../.venv/bin/python -m pytest                     # unit, API, content
SQLTUTOR_TEST_ORACLE_DSN=localhost:1521/FREEPDB1 SQLTUTOR_TEST_ORACLE_USER=sqltutor \
SQLTUTOR_TEST_ORACLE_PASSWORD=… ../.venv/bin/python -m pytest tests/test_oracle.py
python docs/build_docs.py                                       # docs, with consistency checks
```
