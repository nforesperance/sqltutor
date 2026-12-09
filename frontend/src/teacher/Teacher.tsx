import { useEffect, useState } from "react";
import { api, ApiError, auth } from "../api";

// The teacher console is in French: it is used by the course team at UQAM.
type Tab = "cohort" | "policies" | "bounds" | "codes" | "events";

export default function Teacher() {
  const [authed, setAuthed] = useState(!!auth.teacher());
  const [pw, setPw] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>("cohort");

  if (!authed) {
    return (
      <div className="center-page">
        <form className="form card" onSubmit={async (e) => {
          e.preventDefault();
          try { auth.setTeacher((await api.teacherLogin(pw)).token); setAuthed(true); }
          catch (x) { setErr((x as Error).message); }
        }}>
          <h2 style={{ margin: 0 }}>Console enseignante</h2>
          <label>Mot de passe<input type="password" value={pw} onChange={(e) => setPw(e.target.value)} autoFocus /></label>
          {err && <div className="err">{err}</div>}
          <button className="primary">Entrer</button>
        </form>
      </div>
    );
  }
  const logout = () => { auth.setTeacher(null); setAuthed(false); };
  return (
    <div className="app">
      <header className="topbar">
        <h1>Console enseignante</h1>
        <nav className="tabs" style={{ border: "none" }}>
          {([["cohort", "Cohorte"], ["policies", "Politiques"], ["bounds", "Bornes et disponibilité"],
             ["codes", "Codes"], ["events", "Journal"]] as [Tab, string][]).map(([k, l]) =>
            <button key={k} className={tab === k ? "on" : ""} onClick={() => setTab(k)}>{l}</button>)}
        </nav>
        <span className="spacer" />
        <button onClick={async () => {
          const b = await api.exportZip();
          const a = document.createElement("a");
          a.href = URL.createObjectURL(b); a.download = "sqltutor-export.zip"; a.click();
        }} title="Seuls les étudiants ayant consenti sont exportés">Exporter les données</button>
        <button onClick={logout}>Quitter</button>
      </header>
      <div className="teacher">
        <Guard onAuthFail={logout}>
          {tab === "cohort" && <Cohort />}
          {tab === "policies" && <Policies />}
          {tab === "bounds" && <Bounds />}
          {tab === "codes" && <Codes />}
          {tab === "events" && <Events />}
        </Guard>
      </div>
    </div>
  );
}

function Guard({ children, onAuthFail }: { children: React.ReactNode; onAuthFail: () => void }) {
  useEffect(() => {
    api.overview().catch((e) => { if (e instanceof ApiError && e.status === 401) onAuthFail(); });
  }, [onAuthFail]);
  return <>{children}</>;
}

function heat(p: number) {
  const h = Math.round(p * 120);
  return { background: `hsl(${h} 60% 45% / .25)` };
}

function Cohort() {
  const [d, setD] = useState<any>(null);
  useEffect(() => { api.overview().then(setD); const id = setInterval(() => api.overview().then(setD), 15000);
    return () => clearInterval(id); }, []);
  if (!d) return <div className="muted">…</div>;
  return (
    <div className="card" style={{ overflowX: "auto" }}>
      <p className="muted small">État par étudiant : réussites, aide consommée, politiques reçues, maîtrise estimée par
        concept. Aucune note, aucun classement. Actualisé toutes les 15 s.</p>
      <table className="cohort">
        <thead><tr>
          <th className="left">Pseudonyme</th><th>Groupe</th><th title="A consenti à l'étude">Consent.</th><th>Réussis</th><th>Essayés</th><th>Aides</th><th>Exemples à compléter</th>
          <th>Pré</th><th>Post</th><th className="left">Politiques</th>
          {d.kcs.map((k: any) => <th key={k.id} title={k.name}>{k.id}</th>)}
        </tr></thead>
        <tbody>{d.learners.map((l: any) => (
          <tr key={l.id}>
            <td className="left">{l.pseudonym}</td><td>{l.subgroup}</td><td>{l.consent ? "✓" : "—"}</td><td>{l.solved}</td><td>{l.attempted}</td>
            <td>{l.help_turns}</td><td>{l.bottom_outs}</td><td>{l.pre}</td><td>{l.post}</td>
            <td className="left">{l.policies.join(", ")}</td>
            {d.kcs.map((k: any) => <td key={k.id}><span className="heat" style={heat(l.mastery[k.id])}>
              {Math.round(l.mastery[k.id] * 100)}</span></td>)}
          </tr>))}
        </tbody>
      </table>
    </div>
  );
}

