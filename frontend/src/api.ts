// Typed client for the tutor API. The token lives in localStorage (guarded: it
// may be unavailable in private windows, in which case the session is in-memory).

export type Lang = "fr" | "en";

export interface QueryResult {
  ok: boolean;
  columns: string[];
  rows: unknown[][];
  truncated: boolean;
  error_category: string | null;
  error_code: string | null;
  error_message: string | null;
  engine: string;
  emulated: boolean;
  notes: string[];
  elapsed_ms: number;
}

export interface TutorTurn { id: string; text: string; level: number | null; trigger: string }
export interface HelpState { available: boolean; reason: string | null }
export interface ChatMsg { role: "learner" | "tutor"; text: string; ts?: string; turn_id?: string | null; rating?: number | null }
export interface Column { name: string; type: string; pk: boolean; references: string | null; nullable: boolean }
export interface ForeignKey { columns: string[]; references: string; ref_columns: string[] }
export interface Table { name: string; description: string; columns: Column[]; foreign_keys?: ForeignKey[] }
export interface Figure { src: string; caption: string; alt: string }
export interface DatasetInfo { id: string; title: string; description: string; diagram: Figure | null }

export interface Question {
  id: string; kind: "likert" | "choice" | "text" | "number"; prompt: string; scale: number; anchors: string[];
  multiple: boolean; required: boolean; options: { id: string; label: string }[];
}
export interface Questionnaire { id: string; when: "start" | "end" | "after_exercise"; title: string; intro: string; questions: Question[] }
export interface StudyConfig {
  consent: { text: string; version: string; required: boolean } | null;
  rate_tutor_turns: boolean; rating_reasons: string[]; questionnaires: Questionnaire[];
}
export interface StudyStatus { consent_answered: boolean; consent: boolean; consent_required: boolean; questionnaires_done: string[] }

export interface CourseView {
  course: { id: string; title: string; dialect: string };
  learner: { pseudonym: string; lang: Lang };
  kcs: { id: string; name: string }[];
  mastery: Record<string, number>;
  units: { id: string; title: string; available: boolean;
           exercises: { id: string; kcs: string[]; difficulty: number; status: string; title: string }[] }[];
  next: string | null;
  assessment: { enabled: boolean; pre_done?: boolean; post_done?: boolean; post_open?: boolean };
  engine: { key: string; label: string; personal: boolean; learner_oracle_allowed: boolean };
  study: StudyStatus;
}

export interface ExerciseView {
  id: string; unit: string; kcs: string[]; prompt: string; starter: string; ordered: boolean;
  title: string; source: string | null; figures: Figure[]; dataset: DatasetInfo;
  schema: Table[]; expected: { columns: string[]; rows: unknown[][] } | null;
  status: string; submissions: number; chat: ChatMsg[]; help: HelpState;
}

export interface SubmitResult {
  correct: boolean; message: string; detail: string | null; result: QueryResult; status: string;
  mastery: Record<string, number>; tutor: TutorTurn | null; help: HelpState;
}

const store = {
  get(k: string): string | null { try { return localStorage.getItem(k); } catch { return mem[k] ?? null; } },
  set(k: string, v: string | null) {
    try { v === null ? localStorage.removeItem(k) : localStorage.setItem(k, v); }
    catch { if (v === null) delete mem[k]; else mem[k] = v; }
  },
};
const mem: Record<string, string> = {};

export const auth = {
  learner: () => store.get("sqltutor.token"),
  teacher: () => store.get("sqltutor.teacher"),
  setLearner: (t: string | null) => store.set("sqltutor.token", t),
  setTeacher: (t: string | null) => store.set("sqltutor.teacher", t),
};

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

async function call<T>(method: string, path: string, body?: unknown, token?: string | null): Promise<T> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (token) headers.Authorization = `Bearer ${token}`;
  const r = await fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  if (!r.ok) {
    let msg = r.statusText;
    try { const j = await r.json(); msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail); } catch { /* */ }
    throw new ApiError(r.status, msg);
  }
  const ct = r.headers.get("content-type") || "";
  return (ct.includes("application/json") ? r.json() : r.blob()) as Promise<T>;
}

