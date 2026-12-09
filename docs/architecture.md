# Architecture

The tutor is one Python process (the *runtime*) behind a small web client. Everything a learner or a teacher does is
an HTTP request to that process; the process calls out only to a SQL engine and, optionally, an LLM; every action is
written to an append-only event log. The interactive version of these diagrams (zoom, pan, both themes) is
`docs/site/index.html`, built by `python docs/build_docs.py`.

## 1. Who talks to whom

![System map](diagrams/01-system.svg)

- The **learner app** and the **teacher console** are the same React build; `/teacher` selects the console.
- The **runtime** holds the course content in memory. It is validated at start-up: an unknown KC, policy, move or
  rule fact stops the server from starting. `python -m sqltutor.cli check` and the test suite also run every
  reference solution.
- **Oracle** is reached from the server with python-oracledb in thin mode. It is either the course's shared schema
  (`SQLTUTOR_ENGINE=oracle`) or a learner's own instance, connected from the top bar; otherwise queries run on the
  built-in SQLite engine that emulates Oracle.
- The **LLM** never decides anything: it receives a decision and writes the message (section 3).
- The **event log** is the source of truth for research; state tables (exercise state, mastery) are a cache of it.

## 2. One submission

![Submission pipeline](diagrams/02-submission.svg)

| Step | Code | Notes |
|---|---|---|
| 1 Execute | `sandbox/oracle_rules.py`, `sandbox/sqlite_engine.py`, `sandbox/oracle_engine.py` | Oracle-dialect parse (sqlglot); Oracle's own errors raised on SQLite (ORA-00937, 00979, 00934, 00904, 00918, 00942, 01861, LIMIT); each query runs on a fresh in-memory copy under a read-only authorizer with a time limit. On Oracle: `SET TRANSACTION READ ONLY`, then rollback. |
| 2 Grade | `grading/compare.py` | The expected result is the reference solution run on the learner's own engine, so number and date formats always agree. Rows compared as a multiset; order only when the exercise is `ordered`; column order accepted. |
| 3 Diagnose | `grading/diagnose.py`, `grading/findings.py` | About 25 findings (missing GROUP BY, outer-join condition in WHERE, `COUNT(*)` in an outer join, missing join condition, `= NULL`, missing comma...), each with graded texts. |
| 4 Learner model | `learner/tracer.py` | BKT per KC, guess and slip bounded at 0.3. A wrong answer is evidence against the diagnosed KC only; no evidence after a completion problem was shown. |
| 5 Experiment window | `service.py: _maybe_decision_point` | Micro-randomized decision points with per-learner, per-KC and per-exercise limits. |
| 6 Switching | `pedagogy/rules.py` | Rules from `switching.yaml`, gated by the safety envelope (section 4). |
| 7 Decide | `pedagogy/policy.py: decide` | Speak or not; move; level 0–4. |
| 8 Render and check | `tutor/pipeline.py`, `tutor/markers.py` | Section 3. |

`run` (execute without grading) stops after step 1 and logs `QUERY_RUN`. Assessments use steps 1–3 only, with no
feedback and no help.

## 3. A tutor turn

![Tutor turn](diagrams/03-tutor-turn.svg)

The decision is made by code from the policy, the learner's state on this exercise and KC, and the teacher bounds.
In policy mode it is attached to the student's latest message in the LLM prompt, not hidden in the system prompt:
prior work (paper C) found that an LLM acts on a decision placed at the point of the turn, and largely ignores the
same information given as background. The research arm `state_as_information` sends the learner state instead and
lets the LLM choose; the leak check still applies.

The markers are judge-free. The leak check extracts every SQL fragment from the draft (code blocks, inline code,
lines starting with `SELECT`/`WITH`), runs it on the learner's engine, and rejects the draft if any fragment returns
the expected result, or if the draft quotes the reference query.

## 4. Which policy is in force

![Policy resolution](diagrams/04-policy.svg)

Teacher settings take effect at the next request, without a restart. Experiments outrank the teacher so that an
assignment made mid-study cannot silently move a learner out of their arm; switching rules and experiment windows
are sticky for the exercise. Full reference: [pedagogy.md](pedagogy.md).

## 5. Deployment

![Deployment](diagrams/05-deployment.svg)

One worker on purpose: personal Oracle connections and the expected-result cache live in process memory. The thread
pool serves requests concurrently, and the randomization counters use an atomic `UPDATE … RETURNING`, so concurrent
requests never get the same slot in a block. A learner's own Oracle must be reachable **from the server**, not only
from the learner's machine. Details: [operations.md](operations.md).

## Code map

| Package | Responsibility |
|---|---|
| `sqltutor/content` | Typed content model (pydantic) and YAML loader |
| `sqltutor/sandbox` | Engines: Oracle front end, SQLite engine with Oracle UDFs, Oracle engine, dataset install |
| `sqltutor/grading` | Comparison, findings catalogue, diagnosis, completion problems |
| `sqltutor/learner` | BKT tracer |
| `sqltutor/pedagogy` | Moves and level contract, theory packs, policies and `decide()`, rules, randomization |
| `sqltutor/tutor` | LLM client, marker checks, turn pipeline |
| `sqltutor/service.py` | `Runtime`: every learner and teacher action, in order |
| `sqltutor/db.py` | SQLAlchemy models |
| `sqltutor/export.py` | Analysis export rebuilt from the event log |
| `sqltutor/api/main.py` | HTTP routes |
| `sqltutor/cli.py` | `check`, `install-oracle`, `export` |
| `frontend/src` | Learner app, assessment screen, Oracle dialog, teacher console |

## HTTP routes

<!-- ROUTES:BEGIN (generated by docs/build_docs.py) -->
| Method | Path | Caller |
|---|---|---|
| GET | `/api/health` | public |
| POST | `/api/join` | public |
| GET | `/api/course` | learner |
| POST | `/api/lang` | learner |
| GET | `/api/exercises/{eid}` | learner |
| POST | `/api/exercises/{eid}/run` | learner |
| POST | `/api/exercises/{eid}/submit` | learner |
| POST | `/api/exercises/{eid}/help` | learner |
| POST | `/api/exercises/{eid}/chat` | learner |
| POST | `/api/exercises/{eid}/skip` | learner |
| GET | `/api/assessment/{phase}` | learner |
| POST | `/api/assessment/{phase}/run` | learner |
| POST | `/api/assessment/{phase}/answer` | learner |
| POST | `/api/assessment/{phase}/finish` | learner |
| GET | `/api/study` | public |
| POST | `/api/consent` | learner |
| POST | `/api/questionnaires/{qid}` | learner |
| POST | `/api/ratings` | learner |
| POST | `/api/telemetry` | learner |
| POST | `/api/oracle/connect` | learner |
| GET | `/api/oracle/status` | learner |
| POST | `/api/oracle/install` | learner |
| POST | `/api/oracle/disconnect` | learner |
| POST | `/api/teacher/login` | public |
| GET | `/api/teacher/overview` | teacher |
| GET | `/api/teacher/policies` | teacher |
| GET | `/api/teacher/settings` | teacher |
| PUT | `/api/teacher/settings` | teacher |
| POST | `/api/teacher/codes` | teacher |
| GET | `/api/teacher/events` | teacher |
| GET | `/api/teacher/export` | teacher |
| GET | `/media/{path:path}` | public |
<!-- ROUTES:END -->
