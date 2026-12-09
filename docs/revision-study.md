# Revision study: testing the tutor with INF3080 students

This document covers the course built from `revision/`, what changed in the tutor for sessions with real students,
the data those sessions produce, and what is not supported yet.

## 1. Material

| File in `revision/` | Content | In the tutor |
|---|---|---|
| `INF3080-A2025-Exercices-Révision_Serie2_V1-Solution.pdf` | University schema (Cours, Prealable, USession, GroupeCours, Professeur, Etudiant, Inscription) with its data model. SQL queries 1–7, PL/SQL triggers (exercises 1–2), and a PL/SQL function (exercise 3) whose result table is printed | Queries → R1–R7. Function → R8 (its SQL version). Triggers: **not supported** (§5) |
| `INF3080-ExercicesRevision-SousRequetes_V1_Solution.pdf` | Orchestras, concerts and members, subqueries Q1–Q5 (taken from learnsql) | Q1–Q5 |
| `Revision-final-INF3080-indexation.png` | B+ tree insertion (10, 15, 7, 26, 13, 20, 23, 30; at most 2 keys per node) | **Not supported** (§5) |

Course: `backend/sqltutor/content/courses/inf3080_revision/`, with two units: S2 (R1–R8) and SQ (Q1–Q5).

Datasets:

- `content/datasets/universite.yaml` and `orchestres.yaml`.
- The data-model diagrams were extracted from the PDFs into `content/datasets/assets/`.

### Data

**University (Série 2): the instructor's scripts.** `universite.yaml` is generated from
`revision/Revision-DossierEtudiant-creationTable_V1.sql` and `…insertion_V1.sql` by `tools/sql_to_dataset.py`.
The tables, keys and rows are exactly those of the scripts. A test fails if the dataset drifts from the scripts.
When the instructor updates the script, re-run:

```bash
python tools/sql_to_dataset.py revision/Revision-DossierEtudiant-creationTable_V1.sql \
    revision/Revision-DossierEtudiant-insertion_V1.sql --out backend/sqltutor/content/datasets/universite.yaml
```

The title, description, diagram and table descriptions in the YAML header are kept across re-imports. The tool
stops on anything it cannot read rather than writing a different dataset.

