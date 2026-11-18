import { useEffect, useState } from "react";
import { api, type Lang } from "../api";
import { t } from "../i18n";

export default function OracleDialog({ lang, onClose }: { lang: Lang; onClose: () => void }) {
  const [dsn, setDsn] = useState("localhost:1521/FREEPDB1");
  const [user, setUser] = useState("");
  const [password, setPassword] = useState("");
  const [status, setStatus] = useState<any>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [replace, setReplace] = useState(false);

  const refresh = () => api.oracleStatus().then(setStatus);
  useEffect(() => { refresh(); }, []);

  async function connect(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setMsg(null);
    try {
      const r = await api.oracleConnect({ dsn, user, password });
      setMsg(r.connected ? "OK" : r.message ?? "?");
      setPassword("");
      refresh();
    } finally { setBusy(false); }
  }

  const personal = status?.engine?.personal;
  const missing = status && Object.values(status.datasets || {}).some((d: any) =>
    Object.values(d).some((s) => s !== "ok"));

  return (
    <div className="modal-bg" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <h3 style={{ marginTop: 0 }}>{t(lang, "oracle")}</h3>
        <p className="muted small">{t(lang, "oracleHint")}</p>
        {!personal ? (
          <form className="form" onSubmit={connect} style={{ width: "100%" }}>
            <label>{t(lang, "dsn")}<input value={dsn} onChange={(e) => setDsn(e.target.value)} /></label>
            <label>{t(lang, "user")}<input value={user} onChange={(e) => setUser(e.target.value)} autoComplete="username" /></label>
            <label>{t(lang, "password")}<input type="password" value={password} onChange={(e) => setPassword(e.target.value)}
              autoComplete="current-password" /></label>
            <button className="primary" disabled={busy || !user}>{t(lang, "connect")}</button>
          </form>
        ) : (
          <div className="form" style={{ width: "100%" }}>
            <div className="badge personal">{status.engine.label} · {status.engine.key}</div>
            <pre className="small">{JSON.stringify(status.datasets, null, 1)}</pre>
            {missing && (
              <>
                <label className="check"><input type="checkbox" checked={replace} onChange={(e) => setReplace(e.target.checked)} />
                  <span>{t(lang, "replace")}</span></label>
                <button className="primary" disabled={busy} onClick={async () => {
                  setBusy(true);
                  try { const r = await api.oracleInstall(replace); setMsg(JSON.stringify(r)); refresh(); } finally { setBusy(false); }
                }}>{t(lang, "install")}</button>
              </>
            )}
            <button onClick={async () => { await api.oracleDisconnect(); refresh(); }}>{t(lang, "disconnect")}</button>
          </div>
        )}
        {msg && <pre className="small">{msg}</pre>}
        <div style={{ textAlign: "right", marginTop: 10 }}><button onClick={onClose}>{t(lang, "close")}</button></div>
      </div>
    </div>
  );
}
