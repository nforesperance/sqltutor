import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import CodeMirror, { EditorView, keymap, Prec } from "@uiw/react-codemirror";
import { sql, PLSQL, SQLite } from "@codemirror/lang-sql";
import { api, type ChatMsg, type Figure, type Lang, type QueryResult, type Table } from "../api";
import { t, type Key } from "../i18n";
import { track } from "../telemetry";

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

// "too_revealing" appears on both sides: a learner may find a hint helpful and still too revealing.
const UP_REASONS = ["clear", "too_revealing"];
const DOWN_REASONS = ["unclear", "too_vague", "too_revealing", "wrong", "off_topic"];

/** Thumbs up / down on one tutor message, then optional reasons. */
function Rating({ msg, lang, reasons, onRated }: {
  msg: ChatMsg; lang: Lang; reasons: string[]; onRated: (v: number) => void;
}) {
  const [value, setValue] = useState<number | null>(msg.rating ?? null);
  const [picked, setPicked] = useState<string[]>([]);
  const [open, setOpen] = useState(false);
  if (!msg.turn_id) return null;
  const send = async (v: number, rs: string[]) => {
    setValue(v);
    onRated(v);
    await api.rate(msg.turn_id!, v, rs);
  };
  return (
    <div className="rating">
      <button className={value === 1 ? "on" : ""} title={t(lang, "rateUp")} aria-label={t(lang, "rateUp")}
        onClick={() => { send(1, []); setPicked([]); setOpen(true); }}>👍</button>
      <button className={value === -1 ? "on" : ""} title={t(lang, "rateDown")} aria-label={t(lang, "rateDown")}
        onClick={() => { send(-1, []); setPicked([]); setOpen(true); }}>👎</button>
      {open && value !== null && (
        <span className="reasons">
          <span className="muted small">{t(lang, "whyRating")}</span>
          {(value === 1 ? UP_REASONS : DOWN_REASONS).filter((r) => reasons.includes(r)).map((r) => (
            <button key={r} className={`chip ${picked.includes(r) ? "on" : ""}`} onClick={() => {
              const next = picked.includes(r) ? picked.filter((x) => x !== r) : [...picked, r];
              setPicked(next);
              send(value, next);
            }}>{t(lang, `reason_${r}` as Key)}</button>))}
        </span>
      )}
    </div>
  );
}

export function ChatList({ msgs, busy, lang, reasons, rate }: {
  msgs: ChatMsg[]; busy: boolean; lang: Lang; reasons?: string[]; rate?: boolean;
}) {
  return (
    <>
      {msgs.map((m, i) => (
        <div key={m.turn_id ?? i} className={`msg ${m.role}`} data-copy-source={m.role === "tutor" ? "tutor" : "chat"}>
          <RichText text={m.text} />
          {rate && m.role === "tutor" && m.turn_id &&
            <Rating msg={m} lang={lang} reasons={reasons ?? []} onRated={(v) => { m.rating = v; }} />}
        </div>
      ))}
      {busy && <div className="msg tutor muted">{t(lang, "tutorTyping")}</div>}
    </>
  );
}

/** An image that opens full size on click (diagrams are wider than the panels). */
export function FigureView({ fig, exerciseId, panel = "figure" }: { fig: Figure; exerciseId?: string; panel?: string }) {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!open) return;
    const close = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    window.addEventListener("keydown", close);
    return () => window.removeEventListener("keydown", close);
  }, [open]);
  return (
    <figure className="figure">
      <img src={fig.src} alt={fig.alt} loading="lazy" onClick={() => {
        setOpen(true);
        track("UI_VIEW", { panel: `${panel}_zoom`, src: fig.src }, exerciseId);
      }} />
      {fig.caption && <figcaption className="muted small">{fig.caption}</figcaption>}
      {open && createPortal(
        // rendered on <body>, so the zoom is the same size wherever the figure is shown
        <div className="lightbox" onClick={() => setOpen(false)} role="dialog" aria-label={fig.alt}>
          <img src={fig.src} alt={fig.alt} />
          {fig.caption && <div className="small">{fig.caption}</div>}
        </div>,
        document.body,
      )}
    </figure>
  );
}

export function SchemaView({ schema }: { schema: Table[] }) {
  return (
    <div data-copy-source="schema">
      {schema.map((tb) => {
        const composite = (tb.foreign_keys ?? []).filter((fk) => fk.columns.length > 1);
        return (
          <div key={tb.name} className="schema-table">
            <b>{tb.name}</b> {tb.description && <span className="muted small">— {tb.description}</span>}
            <ul>
              {tb.columns.map((c) => (
                <li key={c.name}>
                  {c.pk ? <u>{c.name}</u> : c.name} <span className="muted">{c.type}{c.nullable ? "" : " not null"}
                  {c.references ? ` → ${c.references}` : ""}</span>
                </li>
              ))}
              {composite.map((fk, i) => (
                <li key={`fk${i}`} className="muted">
                  ({fk.columns.join(", ")}) → {fk.references}({fk.ref_columns.join(", ")})
                </li>
              ))}
            </ul>
          </div>
        );
      })}
    </div>
  );
}

/** A draggable edge between two layout columns. `side` says which column it sizes: "left" grows when
 *  dragged right, "right" grows when dragged left. Arrow keys move it; double-click restores the default. */
export function ColumnResizer({ side, width, onChange, min, max, fallback, label }: {
  side: "left" | "right"; width: number; onChange: (w: number, done: boolean) => void;
  min: number; max: number; fallback: number; label: string;
}) {
  const drag = useRef<{ x: number; w: number } | null>(null);
  const clamp = (w: number) => Math.round(Math.min(Math.max(w, min), Math.min(max, window.innerWidth * 0.6)));
  const at = (x: number) => {
    const d = drag.current!;
    return clamp(d.w + (side === "left" ? x - d.x : d.x - x));
  };
  return (
    <div className={`col-resizer at-${side}`} role="separator" aria-orientation="vertical" aria-label={label}
      aria-valuenow={width} aria-valuemin={min} aria-valuemax={max} tabIndex={0} title={label}
      onPointerDown={(e) => {
        e.preventDefault();
        e.currentTarget.setPointerCapture(e.pointerId);
        drag.current = { x: e.clientX, w: width };
        document.body.classList.add("resizing");
      }}
      onPointerMove={(e) => { if (drag.current) onChange(at(e.clientX), false); }}
      onPointerUp={(e) => {
        if (!drag.current) return;
        onChange(at(e.clientX), true);
        drag.current = null;
        document.body.classList.remove("resizing");
      }}
      onPointerCancel={() => { drag.current = null; document.body.classList.remove("resizing"); }}
      onDoubleClick={() => onChange(fallback, true)}
      onKeyDown={(e) => {
        const step = e.shiftKey ? 64 : 16;
        const grow = side === "left" ? "ArrowRight" : "ArrowLeft";
        const shrink = side === "left" ? "ArrowLeft" : "ArrowRight";
        if (e.key === grow || e.key === shrink) {
          e.preventDefault();
          onChange(clamp(width + (e.key === grow ? step : -step)), true);
        }
      }} />
  );
}
