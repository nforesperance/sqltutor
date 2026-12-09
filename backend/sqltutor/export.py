"""Analysis export: everything is rebuilt from the append-only event log.

    events.jsonl            every event, verbatim
    participants.csv        one row per learner: subgroup, language, consent, arms, versions seen, and per
                            test (pre, post): form, score, items answered, duration, pastes, time away
    attempts.csv            one row per graded submission (with the activity since the previous one)
    tutor_turns.csv         one row per tutor message, with its rating and what the next submission did
    exercise_summary.csv    one row per learner x exercise: time, submissions, help, chat, pastes, focus
    ratings.csv             one row per rating of a tutor message (last rating per message)
    questionnaires.csv      one row per questionnaire answer (long format)
    ui_events.csv           one row per client interaction event (edits, pastes, focus, panels)
    switches.csv            policy switches and blocked switches
    decision_points.csv     micro-randomized decision points with their outcome
    assessments.csv         one row per assessment answer (last answer per item)
    kc_trajectories.csv     one row per learner-model update
    manifest.json           counts, course id, export time, versions, consent filter

By default only learners who consented are exported (`consented_only`); the
manifest says how many were left out. Learners appear only by their internal id
and pseudonym; no other personal data is stored by the application.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import json
import zipfile
from collections import defaultdict

from sqlalchemy import select

from .db import Event, Learner, now

SCHEMA_VERSION = 2


def _csv(rows: list[dict], cols: list[str]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow({k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v)
                    for k, v in r.items()})
    return buf.getvalue()


def _ts(e: Event) -> dt.datetime:
    return e.ts if e.ts.tzinfo else e.ts.replace(tzinfo=dt.timezone.utc)


def _secs(a: dt.datetime | None, b: dt.datetime | None) -> float | None:
    return round((b - a).total_seconds(), 1) if a and b else None


class _Summary:
    """Accumulates one learner x exercise row."""

    def __init__(self):
        self.first_seen = self.first_submit = self.solved_at = self.last_event = None
        self.submissions = self.runs = self.help_requests = self.help_refused = 0
        self.tutor_turns = self.help_turns = self.chat_messages = 0
        self.max_level = None
        self.bottom_out = self.skipped = False
        self.pastes = self.paste_chars = self.edits = self.focus_losses = 0
        self.away_ms = 0
        self.views: dict[str, int] = defaultdict(int)
        self.ratings_up = self.ratings_down = 0
        self.findings: list[str] = []


def build_export(db, course_id: str, consented_only: bool = True, versions: dict | None = None) -> bytes:
    learners = {l.id: l for l in db.scalars(select(Learner).where(Learner.course_id == course_id)).all()}
    keep = {lid for lid, l in learners.items() if l.consent or not consented_only}
    all_events = db.scalars(select(Event).where(Event.course_id == course_id).order_by(Event.id)).all()
    events = [e for e in all_events if e.learner_id is None or e.learner_id in keep]

    attempts, turns, switches, dps, answers, kcs = [], [], [], {}, {}, []
    ratings: dict[tuple, dict] = {}
    quest, ui = [], []
    participants: dict[str, dict] = {}
    summary: dict[tuple, _Summary] = defaultdict(_Summary)
    turn_by_id: dict[str, dict] = {}
    pending_turns: dict[tuple, list[dict]] = defaultdict(list)     # (learner, exercise) -> turns awaiting a submit
    since_prev: dict[tuple, dict] = defaultdict(lambda: {"runs": 0, "turns": 0, "edits": 0, "pastes": 0,
                                                         "last": None})

    def part(lid):
        if lid not in participants:
            l = learners.get(lid)
            participants[lid] = {"learner_id": lid, "pseudonym": l.pseudonym if l else "",
                                 "subgroup": l.subgroup if l else "", "lang": l.lang if l else "",
                                 "consent": l.consent if l else None, "consent_version": None,
                                 "enrolled_at": l.created_at.isoformat() if l else None, "arms": {},
                                 "versions": [], "first_event": None, "last_event": None}
            for ph in ("pre", "post"):
                participants[lid].update({f"{ph}_form": None, f"{ph}_score": None, f"{ph}_answered": None,
                                          f"{ph}_s": None, f"{ph}_pastes": 0, f"{ph}_s_away": 0.0})
        return participants[lid]

    # Time away from the page, as intervals: leaving fires both `hidden` and `blur` (and coming
    # back both `visible` and `focus`), so the first of each pair opens or closes the interval.
    away: dict[str, dict] = {}
    assess_start: dict[tuple, dt.datetime] = {}

    for e in events:
        d = e.data or {}
        lid, eid, ts = e.learner_id, e.exercise_id, _ts(e)
        base = {"event_id": e.id, "ts": ts.isoformat(), "learner_id": lid,
                "pseudonym": learners[lid].pseudonym if lid in learners else "", "exercise_id": eid}
        if lid:
            p = part(lid)
            p["first_event"] = p["first_event"] or ts.isoformat()
            p["last_event"] = ts.isoformat()
            v = d.get("versions")
            if v and v not in p["versions"]:
                p["versions"].append(v)
        key = (lid, eid)
        sm = summary[key] if lid and eid else None
        if sm:
            sm.first_seen = sm.first_seen or ts
            sm.last_event = ts
            sp = since_prev[key]
            sp["last"] = sp["last"] or ts

        if e.type == "SUBMIT":
            cmp = d.get("comparison") or {}
            prim = (d.get("diagnosis") or {}).get("primary") or {}
            sp = since_prev[key]
            attempts.append({**base, "submission": d.get("submission"), "correct": d.get("correct"),
                             "matched": d.get("matched"), "difficulty": d.get("difficulty"),
                             "policy": d.get("policy"), "theory": d.get("theory"),
                             "engine": d.get("engine"), "emulated": d.get("emulated"),
                             "error_code": d.get("error_code"), "error_category": d.get("error_category"),
                             "finding": prim.get("code"), "finding_kc": prim.get("kc"),
                             "n_got_rows": cmp.get("n_got_rows"), "n_expected_rows": cmp.get("n_expected_rows"),
                             "bottom_out_before": d.get("bottom_out_before"),
                             "s_since_prev": _secs(sp["last"], ts), "runs_since_prev": sp["runs"],
                             "tutor_turns_since_prev": sp["turns"], "edits_since_prev": sp["edits"],
                             "pastes_since_prev": sp["pastes"], "sql": d.get("sql")})
            since_prev[key] = {"runs": 0, "turns": 0, "edits": 0, "pastes": 0, "last": ts}
            for t in pending_turns.pop(key, []):
                t["next_submit_correct"] = d.get("correct")
                t["next_finding"] = prim.get("code")
                t["finding_persisted"] = (t.get("finding") is not None and prim.get("code") == t.get("finding"))
                t["s_to_next_submit"] = _secs(dt.datetime.fromisoformat(t["ts"]), ts)
            for u in d.get("kc_updates") or []:
                kcs.append({**base, "difficulty": d.get("difficulty"), **u})
            if sm:
                sm.submissions += 1
                sm.first_submit = sm.first_submit or ts
                if d.get("correct") and not sm.solved_at:
                    sm.solved_at = ts
                if prim.get("code"):
                    sm.findings.append(prim["code"])
        elif e.type == "QUERY_RUN":
            since_prev[key]["runs"] += 1
            if sm:
                sm.runs += 1
        elif e.type == "HELP_REQUEST":
            if sm:
                sm.help_requests += 1
                sm.help_refused += bool(d.get("refused"))
        elif e.type == "CHAT_MESSAGE":
            if sm:
                sm.chat_messages += 1
        elif e.type == "TUTOR_TURN":
            dec = d.get("decision") or {}
            mk = d.get("markers") or {}
            row = {**base, "turn_id": d.get("turn_id"), "trigger": d.get("trigger"), "policy": d.get("policy"),
                   "theory": d.get("theory"), "decision_mode": d.get("decision_mode"),
                   "move": dec.get("move"), "level": dec.get("level"), "finding": d.get("finding"),
                   "renderer": d.get("renderer"), "markers_ok": mk.get("ok"), "leak": mk.get("leak"),
                   "level_violation": mk.get("level_violation"), "regenerations": d.get("regenerations"),
                   "fallback_reason": d.get("fallback_reason"), "counts_as_help": d.get("counts_as_help"),
                   "cited_principles": d.get("cited_principles"),
                   "llm_model": (d.get("llm") or {}).get("model"),
                   "llm_latency_ms": (d.get("llm") or {}).get("latency_ms"),
                   "llm_input_tokens": (d.get("llm") or {}).get("input_tokens"),
                   "llm_output_tokens": (d.get("llm") or {}).get("output_tokens"),
                   "rating": None, "rating_reasons": None, "next_submit_correct": None, "next_finding": None,
                   "finding_persisted": None, "s_to_next_submit": None, "text": d.get("text")}
            turns.append(row)
            turn_by_id[d.get("turn_id")] = row
            if d.get("trigger") != "submit_success":
                pending_turns[key].append(row)
            since_prev[key]["turns"] += 1
            if sm:
                sm.tutor_turns += 1
                if d.get("counts_as_help") and dec.get("level") is not None:
                    sm.help_turns += 1
                    sm.max_level = max(sm.max_level or 0, dec["level"])
                    sm.bottom_out = sm.bottom_out or dec["level"] >= 4
        elif e.type == "TURN_RATING":
            ratings[(lid, d.get("turn_id"))] = {**base, "turn_id": d.get("turn_id"), "value": d.get("value"),
                                                "reasons": d.get("reasons")}
        elif e.type == "EXERCISE_SKIP":
            if sm:
                sm.skipped = True
        elif e.type == "QUESTIONNAIRE_ANSWER":
            for q, v in (d.get("answers") or {}).items():
                quest.append({**base, "questionnaire": d.get("questionnaire"), "when": d.get("when"),
                              "scope": d.get("scope"), "question": q, "value": v})
        elif e.type == "CONSENT":
            part(lid)["consent_version"] = d.get("version")
        elif e.type == "RANDOMIZATION" and lid:
            part(lid)["arms"][d.get("experiment")] = d.get("arm")
        elif e.type.startswith("UI_"):
            ui.append({**base, "type": e.type, "client_ts": d.get("client_ts"),
                       "data": {k: v for k, v in d.items() if k not in ("client_ts", "versions")}})
            if e.type == "UI_EDIT":
                since_prev[key]["edits"] += 1
                if sm:
                    sm.edits += 1
            elif e.type == "UI_PASTE":
                if d.get("assessment") in ("pre", "post") and lid:
                    part(lid)[f"{d['assessment']}_pastes"] += 1
                since_prev[key]["pastes"] += 1
                if sm:
                    sm.pastes += 1
                    sm.paste_chars += int(d.get("length") or 0)
            elif e.type == "UI_FOCUS" and lid:
                state, cts = d.get("state"), d.get("client_ts")
                if state in ("hidden", "blur"):
                    if lid not in away:
                        away[lid] = {"t": cts, "sm": sm, "phase": d.get("assessment")}
                        if sm:
                            sm.focus_losses += 1
                elif state in ("visible", "focus") and lid in away:
                    a = away.pop(lid)
                    ms = (cts - a["t"]) if isinstance(cts, (int, float)) and isinstance(a["t"], (int, float)) \
                        else int(d.get("away_ms") or 0)
                    if a["sm"]:
                        a["sm"].away_ms += max(ms, 0)
                    if a["phase"] in ("pre", "post"):
                        part(lid)[f"{a['phase']}_s_away"] += round(max(ms, 0) / 1000, 1)
            elif e.type == "UI_VIEW" and sm:
                sm.views[str(d.get("panel"))] += 1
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
        elif e.type == "ASSESSMENT_VIEW" and lid:
            assess_start.setdefault((lid, d.get("phase")), ts)
        elif e.type == "ASSESSMENT_FINISHED" and lid and d.get("phase") in ("pre", "post"):
            ph, p = d["phase"], part(lid)
            p[f"{ph}_form"], p[f"{ph}_score"], p[f"{ph}_answered"] = d.get("form"), d.get("correct"), d.get("answered")
            if (lid, ph) in assess_start:
                p[f"{ph}_s"] = round((ts - assess_start[(lid, ph)]).total_seconds())
        elif e.type == "ASSESSMENT_ANSWER":
            answers[(lid, d.get("phase"), d.get("item"))] = {
                **base, "phase": d.get("phase"), "form": d.get("form"), "item": d.get("item"),
                "kcs": d.get("kcs"), "correct": d.get("correct"), "finding": d.get("finding"), "sql": d.get("sql")}

    for (lid, tid), r in ratings.items():
        t = turn_by_id.get(tid)
        if t is not None:
            t["rating"], t["rating_reasons"] = r["value"], r["reasons"]
            r.update(policy=t["policy"], theory=t["theory"], move=t["move"], level=t["level"],
                     finding=t["finding"], renderer=t["renderer"], trigger=t["trigger"])
            ex = summary.get((lid, t["exercise_id"]))
            if ex:
                ex.ratings_up += r["value"] == 1
                ex.ratings_down += r["value"] == -1

    ex_rows = []
    for (lid, eid), sm in summary.items():
        ex_rows.append({
            "learner_id": lid, "pseudonym": learners[lid].pseudonym if lid in learners else "", "exercise_id": eid,
            "first_seen": sm.first_seen.isoformat() if sm.first_seen else None,
            "solved": sm.solved_at is not None, "skipped": sm.skipped and sm.solved_at is None,
            "s_to_first_submit": _secs(sm.first_seen, sm.first_submit),
            "s_to_solve": _secs(sm.first_seen, sm.solved_at),
            "s_active_span": _secs(sm.first_seen, sm.last_event),
            "submissions": sm.submissions, "runs": sm.runs, "help_requests": sm.help_requests,
            "help_refused": sm.help_refused, "tutor_turns": sm.tutor_turns, "help_turns": sm.help_turns,
            "max_help_level": sm.max_level, "bottom_out": sm.bottom_out, "chat_messages": sm.chat_messages,
            "ratings_up": sm.ratings_up, "ratings_down": sm.ratings_down, "edits": sm.edits,
            "pastes": sm.pastes, "paste_chars": sm.paste_chars, "focus_losses": sm.focus_losses,
            "s_away": round(sm.away_ms / 1000, 1), "views": dict(sm.views),
            "findings": sm.findings})

    excluded = len(learners) - len(keep)
    out = io.BytesIO()
    T = ["event_id", "ts", "learner_id", "pseudonym", "exercise_id"]
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("events.jsonl", "\n".join(json.dumps({
            "id": e.id, "ts": e.ts.isoformat(), "learner_id": e.learner_id, "type": e.type,
            "exercise_id": e.exercise_id, "data": e.data, "schema_version": e.schema_version},
            ensure_ascii=False) for e in events) + "\n")
        z.writestr("participants.csv", _csv(list(participants.values()), [
            "learner_id", "pseudonym", "subgroup", "lang", "consent", "consent_version", "enrolled_at",
            "first_event", "last_event", "arms", "versions",
            "pre_form", "pre_score", "pre_answered", "pre_s", "pre_pastes", "pre_s_away",
            "post_form", "post_score", "post_answered", "post_s", "post_pastes", "post_s_away"]))
        z.writestr("attempts.csv", _csv(attempts, T + [
            "submission", "correct", "matched", "difficulty", "policy", "theory", "engine", "emulated", "error_code",
            "error_category", "finding", "finding_kc", "n_got_rows", "n_expected_rows", "bottom_out_before",
            "s_since_prev", "runs_since_prev", "tutor_turns_since_prev", "edits_since_prev", "pastes_since_prev",
            "sql"]))
        z.writestr("tutor_turns.csv", _csv(turns, T + [
            "turn_id", "trigger", "policy", "theory", "decision_mode", "move", "level", "finding", "renderer",
            "markers_ok", "leak", "level_violation", "regenerations", "fallback_reason", "counts_as_help",
            "cited_principles", "llm_model", "llm_latency_ms", "llm_input_tokens", "llm_output_tokens",
            "rating", "rating_reasons", "next_submit_correct", "next_finding", "finding_persisted",
            "s_to_next_submit", "text"]))
        z.writestr("exercise_summary.csv", _csv(ex_rows, [
            "learner_id", "pseudonym", "exercise_id", "first_seen", "solved", "skipped", "s_to_first_submit",
            "s_to_solve", "s_active_span", "submissions", "runs", "help_requests", "help_refused", "tutor_turns",
            "help_turns", "max_help_level", "bottom_out", "chat_messages", "ratings_up", "ratings_down", "edits",
            "pastes", "paste_chars", "focus_losses", "s_away", "views", "findings"]))
        z.writestr("ratings.csv", _csv(list(ratings.values()), T + [
            "turn_id", "value", "reasons", "trigger", "policy", "theory", "move", "level", "finding", "renderer"]))
        z.writestr("questionnaires.csv", _csv(quest, T + ["questionnaire", "when", "scope", "question", "value"]))
        z.writestr("ui_events.csv", _csv(ui, T + ["type", "client_ts", "data"]))
        z.writestr("switches.csv", _csv(switches, T + ["type", "rule", "reason", "from_policy", "to_policy"]))
        z.writestr("decision_points.csv", _csv(list(dps.values()), T + [
            "decision_point", "experiment", "arm", "stratum", "position", "policy_before", "policy_after",
            "recovered", "submissions_after"]))
        z.writestr("assessments.csv", _csv(list(answers.values()), [
            "event_id", "ts", "learner_id", "pseudonym", "phase", "form", "item", "kcs", "correct", "finding", "sql"]))
        z.writestr("kc_trajectories.csv", _csv(kcs, T + ["difficulty", "kc", "prior", "correct", "posterior_obs",
                                                         "posterior"]))
        z.writestr("manifest.json", json.dumps({
            "course_id": course_id, "exported_at": now().isoformat(), "schema_version": SCHEMA_VERSION,
            "versions": versions or {}, "consented_only": consented_only, "learners_excluded": excluded,
            "counts": {"learners": len(keep), "events": len(events), "attempts": len(attempts),
                       "tutor_turns": len(turns), "ratings": len(ratings), "questionnaire_answers": len(quest),
                       "ui_events": len(ui), "exercise_rows": len(ex_rows), "switches": len(switches),
                       "decision_points": len(dps), "assessment_answers": len(answers), "kc_updates": len(kcs)}},
            indent=2))
    return out.getvalue()
