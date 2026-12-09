import { type CSSProperties, useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, type ChatMsg, type CourseView, type ExerciseView, type HelpState, type Lang,
         type QueryResult, type StudyConfig, type SubmitResult } from "../api";
import { t } from "../i18n";
import { flush, installPageTelemetry, setCurrentExercise, setTelemetry, track } from "../telemetry";
import Assessment from "./Assessment";
import OracleDialog from "./OracleDialog";
import { ChatList, ColumnResizer, FigureView, Grid, ResultView, SchemaView, SqlEditor } from "./parts";
import { ConsentPage, QuestionnaireForm } from "./Study";

const LEFT_DEFAULT = 250;
// The right panel (tutor, schema, diagram) shares the space after the exercise list equally with the
// exercise: the tutor is meant to be used, and the diagram needs the width.
const rightDefault = () => Math.max(360, Math.round((window.innerWidth - LEFT_DEFAULT) / 2));

/** A column width kept in localStorage; the setter's `done` flag saves it (not on every drag step). */
function useStoredWidth(key: string, fallback: number): [number, (w: number, done: boolean) => void] {
  const [w, setW] = useState(() => {
    try { const v = Number(localStorage.getItem(key)); return v > 0 ? v : fallback; } catch { return fallback; }
  });
  const set = useCallback((v: number, done: boolean) => {
    setW(v);
    if (done) try { localStorage.setItem(key, String(v)); } catch { /* private mode */ }
  }, [key]);
  return [w, set];
}

export default function Workspace({ onLogout }: { onLogout: () => void }) {
  const [course, setCourse] = useState<CourseView | null>(null);
  const [study, setStudy] = useState<StudyConfig | null>(null);
  const [current, setCurrent] = useState<string | null>(null);
  const [phase, setPhase] = useState<"pre" | "post" | null>(null);
  const [oracleOpen, setOracleOpen] = useState(false);
  const [ending, setEnding] = useState(false);
  const [afterEx, setAfterEx] = useState<string | null>(null);   // exercise awaiting its short questionnaire
  const [err, setErr] = useState<string | null>(null);
  const [leftW, setLeftW] = useStoredWidth("sqltutor.leftWidth", LEFT_DEFAULT);
  const [rightW, setRightW] = useStoredWidth("sqltutor.rightWidth", rightDefault());

  const reload = useCallback(async () => {
    try {
      const c = await api.course();
      setCourse(c);
      if (c.assessment.enabled && !c.assessment.pre_done) setPhase("pre");
      setCurrent((cur) => cur ?? c.next);
      setTelemetry(c.study.consent);
      if (c.study.consent) installPageTelemetry();
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) onLogout();
      else setErr((e as Error).message);
    }
  }, [onLogout]);

  useEffect(() => { reload(); }, [reload]);
  const lang = course?.learner.lang;
  useEffect(() => { if (lang) api.study(lang).then(setStudy); }, [lang]);
  useEffect(() => { setCurrentExercise(current); }, [current]);

  if (err) return <div className="center-page err">{err}</div>;
  if (!course || !study || !lang) return <div className="center-page muted">…</div>;
  const st = course.study;
  const done = new Set(st.questionnaires_done);
  const qWhen = (w: string) => study.questionnaires.find((q) => q.when === w);
  const startQ = qWhen("start"), exQ = qWhen("after_exercise"), endQ = qWhen("end");

  async function switchLang(l: Lang) { await api.setLang(l); reload(); }
  function exerciseFinished(id: string) {
    if (st.consent && exQ && !done.has(`${exQ.id}:${id}`)) setAfterEx(id);
  }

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
      <button onClick={() => { flush(true); onLogout(); }}>{t(lang, "logout")}</button>
    </header>
  );

  // ---- study gates, in order: consent, start questionnaire, pre-test
  if (study.consent && !st.consent_answered)
    return <div className="app">{top}<ConsentPage study={study} lang={lang} onDone={reload} /></div>;
  if (st.consent_required && !st.consent)
    return <div className="app">{top}<div className="center-page err">{t(lang, "consentRequiredNo")}</div></div>;
  if (st.consent && startQ && !done.has(`${startQ.id}:`))
    return <div className="app">{top}<div className="center-page"><QuestionnaireForm q={startQ} lang={lang} onDone={reload} /></div></div>;
  if (phase) {
    return (
      <div className="app">{top}
        <Assessment phase={phase} lang={lang} dialect={course.course.dialect}
          onDone={() => { setPhase(null); reload(); if (phase === "post" && endQ && st.consent) setEnding(true); }} />
      </div>
    );
  }
  if (ending && endQ) {
    return (
      <div className="app">{top}
        <div className="center-page">
          {done.has(`${endQ.id}:`) ? <div className="card">{t(lang, "endDone")}
            <div style={{ marginTop: 10 }}><button onClick={() => setEnding(false)}>{t(lang, "continue")}</button></div></div>
            : <QuestionnaireForm q={endQ} lang={lang} onDone={reload} onLater={() => setEnding(false)} />}
        </div>
      </div>
    );
  }

  return (
    <div className="app">
      {top}
      {oracleOpen && <OracleDialog lang={lang} onClose={() => { setOracleOpen(false); reload(); }} />}
      {afterEx && exQ && (
        <div className="modal-bg">
          <div className="modal">
            <QuestionnaireForm q={exQ} lang={lang} scope={afterEx} compact
              onDone={() => { setAfterEx(null); reload(); }} onLater={() => setAfterEx(null)} />
          </div>
        </div>
      )}
      <div className="work" style={{ "--left-w": `${leftW}px`, "--right-w": `${rightW}px` } as CSSProperties}>
        <ColumnResizer side="left" width={leftW} onChange={setLeftW} min={180} max={520} fallback={LEFT_DEFAULT}
          label={t(lang, "resizeLeft")} />
        <ColumnResizer side="right" width={rightW} onChange={setRightW} min={280} max={1400} fallback={rightDefault()}
          label={t(lang, "resizeRight")} />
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
          {st.consent && endQ && !course.assessment.enabled &&
            <button style={{ marginTop: 12, width: "100%" }} onClick={() => setEnding(true)}>
              {done.has(`${endQ.id}:`) ? "✓ " : ""}{t(lang, "endSession")}</button>}
        </aside>
        {current ? <Exercise key={current} id={current} lang={lang} dialect={course.course.dialect} study={study}
          onProgress={reload} onFinished={exerciseFinished} /> : <main className="center muted">{t(lang, "allDone")}</main>}
      </div>
    </div>
  );
}

