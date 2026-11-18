"""Transparent learner model: Bayesian Knowledge Tracing per knowledge component.

Design choices, all deliberate:
  * BKT with bounded guess/slip (no degenerate fits): an update can never move
    mastery the wrong way (a correct answer never lowers it).
  * Blame assignment: a wrong answer is evidence against the KC the diagnosis
    blames (when the exercise trains it), not against every KC of the exercise.
    A correct answer is evidence for every KC of the exercise.
  * Attempts after bottom-out help (a completion problem) carry no evidence.
  * Every update is returned as a record (prior, evidence, posterior) so it can
    be logged and audited.

This is the slot where the WP1 tracer (LLM judgments as a second observation
channel) plugs in: same interface, `update(kc, correct, ...) -> record`.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

GUESS_MAX, SLIP_MAX = 0.3, 0.3


@dataclass
class BKTParams:
    p_init: float = 0.2
    p_learn: float = 0.15
    p_guess: float = 0.2
    p_slip: float = 0.1

    def __post_init__(self):
        self.p_guess = min(self.p_guess, GUESS_MAX)
        self.p_slip = min(self.p_slip, SLIP_MAX)


@dataclass
class UpdateRecord:
    kc: str
    prior: float
    correct: bool
    posterior_obs: float
    posterior: float

    def to_dict(self):
        return asdict(self)


def bkt_update(p: float, correct: bool, prm: BKTParams) -> tuple[float, float]:
    """Return (posterior after observation, posterior after learning transition)."""
    g, s = prm.p_guess, prm.p_slip
    if correct:
        num, den = p * (1 - s), p * (1 - s) + (1 - p) * g
    else:
        num, den = p * s, p * s + (1 - p) * (1 - g)
    obs = num / den if den > 0 else p
    return obs, obs + (1 - obs) * prm.p_learn


def evidence_targets(exercise_kcs: list[str], correct: bool, blamed_kc: str | None) -> list[str]:
    if correct or not blamed_kc or blamed_kc not in exercise_kcs:
        return list(exercise_kcs)
    return [blamed_kc]


class Tracer:
    def __init__(self, params: dict[str, BKTParams], default: BKTParams):
        self.params, self.default = params, default

    def prm(self, kc: str) -> BKTParams:
        return self.params.get(kc, self.default)

    def initial(self, kc: str) -> float:
        return self.prm(kc).p_init

    def update(self, kc: str, p: float, correct: bool) -> UpdateRecord:
        obs, post = bkt_update(p, correct, self.prm(kc))
        return UpdateRecord(kc=kc, prior=p, correct=correct, posterior_obs=obs, posterior=post)


def tracer_for_course(course) -> Tracer:
    d = BKTParams(**course.bkt.model_dump())
    params = {}
    for k in course.kcs:
        over = {f: getattr(k, f) for f in ("p_init", "p_learn", "p_guess", "p_slip") if getattr(k, f) is not None}
        if over:
            params[k.id] = BKTParams(**{**course.bkt.model_dump(), **over})
    return Tracer(params, d)
