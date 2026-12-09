# SQL Tutor

A tutor for beginner university SQL (Oracle dialect). It pairs an answer box (SQL editor, run, submit, results)
with a chat tutor, and carries a classroom experiment layer. Its pedagogy is declared as **theory packs** and
**policies**, so the theory in force can be assigned, randomized or switched mid-exercise, and every behavioural
parameter of a policy has a tested effect.

It continues the idea of the PSQLTutor4PedRAG prototype: the policy as a named object tied to a theory; teacher bounds
over the policy ("the policy says what to say, the bounds say when and how much"); activation rules for theory
switching under a safety envelope; permuted-block randomization; analysis rebuilt from an append-only log. The
tutoring core is new.

| PSQLTutor | Here |
|---|---|
| Help is 3 fixed sentences per policy | Help is a move at a level, chosen by the policy and written about the learner's actual query (template, or LLM checked before sending) |
| 5 of 7 policy fields never read | Every parameter changes `decide()`; a test fails if one does not |
| "Guidance then fading" = contingent's text | Fading follows the learner model's mastery; contingent tutoring applies Wood & Wood's rule |
| Errors categorized from server messages only | Diagnosis from the result difference plus the query structure (outer-join condition in WHERE, `COUNT(*)` vs `COUNT(col)`, missing join condition, `= NULL`, missing comma...) |
| Exact ordered string comparison | Multiset comparison, order only when the prompt asks, numbers normalized across engines, column order accepted |
| Oracle backend could not parse sqlplus output | python-oracledb (thin mode, no client install); all 39 reference solutions give identical results on SQLite emulation and on Oracle 23ai |
| SQLite accepts errors Oracle rejects | Queries are parsed as Oracle SQL; ORA-00937/00979/00934/00904/00918/00942/01861 are raised exactly as Oracle does |
| Post-test item = practice item | Assessments use a separate dataset; parallel forms A/B, order counterbalanced |
| Study 1 compares hint vs no hint | Both arms of a decision point get a tutor turn; the contrast is the policy |
| JSON state file, single thread | SQLAlchemy (SQLite dev / Postgres prod), atomic block allocation, tokens, participant codes |

## Architecture

Full documentation, with five diagrams, is in [docs/](docs/README.md); `python docs/build_docs.py` rebuilds it
and the interactive page `docs/site/index.html`, and fails if the docs and the code disagree.

```
 learner ── editor · run · submit · help ── chat ─────────────┐
                    │                                          │
                    ▼                                          ▼
 sandbox ─ SQLite (Oracle emulated) │ Oracle (server or personal)
    │   parse as Oracle → Oracle-strict checks → transpile → run read-only
    ▼
 grading ─ compare with the reference run on the SAME engine
    ▼
 diagnosis ─ result difference + query structure → finding (KC, clause, facts)
    ▼
 learner model ─ BKT per KC, blame on the diagnosed KC, no evidence after bottom-out
    ▼
 policy resolution ─ experiment window > switching rules (envelope) > experiment arm > teacher > default
    ▼
 decision (outside the LLM) ─ speak? move? level 0-4?   (teacher bounds can only restrict)
    ▼
 rendering ─ template, or LLM with the decision attached to the turn
    ▼
 markers ─ run any SQL the tutor wrote: if it returns the expected result, it is a leak → regenerate / fall back
    ▼
 event log (append-only) → export: attempts, tutor turns, switches, decision points, assessments, KC trajectories
```

Help levels are the same for every theory: **0** nothing about the fix, **1** symptom in the result,
**2** location (clause or concept), **3** rule or worked example on other tables, **4** completion problem
(the reference query with the fix clause blanked). A theory chooses the move at each level and its defaults
(initiative, gating, start level, ceiling, level rule, on-success move).

## Quick start (development)

```bash
python3 -m venv .venv && .venv/bin/pip install -e "backend[dev]"
cd frontend && npm install && npm run build && cd ..
cd backend && ../.venv/bin/uvicorn sqltutor.api.main:app --reload     # http://localhost:8000
```

`/` is the learner app, `/teacher` the teacher console (password `change-me` unless `SQLTUTOR_TEACHER_PASSWORD`
is set). For frontend work run `npm run dev` in `frontend/` (port 5173, proxies `/api`).

