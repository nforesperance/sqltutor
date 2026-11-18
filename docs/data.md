# Data: events, experiments, export

## Principles

- The event log (`events` table) is append-only and is the primary source for analysis. State tables are caches.
- Learners are identified by pseudonym or participant code. Participant codes are stored only as hashes.
- The export is rebuilt from the log alone, with a manifest of counts.

## Event types

Every event carries `ts` (UTC), `course_id`, `learner_id` (if any), `exercise_id` (if any), `type` and a JSON
`data` payload. `docs/build_docs.py` fails if the code emits an event type that is not listed here.

| Event | When | Main payload fields |
|---|---|---|
| `ENROLL` | a learner joins for the first time | subgroup, lang, consent, via_code |
| `LOGIN` | a known learner or code joins again | |
| `LANG` | the learner changes language | lang |
| `EXERCISE_START` | first view of an exercise | |
| `POLICY_RESOLVED` | the base policy for an exercise is set or changes | policy, source, theory |
| `RANDOMIZATION` | a learner is allocated to a between-subjects or form-order arm | experiment, arm, stratum, position, block_size |
| `QUERY_RUN` | Run (not graded) | sql, ok, error_code, error_category, rows, engine, emulated |
| `SUBMIT` | Submit (graded) | sql, correct, comparison, diagnosis, kc_updates, policy, theory, engine, emulated, bottom_out_before |
| `DECISION_POINT` | a micro-randomized decision point opens | experiment, decision_point, arm, stratum, position, policy_before, policy_after, facts |
| `DECISION_POINT_SKIPPED` | a trigger fired but a limit applied | experiment, reasons |
| `WINDOW_END` | a decision window closes | decision_point, arm, recovered, submissions_after |
| `POLICY_SWITCH` | a switching rule changed the policy | rule, from_policy, to_policy, facts |
| `SWITCH_BLOCKED` | the envelope refused a rule | rule, reason, policy, facts |
| `HELP_REQUEST` | the help button | policy, refused, reasons |
| `CHAT_MESSAGE` | a learner chat message | text |
| `TUTOR_TURN` | the tutor said something | trigger, decision (move, level, reasons), finding, renderer, markers, regenerations, fallback_reason, llm (tokens, latency), text, counts_as_help |
| `TUTOR_SILENT` | the policy chose not to speak | trigger, policy, reasons |
| `EXERCISE_SKIP` | Skip | submissions |
| `ASSESSMENT_VIEW` | an assessment is opened | phase, form |
| `ASSESSMENT_RUN` | Run during an assessment | phase, sql, ok, error_code |
| `ASSESSMENT_ANSWER` | an assessment answer is saved | phase, form, item, kcs, sql, correct, finding |
| `ASSESSMENT_FINISHED` | the learner finishes an assessment | phase, form, answered, correct |
| `ORACLE_CONNECT` | a learner connects their own Oracle | dsn, user, ok, message (never the password) |
| `ORACLE_INSTALL` | course tables installed on a learner's Oracle | replace, result |
| `ORACLE_DISCONNECT` | back to the practice engine | |
| `TEACHER_LOGIN` | teacher console login | |
| `TEACHER_SETTING` | an assignment, bound or availability change | key, value, author |
| `CODES_CREATED` | participant codes generated | n, subgroup, author |

## Experiments (`experiments.yaml`)

All allocations use permuted blocks, reproducible from (experiment id, stratum, block number), and are logged.

- `between_subjects`: one arm per learner for the scoped units or KCs; stratum = subgroup.
- `micro_randomized`: when the trigger fires after a wrong submission (and limits allow), the arm is randomized
  within strata (by default KC × current policy). Both arms deliver a tutor turn, so the contrast is the policy,
  not help against no help. The window closes on a correct submission (recovered) or after
  `window_submissions`.
- `form_order`: pre/post forms A→B or B→A. Forms use the `bibliotheque` dataset, never used in practice.

The shipped experiments are inactive except `forms`. `C1-info-vs-policy` is the information-versus-policy contrast
from paper C, ready for real learners.

## Export (`/teacher` → Exporter, or `python -m sqltutor.cli export out.zip`)

| File | One row per |
|---|---|
| `events.jsonl` | event, verbatim |
| `attempts.csv` | graded submission: correctness, finding and its KC, policy, theory, engine, row counts, SQL |
| `tutor_turns.csv` | tutor message: trigger, policy, move, level, renderer, marker outcome, regenerations, tokens, text |
| `switches.csv` | `POLICY_SWITCH` or `SWITCH_BLOCKED` |
| `decision_points.csv` | decision point with arm, stratum, position and outcome (`recovered`) |
| `assessments.csv` | last answer per learner, phase and item |
| `kc_trajectories.csv` | learner-model update: KC, prior, observation, posterior |
| `manifest.json` | counts, course id, export time, schema version |
