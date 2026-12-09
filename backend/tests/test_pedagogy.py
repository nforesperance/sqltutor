"""Policies, enactment, switching envelope, randomization, learner model."""
from collections import Counter

import pytest

from sqltutor.config import PACKAGE_DIR
from sqltutor.learner.tracer import BKTParams, Tracer, bkt_update, evidence_targets
from sqltutor.pedagogy.policy import (DEFAULT_PARAMS, PARAMS, EffectivePolicy, PolicyBook, PolicySpec,
                                      TurnContext, decide, next_contingent_level)
from sqltutor.pedagogy.rules import Envelope, Rule, Switching, block_arm
from sqltutor.pedagogy.rules import test as cond_test

THEORIES = PACKAGE_DIR / "pedagogy" / "theories"
POLICIES = PACKAGE_DIR / "content" / "courses" / "intro_sql" / "policies.yaml"


@pytest.fixture(scope="module")
def book():
    return PolicyBook.load(THEORIES, POLICIES)


def test_all_theories_and_policies_load(book):
    assert len(book.theories) == 11
    assert "worked_examples" in book.theories
    assert {"guided", "minimal", "constraint", "contingent", "guided_then_fading", "worked_examples"} <= set(book.specs)


def test_composition_order_later_wins(book):
    eff = book.effective("guided_then_fading")
    assert eff.theory == "cognitive_load"
    assert eff.params["level_rule"] == "mastery"          # own params override the combined policy
    assert eff.lineage[-1] == "guided_then_fading"


def test_guided_then_fading_is_not_a_relabelled_copy(book):
    a, b = book.effective("guided_then_fading"), book.effective("contingent")
    assert a.params != b.params


def _with(book, **params):
    spec = PolicySpec(id="probe", name={}, theory="scaffolding", params=params)
    b = PolicyBook(book.theories, {**book.specs, "probe": spec})
    return b, b.effective("probe")


# For each parameter: two values and a context where the decision must differ.
ENACTMENT = {
    "initiative": ("reactive", "proactive", TurnContext("submit_failed", submissions=1, consecutive_failures=1,
                                                        has_diagnosis=True)),
    "proactive_after_failures": (1, 3, TurnContext("submit_failed", submissions=1, consecutive_failures=1,
                                                   has_diagnosis=True)),
    "help_gate_attempts": (0, 2, TurnContext("help_request", submissions=1, has_diagnosis=True)),
    "start_level": (1, 3, TurnContext("help_request", submissions=1, has_diagnosis=True)),
    "max_level": (4, 2, TurnContext("help_request", submissions=3, help_count=1, last_help_level=2,
                                    submissions_since_help=1, has_diagnosis=True)),
    "level_rule": ("escalate", "fixed", TurnContext("help_request", submissions=2, help_count=1, last_help_level=1,
                                                    submissions_since_help=1, has_diagnosis=True)),
    "mastery_cuts": ([0.35, 0.55, 0.75], [0.1, 0.2, 0.3], TurnContext("help_request", submissions=1,
                                                                    mastery=0.25, has_diagnosis=True)),
    "on_success": ("confirm", "self_explain", TurnContext("submit_success", submissions=1)),
    "moves": ({}, {1: "socratic_question"}, TurnContext("help_request", submissions=1, has_diagnosis=True)),
}
EXTRA = {"proactive_after_failures": {"initiative": "proactive"}, "mastery_cuts": {"level_rule": "mastery"},
         "moves": {"level_rule": "escalate"},
         "start_level": {"max_level": 4, "level_rule": "escalate"}}


@pytest.mark.parametrize("param", sorted(ENACTMENT))
def test_every_policy_parameter_changes_behaviour(book, param):
    a, b, ctx = ENACTMENT[param]
    base = EXTRA.get(param, {})
    b1, p1 = _with(book, **base, **{param: a})
    b2, p2 = _with(book, **base, **{param: b})
    d1, d2 = decide(b1, p1, ctx), decide(b2, p2, ctx)
    assert (d1.speak, d1.move, d1.level, d1.refused) != (d2.speak, d2.move, d2.level, d2.refused)


def test_no_parameter_is_left_untested():
    # feedback_detail is enacted in the service (submit feedback); decision_mode in the renderer
    assert set(PARAMS) - set(ENACTMENT) == {"feedback_detail", "decision_mode"}


def test_ladder_escalates_one_rung_per_request(book):
    pol = book.effective("minimal")      # productive failure: start 0, max 3
    levels, last, n = [], None, 0
    for i in range(5):
        ctx = TurnContext("help_request", submissions=i + 1, help_count=n, last_help_level=last,
                          submissions_since_help=1, has_diagnosis=True)
        d = decide(book, pol, ctx)
        if d.refused:
            levels.append(d.refused)
            break
        levels.append(d.level)
        last, n = d.level, n + 1
    assert levels == [0, 1, 2, 3, "exhausted"]


def test_help_gate_and_submission_between_levels(book):
    pol = book.effective("minimal")
    assert decide(book, pol, TurnContext("help_request", submissions=0)).refused == "gate:1"
    ctx = TurnContext("help_request", submissions=2, help_count=1, last_help_level=0, submissions_since_help=0,
                      has_diagnosis=True)
    assert decide(book, pol, ctx).refused == "submit_first"


def test_teacher_bounds_only_restrict(book):
    pol = book.effective("guided")
    ctx = TurnContext("help_request", submissions=1, has_diagnosis=True, bounds={"max_level": 1})
    assert decide(book, pol, ctx).level == 1
    ctx.bounds = {"help_suspended": True}
    assert decide(book, pol, ctx).refused == "suspended"


