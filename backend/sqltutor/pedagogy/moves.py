"""Tutor moves: the shared vocabulary theories choose from.

A *level* says how much a turn may reveal (0 nothing, 1 symptom, 2 location,
3 rule or worked example, 4 completion problem). A *move* says what kind of
turn it is (ask, point, explain, demonstrate...). Theories differ in which move
they make at which level; the level contract is the same for all of them, which
is what makes theories comparable in an experiment.

Each move has a deterministic template so the tutor works offline and so the
LLM renderer always has a safe fallback.
"""
from __future__ import annotations

from dataclasses import dataclass

from ..grading.findings import SPECS, text

LEVEL_CONTRACT = {
    0: "Reveal nothing about the error or the fix. You may encourage, ask the student to state what the "
       "query should return, or ask for their plan. Do not name any clause, column or SQL keyword related to the problem.",
    1: "Point only at the visible symptom in the result (row count, missing or extra rows, columns). "
       "Do not name the cause or the clause responsible.",
    2: "Name the clause or concept where the problem lies. Do not say how to fix it and write no SQL.",
    3: "Explain the SQL rule that applies, or give a worked example on OTHER tables or another question. "
       "Never write the corrected query for this exercise.",
    4: "Give the completion problem exactly as provided (the expected query with a blank). Do not fill the blank.",
}

KC_PRIMER_FINDING = {
    "select": "wrong_columns", "where": "filter_too_loose", "order": "wrong_order",
    "distinct": "missing_distinct", "nulls": "null_equality", "aggregate": "aggregate_mismatch",
    "group_by": "missing_group_by", "having": "missing_having", "inner_join": "missing_join_condition",
    "outer_join": "needs_outer_join", "subquery": "subquery_multiple_rows",
}


@dataclass(frozen=True)
class Move:
    id: str
    min_level: int
    max_level: int
    needs_diagnosis: bool
    describe: str           # instruction for the LLM renderer


MOVES: dict[str, Move] = {m.id: m for m in [
    Move("encourage_attempt", 0, 0, False, "Encourage the student to write and run a first version, even incomplete."),
    Move("elicit_intent", 0, 1, False, "Ask the student what their query should return, or what they expected versus what they got."),
    Move("plan_monitor", 0, 1, False, "Ask the student to state their plan (tables, conditions, grouping, display) and to check the result against each condition of the statement."),
    Move("prompt_compare", 1, 1, True, "Direct the student's attention to the difference between their result and the expected result."),
    Move("socratic_question", 1, 2, True, "Ask one guiding question that leads the student to discover the problem themselves. Ask, do not tell."),
    Move("point_to_clause", 2, 2, True, "Tell the student which clause or concept the problem is in."),
    Move("model_thinking", 2, 3, False, "Verbalise how an expert would approach this query, step by step, without writing the answer."),
    Move("state_rule", 3, 3, False, "State the SQL rule that applies, in general terms, and ask the student to apply it."),
    Move("worked_example", 3, 3, False, "Show a short worked example on other tables or another question, then ask the student to transpose it."),
    Move("explain_directly", 3, 3, False, "Explain clearly what is wrong and the rule to apply, then ask the student to correct their query."),
    Move("completion_problem", 4, 4, False, "Give the completion problem (the expected query with a blank) and ask the student to fill the blank."),
    Move("confirm", 0, 0, False, "Confirm briefly that the answer is correct."),
    Move("self_explain", 0, 0, False, "Congratulate briefly and ask the student to explain in one sentence why their query works."),
    Move("extend", 0, 0, False, "Congratulate briefly and pose a small extension question (another way to write it, or a variation)."),
]}

SUCCESS_MOVES = {"confirm", "self_explain", "extend"}


