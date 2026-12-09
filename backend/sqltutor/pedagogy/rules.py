"""Activation rules (theory switching), the safety envelope, and block randomization."""
from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass, field
from pathlib import Path

import yaml

OPS = {
    "=": lambda a, b: a == b, "!=": lambda a, b: a != b,
    ">": lambda a, b: _n(a) > _n(b), ">=": lambda a, b: _n(a) >= _n(b),
    "<": lambda a, b: _n(a) < _n(b), "<=": lambda a, b: _n(a) <= _n(b),
    "in": lambda a, b: a in (b or []), "contains": lambda a, b: str(b) in str(a or ""),
}


def _n(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return float("nan")


def test(cond: dict | None, facts: dict) -> bool:
    """Condition language: {fact, op, value} | {all: [...]} | {any: [...]} | {not: {...}}."""
    if not cond:
        return True
    if "all" in cond:
        return all(test(c, facts) for c in cond["all"])
    if "any" in cond:
        return any(test(c, facts) for c in cond["any"])
    if "not" in cond:
        return not test(cond["not"], facts)
    op = OPS.get(cond.get("op", "="))
    if op is None:
        raise ValueError(f"unknown operator {cond.get('op')}")
    return bool(op(facts.get(cond["fact"]), cond.get("value")))


def validate(cond: dict | None, known_facts: set[str]):
    if not cond:
        return
    for k in ("all", "any"):
        if k in cond:
            for c in cond[k]:
                validate(c, known_facts)
            return
    if "not" in cond:
        return validate(cond["not"], known_facts)
    if cond.get("fact") not in known_facts:
        raise ValueError(f"unknown fact {cond.get('fact')!r}; known: {sorted(known_facts)}")
    if cond.get("op", "=") not in OPS:
        raise ValueError(f"unknown operator {cond.get('op')}")


FACTS = {"consecutive_failures", "failures", "submissions", "help_count", "last_help_level",
         "last_finding", "last_finding_kc", "last_error_category", "mastery", "time_on_task_s",
         "subgroup", "exercise", "unit", "kc", "difficulty", "policy", "theory", "success_rate",
         "help_turns_in_policy", "failures_in_policy", "failures_after_help",
         "same_finding_streak", "negative_ratings_in_policy"}


@dataclass
class Rule:
    id: str
    when: dict
    to: str
    priority: int = 0
    active: bool = True
    speak: bool = False
    note: str = ""


@dataclass
class Envelope:
    max_switches_per_exercise: int = 2
    cooldown_submissions: int = 2


@dataclass
class SwitchOutcome:
    rule: Rule | None = None
    to: str | None = None
    blocked: list = field(default_factory=list)   # [(rule_id, reason)]


class Switching:
    def __init__(self, rules: list[Rule], envelope: Envelope):
        self.rules = sorted(rules, key=lambda r: -r.priority)
        self.envelope = envelope
        for r in rules:
            validate(r.when, FACTS)

    @staticmethod
    def load(path: Path) -> "Switching":
        if not Path(path).exists():
            return Switching([], Envelope())
        d = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        return Switching([Rule(**r) for r in d.get("rules", [])], Envelope(**(d.get("envelope") or {})))

    def evaluate(self, facts: dict, current_rank: int, rank_of, switches_so_far: int,
                 submissions_since_switch: int | None, current_policy: str) -> SwitchOutcome:
        """First active rule that fires and passes the envelope wins."""
        out = SwitchOutcome()
        for r in self.rules:
            if not r.active or not test(r.when, facts) or r.to == current_policy:
                continue
            if switches_so_far >= self.envelope.max_switches_per_exercise:
                out.blocked.append((r.id, "max_switches"))
                continue
            if submissions_since_switch is not None and submissions_since_switch < self.envelope.cooldown_submissions:
                out.blocked.append((r.id, "cooldown"))
                continue
            if facts.get("consecutive_failures", 0) >= 2 and rank_of(r.to) < current_rank:
                out.blocked.append((r.id, "less_support_while_failing"))
                continue
            out.rule, out.to = r, r.to
            return out
        return out


def block_arm(experiment_id: str, stratum: str, position: int, arm_ids: list[str], block_size: int) -> str:
    """Permuted-block allocation: deterministic given (experiment, stratum, block)."""
    k = len(arm_ids)
    if block_size % k:
        raise ValueError("block_size must be a multiple of the number of arms")
    block, within = divmod(position, block_size)
    seq = [a for a in arm_ids for _ in range(block_size // k)]
    seed = int(hashlib.sha256(f"{experiment_id}|{stratum}|{block}".encode()).hexdigest()[:16], 16)
    random.Random(seed).shuffle(seq)
    return seq[within]


@dataclass
class Experiment:
    id: str
    kind: str                      # between_subjects | micro_randomized | form_order
    arms: list
    active: bool = False
    description: str = ""
    scope: dict = field(default_factory=dict)
    trigger: dict | None = None
    window_submissions: int = 2
    limits: dict = field(default_factory=dict)
    strata: list = field(default_factory=list)
    block_size: int = 4

    @property
    def arm_ids(self):
        return [a["id"] for a in self.arms]

    def arm(self, arm_id):
        return next(a for a in self.arms if a["id"] == arm_id)

    def in_scope(self, exercise) -> bool:
        units, kcs = self.scope.get("units"), self.scope.get("kcs")
        if units and exercise.unit not in units:
            return False
        if kcs and not set(kcs) & set(exercise.kcs):
            return False
        return True


def load_experiments(path: Path) -> list[Experiment]:
    if not Path(path).exists():
        return []
    exps = [Experiment(**d) for d in (yaml.safe_load(Path(path).read_text(encoding="utf-8")) or [])]
    for e in exps:
        if e.kind not in ("between_subjects", "micro_randomized", "form_order"):
            raise ValueError(f"experiment {e.id}: unknown kind {e.kind}")
        if e.trigger:
            validate(e.trigger, FACTS)
    return exps
