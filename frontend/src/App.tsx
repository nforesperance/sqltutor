import { useEffect, useState } from "react";
import { api, auth, type Lang } from "./api";
import { t } from "./i18n";
import Workspace from "./learner/Workspace";
import Teacher from "./teacher/Teacher";

function Join({ onJoined }: { onJoined: () => void }) {
  const [lang, setLang] = useState<Lang>("fr");
  const [pseudonym, setPseudonym] = useState("");
  const [code, setCode] = useState("");
  const [consent, setConsent] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // When the course has a study consent text, consent is asked on its own page after joining.
  const [studyConsent, setStudyConsent] = useState(false);
  useEffect(() => { api.study(lang).then((s) => setStudyConsent(!!s.consent), () => setStudyConsent(false)); }, [lang]);

  async function go(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setErr(null);
    try {
      const r = await api.join({ pseudonym: pseudonym || undefined, code: code || undefined, lang, consent });
      auth.setLearner(r.token);
      onJoined();
    } catch (x) {
      setErr((x as Error).message);
    } finally { setBusy(false); }
  }

  return (
    <div className="center-page">
      <form className="form card" onSubmit={go}>
        <div className="row" style={{ justifyContent: "space-between" }}>
          <h2 style={{ margin: 0 }}>{t(lang, "appTitle")}</h2>
          <select value={lang} onChange={(e) => setLang(e.target.value as Lang)} aria-label="langue">
            <option value="fr">Français</option><option value="en">English</option>
          </select>
        </div>
        <label>{t(lang, "code")}
          <input value={code} onChange={(e) => setCode(e.target.value.toUpperCase())} placeholder={t(lang, "codePlaceholder")} maxLength={32} autoFocus />
        </label>
        <div className="muted small" style={{ textAlign: "center" }}>— {t(lang, "orCode")} —</div>
        <label>{t(lang, "pseudonym")}
          <input value={pseudonym} onChange={(e) => setPseudonym(e.target.value)} maxLength={64} />
        </label>
        <span className="muted small">{t(lang, "joinHint")}</span>
        {!studyConsent && <label className="check">
          <input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} />
          <span>{t(lang, "consent")}</span>
        </label>}
        {err && <div className="err">{err}</div>}
        <button className="primary" disabled={busy || (!pseudonym && !code)}>{t(lang, "join")}</button>
      </form>
    </div>
  );
}

export default function App() {
  const [, force] = useState(0);
  if (window.location.pathname.startsWith("/teacher")) return <Teacher />;
  if (!auth.learner()) return <Join onJoined={() => force((n) => n + 1)} />;
  return <Workspace onLogout={() => { auth.setLearner(null); force((n) => n + 1); }} />;
}
