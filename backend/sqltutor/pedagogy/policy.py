"""Theories, policies and the per-turn decision.

A *theory pack* (YAML) holds a theory's sources, principles, renderer style,
the move it makes at each help level, and default parameters.

A *policy* is what gets assigned to learners: a theory plus parameter
overrides, with inheritance (`extends`) and composition (`combine`), as in the
original PSQLTutor policy lab. The difference: every parameter below changes
behaviour in `decide()`, and a test checks that (no declared-but-inert fields).

    initiative               reactive | proactive (tutor speaks after failures unasked)
    proactive_after_failures consecutive failures before a proactive turn
    help_gate_attempts       submissions required before help opens
    start_level              first help level (0-4)
    max_level                ceiling of the ladder (0-4)
    level_rule               escalate | fixed | mastery | contingent
    mastery_cuts             3 mastery cut points for level_rule = mastery
    feedback_detail          outcome | symptom | diagnosis (shown on a wrong submit)
    on_success               confirm | self_explain | extend
    decision_mode            policy | information (LLM decides from the state; research arm)
    moves                    per-level move overrides {level: move}
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path

import yaml

from .moves import MOVES, SUCCESS_MOVES

PARAMS = ("initiative", "proactive_after_failures", "help_gate_attempts", "start_level", "max_level",
          "level_rule", "mastery_cuts", "feedback_detail", "on_success", "decision_mode", "moves")

DEFAULT_PARAMS = dict(initiative="reactive", proactive_after_failures=0, help_gate_attempts=0,
                      start_level=1, max_level=4, level_rule="escalate", mastery_cuts=[0.35, 0.65, 0.85],
                      feedback_detail="symptom", on_success="confirm", decision_mode="policy", moves={})

ALLOWED = {
    "initiative": {"reactive", "proactive"},
    "level_rule": {"escalate", "fixed", "mastery", "contingent"},
    "feedback_detail": {"outcome", "symptom", "diagnosis"},
    "on_success": SUCCESS_MOVES,
    "decision_mode": {"policy", "information"},
}


@dataclass
class Theory:
    id: str
    name: dict
    sources: list
    summary: dict
    principles: list
    style: dict
    moves: dict            # level -> move id
    on_success: str
    defaults: dict
    avoid: list = field(default_factory=list)

    @staticmethod
    def load(path: Path) -> "Theory":
        d = yaml.safe_load(path.read_text(encoding="utf-8"))
        t = Theory(id=d["id"], name=d["name"], sources=d.get("sources", []), summary=d.get("summary", {}),
                   principles=d.get("principles", []), style=d.get("style", {}),
                   moves={int(k): v for k, v in d["moves"].items()}, on_success=d.get("on_success", "confirm"),
                   defaults=d.get("defaults", {}), avoid=d.get("avoid", []))
        for lvl, m in t.moves.items():
            mv = MOVES.get(m)
            if mv is None:
                raise ValueError(f"theory {t.id}: unknown move {m}")
            if not (mv.min_level <= lvl <= mv.max_level):
                raise ValueError(f"theory {t.id}: move {m} not allowed at level {lvl}")
        if set(t.moves) != {0, 1, 2, 3, 4}:
            raise ValueError(f"theory {t.id}: moves must cover levels 0-4")
        return t


@dataclass
class PolicySpec:
    id: str
    name: dict
    theory: str | None = None
    extends: str | None = None
    combine: list = field(default_factory=list)
    params: dict = field(default_factory=dict)
    published: bool = True
    note: str = ""


@dataclass
class EffectivePolicy:
    """A policy after inheritance and composition: what the tutor actually applies."""
    id: str
    theory: str
    params: dict
    lineage: list            # policies that contributed, in application order

    def support_rank(self) -> int:
        """Coarse amount of support, used by the switching safety envelope."""
        p = self.params
        return p["max_level"] * 3 + p["start_level"] + (1 if p["initiative"] == "proactive" else 0)

    def to_dict(self):
        return asdict(self)


class PolicyBook:
    def __init__(self, theories: dict[str, Theory], specs: dict[str, PolicySpec]):
        self.theories, self.specs = theories, specs
        for pid in specs:
            self.effective(pid)  # validate everything at load time

    @staticmethod
    def load(theories_dir: Path, policies_file: Path) -> "PolicyBook":
        theories = {t.id: t for t in (Theory.load(p) for p in sorted(Path(theories_dir).glob("*.yaml")))}
        raw = yaml.safe_load(Path(policies_file).read_text(encoding="utf-8")) if Path(policies_file).exists() else []
        specs = {}
        for d in raw:
            specs[d["id"]] = PolicySpec(id=d["id"], name=d.get("name", {"fr": d["id"], "en": d["id"]}),
                                        theory=d.get("theory"), extends=d.get("extends"),
                                        combine=d.get("combine", []), params=d.get("params", {}),
                                        published=d.get("published", True), note=d.get("note", ""))
        return PolicyBook(theories, specs)

    def effective(self, pid: str, _seen=None) -> EffectivePolicy:
        _seen = _seen or set()
        if pid in _seen:
            raise ValueError(f"policy cycle through {pid}")
        _seen = _seen | {pid}
        spec = self.specs.get(pid)
        if spec is None:
            raise KeyError(f"unknown policy {pid}")
        params = dict(DEFAULT_PARAMS)
        theory, lineage = None, []
        if spec.extends:
            base = self.effective(spec.extends, _seen)
            params.update(base.params); theory = base.theory; lineage += base.lineage
        for other in spec.combine:
            c = self.effective(other, _seen)
            params.update({k: v for k, v in c.params.items()}); theory = c.theory or theory; lineage += c.lineage
        if spec.theory:
            theory = spec.theory
            th = self.theories[theory]
            params.update(th.defaults)
            # the theory's own on-success move, unless its defaults say otherwise
            params["on_success"] = th.defaults.get("on_success", th.on_success)
        params.update(spec.params)
        if theory is None:
            raise ValueError(f"policy {pid} has no theory")
        params["moves"] = {int(k): v for k, v in (params.get("moves") or {}).items()}
        for k, allowed in ALLOWED.items():
            if params[k] not in allowed:
                raise ValueError(f"policy {pid}: {k}={params[k]!r} not in {sorted(allowed)}")
        for k in ("start_level", "max_level"):
            if not 0 <= int(params[k]) <= 4:
                raise ValueError(f"policy {pid}: {k} must be in 0..4")
        if params["start_level"] > params["max_level"]:
            raise ValueError(f"policy {pid}: start_level > max_level")
        unknown = set(params) - set(PARAMS)
        if unknown:
            raise ValueError(f"policy {pid}: unknown parameters {sorted(unknown)}")
        return EffectivePolicy(id=pid, theory=theory, params=params, lineage=lineage + [pid])

    def move_for(self, pol: EffectivePolicy, level: int) -> str:
        return pol.params["moves"].get(level) or self.theories[pol.theory].moves[level]

    def success_move(self, pol: EffectivePolicy) -> str:
        return pol.params.get("on_success") or self.theories[pol.theory].on_success


# ------------------------------------------------------------------ decision

@dataclass
class TurnContext:
    trigger: str                    # help_request | chat | submit_failed | submit_success | decision_point
    submissions: int = 0            # graded submissions on this exercise
    consecutive_failures: int = 0
    help_count: int = 0             # help turns already given on this exercise
    last_help_level: int | None = None
    submissions_since_help: int = 0
    seconds_since_help: float | None = None
    mastery: float = 0.2            # tracer mastery of the focus KC
    difficulty: int = 1             # exercise difficulty tier (1 = easy, 2 = medium, 3 = hard)
    contingent_level: int | None = None   # Wood & Wood running level for the focus KC
    has_diagnosis: bool = False
    bounds: dict = field(default_factory=dict)   # teacher bounds (override policy, only restrict)


@dataclass
class Decision:
    speak: bool
    move: str | None = None
    level: int | None = None
    refused: str | None = None      # reason shown to the learner when help is refused
    reasons: list = field(default_factory=list)   # audit trail

    def to_dict(self):
        return asdict(self)


def level_from_mastery(m: float, cuts, difficulty: int = 1) -> int:
    """Map calibrated mastery to a support level (0-3), optionally adjusting for item difficulty.

    Higher difficulty lowers effective mastery modestly (monotone in both mastery and difficulty),
    matching Paper C v2's finding that combining skill state with item difficulty improves targeting.
    """
    c1, c2, c3 = cuts
    eff = max(0.0, m - 0.08 * max(0, int(difficulty) - 1))
    return 3 if eff < c1 else 2 if eff < c2 else 1 if eff < c3 else 0


def _ceiling(pol: EffectivePolicy, bounds: dict) -> int:
    cap = pol.params["max_level"]
    if bounds.get("max_level") is not None:
        cap = min(cap, int(bounds["max_level"]))
    return cap


def _help_level(pol: EffectivePolicy, ctx: TurnContext, escalate: bool, reasons: list) -> int:
    """Escalation is one rung above the last level given (not a count of turns),
    so an encouragement turn before any attempt does not use up a rung."""
    p = pol.params
    rule = p["level_rule"]
    last = ctx.last_help_level

    def step(base):
        if last is None:
            return base
        return max(base, last + 1) if escalate else max(base, last)

    if rule == "fixed":
        lvl = p["start_level"]
        reasons.append(f"level_rule=fixed -> {lvl}")
    elif rule == "escalate":
        lvl = step(p["start_level"])
        reasons.append(f"level_rule=escalate: start {p['start_level']}, last {last} -> {lvl}")
    elif rule == "mastery":
        base = level_from_mastery(ctx.mastery, p["mastery_cuts"], ctx.difficulty)
        if ctx.trigger == "policy_switch":
            base = max(base, p["start_level"])
        lvl = step(base)
        reasons.append(f"level_rule=mastery: mastery {ctx.mastery:.2f} (diff {ctx.difficulty}) -> base {base}, last {last} -> {lvl}")
    else:  # contingent
        lvl = ctx.contingent_level if ctx.contingent_level is not None else p["start_level"]
        reasons.append(f"level_rule=contingent: running level {lvl}")
    return lvl


def decide(book: PolicyBook, pol: EffectivePolicy, ctx: TurnContext) -> Decision:
    p, b, reasons = pol.params, ctx.bounds or {}, []
    cap = _ceiling(pol, b)

    if ctx.trigger == "submit_success":
        mv = book.success_move(pol)
        return Decision(speak=mv != "confirm", move=mv, level=0, reasons=[f"on_success={mv}"])

    if ctx.trigger == "submit_failed":
        if p["initiative"] != "proactive":
            return Decision(speak=False, reasons=["initiative=reactive"])
        if ctx.consecutive_failures < max(p["proactive_after_failures"], 1):
            return Decision(speak=False, reasons=[f"proactive after {p['proactive_after_failures']} failures"])
        if b.get("help_suspended"):
            return Decision(speak=False, reasons=["teacher: help suspended"])
        reasons.append("initiative=proactive")
        escalate = True
    elif ctx.trigger == "help_request":
        gate = max(int(p["help_gate_attempts"]), int(b.get("help_gate_attempts") or 0))
        if b.get("help_suspended"):
            return Decision(speak=False, refused="suspended", reasons=["teacher: help suspended"])
        if ctx.submissions < gate:
            return Decision(speak=False, refused=f"gate:{gate}", reasons=[f"help_gate_attempts={gate}"])
        if ctx.help_count and b.get("require_submission_between", True) and ctx.submissions_since_help == 0:
            return Decision(speak=False, refused="submit_first", reasons=["submission required between levels"])
        wait = int(b.get("min_seconds_between") or 0)
        if ctx.help_count and wait and ctx.seconds_since_help is not None and ctx.seconds_since_help < wait:
            return Decision(speak=False, refused=f"wait:{int(wait - ctx.seconds_since_help)}",
                            reasons=["min seconds between help"])
        if ctx.last_help_level is not None and ctx.last_help_level >= cap and ctx.help_count:
            return Decision(speak=False, refused="exhausted", reasons=[f"ladder exhausted at {cap}"])
        escalate = True
    elif ctx.trigger == "chat":
        # Chat never escalates: it can discuss, but cannot extract more than the ladder allows.
        gate = max(int(p["help_gate_attempts"]), int(b.get("help_gate_attempts") or 0))
        if b.get("help_suspended") or ctx.submissions < gate:
            lvl = 0
            reasons.append("chat before help opens -> level 0")
        elif ctx.last_help_level is not None:
            lvl = ctx.last_help_level
            reasons.append(f"chat at current level {lvl}")
        else:
            lvl = min(_help_level(pol, ctx, escalate=False, reasons=reasons), 1)
            reasons.append("chat without prior help -> at most level 1")
        lvl = max(0, min(lvl, cap))
        return Decision(speak=True, move=_move(book, pol, lvl, ctx, reasons), level=lvl, reasons=reasons)
    elif ctx.trigger == "decision_point":
        escalate = True
        reasons.append("experiment decision point")
    elif ctx.trigger == "policy_switch":
        if b.get("help_suspended"):
            return Decision(speak=False, reasons=["teacher: help suspended"])
        # Keep the new theory at its own entry level (e.g. L3 worked_example / explain_directly)
        # rather than jumping straight to bottom-out L4 completion on the switch turn itself.
        escalate = False
        reasons.append("policy switch -> new theory intervenes")
    else:
        raise ValueError(ctx.trigger)

    lvl = _help_level(pol, ctx, escalate=escalate, reasons=reasons)
    lvl = max(0, min(lvl, cap))
    if not ctx.has_diagnosis and lvl in (1, 2):
        reasons.append("no diagnosis yet -> level 0")
        lvl = 0
    return Decision(speak=True, move=_move(book, pol, lvl, ctx, reasons), level=lvl, reasons=reasons)


def _move(book: PolicyBook, pol: EffectivePolicy, lvl: int, ctx: TurnContext, reasons: list) -> str:
    mv = book.move_for(pol, lvl)
    if MOVES[mv].needs_diagnosis and not ctx.has_diagnosis:
        mv = book.move_for(pol, 0)
        reasons.append(f"move needs a diagnosis -> {mv}")
    reasons.append(f"theory {pol.theory} level {lvl} -> {mv}")
    return mv


def next_contingent_level(current: int | None, start: int, max_level: int, outcome: str,
                          had_help: bool) -> int:
    """Wood & Wood: fail after help -> more help; success -> less."""
    lvl = start if current is None else current
    if outcome == "success":
        return max(lvl - 1, 0)
    if outcome == "failure" and had_help:
        return min(lvl + 1, max_level)
    return lvl