function Exercise({ id, lang, dialect, study, onProgress, onFinished }: {
  id: string; lang: Lang; dialect: string; study: StudyConfig; onProgress: () => void; onFinished: (id: string) => void;
}) {
  const [ex, setEx] = useState<ExerciseView | null>(null);
  const [sql, setSql] = useState("");
  const [result, setResult] = useState<QueryResult | null>(null);
  const [feedback, setFeedback] = useState<SubmitResult | null>(null);
  const [tab, setTab] = useState<"mine" | "expected">("mine");
  const [side, setSide] = useState<"tutor" | "schema" | "diagram">("tutor");
  const [chat, setChat] = useState<ChatMsg[]>([]);
  const [help, setHelp] = useState<HelpState>({ available: true, reason: null });
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const [tutorBusy, setTutorBusy] = useState(false);
  const chatEnd = useRef<HTMLDivElement>(null);
  const chatInput = useRef<HTMLTextAreaElement>(null);
  // The diagram can also sit inline, under the prompt, at the centre column's width (the side
  // panel is too narrow to read it while writing). The choice holds across exercises.
  const [inlineDiagram, setInlineDiagram] = useState(() => {
    try { return localStorage.getItem("sqltutor.inlineDiagram") === "1"; } catch { return false; }
  });
  const edit = useRef({ last: "", added: 0, removed: 0, start: 0, timer: 0 as number | undefined });

  useEffect(() => {
    api.exercise(id).then((v) => {
      setEx(v); setSql(v.starter); setChat(v.chat); setHelp(v.help);
      edit.current.last = v.starter;
    });
    return () => { flushEdit(); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);
  useEffect(() => { chatEnd.current?.scrollIntoView({ behavior: "smooth" }); }, [chat, tutorBusy]);

  // Editor snapshots: one UI_EDIT after each typing pause (2.5 s), with how much changed.
  function flushEdit() {
    const e = edit.current;
    if (e.timer !== undefined) { window.clearTimeout(e.timer); e.timer = undefined; }
    if (!e.added && !e.removed) return;
    track("UI_EDIT", { sql: e.last, chars_added: e.added, chars_removed: e.removed,
                       typing_ms: e.start ? Date.now() - e.start : 0 }, id);
    e.added = e.removed = e.start = 0;
  }
  function onEdit(v: string) {
    const e = edit.current;
    const delta = v.length - e.last.length;
    if (delta >= 0) e.added += delta; else e.removed -= delta;
    if (delta === 0 && v !== e.last) e.added += 1;
    e.last = v;
    e.start = e.start || Date.now();
    if (e.timer !== undefined) window.clearTimeout(e.timer);
    e.timer = window.setTimeout(flushEdit, 2500);
    setSql(v);
  }
  function onPaste(target: string) {
    return (e: React.ClipboardEvent) => {
      const text = e.clipboardData.getData("text");
      track("UI_PASTE", { target, length: text.length, text: text.slice(0, 2000) }, id);
    };
  }
  function view(panel: string, extra: Record<string, unknown> = {}) { track("UI_VIEW", { panel, ...extra }, id); }

  const addTutor = (turn?: { id: string; text: string } | null) => {
    if (turn?.text) setChat((c) => [...c, { role: "tutor", text: turn.text, turn_id: turn.id }]);
  };

  const run = useCallback(async () => {
    flushEdit();
    setBusy(true);
    try { await flush(); setResult(await api.run(id, sql)); setTab("mine"); } finally { setBusy(false); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id, sql]);

  const submit = useCallback(async () => {
    flushEdit();
    setBusy(true); setTutorBusy(true);
    try {
      const before = ex?.status;
      await flush();
      const r = await api.submit(id, sql);
      setFeedback(r); setResult(r.result); setTab("mine"); setHelp(r.help);
      addTutor(r.tutor);
      onProgress();
      if (r.status === "solved" && before !== "solved") {
        setEx((x) => x && { ...x, status: "solved" });
        onFinished(id);
      }
    } finally { setBusy(false); setTutorBusy(false); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id, sql, onProgress, ex?.status]);

  async function askHelp() {
    setTutorBusy(true); setSide("tutor");
    try {
      flushEdit();
      await flush();
      const r = await api.help(id);
      setHelp(r.help);
      if (r.refused) setHelp({ available: false, reason: r.refused });
      addTutor(r.tutor);
    } finally { setTutorBusy(false); }
  }

  async function send(e?: React.FormEvent) {
    e?.preventDefault();
    const m = msg.trim();
    if (!m) return;
    setMsg(""); setChat((c) => [...c, { role: "learner", text: m }]); setTutorBusy(true);
    try { await flush(); addTutor((await api.chat(id, m)).tutor); } finally { setTutorBusy(false); }
  }

  function showSide(s: "tutor" | "schema" | "diagram") { setSide(s); view(s); }
  // From a wrong submission's feedback: open the tutor with the cursor in the question box.
  function askTutor() {
    if (side !== "tutor") showSide("tutor");
    track("UI_VIEW", { panel: "tutor_from_feedback" }, id);
    window.setTimeout(() => chatInput.current?.focus(), 0);
  }
  function suggest(text: string) {
    setMsg(text);
    track("UI_SUGGESTION", { text }, id);
    window.setTimeout(() => {
      const el = chatInput.current;
      if (el) { el.focus(); el.setSelectionRange(text.length, text.length); }
    }, 0);
  }
  function showTab(tb: "mine" | "expected") { setTab(tb); view(tb === "mine" ? "result" : "expected"); }

  if (!ex) return <main className="center muted">…</main>;
  const diagram = ex.dataset?.diagram;
  return (
    <>
      <main className="center">
        <div className="card prompt" data-copy-source="prompt">
          <span className="id">{ex.id}</span>{ex.title && <b className="ex-title">{ex.title} — </b>}{ex.prompt}
          {ex.ordered && <div className="muted small" style={{ marginTop: 4 }}>{t(lang, "orderMatters")}</div>}
          {ex.figures.length > 0 && (
            <div className="figures">{ex.figures.map((f) => <FigureView key={f.src} fig={f} exerciseId={id} />)}</div>
          )}
          <div className="prompt-foot">
            {ex.source && <span className="muted small">{t(lang, "source")} : {ex.source}</span>}
            {diagram && <button className="link small" onClick={() => {
              const on = !inlineDiagram;
              setInlineDiagram(on);
              try { localStorage.setItem("sqltutor.inlineDiagram", on ? "1" : "0"); } catch { /* */ }
              view(on ? "diagram_inline" : "diagram_inline_hidden");
            }}>{t(lang, inlineDiagram ? "hideDiagram" : "showDiagram")}</button>}
          </div>
          {diagram && inlineDiagram && <FigureView fig={diagram} exerciseId={id} panel="diagram_inline" />}
        </div>
        <div onPaste={onPaste("editor")}>
          <SqlEditor value={sql} onChange={onEdit} schema={ex.schema} dialect={dialect} onRun={run} onSubmit={submit} />
        </div>
        <div className="actions">
          <button onClick={run} disabled={busy}>{t(lang, "run")}</button>
          <button className="primary" onClick={submit} disabled={busy}>{t(lang, "submit")}</button>
          <button onClick={askHelp} disabled={!help.available || tutorBusy} title={help.reason ?? ""}>{t(lang, "help")}</button>
          <button onClick={async () => {
            flushEdit();
            const r: any = await api.skip(id);
            onProgress();
            if (r?.status === "skipped") onFinished(id);
          }}>{t(lang, "skip")}</button>
          <span className="hint muted small">{t(lang, "shortcuts")}</span>
        </div>
        {!help.available && help.reason && <div className="muted small">{help.reason}</div>}
        {feedback && (
          <div className={`feedback ${feedback.correct ? "ok" : "bad"}`}>
            {feedback.message}
            {feedback.detail && <div className="detail">{feedback.detail}</div>}
            {!feedback.correct && (
              <button className="ask-tutor" onClick={askTutor}>{t(lang, "askTutorAbout")}</button>
            )}
          </div>
        )}
        <div className="card">
          <div className="tabs">
            <button className={tab === "mine" ? "on" : ""} onClick={() => showTab("mine")}>{t(lang, "yourResult")}</button>
            {ex.expected && <button className={tab === "expected" ? "on" : ""} onClick={() => showTab("expected")}>{t(lang, "expected")}</button>}
          </div>
          <div style={{ paddingTop: 10 }}>
            {tab === "mine" ? <div data-copy-source="result"><ResultView r={result} lang={lang} /></div> :
              ex.expected && <div className="result" data-copy-source="expected"><Grid columns={ex.expected.columns} rows={ex.expected.rows} /></div>}
          </div>
        </div>
      </main>
      <aside className="right">
        <div className="tabs" style={{ padding: "0 8px" }}>
          <button className={side === "tutor" ? "on" : ""} onClick={() => showSide("tutor")}>{t(lang, "tutor")}</button>
          <button className={side === "schema" ? "on" : ""} onClick={() => showSide("schema")}>{t(lang, "schema")}</button>
          {diagram && <button className={side === "diagram" ? "on" : ""} onClick={() => showSide("diagram")}>{t(lang, "diagram")}</button>}
        </div>
        {side === "tutor" ? (
          chat.length === 0 && !tutorBusy ? (
            // No conversation yet on this exercise: the question box sits in the middle of the panel,
            // with what the tutor is for and a few ways to start.
            <div className="chat-intro">
              <h2>{t(lang, "tutorIntroTitle")}</h2>
              <p className="muted">{t(lang, "tutorIntroBody")}</p>
              <form className="chatbox intro" onSubmit={send}>
                <textarea ref={chatInput} value={msg} onChange={(e) => setMsg(e.target.value)} rows={3}
                  placeholder={t(lang, "chatPlaceholderIntro")} onPaste={onPaste("chat")}
                  onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }} maxLength={2000} />
                <button className="primary" disabled={tutorBusy || !msg.trim()}>{t(lang, "send")}</button>
              </form>
              <div className="suggestions">
                {(["sugStart", "sugTables", "sugPrompt", ...(feedback && !feedback.correct ? ["sugWrong" as const] : [])] as const)
                  .map((k) => <button key={k} className="chip" onClick={() => suggest(t(lang, k))}>{t(lang, k)}</button>)}
              </div>
              <p className="muted small">{t(lang, "tutorIntroFoot")}</p>
            </div>
          ) : (
          <>
            <div className="chat">
              <ChatList msgs={chat} busy={tutorBusy} lang={lang} rate={study.rate_tutor_turns} reasons={study.rating_reasons} />
              <div ref={chatEnd} />
            </div>
            <form className="chatbox" onSubmit={send}>
              <textarea ref={chatInput} value={msg} onChange={(e) => setMsg(e.target.value)} placeholder={t(lang, "chatPlaceholder")}
                onPaste={onPaste("chat")}
                onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }} maxLength={2000} />
              <button className="primary" disabled={tutorBusy || !msg.trim()}>{t(lang, "send")}</button>
            </form>
          </>
          )
        ) : side === "schema" ? <div className="panel-body"><SchemaView schema={ex.schema} /></div>
          : <div className="panel-body">
              {diagram ? <>
                <FigureView fig={diagram} exerciseId={id} panel="diagram" />
                <p className="muted small">{t(lang, "zoomHint")}</p>
              </> : <p className="muted">{t(lang, "noDiagram")}</p>}
            </div>}
      </aside>
    </>
  );
}
