import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, type ChatMsg, type CourseView, type ExerciseView, type HelpState, type Lang,
         type QueryResult, type SubmitResult } from "../api";
import { t } from "../i18n";
import Assessment from "./Assessment";
import OracleDialog from "./OracleDialog";
import { ChatList, Grid, ResultView, SchemaView, SqlEditor } from "./parts";

export default function Workspace({ onLogout }: { onLogout: () => void }) {
  const [course, setCourse] = useState<CourseView | null>(null);
  const [current, setCurrent] = useState<string | null>(null);
  const [phase, setPhase] = useState<"pre" | "post" | null>(null);
  const [oracleOpen, setOracleOpen] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const reload = useCallback(async () => {
    try {
      const c = await api.course();
      setCourse(c);
      if (c.assessment.enabled && !c.assessment.pre_done) setPhase("pre");
      setCurrent((cur) => cur ?? c.next);
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) onLogout();
      else setErr((e as Error).message);
    }
  }, [onLogout]);

  useEffect(() => { reload(); }, [reload]);

  if (err) return <div className="center-page err">{err}</div>;
  if (!course) return <div className="center-page muted">…</div>;
  const lang = course.learner.lang;

  async function switchLang(l: Lang) { await api.setLang(l); reload(); }

  const top = (
    <header className="topbar">
      <h1>{course.course.title}</h1>
      <span className={`badge ${course.engine.personal ? "personal" : ""}`} title={t(lang, "engine")}>
        {course.engine.key === "sqlite" ? t(lang, "emulated") : course.engine.label}
      </span>
      <span className="spacer" />
      {course.engine.learner_oracle_allowed &&
        <button onClick={() => setOracleOpen(true)}>{t(lang, "oracle")}</button>}
      <select value={lang} onChange={(e) => switchLang(e.target.value as Lang)} aria-label="langue">
        <option value="fr">FR</option><option value="en">EN</option>
      </select>
      <span className="muted small">{course.learner.pseudonym}</span>
      <button onClick={onLogout}>{t(lang, "logout")}</button>
    </header>
  );

  if (phase) {
    return (
      <div className="app">{top}
        <Assessment phase={phase} lang={lang} dialect={course.course.dialect}
          onDone={() => { setPhase(null); reload(); }} />
      </div>
    );
  }

  return (
    <div className="app">
      {top}
      {oracleOpen && <OracleDialog lang={lang} onClose={() => { setOracleOpen(false); reload(); }} />}
      <div className="work">
        <aside className="side">
          {course.units.filter((u) => u.available).map((u) => (
            <div className="unit" key={u.id}>
              <h3>{u.title}</h3>
              <div className="exlist">
                {u.exercises.map((e) => (
                  <button key={e.id} className={`exbtn ${e.status} ${e.id === current ? "current" : ""}`}
                    title={`${e.title} — ${t(lang, e.status as any)}`} onClick={() => setCurrent(e.id)}>{e.id}</button>
                ))}
              </div>
            </div>
          ))}
          <h3 className="small muted" style={{ textTransform: "uppercase" }}>{t(lang, "mastery")}</h3>
          {course.kcs.map((k) => (
            <div className="kc" key={k.id}>
              {k.name}
              <div className="bar"><i style={{ width: `${Math.round((course.mastery[k.id] ?? 0) * 100)}%` }} /></div>
            </div>
          ))}
          {course.assessment.enabled && course.assessment.pre_done && !course.assessment.post_done &&
            course.assessment.post_open &&
            <button style={{ marginTop: 12, width: "100%" }} onClick={() => setPhase("post")}>{t(lang, "startPost")}</button>}
          {course.assessment.post_done && <p className="muted small">{t(lang, "allDone")}</p>}
        </aside>
        {current ? <Exercise key={current} id={current} lang={lang} dialect={course.course.dialect}
          onProgress={reload} onNext={() => { reload(); }} /> : <main className="center muted">{t(lang, "allDone")}</main>}
      </div>
    </div>
  );
}

