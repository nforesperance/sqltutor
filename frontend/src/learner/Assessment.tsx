import { useEffect, useState } from "react";
import { api, type Lang, type QueryResult, type Table } from "../api";
import { t } from "../i18n";
import { ResultView, SchemaView, SqlEditor } from "./parts";

interface Item { id: string; prompt: string; answer: string }

export default function Assessment({ phase, lang, dialect, onDone }: {
  phase: "pre" | "post"; lang: Lang; dialect: string; onDone: () => void;
}) {
  const [items, setItems] = useState<Item[]>([]);
  const [schema, setSchema] = useState<Table[]>([]);
  const [i, setI] = useState(0);
  const [sql, setSql] = useState<Record<string, string>>({});
  const [saved, setSaved] = useState<Record<string, boolean>>({});
  const [result, setResult] = useState<QueryResult | null>(null);

  useEffect(() => {
    api.assessment(phase).then((v) => {
      if (v.done) return onDone();
      setItems(v.items); setSchema(v.schema);
      setSql(Object.fromEntries(v.items.map((x: Item) => [x.id, x.answer || "SELECT ...\n"])));
      setSaved(Object.fromEntries(v.items.map((x: Item) => [x.id, !!x.answer])));
    });
  }, [phase, onDone]);

  if (!items.length) return <div className="center-page muted">…</div>;
  const it = items[i];
  const save = async () => { await api.assessmentAnswer(phase, it.id, sql[it.id]); setSaved((s) => ({ ...s, [it.id]: true })); };
  const finish = async () => { if (window.confirm(t(lang, "finishConfirm"))) { await api.assessmentFinish(phase); onDone(); } };

  return (
    <div className="work" style={{ gridTemplateColumns: "220px minmax(0,1fr) 300px" }}>
      <aside className="side">
        <h3>{t(lang, phase === "pre" ? "pretest" : "posttest")}</h3>
        <p className="muted small">{t(lang, "assessHint")}</p>
        <div className="exlist">
          {items.map((x, k) => (
            <button key={x.id} className={`exbtn ${saved[x.id] ? "solved" : ""} ${k === i ? "current" : ""}`}
              onClick={() => { setI(k); setResult(null); }}>{k + 1}</button>
          ))}
        </div>
        <button className="primary" style={{ marginTop: 16, width: "100%" }} onClick={finish}>{t(lang, "finish")}</button>
      </aside>
      <main className="center">
        <div className="card prompt"><span className="id">{i + 1}.</span>{it.prompt}</div>
        <SqlEditor value={sql[it.id]} dialect={dialect} schema={schema}
          onChange={(v) => { setSql((s) => ({ ...s, [it.id]: v })); setSaved((s) => ({ ...s, [it.id]: false })); }}
          onRun={async () => setResult(await api.assessmentRun(phase, sql[it.id]))} onSubmit={save} />
        <div className="actions">
          <button onClick={async () => setResult(await api.assessmentRun(phase, sql[it.id]))}>{t(lang, "run")}</button>
          <button className="primary" onClick={save}>{saved[it.id] ? t(lang, "saved") : t(lang, "save")}</button>
        </div>
        <div className="card"><ResultView r={result} lang={lang} /></div>
      </main>
      <aside className="right"><div className="panel-body"><SchemaView schema={schema} /></div></aside>
    </div>
  );
}
