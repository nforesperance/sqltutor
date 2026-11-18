import { useMemo } from "react";
import CodeMirror, { EditorView, keymap, Prec } from "@uiw/react-codemirror";
import { sql, PLSQL, SQLite } from "@codemirror/lang-sql";
import type { ChatMsg, Lang, QueryResult, Table } from "../api";
import { t } from "../i18n";

export function SqlEditor(props: {
  value: string; onChange: (v: string) => void; schema: Table[]; dialect: string;
  onRun?: () => void; onSubmit?: () => void; height?: string;
}) {
  const { schema, dialect, onRun, onSubmit } = props;
  const extensions = useMemo(() => {
    const sch: Record<string, string[]> = {};
    for (const tb of schema) sch[tb.name] = tb.columns.map((c) => c.name);
    return [
      sql({ dialect: dialect === "oracle" ? PLSQL : SQLite, schema: sch, upperCaseKeywords: true }),
      EditorView.lineWrapping,
      Prec.highest(keymap.of([
        { key: "Mod-Enter", run: () => { onRun?.(); return true; } },
        { key: "Mod-Shift-Enter", run: () => { onSubmit?.(); return true; } },
      ])),
    ];
  }, [schema, dialect, onRun, onSubmit]);
  return (
    <div className="editor">
      <CodeMirror value={props.value} onChange={props.onChange} extensions={extensions}
        height={props.height ?? "170px"} basicSetup={{ lineNumbers: true, foldGutter: false }}
        theme={window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light"} />
    </div>
  );
}

export function Grid({ columns, rows }: { columns: string[]; rows: unknown[][] }) {
  return (
    <table className="grid">
      <thead><tr>{columns.map((c, i) => <th key={i}>{c}</th>)}</tr></thead>
      <tbody>
        {rows.map((r, i) => (
          <tr key={i}>{r.map((v, j) => <td key={j}>{v === null ? <span className="null">NULL</span> : String(v)}</td>)}</tr>
        ))}
      </tbody>
    </table>
  );
}

export function ResultView({ r, lang }: { r: QueryResult | null; lang: Lang }) {
  if (!r) return <div className="muted">{t(lang, "noResult")}</div>;
  if (!r.ok)
    return (
      <div>
        <div className="error">{r.error_message}</div>
        {r.notes?.map((n, i) => <div key={i} className="muted small">{n}</div>)}
      </div>
    );
  return (
    <div>
      <div className="muted small">{r.rows.length} {t(lang, "rows")} {r.truncated && t(lang, "truncated")} · {r.elapsed_ms} ms</div>
      <div className="result"><Grid columns={r.columns} rows={r.rows} /></div>
    </div>
  );
}

/** Renders tutor text: paragraphs plus ``` fenced code blocks. React escapes everything. */
export function RichText({ text }: { text: string }) {
  const parts = text.split(/```(?:sql)?\n?/);
  return (
    <>
      {parts.map((p, i) => (i % 2 ? <pre key={i}>{p.trim()}</pre> : <span key={i}>{p}</span>))}
    </>
  );
}

export function ChatList({ msgs, busy, lang }: { msgs: ChatMsg[]; busy: boolean; lang: Lang }) {
  return (
    <>
      {msgs.map((m, i) => (
        <div key={i} className={`msg ${m.role}`}><RichText text={m.text} /></div>
      ))}
      {busy && <div className="msg tutor muted">{t(lang, "tutorTyping")}</div>}
    </>
  );
}

export function SchemaView({ schema }: { schema: Table[] }) {
  return (
    <div>
      {schema.map((tb) => (
        <div key={tb.name} className="schema-table">
          <b>{tb.name}</b> {tb.description && <span className="muted small">— {tb.description}</span>}
          <ul>
            {tb.columns.map((c) => (
              <li key={c.name}>
                {c.pk ? <u>{c.name}</u> : c.name} <span className="muted">{c.type}{c.nullable ? "" : " not null"}
                {c.references ? ` → ${c.references}` : ""}</span>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </div>
  );
}
