import { useEffect, useRef, useState } from "react";
import { api, type DatasetInfo, type Lang, type QueryResult, type Table } from "../api";
import { t } from "../i18n";
import { flush, setCurrentExercise, setTelemetryContext, track } from "../telemetry";
import { FigureView, ResultView, SchemaView, SqlEditor } from "./parts";

interface Item { id: string; prompt: string; answer: string }

export default function Assessment({ phase, lang, dialect, onDone }: {
  phase: "pre" | "post"; lang: Lang; dialect: string; onDone: () => void;
}) {
  const [items, setItems] = useState<Item[]>([]);
  const [schema, setSchema] = useState<Table[]>([]);
  const [dataset, setDataset] = useState<DatasetInfo | null>(null);
  const [side, setSide] = useState<"diagram" | "schema">("diagram");
  const [i, setI] = useState(0);
  const [sql, setSql] = useState<Record<string, string>>({});
  const [saved, setSaved] = useState<Record<string, boolean>>({});
  const [result, setResult] = useState<QueryResult | null>(null);
  const [flash, setFlash] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    api.assessment(phase).then((v) => {
      if (v.done) return onDone();
      setItems(v.items); setSchema(v.schema); setDataset(v.dataset ?? null);
      if (!v.dataset?.diagram) setSide("schema");
      setSql(Object.fromEntries(v.items.map((x: Item) => [x.id, x.answer || "SELECT ...\n"])));
      setSaved(Object.fromEntries(v.items.map((x: Item) => [x.id, !!x.answer])));
    });
  }, [phase, onDone]);

  // Telemetry: every event during the test carries the phase and the item on screen; pastes and
  // typing pauses are logged as in the exercises, so answers brought from elsewhere can be flagged.
  const itemId = items[i]?.id;
  useEffect(() => {
    setCurrentExercise(null);
    if (!itemId) return;
    setTelemetryContext({ assessment: phase, item: itemId });
    track("UI_VIEW", { panel: "assessment_item" });
  }, [phase, itemId]);
  useEffect(() => () => { flushEdit(); setTelemetryContext({}); }, []);  // eslint-disable-line react-hooks/exhaustive-deps
  const edit = useRef({ item: "", last: "", added: 0, removed: 0, start: 0, timer: undefined as number | undefined });
  function flushEdit() {
    const e = edit.current;
    if (e.timer !== undefined) { window.clearTimeout(e.timer); e.timer = undefined; }
    if (!e.added && !e.removed) return;
    track("UI_EDIT", { item: e.item, sql: e.last, chars_added: e.added, chars_removed: e.removed,
                       typing_ms: Date.now() - e.start });
    e.added = e.removed = e.start = 0;
  }
  function onEdit(id: string, v: string) {
    const e = edit.current;
    if (e.item !== id) { flushEdit(); e.item = id; e.last = sql[id] ?? ""; }
    const delta = v.length - e.last.length;
    if (delta >= 0) e.added += delta; else e.removed -= delta;
    if (delta === 0 && v !== e.last) e.added += 1;
    e.last = v;
    e.start = e.start || Date.now();
    if (e.timer !== undefined) window.clearTimeout(e.timer);
    e.timer = window.setTimeout(flushEdit, 2500);
  }

  if (!items.length) return <div className="center-page muted">…</div>;
  const it = items[i];
  const last = i === items.length - 1;
  const nSaved = items.filter((x) => saved[x.id]).length;
  const before = async () => { flushEdit(); await flush(); };
  const run = async () => {
    await before();
    try { setResult(await api.assessmentRun(phase, sql[it.id])); setError(""); }
    catch (e) { setError(String((e as Error).message || e)); }
  };
  // An answer counts as written once it differs from the placeholder; an untouched item is not saved.
  const written = (id: string) => !!sql[id]?.trim() && sql[id].trim() !== "SELECT ...";
  async function store(id: string): Promise<boolean> {
    if (saved[id] || !written(id)) return true;
    try {
      await api.assessmentAnswer(phase, id, sql[id]);
      setSaved((s) => ({ ...s, [id]: true }));
      setError("");
      return true;
    } catch (e) { setError(String((e as Error).message || e)); return false; }
  }
  // Moving to another question saves the current answer first, so nothing typed is lost.
  async function go(k: number, how: string) {
    if (k === i || k < 0 || k >= items.length) return;
    await before();
    if (!(await store(it.id))) return;
    track("UI_NAV", { how, from: it.id, to: items[k].id });
    setI(k); setResult(null); setFlash("");
  }
  const save = async () => {
    await before();
    if (!written(it.id)) { setError(t(lang, "assessEmpty")); return; }
    if (!(await store(it.id))) return;
    if (!last) { await go(i + 1, "save_next"); setFlash(t(lang, "assessSavedNext")); }
    else setFlash(t(lang, "assessSavedLast"));
  };
  const finish = async () => {
    await before();
    for (const x of items) if (!(await store(x.id))) return;
    const missing = items.filter((x) => !written(x.id)).length;
    const msg = missing ? t(lang, "finishConfirmMissing").replace("{n}", String(missing)) : t(lang, "finishConfirm");
    if (!window.confirm(msg)) return;
    await api.assessmentFinish(phase);
    onDone();
  };

  return (
    <div className="work" style={{ gridTemplateColumns: "220px minmax(0,1fr) minmax(360px, 42%)" }}>
      <aside className="side">
        <h3>{t(lang, phase === "pre" ? "pretest" : "posttest")}</h3>
        <p className="muted small">{t(lang, "assessHint")}</p>
        <div className="exlist">
          {items.map((x, k) => (
            <button key={x.id} className={`exbtn ${saved[x.id] ? "solved" : ""} ${k === i ? "current" : ""}`}
              onClick={() => go(k, "number")}>{k + 1}</button>
          ))}
        </div>
        <p className="muted small">{t(lang, "assessProgress").replace("{n}", String(nSaved)).replace("{total}", String(items.length))}</p>
        <button className="primary" style={{ marginTop: 16, width: "100%" }} onClick={finish}>{t(lang, "finish")}</button>
      </aside>
      <main className="center">
        {dataset && (
          <div className="dataset-banner">
            <b>{t(lang, "testDatabase")} : {dataset.title}</b>
            {dataset.description && <span className="muted"> — {dataset.description}</span>}
            <div className="muted small">{t(lang, "testDatabaseNote")}</div>
          </div>
        )}
        <div className="assess-head">
          <button onClick={() => go(i - 1, "prev")} disabled={i === 0}>← {t(lang, "prevQuestion")}</button>
          <b>{t(lang, "questionOf").replace("{n}", String(i + 1)).replace("{total}", String(items.length))}</b>
          <button onClick={() => go(i + 1, "next")} disabled={last}>{t(lang, "nextQuestion")} →</button>
        </div>
        <div className="card prompt"><span className="id">{i + 1}.</span>{it.prompt}</div>
        <div onPaste={(e) => {
          const text = e.clipboardData.getData("text");
          track("UI_PASTE", { target: "assessment", length: text.length, text: text.slice(0, 2000) });
        }}>
          <SqlEditor key={it.id} value={sql[it.id]} dialect={dialect} schema={schema}
            onChange={(v) => { onEdit(it.id, v); setSql((s) => ({ ...s, [it.id]: v })); setSaved((s) => ({ ...s, [it.id]: false })); setFlash(""); }}
            onRun={run} onSubmit={save} />
        </div>
        <div className="actions">
          <button onClick={run}>{t(lang, "run")}</button>
          <button className="primary" onClick={save}>{t(lang, last ? "save" : "saveNext")}</button>
          {saved[it.id] && <span className="muted small">✓ {t(lang, "saved")}</span>}
          {last && nSaved === items.length &&
            <button className="primary" style={{ marginLeft: "auto" }} onClick={finish}>{t(lang, "finish")}</button>}
        </div>
        {flash && <div className="feedback ok small">{flash}</div>}
        {error && <div className="feedback bad small">{error}</div>}
        <div className="card"><ResultView r={result} lang={lang} /></div>
      </main>
      <aside className="right">
        <div className="tabs" style={{ padding: "0 8px" }}>
          {dataset?.diagram && <button className={side === "diagram" ? "on" : ""}
            onClick={() => { setSide("diagram"); track("UI_VIEW", { panel: "diagram" }); }}>{t(lang, "diagram")}</button>}
          <button className={side === "schema" ? "on" : ""}
            onClick={() => { setSide("schema"); track("UI_VIEW", { panel: "schema" }); }}>{t(lang, "schema")}</button>
        </div>
        <div className="panel-body">
          {side === "diagram" && dataset?.diagram ? <>
            <FigureView fig={dataset.diagram} panel="diagram" />
            <p className="muted small">{t(lang, "zoomHint")}</p>
          </> : <SchemaView schema={schema} />}
        </div>
      </aside>
    </div>
  );
}