const L = () => auth.learner();
const T = () => auth.teacher();

export const api = {
  join: (b: { pseudonym?: string; code?: string; lang: Lang; consent: boolean }) =>
    call<{ token: string; pseudonym: string; lang: Lang }>("POST", "/api/join", b),
  course: () => call<CourseView>("GET", "/api/course", undefined, L()),
  setLang: (lang: Lang) => call("POST", "/api/lang", { lang }, L()),
  exercise: (id: string) => call<ExerciseView>("GET", `/api/exercises/${id}`, undefined, L()),
  run: (id: string, sql: string) => call<QueryResult>("POST", `/api/exercises/${id}/run`, { sql }, L()),
  submit: (id: string, sql: string) => call<SubmitResult>("POST", `/api/exercises/${id}/submit`, { sql }, L()),
  help: (id: string) =>
    call<{ tutor: TutorTurn | null; refused: string | null; help: HelpState }>("POST", `/api/exercises/${id}/help`, undefined, L()),
  chat: (id: string, message: string) =>
    call<{ tutor: TutorTurn }>("POST", `/api/exercises/${id}/chat`, { message }, L()),
  skip: (id: string) => call("POST", `/api/exercises/${id}/skip`, undefined, L()),
  assessment: (phase: string) => call<any>("GET", `/api/assessment/${phase}`, undefined, L()),
  assessmentRun: (phase: string, sql: string) => call<QueryResult>("POST", `/api/assessment/${phase}/run`, { sql }, L()),
  assessmentAnswer: (phase: string, item_id: string, sql: string) =>
    call("POST", `/api/assessment/${phase}/answer`, { item_id, sql }, L()),
  assessmentFinish: (phase: string) => call("POST", `/api/assessment/${phase}/finish`, undefined, L()),
  study: (lang: Lang) => call<StudyConfig>("GET", `/api/study?lang=${lang}`),
  consent: (given: boolean) => call<StudyStatus>("POST", "/api/consent", { given }, L()),
  answer: (qid: string, answers: Record<string, unknown>, scope = "") =>
    call("POST", `/api/questionnaires/${qid}`, { scope, answers }, L()),
  rate: (turn_id: string, value: number, reasons: string[] = []) =>
    call("POST", "/api/ratings", { turn_id, value, reasons }, L()),
  telemetry: (events: unknown[], keepalive = false) => {
    const token = L();
    if (!token) return Promise.resolve();
    return fetch("/api/telemetry", { method: "POST", keepalive,
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
      body: JSON.stringify({ events }) }).then(() => undefined, () => undefined);
  },
  oracleConnect: (b: { dsn: string; user: string; password: string }) =>
    call<{ connected: boolean; message?: string; datasets?: any }>("POST", "/api/oracle/connect", b, L()),
  oracleStatus: () => call<any>("GET", "/api/oracle/status", undefined, L()),
  oracleInstall: (replace: boolean) => call<any>("POST", "/api/oracle/install", { replace }, L()),
  oracleDisconnect: () => call("POST", "/api/oracle/disconnect", undefined, L()),

  teacherLogin: (password: string) => call<{ token: string }>("POST", "/api/teacher/login", { password }),
  overview: () => call<any>("GET", "/api/teacher/overview", undefined, T()),
  policies: () => call<any>("GET", "/api/teacher/policies", undefined, T()),
  settings: () => call<any>("GET", "/api/teacher/settings", undefined, T()),
  putSetting: (key: string, value: unknown) => call("PUT", "/api/teacher/settings", { key, value }, T()),
  codes: (n: number, subgroup: string) => call<{ codes: string[] }>("POST", "/api/teacher/codes", { n, subgroup }, T()),
  events: (limit = 200) => call<{ events: any[] }>("GET", `/api/teacher/events?limit=${limit}`, undefined, T()),
  exportZip: () => call<Blob>("GET", "/api/teacher/export", undefined, T()),
};
