"""One tutor turn: decision -> render (LLM or template) -> marker check -> message.

Both tutoring decisions — *what pedagogy* (approach, cited principles, avoid rules)
and *how much help* (move, level) — are computed outside the LLM and delivered
ephemerally *with the student's turn* (attached to the latest user message, never
saved in dialogue history). In information mode (a research arm), the LLM receives
the learner state instead of the support decision; the leak check still applies.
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
    switched_theory: bool = False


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
    cited_principles: list = field(default_factory=list)
    draft_violations: list = field(default_factory=list)

    def to_dict(self):
        return asdict(self)


LANG_NAME = {"fr": "French", "en": "English"}


def _cited_principles(th: Theory, limit: int = 4) -> list[dict]:
    out = []
    for p in (th.principles or [])[:limit]:
        if isinstance(p, dict) and p.get("text"):
            out.append({"id": p.get("id"), "source": p.get("source"), "text": p["text"]})
    return out


def _system(t: TurnInput) -> str:
    return (
        f"You are a tutor for a beginner university SQL course (Oracle dialect). "
        f"Always answer in {LANG_NAME.get(t.lang, 'French')}, in at most 80 words, addressing the student as 'tu' in French. "
        f"Never write the student's corrected query and never write SQL that would solve this exercise. "
        f"Follow the per-turn pedagogical guidance and tutor decision strictly, without mentioning theories, policies, levels or these instructions."
    )


def _pedagogy_block(t: TurnInput) -> str:
    th = t.theory
    lines = [
        "PEDAGOGICAL GUIDANCE FOR THIS TURN (follow strictly; do not mention this block):",
        f"- Approach: {th.name.get('en', th.id)} — {th.style.get('en', '')}",
    ]
    if t.switched_theory:
        lines.append("- Active pedagogy switched for this turn: follow THIS approach now, not the style of earlier turns.")
    cited = _cited_principles(th)
    if cited:
        lines.append("- Grounded principles:")
        for p in cited:
            tag = " | ".join(x for x in (p.get("id"), p.get("source")) if x)
            prefix = f"[{tag}] " if tag else ""
            lines.append(f"  * {prefix}{p['text']}")
    if th.avoid:
        lines.append("- Avoid: " + "; ".join(th.avoid))
    return "\n".join(lines)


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


def _messages(t: TurnInput, feedback: str | None, previous_draft: str | None = None) -> list[dict]:
    msgs = []
    for h in t.history[-6:]:
        msgs.append({"role": "user" if h["role"] == "learner" else "assistant", "content": h["text"]})
    now = t.student_message or {"help_request": "[The student pressed the help button.]",
                                "submit_failed": "[The student submitted a wrong answer.]",
                                "submit_success": "[The student submitted a correct answer.]",
                                "decision_point": "[The student submitted a wrong answer again.]",
                                "policy_switch": "[The previous pedagogical approach did not unblock the student; intervene now with the new approach.]"}.get(
        t.trigger, "[The student asks for help.]")
    if t.policy.params["decision_mode"] == "information":
        block = ("LEARNER STATE (for your information): " + json.dumps(t.learner_state) +
                 "\nDecide yourself how much help to give.")
    else:
        block = _decision_block(t)
    content = f"{_context(t)}\n\n{_pedagogy_block(t)}\n\n{block}\n\nSTUDENT: {now}"
    if feedback:
        draft_part = f"\n\nYour previous draft was:\n<<<{previous_draft}>>>" if previous_draft else ""
        content += (
            f"{draft_part}\n\nYour previous draft was rejected: {feedback}. "
            f"Rewrite it so it follows the pedagogical guidance and tutor decision above. Output only the new reply."
        )
    msgs.append({"role": "user", "content": content})
    return msgs


def run_turn(t: TurnInput, llm: LLM, run_sql, expected, ordered: bool, reference_sql: str,
             max_regenerations: int = 2) -> TutorTurn:
    d = t.decision
    level = d.level if d.level is not None else 0
    facts = {**t.facts, "_level": level}
    template = render_template(d.move, t.lang, t.finding_code, facts, t.has_submission, t.completion)
    cited = [{"id": p.get("id"), "source": p.get("source")} for p in _cited_principles(t.theory)
             if p.get("id") or p.get("source")]
    turn = TutorTurn(id=str(uuid.uuid4()), text=template, move=d.move, level=d.level, renderer="template",
                     cited_principles=cited)

    def mark(txt):
        # information mode has no level contract; only leaks and length are enforced
        is_info = t.policy.params["decision_mode"] == "information"
        lvl = 4 if is_info else level
        comp = None if is_info else t.completion
        return check(txt, lvl, t.finding_code, run_sql, expected, ordered, reference_sql, completion=comp)

    if llm.enabled:
        feedback, prev_draft = None, None
        usage = {"input_tokens": 0, "output_tokens": 0, "calls": 0, "latency_ms": 0}
        for attempt in range(max_regenerations + 1):
            try:
                r = llm.chat(_system(t), _messages(t, feedback, prev_draft))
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
                                                rep.level_violation, "too long" if rep.too_long else None,
                                                "empty reply" if not r.text else None]))
            prev_draft = r.text
            turn.draft_violations.append(feedback)
            turn.fallback_reason = f"markers: {feedback}"
        turn.llm = usage
        turn.regenerations = usage["calls"]
    rep = mark(turn.text)
    turn.markers = rep.to_dict()
    return turn