def test_chat_never_escalates(book):
    pol = book.effective("guided")
    ctx = TurnContext("chat", submissions=3, help_count=1, last_help_level=2, submissions_since_help=2,
                      has_diagnosis=True)
    assert decide(book, pol, ctx).level == 2


def test_no_content_help_without_a_diagnosis(book):
    pol = book.effective("contingent")
    d = decide(book, pol, TurnContext("help_request", submissions=0))
    assert d.level == 0 and d.move == "elicit_intent"


def test_contingency_rule():
    assert next_contingent_level(1, 1, 4, "failure", had_help=True) == 2
    assert next_contingent_level(2, 1, 4, "success", had_help=True) == 1
    assert next_contingent_level(1, 1, 4, "failure", had_help=False) == 1


def test_mastery_rule_fades_support(book):
    pol = book.effective("guided_then_fading")
    lo = decide(book, pol, TurnContext("help_request", submissions=1, mastery=0.2, has_diagnosis=True))
    hi = decide(book, pol, TurnContext("help_request", submissions=1, mastery=0.9, has_diagnosis=True))
    assert lo.level > hi.level


def test_calibrated_cuts_do_not_skip_level_2_after_first_success(book):
    pol = book.effective("adaptive_policy")
    prm = BKTParams()
    p0 = prm.p_init
    _, p1 = bkt_update(p0, True, prm)
    _, p2 = bkt_update(p1, True, prm)
    d0 = decide(book, pol, TurnContext("help_request", submissions=1, mastery=p0, has_diagnosis=True))
    d1 = decide(book, pol, TurnContext("help_request", submissions=1, mastery=p1, has_diagnosis=True))
    d2 = decide(book, pol, TurnContext("help_request", submissions=1, mastery=p2, has_diagnosis=True))
    assert (d0.level, d1.level, d2.level) == (3, 2, 0)


def test_difficulty_adjusts_mastery_level_monotonically(book):
    pol = book.effective("adaptive_policy")
    easy = decide(book, pol, TurnContext("help_request", submissions=1, mastery=0.68, difficulty=1, has_diagnosis=True))
    hard = decide(book, pol, TurnContext("help_request", submissions=1, mastery=0.68, difficulty=3, has_diagnosis=True))
    assert hard.level > easy.level


# ------------------------------------------------------------ switching envelope
def _sw():
    return Switching([Rule(id="down", when={"fact": "consecutive_failures", "op": ">=", "value": 2}, to="minimal",
                           priority=2),
                      Rule(id="up", when={"fact": "consecutive_failures", "op": ">=", "value": 2}, to="guided",
                           priority=1)], Envelope(max_switches_per_exercise=1, cooldown_submissions=2))


def test_envelope_refuses_less_support_while_failing(book):
    rank = lambda pid: book.effective(pid).support_rank()
    out = _sw().evaluate({"consecutive_failures": 2}, rank("contingent"), rank, 0, None, "contingent")
    assert ("down", "less_support_while_failing") in out.blocked and out.to == "guided"


def test_envelope_limits_and_cooldown(book):
    rank = lambda pid: book.effective(pid).support_rank()
    out = _sw().evaluate({"consecutive_failures": 2}, rank("contingent"), rank, 1, None, "contingent")
    assert out.to is None and all(r == "max_switches" for _, r in out.blocked)
    sw = Switching(_sw().rules, Envelope(max_switches_per_exercise=5, cooldown_submissions=2))
    out = sw.evaluate({"consecutive_failures": 2}, rank("contingent"), rank, 1, 1, "contingent")
    assert out.to is None and all(r == "cooldown" for _, r in out.blocked)


def test_condition_language():
    f = {"a": 3, "b": "x"}
    assert cond_test({"all": [{"fact": "a", "op": ">=", "value": 2}, {"fact": "b", "op": "=", "value": "x"}]}, f)
    assert cond_test({"any": [{"fact": "a", "op": "<", "value": 2}, {"not": {"fact": "b", "op": "=", "value": "y"}}]}, f)


# ------------------------------------------------------------ randomization
def test_permuted_blocks_are_balanced_and_reproducible():
    arms = [block_arm("E", "s", i, ["a", "b"], 4) for i in range(40)]
    for k in range(0, 40, 4):
        assert Counter(arms[k:k + 4]) == Counter({"a": 2, "b": 2})
    assert arms == [block_arm("E", "s", i, ["a", "b"], 4) for i in range(40)]
    assert arms != [block_arm("E", "other", i, ["a", "b"], 4) for i in range(40)]


# ------------------------------------------------------------ learner model
def test_bkt_correct_answer_never_lowers_mastery():
    prm = BKTParams()
    for p in [0.01, 0.2, 0.5, 0.9, 0.99]:
        assert bkt_update(p, True, prm)[1] >= p
        assert bkt_update(p, False, prm)[0] <= p


def test_guess_and_slip_are_bounded():
    prm = BKTParams(p_guess=0.9, p_slip=0.8)
    assert prm.p_guess <= 0.3 and prm.p_slip <= 0.3


def test_blame_goes_to_the_diagnosed_kc():
    assert evidence_targets(["outer_join", "group_by"], False, "outer_join") == ["outer_join"]
    assert evidence_targets(["outer_join", "group_by"], True, "outer_join") == ["outer_join", "group_by"]
    assert evidence_targets(["outer_join", "group_by"], False, "where") == ["outer_join", "group_by"]


def test_theory_on_success_move_is_enacted(book):
    # regression: a default parameter used to mask every theory's own on-success move
    assert book.effective("minimal").params["on_success"] == "self_explain"
    assert book.effective("constructivist").params["on_success"] == "extend"
    assert book.effective("guided").params["on_success"] == "confirm"
    d = decide(book, book.effective("minimal"), TurnContext("submit_success", submissions=1))
    assert d.speak and d.move == "self_explain"
