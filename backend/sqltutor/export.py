"""Analysis export: everything is rebuilt from the append-only event log.

    events.jsonl          every event, verbatim
    attempts.csv          one row per graded submission
    tutor_turns.csv       one row per tutor message (decision, renderer, markers)
    switches.csv          policy switches and blocked switches
    decision_points.csv   micro-randomized decision points with their outcome
    assessments.csv       one row per assessment answer (last answer per item)
    kc_trajectories.csv   one row per learner-model update
    manifest.json         counts, course id, export time, schema version

Learners appear only by their internal id and pseudonym; no other personal
data is stored by the application.
"""
from __future__ import annotations

import csv
import io
import json
import zipfile

from sqlalchemy import select

from .db import Event, Learner, now


def _csv(rows: list[dict], cols: list[str]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow({k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v)
                    for k, v in r.items()})
    return buf.getvalue()


def build_export(db, course_id: str) -> bytes:
    events = db.scalars(select(Event).where(Event.course_id == course_id).order_by(Event.id)).all()
    pseudo = {l.id: l.pseudonym for l in db.scalars(select(Learner)).all()}
    attempts, turns, switches, dps, answers, kcs = [], [], [], {}, {}, []
    for e in events:
        base = {"event_id": e.id, "ts": e.ts.isoformat(), "learner_id": e.learner_id,
                "pseudonym": pseudo.get(e.learner_id, ""), "exercise_id": e.exercise_id}
        d = e.data or {}
        if e.type == "SUBMIT":
            cmp = d.get("comparison") or {}
            prim = (d.get("diagnosis") or {}).get("primary") or {}
            attempts.append({**base, "submission": d.get("submission"), "correct": d.get("correct"),
                             "policy": d.get("policy"), "theory": d.get("theory"), "engine": d.get("engine"),
                             "emulated": d.get("emulated"), "error_code": d.get("error_code"),
                             "error_category": d.get("error_category"), "finding": prim.get("code"),
                             "finding_kc": prim.get("kc"), "n_got_rows": cmp.get("n_got_rows"),
                             "n_expected_rows": cmp.get("n_expected_rows"),
                             "bottom_out_before": d.get("bottom_out_before"), "sql": d.get("sql")})
            for u in d.get("kc_updates") or []:
                kcs.append({**base, **u})
        elif e.type == "TUTOR_TURN":
            dec = d.get("decision") or {}
            mk = d.get("markers") or {}
            turns.append({**base, "turn_id": d.get("turn_id"), "trigger": d.get("trigger"), "policy": d.get("policy"),
                          "theory": d.get("theory"), "decision_mode": d.get("decision_mode"),
                          "move": dec.get("move"), "level": dec.get("level"), "finding": d.get("finding"),
                          "renderer": d.get("renderer"), "markers_ok": mk.get("ok"), "leak": mk.get("leak"),
                          "level_violation": mk.get("level_violation"), "regenerations": d.get("regenerations"),
                          "fallback_reason": d.get("fallback_reason"), "counts_as_help": d.get("counts_as_help"),
                          "llm_input_tokens": (d.get("llm") or {}).get("input_tokens"),
                          "llm_output_tokens": (d.get("llm") or {}).get("output_tokens"), "text": d.get("text")})
        elif e.type in ("POLICY_SWITCH", "SWITCH_BLOCKED"):
            switches.append({**base, "type": e.type, "rule": d.get("rule"), "reason": d.get("reason"),
                             "from_policy": d.get("from_policy") or d.get("policy"), "to_policy": d.get("to_policy")})
        elif e.type == "DECISION_POINT":
            dps[d["decision_point"]] = {**base, "decision_point": d["decision_point"], "experiment": d.get("experiment"),
                                        "arm": d.get("arm"), "stratum": d.get("stratum"), "position": d.get("position"),
                                        "policy_before": d.get("policy_before"), "policy_after": d.get("policy_after"),
                                        "recovered": None, "submissions_after": None}
        elif e.type == "WINDOW_END" and d.get("decision_point") in dps:
            dps[d["decision_point"]].update(recovered=d.get("recovered"), submissions_after=d.get("submissions_after"))
        elif e.type == "ASSESSMENT_ANSWER":
            answers[(e.learner_id, d.get("phase"), d.get("item"))] = {
                **base, "phase": d.get("phase"), "form": d.get("form"), "item": d.get("item"),
                "kcs": d.get("kcs"), "correct": d.get("correct"), "finding": d.get("finding"), "sql": d.get("sql")}

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("events.jsonl", "\n".join(json.dumps({
            "id": e.id, "ts": e.ts.isoformat(), "learner_id": e.learner_id, "type": e.type,
            "exercise_id": e.exercise_id, "data": e.data, "schema_version": e.schema_version},
            ensure_ascii=False) for e in events) + "\n")
        z.writestr("attempts.csv", _csv(attempts, ["event_id", "ts", "learner_id", "pseudonym", "exercise_id",
                                                   "submission", "correct", "policy", "theory", "engine", "emulated",
                                                   "error_code", "error_category", "finding", "finding_kc",
                                                   "n_got_rows", "n_expected_rows", "bottom_out_before", "sql"]))
        z.writestr("tutor_turns.csv", _csv(turns, ["event_id", "ts", "learner_id", "pseudonym", "exercise_id",
                                                   "turn_id", "trigger", "policy", "theory", "decision_mode", "move",
                                                   "level", "finding", "renderer", "markers_ok", "leak",
                                                   "level_violation", "regenerations", "fallback_reason",
                                                   "counts_as_help", "llm_input_tokens", "llm_output_tokens", "text"]))
        z.writestr("switches.csv", _csv(switches, ["event_id", "ts", "learner_id", "pseudonym", "exercise_id", "type",
                                                   "rule", "reason", "from_policy", "to_policy"]))
        z.writestr("decision_points.csv", _csv(list(dps.values()), [
            "event_id", "ts", "learner_id", "pseudonym", "exercise_id", "decision_point", "experiment", "arm",
            "stratum", "position", "policy_before", "policy_after", "recovered", "submissions_after"]))
        z.writestr("assessments.csv", _csv(list(answers.values()), [
            "event_id", "ts", "learner_id", "pseudonym", "phase", "form", "item", "kcs", "correct", "finding", "sql"]))
        z.writestr("kc_trajectories.csv", _csv(kcs, ["event_id", "ts", "learner_id", "pseudonym", "exercise_id", "kc",
                                                     "prior", "correct", "posterior_obs", "posterior"]))
        z.writestr("manifest.json", json.dumps({
            "course_id": course_id, "exported_at": now().isoformat(), "schema_version": 1,
            "counts": {"events": len(events), "attempts": len(attempts), "tutor_turns": len(turns),
                       "switches": len(switches), "decision_points": len(dps), "assessment_answers": len(answers),
                       "kc_updates": len(kcs)}}, indent=2))
    return out.getvalue()