_T = {
    "encourage_attempt": {"fr": "Écris une première version, même incomplète, exécute-la et regarde ce que le serveur répond. On partira de là.",
                          "en": "Write a first version, even an incomplete one, run it and look at what the server answers. We'll start from there."},
    "elicit_intent_new": {"fr": "Avant d'écrire la requête : que doit-elle rendre ? Décris en une phrase les lignes et les colonnes attendues.",
                          "en": "Before writing the query: what should it return? Describe in one sentence the expected rows and columns."},
    "elicit_intent": {"fr": "Qu'attendais-tu de ta requête, et qu'est-ce que tu obtiens ? Dis-le en une phrase.",
                      "en": "What did you expect your query to return, and what do you get? Say it in one sentence."},
    "plan_monitor": {"fr": "Quel est ton plan : quelles tables, quelles conditions, faut-il regrouper, quoi afficher et dans quel ordre ? Ensuite, vérifie ton résultat contre chaque condition de l'énoncé.",
                     "en": "What is your plan: which tables, which conditions, is grouping needed, what to show and in which order? Then check your result against each condition of the statement."},
    "compare_tail": {"fr": " Compare ton résultat au résultat attendu.", "en": " Compare your result with the expected result."},
    "q_generic": {"fr": "Qu'est-ce qui distingue ton résultat du résultat attendu, et quelle partie de ta requête en est responsable, selon toi ?",
                  "en": "What distinguishes your result from the expected one, and which part of your query is responsible, in your view?"},
    "q_extra": {"fr": "Prends la ligne {extra_example} de ton résultat : devrait-elle y être, d'après l'énoncé ? Qu'est-ce qui la laisse passer ?",
                "en": "Take the row {extra_example} in your result: should it be there, according to the statement? What lets it through?"},
    "q_missing": {"fr": "La ligne {missing_example} est attendue mais absente : à quelle étape de ta requête disparaît-elle ?",
                  "en": "The row {missing_example} is expected but absent: at which step of your query does it disappear?"},
    "q_count": {"fr": "L'énoncé attend {n_expected} ligne(s) et tu en obtiens {n_got}. D'où vient cette différence ?",
                "en": "The statement expects {n_expected} row(s) and you get {n_got}. Where does the difference come from?"},
    "q_order": {"fr": "Tes lignes sont les bonnes. Dans quel ordre l'énoncé les demande-t-il, et qu'est-ce qui fixe cet ordre dans une requête ?",
                "en": "Your rows are right. In what order does the statement ask for them, and what sets that order in a query?"},
    "model_thinking": {"fr": "Voici comment je m'y prendrais : 1) quelles tables contiennent l'information ? 2) quelles lignes garder ? 3) faut-il regrouper ? 4) quoi afficher, dans quel ordre ? En suivant ces étapes ici : {locate}",
                       "en": "Here is how I would approach it: 1) which tables hold the information? 2) which rows to keep? 3) is grouping needed? 4) what to show, in which order? Following these steps here: {locate}"},
    "apply": {"fr": " Applique-la à ta requête.", "en": " Apply it to your query."},
    "transpose": {"fr": " Transpose à ton exercice.", "en": " Transpose it to your exercise."},
    "fix": {"fr": " Corrige ta requête en appliquant cette règle.", "en": " Fix your query by applying this rule."},
    "completion": {"fr": "Voici la requête attendue avec une partie masquée. Complète les ____ :\n```sql\n{completion}\n```",
                   "en": "Here is the expected query with a part hidden. Fill in the ____:\n```sql\n{completion}\n```"},
    "confirm": {"fr": "Correct !", "en": "Correct!"},
    "self_explain": {"fr": "Correct ! En une phrase : pourquoi ta requête donne-t-elle le bon résultat ? Quelle clause était décisive ?",
                     "en": "Correct! In one sentence: why does your query give the right result? Which clause was decisive?"},
    "extend": {"fr": "Correct ! Pour aller plus loin : pourrais-tu obtenir le même résultat avec une requête écrite autrement ?",
               "en": "Correct! Going further: could you get the same result with a query written differently?"},
}


def _p(key: str, lang: str, facts: dict | None = None) -> str:
    s = _T[key].get(lang) or _T[key]["fr"]
    try:
        return s.format(**(facts or {}))
    except (KeyError, IndexError):
        return s


def render_template(move: str, lang: str, finding_code: str | None, facts: dict,
                    has_submission: bool, completion: str | None = None) -> str:
    """Deterministic rendering of a move, using the finding's graded texts."""
    spec = SPECS.get(finding_code or "")
    f = dict(facts or {})
    if move == "encourage_attempt":
        return _p("encourage_attempt", lang)
    if move == "elicit_intent":
        return _p("elicit_intent" if has_submission else "elicit_intent_new", lang)
    if move == "plan_monitor":
        return _p("plan_monitor", lang)
    if move in SUCCESS_MOVES:
        return _p(move, lang)
    if move == "completion_problem":
        return _p("completion", lang, {"completion": completion or "SELECT ____"})
    if spec is None:
        return _p("encourage_attempt", lang) if not has_submission else _p("q_generic", lang)
    if move == "prompt_compare":
        return text(spec.symptom, lang, f) + _p("compare_tail", lang)
    if move == "socratic_question":
        if finding_code == "wrong_order":
            return _p("q_order", lang, f)
        if f.get("extra_example") and not f.get("missing_example"):
            return _p("q_extra", lang, f)
        if f.get("missing_example") and not f.get("extra_example"):
            return _p("q_missing", lang, f)
        if f.get("n_got") is not None and f.get("n_got") != f.get("n_expected"):
            return _p("q_count", lang, f)
        return text(spec.locate, lang, f) if facts.get("_level", 1) >= 2 else _p("q_generic", lang)
    if move == "point_to_clause":
        return text(spec.locate, lang, f)
    if move == "model_thinking":
        return _p("model_thinking", lang, {"locate": text(spec.locate, lang, f)})
    if move == "state_rule":
        return text(spec.rule, lang, f) + _p("apply", lang)
    if move == "worked_example":
        if spec.example:
            return text(spec.example, lang, f) + _p("transpose", lang)
        return text(spec.rule, lang, f) + _p("apply", lang)
    if move == "explain_directly":
        return text(spec.locate, lang, f) + " " + text(spec.rule, lang, f) + _p("fix", lang)
    return text(spec.locate, lang, f)
