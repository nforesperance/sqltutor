# Data: events, experiments, export

## Principles

- The event log (`events` table) is append-only and is the primary source for analysis. State tables are caches.
- Learners are identified by pseudonym or participant code. Participant codes are stored only as hashes.
- Every login and consent records the versions in use (`app`, `build` = git commit, `content` = fingerprint of the
  course and datasets), so data from different builds or content revisions can be told apart.
- Client telemetry (`UI_*`) is recorded only for learners who consented; the export keeps only consenting learners
  unless asked otherwise.
- The export is rebuilt from the log alone, with a manifest of counts.

## Event types

Every event carries `ts` (UTC), `course_id`, `learner_id` (if any), `exercise_id` (if any), `type` and a JSON
`data` payload. `docs/build_docs.py` fails if the code emits an event type that is not listed here.

| Event | When | Main payload fields |
|---|---|---|
| `ENROLL` | a learner joins for the first time | subgroup, lang, consent, via_code, versions |
| `LOGIN` | a known learner or code joins again | versions |
| `CONSENT` | the learner answers the study consent page | given, version (consent text version), versions |
| `QUESTIONNAIRE_ANSWER` | a questionnaire (`study.yaml`) is submitted | questionnaire, when, scope (`course` or exercise id), answers |
| `TURN_RATING` | the learner rates a tutor message | turn_id, value (+1/-1), reasons |
| `LANG` | the learner changes language | lang |
| `EXERCISE_START` | first view of an exercise | |
| `POLICY_RESOLVED` | the base policy for an exercise is set or changes | policy, source, theory |
| `RANDOMIZATION` | a learner is allocated to a between-subjects or form-order arm | experiment, arm, stratum, position, block_size |
| `QUERY_RUN` | Run (not graded) | sql, ok, error_code, error_category, rows, engine, emulated |
| `SUBMIT` | Submit (graded) | sql, correct, matched (accepted variant), reads_tables, difficulty, comparison, diagnosis, kc_updates, policy, theory, engine, emulated, bottom_out_before |
| `DECISION_POINT` | a micro-randomized decision point opens | experiment, decision_point, arm, stratum, position, policy_before, policy_after, facts |
| `DECISION_POINT_SKIPPED` | a trigger fired but a limit applied | experiment, reasons |
| `WINDOW_END` | a decision window closes | decision_point, arm, recovered, submissions_after |
| `POLICY_SWITCH` | a switching rule changed the policy | rule, from_policy, to_policy, facts |
| `SWITCH_BLOCKED` | the envelope refused a rule | rule, reason, policy, facts |
| `HELP_REQUEST` | the help button | policy, refused, reasons |
| `CHAT_MESSAGE` | a learner chat message | text |
| `TUTOR_TURN` | the tutor said something | turn_id, trigger, decision (move, level, reasons), finding, renderer, markers, regenerations, draft_violations, cited_principles, fallback_reason, llm (tokens, latency), text, counts_as_help |
| `TUTOR_SILENT` | the policy chose not to speak | trigger, policy, reasons |
| `EXERCISE_SKIP` | Skip | submissions |
| `ASSESSMENT_VIEW` | an assessment is opened | phase, form |
| `ASSESSMENT_RUN` | Run during an assessment | phase, sql, ok, error_code |
| `ASSESSMENT_ANSWER` | an assessment answer is saved | phase, form, item, kcs, sql, correct, matched, finding |
| `ASSESSMENT_FINISHED` | the learner finishes an assessment | phase, form, answered, correct |
| `ORACLE_CONNECT` | a learner connects their own Oracle | dsn, user, ok, message (never the password) |
| `ORACLE_INSTALL` | course tables installed on a learner's Oracle | replace, result |
| `ORACLE_DISCONNECT` | back to the practice engine | |
| `TEACHER_LOGIN` | teacher console login | |
| `TEACHER_SETTING` | an assignment, bound or availability change | key, value, author |
| `CODES_CREATED` | participant codes generated | n, subgroup, author |
| `UI_SESSION` | client: the page loads | client_ts, viewport, screen, user_agent, tz_offset_min |
| `UI_EDIT` | client: a pause of 2.5 s after typing in the editor | client_ts, sql, chars_added, chars_removed, typing_ms |
| `UI_PASTE` | client: paste into the editor or the chat | client_ts, target, length, text (first 2000 characters) |
| `UI_COPY` | client: copy from the page | client_ts, source (prompt, tutor, expected, result, schema), length |
| `UI_FOCUS` | client: page hidden or shown, window blurred or focused | client_ts, state, away_ms |
| `UI_VIEW` | client: a panel or figure is shown | client_ts, panel (expected, result, schema, diagram, diagram_zoom, figure, tutor, tutor_from_feedback), src |
| `UI_SUGGESTION` | client: an example question is put in the empty chat's box | client_ts, text (the message actually sent is the next `CHAT_MESSAGE`) |
| `UI_NAV` | client: the learner moves to another test question (the answer on screen is saved first, as an `ASSESSMENT_ANSWER`) | client_ts, how (number, prev, next, save_next), from, to, assessment, item |