**The diagram and the table disagree on one column.** The diagram (and R1's statement in the PDF) say
`code_programme`; the script creates `codeProgramme`, which is what the PDF's solutions use. The tutor follows the
script. R1's statement names the real column, and the Etudiant description in the schema panel points out the
difference. A student who types the diagram's name gets ORA-00904, as they would in class.

**What the real data can and cannot reveal.** Every reference solution was run on it, together with the usual
mistakes:

| Mistake | Caught? |
|---|---|
| R3 with strict bounds (`>`/`<`) | yes, no rows |
| R4 with an inner join | yes, Tremblay Yvon has no enrolment |
| R5 joined on `sigle` only | yes, 20 rows instead of 5 |
| R6 without DISTINCT | yes, Tremblay Jean teaches three INF1110 groups |
| R7 without excluding Galois | yes |
| R8 with inner joins | yes, the 0-credit student is missing |
| R7 with the PDF's exclusion (`nom <> 'Galois' AND prenom <> 'Evariste'`) | **no**: there is no other Galois or Evariste |
| R8 counting a course passed twice | **no**: nobody passed the same course twice (Van Gogh's repeat follows an abandon) |

R8 reproduces the PDF's Ex 3 table exactly.

**Orchestras (sous-requêtes): still placeholder rows.** The PDF has no data, and the script for this schema was not
provided. The rows in `orchestres.yaml` were written for Q1–Q5 (see its header). If a script exists, convert it
with the same tool.

### Corrections to the PDF solutions

Every change is recorded in the exercise's `note` field and visible in the teacher view.

| Exercise | Problem in the PDF | What was done |
|---|---|---|
| R1 | the statement says `code_programme` (as the diagram does); the table has `codeProgramme` | the statement names the real column |
| R1, R2 | the prompt does not say what to do with students who have no programme | the NULL programme can be listed, counted (0 or 3) or left out (accepted variants) |
| R5 | the statement says "for a given session and group", the note says all of them | merged into one statement (all sessions and groups) |
| R7 | it displays `sigle`, which was not asked for. It excludes Galois with `nom <> 'Galois' AND prenom <> 'Evariste'`, which also removes every other Galois and every Evariste (De Morgan) | extra column removed; exclusion `NOT (nom = 'Galois' AND prenom = 'Evariste')` |
| Q3 | the note says "violonistes", the solution uses `'violoniste'` | the statement gives the stored value |
| Q5 | the solution is PostgreSQL (`FROM (...) AS d`, `d.count`), which is invalid in Oracle | rewritten as `AVG(COUNT(id))`; the derived-table form is also correct |

R7's exclusion bug cannot be caught on the instructor's data (see above). Talk about it in the debrief, or add a
second Galois to the data if catching it matters more than keeping the class data unchanged.

## 2. Changes to the tutor

### Content and grading

- **Composite foreign keys.** These are needed for Inscription → GroupeCours. They are declared in `foreign_keys:`, created on both engines, and shown in the schema panel and in the schema text the tutor sees.
- **Accepted variants.** `accepted:` lists other correct readings of an ambiguous prompt, such as the NULL group in R1 and R2. SUBMIT logs which variant was `matched`.
- **Order checking with ties.** Only the ORDER BY key is checked, so rows that tie may come in any order (R4, R8).
- **Oracle fidelity** in the emulation:
  - `AS` before a table alias gives ORA-00933;
  - a scalar subquery returning several rows gives ORA-01427;
  - nested aggregates (`AVG(COUNT(x))`) work.
- **New diagnoses**, each with feedback at every help level:
  - `partial_key_join`: a join on part of a composite key, giving extra rows;
  - `table_alias_as`;
  - `literal_not_in_data`: a WHERE literal that matches no value in its column, for example `'violonistes'`.
- **Fixed bug:** the "wrong number of columns" message gave row counts.

### Images

- Exercises can carry `figures:` and datasets a `diagram:`. Both are served at `/media/…`, and `cli check` fails if an image file is missing.
- The data model has its own tab, an inline toggle under the prompt, and a zoom view.
- Opening and zooming are logged (`UI_VIEW`), so you can see who consults the model and when.

### Study flow

The learner goes through these steps (configured in `study.yaml`):

1. Join.
2. Consent page (versioned text).
3. Profile questionnaire.
4. Pre-test (form A or B, no tutor).
5. Exercises. After each solved or skipped exercise, a two-item questionnaire appears: effort on Paas's 9-point scale, and whether the tutor helped.
6. "Terminer la séance (évaluation finale)". This opens the post-test (the other form), then the final questionnaire: the four self-efficacy items of the profile again, perception of the tutor, the SUS, and two open questions.

Questionnaire answers can be skipped ("plus tard") except where an item is required.

### Pre/post tests

Two parallel forms, A and B, in `inf3080_revision/assessments.yaml`, on the `centre_sportif` dataset. That
dataset has the same shape as the university schema (a group identified by activity, number and season; enrolments
referencing it by that 3-column key) on a new surface, and is never used in practice. The tests therefore
measure transfer to an unseen schema, not recall of the revision solutions.

| # | Skill | Trap it targets | Revision exercise |
|---|---|---|---|
| 1 | Join on a 3-column key | joining on part of the key | R5 |
| 2 | Outer join with a count, 0 included | the filter in WHERE, `COUNT(*)` | R4, R8 |
| 3 | IN subquery with an exclusion | De Morgan, missing DISTINCT | R7 |
| 4 | HAVING against an average of counts | nested aggregate | Q5 |

Question k of A and question k of B test the same skill with the same structure. Each learner gets A then B or
B then A, by block randomization (experiment `forms`). Form difficulty is therefore balanced across the two
orders and can be estimated from them. `tests/test_assessment_forms.py` checks, for every question, that each
listed mistake is graded wrong and that other correct formulations (comma joins, NATURAL JOIN,
correlated subqueries, EXISTS, a derived table for the average) are graded right.
The data was written so that each mistake changes the result (see the dataset's header).

**Review before the session:** the instructor should read the 8 prompts for wording and level. If a question is
changed, run the test file: it says whether its traps still discriminate.

What the test screen records: the answers (last saved per question, plus every save in the log), runs, and the
duration. Pastes, typing pauses and window switches are also recorded, each tagged with the test and question.
There is no time limit; the instructions ask for no outside tool. Four core questions at this level take an
estimated 12 to 15 minutes per test (~25–30 minutes total for pre + post).

### Inside the workspace

- Each tutor message has a thumbs up or down rating with reasons: clear, unclear, too vague, too revealing, wrong, off topic.
- Exercises show their title and source.

## 3. Data collected

Everything goes into the append-only event log. The export rebuilds the tables from that log (`docs/data.md` lists
every field).

### Research questions and their data

| Question | Data | Export |
|---|---|---|
| Does the tutor's help lead to progress? | Each tutor message, with: the next submission, whether it was correct, whether the same finding persisted, and the time until it | `tutor_turns.csv` |
| Is the help pitched right? | Ratings with reasons, linked to each message's level, move and finding | `ratings.csv`, `tutor_turns.csv` |
| How do students work between attempts? | Seconds, runs, tutor turns, edits and pastes since the previous submission | `attempts.csv` |
| Do they bring answers from elsewhere? | Pastes (length and text), window or tab switches with time away | `ui_events.csv`, `exercise_summary.csv` |
| Do they use the data model? | Views and zooms of diagrams and figures | `ui_events.csv`, `exercise_summary.csv` |
| Where do they get stuck? | Findings per submission, help levels reached, skips | `attempts.csv`, `exercise_summary.csv` |
| How hard did each exercise feel, and was the tutor useful? | After-exercise questionnaire | `questionnaires.csv` |
| Overall perception and usability | Final questionnaire (tutor items, SUS) | `questionnaires.csv` |
| Did they learn during the session? | Pre- and post-test scores per learner and form, per-question correctness and finding; self-efficacy before and after | `participants.csv`, `assessments.csv`, `questionnaires.csv` |
| Were the tests taken without outside help? | Pastes and time away during each test | `participants.csv`, `ui_events.csv` |
| Who are the students? | Profile: SQL background, whether they had done or read the solutions, use of AI tools, self-efficacy by topic | `questionnaires.csv` |
| Which build and content produced the data? | `versions`: app, git commit, content fingerprint | `participants.csv`, manifest |

### Consent

- UI telemetry is not recorded for learners who did not consent.
- The export keeps only learners who consented. `export --all` includes everyone; use it for debugging only.

Points to check with the ethics board:

- Edit snapshots (`UI_EDIT`) keep the SQL that is being typed.
- Pastes keep up to 2000 characters.
- The chat is free text. The consent text asks students not to write personal information in it.

## 4. Running a session

1. Fill in every `[À COMPLÉTER]` in `study.yaml` with the approved wording. Bump `consent_version` whenever the text changes. Set `require_consent: true` if the tutor should only be used by participants.
2. Check the SUS items against the validated French version (F-SUS) you cite, and adjust the wording if needed.
3. Choose the LLM. With `LLM_PROVIDER=none` the help comes from templates, which is fully reproducible but chat cannot answer free questions. Live `gpt-4.1-mini` (`LLM_PROVIDER=openai`) is configured in `.env` and verified against the marker/rewrite loop.
4. Start a dedicated instance and database (`docs/operations.md`, "Running a study course"). Then:
   - set `OPEN_ENROLLMENT=false` and give out participant codes (or keep `true` for open pseudonym enrollment);
   - change the teacher password.
5. Have the instructor review the 8 test questions (§2, "Pre/post tests").
6. Run a dry pass as a student: consent, pre-test, one wrong and one correct submission, help, rating, post-test, final questionnaire, then export. Check that `exercise_summary.csv` and the test columns of `participants.csv` have your row.
7. Plan the time: an estimated 12 to 15 minutes per test with four questions and 5 for the final questionnaire, on top of the exercises. The post-test opens when the learner ends the session; the teacher console can also close it (`assessment:post_open`) until a set time.
8. After the session, export, and keep the zip together with the commit hash.

## 5. Not supported yet

| Material | What it would need |
|---|---|
| PL/SQL triggers (Série 2, exercises 1–2) | DDL and PL/SQL execution. The emulation only runs one read-only query. This needs a real Oracle with one schema per learner, reset between attempts. Grading would be test cases: DML statements run against the trigger, then the resulting state or the raised error is compared. A diagnosis catalogue for PL/SQL errors (PLS-) would also be needed. |
| PL/SQL function (exercise 3) | The same execution environment, plus capture of `DBMS_OUTPUT` and calls with chosen arguments. R8 covers the SQL part in the meantime. |
| B+ tree insertion | A new exercise kind, not SQL. It needs a tree editor (or a step-by-step entry of splits), a grader that simulates the insertions and compares each step, and findings for the usual mistakes (wrong split point, no promotion, split up the wrong path). |

The learner-owned Oracle connection that exists today could host the PL/SQL exercises, but each student would have to provide their own database. A shared server with per-learner schemas is more reliable for a class.

## 6. Study design

- **Adaptive pedagraph-only switching.** Only the 7 compiled pedagraph theories are published in `policies.yaml` (`scaffolding`, `worked_examples`, `direct`, `socratic`, `apprenticeship`, `srl`, `constructivist`; no legacy `guided` or hand-written policies). Learners start on `socratic` (question-led discovery). When the current theory is not producing results on an exercise — same SQL finding persisting after help, two failed attempts after help, a negative turn rating followed by failure, or three consecutive failures — `switching.yaml` automatically switches along the compiled-theory ladder **`socratic → worked_examples → direct`** under the safety envelope (`max_switches_per_exercise: 2`, `cooldown_submissions: 2`) and immediately delivers a French turn from the new theory (`speak: true`) with turn-level cited guidance (`switched_theory=True`). Every switch and blocked switch is logged in `switches.csv`. Randomized contrasts (`S1-switch`, `C1-info-vs-policy` in `experiments.yaml`) remain available for later cohorts.
- **Learning measure.** Pre/post tests on an unseen schema (§2), plus self-efficacy before and after. With one
  group, this shows whether students improved during the session and whether gains go with how they used the
  tutor (help level reached, chat use, ratings). It does not show that the tutor caused the gains: that needs a
  comparison group (for example help against reduced help, or two policies), planned for a later session.
- **Delayed measure (optional).** Final-exam results, linked through the participant code, would be the
  strongest outcome. They need explicit consent and the ethics board's approval, and are not collected by the
  tutor.
- **Prior exposure.** Students may have seen the PDFs with solutions before the session. The profile question `did_exercises` captures this, and pastes show answers brought in from outside.
- **Sample size.** With one class, report descriptives per exercise and per tutor message, and the qualitative open answers. Leave inferential contrasts for a later session.