Tests: `cd backend && ../.venv/bin/python -m pytest`. The Oracle integration tests run when
`SQLTUTOR_TEST_ORACLE_DSN`, `_USER`, `_PASSWORD` are set (see below).

## Deployment (Docker)

```bash
cp .env.example .env            # set POSTGRES_PASSWORD and SQLTUTOR_TEACHER_PASSWORD
docker compose up -d --build    # app + Postgres on :8000
docker compose --profile oracle up -d    # also Oracle Database Free 23ai on :1521
```

Server-wide Oracle: set `SQLTUTOR_ENGINE=oracle`, `SQLTUTOR_ORACLE_DSN=oracle:1521/FREEPDB1`, user/password, then
install the course tables once: `docker compose exec app python -m sqltutor.cli install-oracle`.

Personal Oracle: learners can connect their own local or remote instance from the top bar ("Connexion Oracle");
the tutor installs the course tables there on request (never over existing tables unless asked) and from then on
runs and grades on that instance. Passwords are kept in server memory only for the session. Use a dedicated schema.

The app runs a single worker by design (personal connections and caches are per process); the thread pool serves
requests concurrently. Put it behind a TLS reverse proxy for a class.

## LLM

`SQLTUTOR_LLM_PROVIDER=none` (default) uses deterministic templates: no cost, no data leaves the server.
`openai` uses any OpenAI-compatible endpoint (OpenAI, Gemini, Anthropic compatibility API, Ollama/vLLM): see
`.env.example`. The LLM never chooses the move or level in policy mode; it phrases the decision. Every reply is
checked by `tutor/markers.py` (executes any SQL it contains; checks the level contract; length), regenerated once
with the reason, then replaced by the template. Usage and fallbacks are logged per turn.
Sending learner text to a provider must be covered by the ethics approval.

## Content and pedagogy (YAML)

```
backend/sqltutor/content/datasets/*.yaml          tables + rows (one definition → SQLite and Oracle DDL)
backend/sqltutor/content/courses/intro_sql/
    course.yaml        KCs, units, BKT defaults
    exercises.yaml     27 exercises (prompt fr/en, KCs, reference solution, ordered)
    assessments.yaml   parallel forms A/B on the `bibliotheque` dataset
    policies.yaml      named policies: theory + overrides, extends / combine
    switching.yaml     activation rules + safety envelope
    experiments.yaml   between_subjects | micro_randomized | form_order
backend/sqltutor/pedagogy/theories/*.yaml         10 theory packs (sources, principles, moves per level, defaults)
```

Expected results are not stored: they are computed by running the reference solution on the learner's engine.
`python -m sqltutor.cli check` validates everything and runs every reference solution; the tests also enforce that
`ordered` matches the solution's ORDER BY and the prompt's wording.

Six packs (Socratic, scaffolding, direct instruction, cognitive apprenticeship, SRL, constructivism) take their
principles, with source and quote, from the compiled pedagraph graphs:
`python tools/import_pedagraph.py --graphs ~/workspace/phd/tutor/study/prompts_g2`. Review them: corpus noise
gets through (e.g. an English-language-learner principle under Socratic).

## Data

Learners are identified by pseudonym or participant code (`/teacher` → Codes; only hashes are stored). Teacher →
"Exporter les données" (or `python -m sqltutor.cli export out.zip`) gives `events.jsonl` and CSV tables rebuilt
from the log alone, with a manifest. Only learners who consented are exported unless `--all` is given.

## Study with real students

`backend/sqltutor/content/courses/inf3080_revision` turns the INF3080 revision material (`revision/`) into a course
with a consent page, questionnaires, tutor-message ratings and interaction telemetry. Run it with
`SQLTUTOR_COURSE_DIR=sqltutor/content/courses/inf3080_revision` and its own database; the protocol, the data plan
and what is not yet supported are in [docs/revision-study.md](docs/revision-study.md).

## Known limits (v0.1)

- The LLM path is tested with a fake model only; run a pilot with a real model before a class.
- Without an LLM, chat answers with the current help move; it cannot answer free questions.
- No migrations yet (tables are created at start-up); add Alembic before the schema changes with data in it.
- Teacher access is one shared password.
- The emulation does not cover Oracle's `(+)` joins or every function; those work on a real Oracle connection.
- Content (27 exercises, 11 KCs) needs review by the course instructor before use.
