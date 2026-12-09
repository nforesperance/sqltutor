"""Tutor turns: marker checks and the LLM fallback path (with a fake LLM)."""
from sqltutor.config import PACKAGE_DIR
from sqltutor.pedagogy.policy import Decision, PolicyBook
from sqltutor.tutor.markers import check, sql_fragments
from sqltutor.tutor.pipeline import TurnInput, run_turn

BOOK = PolicyBook.load(PACKAGE_DIR / "pedagogy" / "theories",
                       PACKAGE_DIR / "content" / "courses" / "intro_sql" / "policies.yaml")


def _ex(content, eid="L2"):
    ex = content.course.exercise(eid)
    return ex


def test_sql_fragment_extraction():
    t = "Try this:\n```sql\nSELECT a FROM t\n```\nor `SELECT b FROM u WHERE x = 1` then\nSELECT c FROM v\n"
    assert len(sql_fragments(t)) == 3


def test_leak_is_detected_by_execution(content, engine):
    ex = _ex(content)
    expected = engine.run(ex.solution, ex.dataset)
    msg = ("Essaie ceci :\n```sql\nselect c.nom, count(k.id) from client c left join commande k "
           "on c.id = k.client_id and k.statut = 'annulee' group by c.nom order by c.nom\n```")
    rep = check(msg, 3, "outer_condition_in_where", lambda q: engine.run(q, ex.dataset), expected, True, ex.solution)
    assert rep.leak and not rep.ok


def test_worked_example_on_other_tables_is_not_a_leak(content, engine):
    ex = _ex(content)
    expected = engine.run(ex.solution, ex.dataset)
    msg = "Exemple :\n```sql\nSELECT p.nom, l.quantite FROM produit p LEFT JOIN ligne l ON l.produit_id = p.id\n```"
    rep = check(msg, 3, "needs_outer_join", lambda q: engine.run(q, ex.dataset), expected, True, ex.solution)
    assert not rep.leak and rep.ok


def test_level_violations(content, engine):
    ex = _ex(content)
    expected = engine.run(ex.solution, ex.dataset)
    run = lambda q: engine.run(q, ex.dataset)
    rep = check("Utilise un LEFT JOIN.", 1, "needs_outer_join", run, expected, True, ex.solution)
    assert rep.level_violation
    rep = check("```sql\nSELECT 1 FROM dual\n```", 2, "needs_outer_join", run, expected, True, ex.solution)
    assert rep.level_violation == "sql_code_below_level_3"


class FakeLLM:
    def __init__(self, replies):
        self.enabled, self.replies, self.calls = True, list(replies), []

    def chat(self, system, messages):
        from sqltutor.tutor.llm import LLMReply
        self.calls.append((system, messages))
        return LLMReply(text=self.replies.pop(0), model="fake", input_tokens=10, output_tokens=5)


def _input(content, decision, policy="guided"):
    ex = _ex(content)
    pol = BOOK.effective(policy)
    return ex, TurnInput(lang="fr", decision=decision, policy=pol, theory=BOOK.theories[pol.theory],
                         exercise_prompt=ex.prompt["fr"], schema_text="client(id, nom)", student_sql="SELECT 1",
                         result_summary="1 row", finding_code="needs_outer_join",
                         facts={"missing_example": "(Hugo, 0)", "n_got": 2, "n_expected": 8}, completion=None,
                         history=[], student_message=None, learner_state={"mastery": {}}, has_submission=True,
                         trigger="help_request")


def test_llm_reply_that_passes_markers_is_used(content, engine):
    ex, ti = _input(content, Decision(speak=True, move="point_to_clause", level=2), policy="scaffolding")
    llm = FakeLLM(["Regarde le type de jointure que tu utilises."])
    t = run_turn(ti, llm, lambda q: engine.run(q, ex.dataset), engine.run(ex.solution, ex.dataset), True,
                 ex.solution)
    assert t.renderer == "llm" and t.regenerations == 0
    # both pedagogy guidance and the decision are delivered ephemerally with the turn, not in the system prompt
    system, msgs = llm.calls[0]
    assert "TUTOR DECISION" in msgs[-1]["content"] and "TUTOR DECISION" not in system
    assert "PEDAGOGICAL GUIDANCE" in msgs[-1]["content"] and "PEDAGOGICAL GUIDANCE" not in system
    assert t.cited_principles and all("id" in p and "source" in p for p in t.cited_principles)


def test_leaking_llm_reply_is_regenerated_then_falls_back(content, engine):
    ex, ti = _input(content, Decision(speak=True, move="point_to_clause", level=2))
    bad = "```sql\n" + ex.solution + "\n```"
    llm = FakeLLM([bad, bad])
    t = run_turn(ti, llm, lambda q: engine.run(q, ex.dataset), engine.run(ex.solution, ex.dataset), True,
                 ex.solution, max_regenerations=1)
    assert t.renderer == "template" and len(llm.calls) == 2 and t.markers["ok"]
    assert "rejected" in llm.calls[1][1][-1]["content"]
    assert "<<<" in llm.calls[1][1][-1]["content"]