function Policies() {
  const [p, setP] = useState<any>(null);
  const [s, setS] = useState<any>(null);
  const load = () => { api.policies().then(setP); api.settings().then(setS); };
  useEffect(load, []);
  if (!p || !s) return <div className="muted">…</div>;
  const published = p.policies.filter((x: any) => x.published);
  const assign = async (key: string, policy: string) => { await api.putSetting(key, { policy: policy || null }); load(); };
  const cur = (key: string) => s.settings[key]?.value?.policy ?? "";
  return (
    <>
      <div className="card">
        <h3 style={{ marginTop: 0 }}>Attribution par unité</h3>
        <p className="muted small">S'applique à la prochaine interaction. Les expériences actives et les règles de bascule passent
          avant cette attribution ; chaque attribution est journalisée avec son auteur.</p>
        {s.units.map((u: any) => (
          <div className="row" key={u.id} style={{ marginBottom: 6 }}>
            <b style={{ width: 40 }}>{u.id}</b><span style={{ width: 260 }}>{u.title.fr}</span>
            <select value={cur(`assign:unit:${u.id}`)} onChange={(e) => assign(`assign:unit:${u.id}`, e.target.value)}>
              <option value="">(politique par défaut)</option>
              {published.map((x: any) => <option key={x.id} value={x.id}>{x.name.fr} — {x.theory_name.fr}</option>)}
            </select>
          </div>))}
      </div>
      <div className="card">
        <h3 style={{ marginTop: 0 }}>Ce que fait chaque politique</h3>
        <p className="muted small">Politique effective après héritage et composition : le coup joué à chaque niveau d'aide
          (0 rien, 1 symptôme, 2 localisation, 3 règle ou exemple, 4 requête à compléter) et les paramètres appliqués.</p>
        <table className="cohort">
          <thead><tr><th className="left">Politique</th><th className="left">Théorie</th><th>Initiative</th><th>Seuil</th>
            <th>Départ</th><th>Plafond</th><th>Règle de niveau</th>{[0, 1, 2, 3, 4].map((l) => <th key={l}>N{l}</th>)}
            <th>Réussite</th></tr></thead>
          <tbody>{p.policies.map((x: any) => (
            <tr key={x.id} style={{ opacity: x.published ? 1 : .6 }}>
              <td className="left">{x.name.fr}{!x.published && " (brouillon)"}</td><td className="left">{x.theory_name.fr}</td>
              <td>{x.params.initiative}</td><td>{x.params.help_gate_attempts}</td><td>{x.params.start_level}</td>
              <td>{x.params.max_level}</td><td>{x.params.level_rule}</td>
              {[0, 1, 2, 3, 4].map((l) => <td key={l} className="small">{x.moves[l]}</td>)}<td className="small">{x.on_success}</td>
            </tr>))}</tbody>
        </table>
      </div>
      <div className="card">
        <h3 style={{ marginTop: 0 }}>Règles de bascule (expert)</h3>
        <p className="muted small">Enveloppe : au plus {p.envelope.max_switches_per_exercise} bascules par exercice, {p.envelope.cooldown_submissions} soumissions
          entre deux bascules, et jamais vers moins d'aide quand l'étudiant échoue.</p>
        {p.rules.map((r: any) => <div key={r.id}><b>{r.id}</b> {r.active ? "" : "(inactive)"} → {r.to} : {r.note}
          <code className="small muted"> {JSON.stringify(r.when)}</code></div>)}
        <h3>Expériences</h3>
        {p.experiments.map((e: any) => <div key={e.id}><b>{e.id}</b> [{e.kind}] {e.active ? "active" : "inactive"} — {e.description}</div>)}
      </div>
    </>
  );
}