function Exercise({ id, lang, dialect, onProgress }: {
  id: string; lang: Lang; dialect: string; onProgress: () => void; onNext: () => void;
}) {
  const [ex, setEx] = useState<ExerciseView | null>(null);
  const [sql, setSql] = useState("");
  const [result, setResult] = useState<QueryResult | null>(null);
  const [feedback, setFeedback] = useState<SubmitResult | null>(null);
  const [tab, setTab] = useState<"mine" | "expected">("mine");
  const [side, setSide] = useState<"tutor" | "schema">("tutor");
  const [chat, setChat] = useState<ChatMsg[]>([]);
  const [help, setHelp] = useState<HelpState>({ available: true, reason: null });
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const [tutorBusy, setTutorBusy] = useState(false);
  const chatEnd = useRef<HTMLDivElement>(null);

  useEffect(() => {
    api.exercise(id).then((v) => { setEx(v); setSql(v.starter); setChat(v.chat); setHelp(v.help); });
  }, [id]);
  useEffect(() => { chatEnd.current?.scrollIntoView({ behavior: "smooth" }); }, [chat, tutorBusy]);

  const addTutor = (text?: string | null) => { if (text) setChat((c) => [...c, { role: "tutor", text }]); };

  const run = useCallback(async () => {
    setBusy(true);
    try { setResult(await api.run(id, sql)); setTab("mine"); } finally { setBusy(false); }
  }, [id, sql]);

  const submit = useCallback(async () => {
    setBusy(true); setTutorBusy(true);
    try {
      const r = await api.submit(id, sql);
      setFeedback(r); setResult(r.result); setTab("mine"); setHelp(r.help);
      addTutor(r.tutor?.text);
      onProgress();
    } finally { setBusy(false); setTutorBusy(false); }
  }, [id, sql, onProgress]);

  async function askHelp() {
    setTutorBusy(true); setSide("tutor");
    try {
      const r = await api.help(id);
      setHelp(r.help);
      if (r.refused) setHelp({ available: false, reason: r.refused });
      addTutor(r.tutor?.text);
    } finally { setTutorBusy(false); }
  }

  async function send(e?: React.FormEvent) {
    e?.preventDefault();
    const m = msg.trim();
    if (!m) return;
    setMsg(""); setChat((c) => [...c, { role: "learner", text: m }]); setTutorBusy(true);
    try { addTutor((await api.chat(id, m)).tutor.text); } finally { setTutorBusy(false); }
  }

  if (!ex) return <main className="center muted">…</main>;
  return (
    <>
      <main className="center">
        <div className="card prompt">
          <span className="id">{ex.id}</span>{ex.prompt}
          {ex.ordered && <div className="muted small" style={{ marginTop: 4 }}>{t(lang, "orderMatters")}</div>}
        </div>
        <SqlEditor value={sql} onChange={setSql} schema={ex.schema} dialect={dialect} onRun={run} onSubmit={submit} />
        <div className="actions">
          <button onClick={run} disabled={busy}>{t(lang, "run")}</button>
          <button className="primary" onClick={submit} disabled={busy}>{t(lang, "submit")}</button>
          <button onClick={askHelp} disabled={!help.available || tutorBusy} title={help.reason ?? ""}>{t(lang, "help")}</button>
          <button onClick={async () => { await api.skip(id); onProgress(); }}>{t(lang, "skip")}</button>
          <span className="hint muted small">{t(lang, "shortcuts")}</span>
        </div>
        {!help.available && help.reason && <div className="muted small">{help.reason}</div>}
        {feedback && (
          <div className={`feedback ${feedback.correct ? "ok" : "bad"}`}>
            {feedback.message}
            {feedback.detail && <div className="detail">{feedback.detail}</div>}
          </div>
        )}
        <div className="card">
          <div className="tabs">
            <button className={tab === "mine" ? "on" : ""} onClick={() => setTab("mine")}>{t(lang, "yourResult")}</button>
            {ex.expected && <button className={tab === "expected" ? "on" : ""} onClick={() => setTab("expected")}>{t(lang, "expected")}</button>}
          </div>
          <div style={{ paddingTop: 10 }}>
            {tab === "mine" ? <ResultView r={result} lang={lang} /> :
              ex.expected && <div className="result"><Grid columns={ex.expected.columns} rows={ex.expected.rows} /></div>}
          </div>
        </div>
      </main>
      <aside className="right">
        <div className="tabs" style={{ padding: "0 8px" }}>
          <button className={side === "tutor" ? "on" : ""} onClick={() => setSide("tutor")}>{t(lang, "tutor")}</button>
          <button className={side === "schema" ? "on" : ""} onClick={() => setSide("schema")}>{t(lang, "schema")}</button>
        </div>
        {side === "tutor" ? (
          <>
            <div className="chat">
              <ChatList msgs={chat} busy={tutorBusy} lang={lang} />
              <div ref={chatEnd} />
            </div>
            <form className="chatbox" onSubmit={send}>
              <textarea value={msg} onChange={(e) => setMsg(e.target.value)} placeholder={t(lang, "chatPlaceholder")}
                onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }} maxLength={2000} />
              <button className="primary" disabled={tutorBusy || !msg.trim()}>{t(lang, "send")}</button>
            </form>
          </>
        ) : <div className="panel-body"><SchemaView schema={ex.schema} /></div>}
      </aside>
    </>
  );
}