def test_two_retries_include_previous_draft_and_recover(content, engine):
    ex, ti = _input(content, Decision(speak=True, move="point_to_clause", level=2), policy="socratic")
    ti.switched_theory = True
    bad1 = "```sql\nSELECT 1 FROM dual\n```"
    bad2 = "```sql\n" + ex.solution + "\n```"
    good = "Quel type de jointure permet de garder aussi les clients sans commande ?"
    llm = FakeLLM([bad1, bad2, good])
    t = run_turn(ti, llm, lambda q: engine.run(q, ex.dataset), engine.run(ex.solution, ex.dataset), True,
                 ex.solution, max_regenerations=2)
    assert t.renderer == "llm" and t.text == good and t.regenerations == 2
    assert len(t.draft_violations) == 2
    assert "Active pedagogy switched" in llm.calls[0][1][-1]["content"]
    assert bad1 in llm.calls[1][1][-1]["content"]
    assert bad2 in llm.calls[2][1][-1]["content"]


def test_level0_clause_and_level4_blank_markers(content, engine):
    ex = _ex(content)
    expected = engine.run(ex.solution, ex.dataset)
    run = lambda q: engine.run(q, ex.dataset)
    # Ordinary English prose must not false-positive at level 0
    assert check("Write a first version and we'll start from there. Where does it differ?", 0, None,
                 run, expected, True, ex.solution).ok
    # Explicit SQL clause names at level 0 are caught even without a finding spec
    rep0 = check("Check your GROUP BY and WHERE clauses.", 0, None, run, expected, True, ex.solution)
    assert not rep0.ok and rep0.level_violation == "names a clause at level 0"
    # Level 4 completion must keep the blank present
    comp = "SELECT c.nom, COUNT(k.id) FROM client c ____ GROUP BY c.nom"
    rep4_miss = check("Try fixing the join yourself.", 4, "needs_outer_join", run, expected, True,
                      ex.solution, completion=comp)
    assert not rep4_miss.ok and rep4_miss.level_violation == "missing_completion_blank"
    rep4_ok = check(f"Complete:\n```sql\n{comp}\n```", 4, "needs_outer_join", run, expected, True,
                    ex.solution, completion=comp)
    assert rep4_ok.ok


def test_llm_gpt5_uses_completion_tokens():
    from sqltutor.tutor.llm import _uses_completion_tokens
    assert _uses_completion_tokens("gpt-5.4-mini")
    assert _uses_completion_tokens("o3-mini")
    assert not _uses_completion_tokens("gpt-4.1-mini")
    assert not _uses_completion_tokens("claude-haiku-5-5")


def test_information_mode_sends_state_not_decision(content, engine):
    ex, ti = _input(content, Decision(speak=True, move="point_to_clause", level=2), policy="state_as_information")
    llm = FakeLLM(["Compare les lignes attendues aux tiennes."])
    run_turn(ti, llm, lambda q: engine.run(q, ex.dataset), engine.run(ex.solution, ex.dataset), True, ex.solution)
    content_ = llm.calls[0][1][-1]["content"]
    assert "LEARNER STATE" in content_ and "TUTOR DECISION" not in content_


def test_every_template_passes_its_own_markers(content, engine):
    """Offline mode must never leak or exceed its level, for any theory/level/finding in FR and EN."""
    from sqltutor.grading.diagnose import completion_clause, completion_problem
    from sqltutor.grading.findings import SPECS
    from sqltutor.pedagogy.moves import render_template
    ex = _ex(content)
    expected = engine.run(ex.solution, ex.dataset)
    run = lambda q: engine.run(q, ex.dataset)
    facts = {"missing_example": "(Aline, 0)", "extra_example": "(Bruno, 2)", "n_got": 2, "n_expected": 8,
             "n_got_cols": 1, "n_expected_cols": 2}
    for lang in ("fr", "en"):
        for th in BOOK.theories.values():
            for lvl, mv in th.moves.items():
                for code in SPECS:
                    cp = completion_problem(ex.solution, completion_clause(code, ex.solution)) if lvl == 4 else None
                    txt = render_template(mv, lang, code, {**facts, "_level": lvl}, True, cp)
                    rep = check(txt, lvl, code, run, expected, ex.ordered, ex.solution, completion=cp)
                    assert not rep.leak, (lang, th.id, lvl, mv, code)
                    if lvl == 3:
                        continue
                    assert rep.level_violation is None, (lang, th.id, lvl, mv, code, rep.level_violation, txt)