function Bounds() {
  const [s, setS] = useState<any>(null);
  const [scope, setScope] = useState("bounds:course");
  const load = () => api.settings().then(setS);
  useEffect(() => { load(); }, []);
  if (!s) return <div className="muted">…</div>;
  const b = s.settings[scope]?.value ?? {};
  const set = async (k: string, v: unknown) => { await api.putSetting(scope, { ...b, [k]: v }); load(); };
  const num = (k: string, label: string, note?: string) => (
    <label className="row">{label}
      <input type="number" min={0} style={{ width: 80 }} value={b[k] ?? ""} onChange={(e) =>
        set(k, e.target.value === "" ? null : Number(e.target.value))} />
      {note && <span className="muted small">{note}</span>}
    </label>);
  return (
    <>
      <div className="card form" style={{ width: "100%" }}>
        <h3 style={{ margin: 0 }}>Bornes d'usage de l'aide</h3>
        <p className="muted small">La politique dit quoi dire ; les bornes disent quand et combien. Elles ne peuvent que restreindre.</p>
        <label className="row">Portée
          <select value={scope} onChange={(e) => setScope(e.target.value)}>
            <option value="bounds:course">Tout le cours</option>
            {s.units.map((u: any) => <option key={u.id} value={`bounds:unit:${u.id}`}>Unité {u.id}</option>)}
            {s.exercises.map((x: any) => <option key={x.id} value={`bounds:exercise:${x.id}`}>Exercice {x.id}</option>)}
          </select>
        </label>
        {num("max_level", "Niveau d'aide maximal (0-4)", b.max_level === 4 || b.max_level === undefined ? "" : "Au-dessous de 4, aucun exemple à compléter n'est donné : un étudiant bloqué devra passer l'exercice.")}
        {num("help_gate_attempts", "Soumissions avant que l'aide s'ouvre")}
        {num("min_seconds_between", "Secondes minimales entre deux aides", (b.min_seconds_between ?? 0) > 180 ? "Plus de trois minutes rend l'étayage difficile à utiliser pendant une séance." : "")}
        <label className="check"><input type="checkbox" checked={b.require_submission_between ?? true}
          onChange={(e) => set("require_submission_between", e.target.checked)} />
          <span>Exiger une nouvelle soumission entre deux niveaux d'aide</span></label>
        <label className="check"><input type="checkbox" checked={!!b.help_suspended}
          onChange={(e) => set("help_suspended", e.target.checked)} /><span>Suspendre l'aide (par exemple pendant une évaluation)</span></label>
      </div>
      <div className="card">
        <h3 style={{ marginTop: 0 }}>Disponibilité</h3>
        {s.units.map((u: any) => {
          const key = `available:unit:${u.id}`;
          const on = s.settings[key]?.value?.available ?? true;
          return <label key={u.id} className="check"><input type="checkbox" checked={on}
            onChange={async (e) => { await api.putSetting(key, { available: e.target.checked }); load(); }} />
            <span>Unité {u.id} — {u.title.fr}</span></label>;
        })}
        <label className="check"><input type="checkbox" checked={s.settings["assessment:post_open"]?.value?.open ?? true}
          onChange={async (e) => { await api.putSetting("assessment:post_open", { open: e.target.checked }); load(); }} />
          <span>Évaluation finale ouverte</span></label>
      </div>
    </>
  );
}

function Codes() {
  const [n, setN] = useState(30);
  const [group, setGroup] = useState("");
  const [codes, setCodes] = useState<string[]>([]);
  return (
    <div className="card form" style={{ width: "100%" }}>
      <h3 style={{ margin: 0 }}>Codes de participation</h3>
      <p className="muted small">Distribuez un code par étudiant : il remplace tout nom. Les codes ne sont affichés qu'une fois
        (seule leur empreinte est conservée) ; copiez-les maintenant.</p>
      <div className="row">
        <label className="row">Nombre<input type="number" min={1} max={500} value={n} onChange={(e) => setN(Number(e.target.value))} style={{ width: 80 }} /></label>
        <label className="row">Sous-groupe<input value={group} onChange={(e) => setGroup(e.target.value)} placeholder="ex. TP-A" /></label>
        <button className="primary" onClick={async () => setCodes((await api.codes(n, group)).codes)}>Générer</button>
      </div>
      {codes.length > 0 && <pre>{codes.join("\n")}</pre>}
    </div>
  );
}

function Events() {
  const [ev, setEv] = useState<any[]>([]);
  useEffect(() => { api.events(300).then((r) => setEv(r.events)); }, []);
  return (
    <div className="card events">
      {ev.map((e) => <div key={e.id}><span className="muted">{e.ts.slice(11, 19)}</span> <b>{e.type}</b> {e.exercise_id ?? ""}{" "}
        <span className="muted">{JSON.stringify(e.data).slice(0, 220)}</span></div>)}
    </div>
  );
}