On the test screens every `UI_*` event also carries `assessment` (`pre` or `post`) and `item`.
Time away is counted once per absence: leaving fires both `hidden` and `blur`, coming back both `visible` and
`focus`, so the export opens the interval at the first and closes it at the second (browser clock).

`UI_*` events come from `POST /api/telemetry` in batches. The client flushes its queue before every Run, Submit,
help request and chat message, so their server timestamps precede the action they lead to; `client_ts` is the
browser clock in milliseconds.

## Experiments (`experiments.yaml`)

All allocations use permuted blocks, reproducible from (experiment id, stratum, block number), and are logged.

- `between_subjects`: one arm per learner for the scoped units or KCs; stratum = subgroup.
- `micro_randomized`: when the trigger fires after a wrong submission (and limits allow), the arm is randomized
  within strata (by default KC × current policy). Both arms deliver a tutor turn, so the contrast is the policy,
  not help against no help. The window closes on a correct submission (recovered) or after
  `window_submissions`.
- `form_order`: pre/post forms A→B or B→A. Forms use a dataset never used in practice (`bibliotheque` in
  `intro_sql`, `centre_sportif` in `inf3080_revision`).

The shipped experiments are inactive except `forms`. `C1-info-vs-policy` is the information-versus-policy contrast
from paper C, ready for real learners.

## Study instruments (`study.yaml`)

An optional per-course file: consent text (versioned; `require_consent` blocks the workspace until the learner
answers) and questionnaires shown at `start`, `end` (the "Terminer la séance" button) or `after_exercise` (after a
solve or a skip). Questions are `likert` (scale, anchors), `choice` (options, `multiple`), `number` or `text`.
Answers are validated on the server and stored in `questionnaire_responses` (last answer per scope) as well as in
the log.

## Export (`/teacher` → Exporter, or `python -m sqltutor.cli export out.zip [--all]`)

By default only learners who consented are exported; `--all` (or `include_all=true` on the API) includes everyone,
and the manifest records which.

| File | One row per |
|---|---|
| `events.jsonl` | event, verbatim |
| `participants.csv` | learner: subgroup, language, consent, arms, versions seen; per test (`pre_`, `post_`): form, score, items answered, duration (s), pastes, seconds away |
| `attempts.csv` | graded submission: correctness, accepted variant matched, finding and its KC, policy, theory, engine, row counts, SQL, and the activity since the previous submission (seconds, runs, tutor turns, edits, pastes) |
| `tutor_turns.csv` | tutor message: trigger, policy, move, level, renderer, marker outcome, regenerations, model, tokens, latency, text, its rating, and what the next submission did (correct, finding, whether the finding persisted, seconds to it) |
| `exercise_summary.csv` | learner × exercise: first and last time, solved/skipped, submissions, runs, help requests, maximum help level, chat messages, ratings, edits, pastes, focus losses, seconds away, panel views, findings seen |
| `ratings.csv` | rated tutor message (last rating): value, reasons, level, move, finding |
| `questionnaires.csv` | questionnaire answer, long format: questionnaire, when, scope, question, value |
| `ui_events.csv` | client telemetry event: type, client time, payload |
| `switches.csv` | `POLICY_SWITCH` or `SWITCH_BLOCKED` |
| `decision_points.csv` | decision point with arm, stratum, position and outcome (`recovered`) |
| `assessments.csv` | last answer per learner, phase and item |
| `kc_trajectories.csv` | learner-model update: KC, prior, observation, posterior |
| `manifest.json` | counts, course id, export time, schema version (2), versions, consented_only, learners excluded |
