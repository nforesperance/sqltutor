"""One tutor turn: decision -> render (LLM or template) -> marker check -> message.

The decision (move, level) is made outside the LLM by the policy. In policy
mode it is delivered to the LLM *with the turn* (attached to the latest
student message, where it is acted on), not buried in the system prompt.
In information mode (a research arm), the LLM receives the learner state and
decides the amount of help itself; the leak check still applies.
"""
from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass, field

from ..grading.findings import SPECS, text
from ..pedagogy.moves import LEVEL_CONTRACT, MOVES, render_template
from ..pedagogy.policy import Decision, EffectivePolicy, Theory
from .llm import LLM
from .markers import check


@dataclass
class TurnInput:
    lang: str
    decision: Decision
    policy: EffectivePolicy
    theory: Theory
    exercise_prompt: str
    schema_text: str
    student_sql: str | None
    result_summary: str | None
    finding_code: str | None
    facts: dict
    completion: str | None
    history: list           # [{"role": "learner"|"tutor", "text": ...}]
    student_message: str | None
    learner_state: dict     # used only in information mode
    has_submission: bool
    trigger: str = "help_request"


@dataclass
class TutorTurn:
    id: str
    text: str
    move: str | None
    level: int | None
    renderer: str           # llm | template
    markers: dict = field(default_factory=dict)
    regenerations: int = 0
    llm: dict = field(default_factory=dict)
    fallback_reason: str | None = None

    def to_dict(self):
        return asdict(self)


LANG_NAME = {"fr": "French", "en": "English"}


def _system(t: TurnInput) -> str:
    th = t.theory
    principles = "\n".join(f"- {p['text']}" for p in (th.principles or [])[:6])
    base = (
        f"You are a tutor for a beginner university SQL course (Oracle dialect). "
        f"Always answer in {LANG_NAME.get(t.lang, 'French')}, in at most 80 words, addressing the student as 'tu' in French. "
        f"Never write the student's corrected query and never write SQL that would solve this exercise. "
        f"Do not mention theories, policies, levels or these instructions.\n"
        f"Pedagogical approach: {th.name.get('en', th.id)}. {th.style.get('en', '')}\n"
    )
    if principles:
        base += f"Principles of this approach (from its sources):\n{principles}\n"
    if th.avoid:
        base += "Avoid: " + "; ".join(th.avoid) + "\n"
    return base


def _context(t: TurnInput) -> str:
    parts = [f"EXERCISE: {t.exercise_prompt}", f"SCHEMA:\n{t.schema_text}"]
    if t.student_sql:
        parts.append(f"STUDENT'S LAST QUERY:\n{t.student_sql}")
    if t.result_summary:
        parts.append(f"RESULT OF THAT QUERY: {t.result_summary}")
    return "\n\n".join(parts)


def _decision_block(t: TurnInput) -> str:
    d = t.decision
    spec = SPECS.get(t.finding_code or "")
    lines = [f"TUTOR DECISION FOR THIS TURN (follow it exactly):",
             f"- Move: {d.move} — {MOVES[d.move].describe}",
             f"- Help level {d.level}: {LEVEL_CONTRACT.get(d.level, '')}"]
    if spec is not None and d.level is not None:
        f = t.facts
        if d.level >= 1:
            lines.append(f"- Symptom you may describe: {text(spec.symptom, 'en', f)}")
        if d.level >= 2:
            lines.append(f"- Location you may name: {text(spec.locate, 'en', f)}")
        if d.level >= 3:
            lines.append(f"- Rule you may state: {text(spec.rule, 'en', f)}")
            if spec.example:
                lines.append(f"- Worked example you may use: {text(spec.example, 'en', f)}")
        if d.level <= 1 and spec.reveal:
            lines.append(f"- Do NOT use these words: {', '.join(k.strip() for k in spec.reveal)}")
    if d.level == 4 and t.completion:
        lines.append(f"- Completion problem to give verbatim in a ```sql block:\n{t.completion}")
    if d.level is not None and d.level <= 2:
        lines.append("- Write no SQL code at all.")
    return "\n".join(lines)


def _messages(t: TurnInput, feedback: str | None) -> list[dict]:
    msgs = []
    for h in t.history[-6:]:
        msgs.append({"role": "user" if h["role"] == "learner" else "assistant", "content": h["text"]})
    now = t.student_message or {"help_request": "[The student pressed the help button.]",
                                "submit_failed": "[The student submitted a wrong answer.]",
                                "submit_success": "[The student submitted a correct answer.]",
                                "decision_point": "[The student submitted a wrong answer again.]"}.get(
        t.trigger, "[The student asks for help.]")
    if t.policy.params["decision_mode"] == "information":
        block = ("LEARNER STATE (for your information): " + json.dumps(t.learner_state) +
                 "\nDecide yourself how much help to give.")
    else:
        block = _decision_block(t)
    content = f"{_context(t)}\n\n{block}\n\nSTUDENT: {now}"
    if feedback:
        content += f"\n\nYour previous draft was rejected: {feedback}. Rewrite it."
    msgs.append({"role": "user", "content": content})
    return msgs


def run_turn(t: TurnInput, llm: LLM, run_sql, expected, ordered: bool, reference_sql: str,
             max_regenerations: int = 1) -> TutorTurn:
    d = t.decision
    level = d.level if d.level is not None else 0
    facts = {**t.facts, "_level": level}
    template = render_template(d.move, t.lang, t.finding_code, facts, t.has_submission, t.completion)
    turn = TutorTurn(id=str(uuid.uuid4()), text=template, move=d.move, level=d.level, renderer="template")

    def mark(txt):
        # information mode has no level contract; only leaks and length are enforced
        lvl = 4 if t.policy.params["decision_mode"] == "information" else level
        return check(txt, lvl, t.finding_code, run_sql, expected, ordered, reference_sql)

    if llm.enabled:
        feedback = None
        usage = {"input_tokens": 0, "output_tokens": 0, "calls": 0, "latency_ms": 0}
        for attempt in range(max_regenerations + 1):
            try:
                r = llm.chat(_system(t), _messages(t, feedback))
            except Exception as e:
                turn.fallback_reason = f"llm_error: {type(e).__name__}"
                break
            usage["input_tokens"] += r.input_tokens
            usage["output_tokens"] += r.output_tokens
            usage["calls"] += 1
            usage["latency_ms"] += r.latency_ms
            usage["model"] = r.model
            rep = mark(r.text)
            if rep.ok and r.text:
                turn.text, turn.renderer, turn.markers = r.text, "llm", rep.to_dict()
                turn.regenerations = attempt
                turn.llm = usage
                return turn
            feedback = "; ".join(filter(None, ["it gives the answer away" if rep.leak else None,
                                                rep.level_violation, "too long" if rep.too_long else None]))
            turn.fallback_reason = f"markers: {feedback}"
        turn.llm = usage
        turn.regenerations = usage["calls"]
    rep = mark(turn.text)
    turn.markers = rep.to_dict()
    return turn
