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
  const before = async () => { flushEdit(); await flush(); };
  const run = async () => { await before(); setResult(await api.assessmentRun(phase, sql[it.id])); };
  const save = async () => {
    await before();
    await api.assessmentAnswer(phase, it.id, sql[it.id]);
    setSaved((s) => ({ ...s, [it.id]: true }));
  };
  const finish = async () => {
    if (!window.confirm(t(lang, "finishConfirm"))) return;
    await before();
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
              onClick={() => { flushEdit(); setI(k); setResult(null); }}>{k + 1}</button>
          ))}
        </div>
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
        <div className="card prompt"><span className="id">{i + 1}.</span>{it.prompt}</div>
        <div onPaste={(e) => {
          const text = e.clipboardData.getData("text");
          track("UI_PASTE", { target: "assessment", length: text.length, text: text.slice(0, 2000) });
        }}>
          <SqlEditor value={sql[it.id]} dialect={dialect} schema={schema}
            onChange={(v) => { onEdit(it.id, v); setSql((s) => ({ ...s, [it.id]: v })); setSaved((s) => ({ ...s, [it.id]: false })); }}
            onRun={run} onSubmit={save} />
        </div>
        <div className="actions">
          <button onClick={run}>{t(lang, "run")}</button>
          <button className="primary" onClick={save}>{saved[it.id] ? t(lang, "saved") : t(lang, "save")}</button>
        </div>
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
