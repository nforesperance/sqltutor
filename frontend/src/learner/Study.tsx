import { useState } from "react";
import { api, type Lang, type Question, type Questionnaire, type StudyConfig } from "../api";
import { t } from "../i18n";

/** Informed consent, shown once after joining when the course defines a study text. */
export function ConsentPage({ study, lang, onDone }: { study: StudyConfig; lang: Lang; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState(false);
  const c = study.consent!;
  async function answer(given: boolean) {
    setBusy(true);
    try {
      await api.consent(given);
      if (!given && c.required) setRefused(true);
      else onDone();
    } finally { setBusy(false); }
  }
  return (
    <div className="center-page">
      <div className="card form" style={{ width: "min(680px, 100%)" }}>
        <h2 style={{ margin: 0 }}>{t(lang, "consentTitle")}</h2>
        <div className="consent-text">{c.text}</div>
        <div className="muted small">v. {c.version}</div>
        {refused ? <div className="err">{t(lang, "consentRequiredNo")}</div> : (
          <div className="row">
            <button className="primary" disabled={busy} onClick={() => answer(true)}>{t(lang, "consentYes")}</button>
            <button disabled={busy} onClick={() => answer(false)}>{t(lang, "consentNo")}</button>
          </div>
        )}
      </div>
    </div>
  );
}

function QuestionField({ q, value, onChange, lang, missing }: {
  q: Question; value: unknown; onChange: (v: unknown) => void; lang: Lang; missing: boolean;
}) {
  const name = `q-${q.id}`;
  let field: React.ReactNode;
  if (q.kind === "likert") {
    field = (
      <div className="likert" role="radiogroup" aria-label={q.prompt}>
        {q.anchors[0] && <span className="muted small">{q.anchors[0]}</span>}
        {Array.from({ length: q.scale }, (_, i) => i + 1).map((n) => (
          <label key={n} className="likert-pt">
            <input type="radio" name={name} checked={value === n} onChange={() => onChange(n)} />
            <span className="small">{n}</span>
          </label>
        ))}
        {q.anchors[1] && <span className="muted small">{q.anchors[1]}</span>}
      </div>
    );
  } else if (q.kind === "choice") {
    const vals = Array.isArray(value) ? value : value ? [value] : [];
    field = (
      <div className="choices">
        {q.options.map((o) => (
          <label key={o.id} className="check">
            <input type={q.multiple ? "checkbox" : "radio"} name={name} checked={vals.includes(o.id)}
              onChange={(e) => {
                if (!q.multiple) return onChange(o.id);
                onChange(e.target.checked ? [...vals, o.id] : vals.filter((x) => x !== o.id));
              }} />
            <span>{o.label}</span>
          </label>
        ))}
      </div>
    );
  } else if (q.kind === "number") {
    field = <input type="number" value={(value as number) ?? ""} onChange={(e) =>
      onChange(e.target.value === "" ? null : Number(e.target.value))} style={{ width: 120 }} />;
  } else {
    field = <textarea rows={3} maxLength={2000} value={(value as string) ?? ""} onChange={(e) => onChange(e.target.value)} />;
  }
  return (
    <fieldset className={`question ${missing ? "missing" : ""}`}>
      <legend>{q.prompt}{q.required && <span className="muted"> *</span>}</legend>
      {field}
      {missing && <div className="err small">{t(lang, "required")}</div>}
    </fieldset>
  );
}

/** A questionnaire as a form; `onLater` (optional) lets the learner skip it. */
export function QuestionnaireForm({ q, lang, scope = "", onDone, onLater, compact = false }: {
  q: Questionnaire; lang: Lang; scope?: string; onDone: () => void; onLater?: () => void; compact?: boolean;
}) {
  const [answers, setAnswers] = useState<Record<string, unknown>>({});
  const [missing, setMissing] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const empty = (v: unknown) => v === undefined || v === null || v === "" || (Array.isArray(v) && !v.length);

  async function send(e: React.FormEvent) {
    e.preventDefault();
    const miss = new Set(q.questions.filter((x) => x.required && empty(answers[x.id])).map((x) => x.id));
    setMissing(miss);
    if (miss.size) return;
    setBusy(true); setErr(null);
    try { await api.answer(q.id, answers, scope); onDone(); }
    catch (x) { setErr((x as Error).message); }
    finally { setBusy(false); }
  }
  return (
    <form className={`form questionnaire ${compact ? "" : "card"}`} onSubmit={send}
      style={{ width: compact ? "100%" : "min(720px, 100%)" }}>
      <h2 style={{ margin: 0, fontSize: compact ? 16 : undefined }}>{q.title}</h2>
      {q.intro && <p className="muted" style={{ margin: 0 }}>{q.intro}</p>}
      {q.questions.map((x) => (
        <QuestionField key={x.id} q={x} lang={lang} value={answers[x.id]} missing={missing.has(x.id)}
          onChange={(v) => setAnswers((a) => ({ ...a, [x.id]: v }))} />
      ))}
      {err && <div className="err">{err}</div>}
      <div className="row">
        <button className="primary" disabled={busy}>{t(lang, "submitAnswers")}</button>
        {onLater && <button type="button" onClick={onLater}>{t(lang, "later")}</button>}
      </div>
    </form>
  );
}
