// Interaction telemetry for the study: batched, best effort, never blocks the UI.
// The server keeps these events only for learners who consented.
import { api } from "./api";

type Ev = { type: string; exercise_id?: string | null; t: number; data: Record<string, unknown> };
const queue: Ev[] = [];
let timer: number | undefined;
let enabled = false;

export function setTelemetry(on: boolean) { enabled = on; if (!on) queue.length = 0; }

// Extra fields merged into every event while set: the assessment screens use it so that
// page-level events (focus, copy) also say which test and item they happened on.
let context: Record<string, unknown> = {};
export function setTelemetryContext(c: Record<string, unknown>) { context = c; }

export function track(type: string, data: Record<string, unknown> = {}, exercise_id?: string | null) {
  if (!enabled) return;
  queue.push({ type, exercise_id: exercise_id ?? null, t: Date.now(), data: { ...context, ...data } });
  if (queue.length >= 40) flush();
  else if (timer === undefined) timer = window.setTimeout(flush, 3000);
}

/** Send queued events. Learner actions await it first, so the server logs interaction
 *  events before the run / submit / help request they preceded. */
export function flush(keepalive = false): Promise<void> {
  if (timer !== undefined) { window.clearTimeout(timer); timer = undefined; }
  if (!queue.length) return Promise.resolve();
  const batch = queue.splice(0, 100);
  return api.telemetry(batch, keepalive);
}

let installed = false;
let current: string | null = null;
export function setCurrentExercise(id: string | null) { current = id; }

/** Page-level listeners: focus and visibility, copies. Installed once. */
export function installPageTelemetry() {
  if (installed) return;
  installed = true;
  let hiddenAt: number | null = null;
  let blurAt: number | null = null;
  track("UI_SESSION", {
    viewport: [window.innerWidth, window.innerHeight], screen: [window.screen.width, window.screen.height],
    user_agent: navigator.userAgent, tz_offset_min: new Date().getTimezoneOffset(),
  });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") {
      hiddenAt = Date.now();
      track("UI_FOCUS", { state: "hidden" }, current);
      flush(true);
    } else {
      track("UI_FOCUS", { state: "visible", away_ms: hiddenAt ? Date.now() - hiddenAt : null }, current);
      hiddenAt = null;
    }
  });
  window.addEventListener("blur", () => { blurAt = Date.now(); track("UI_FOCUS", { state: "blur" }, current); });
  window.addEventListener("focus", () => {
    if (blurAt) track("UI_FOCUS", { state: "focus", away_ms: Date.now() - blurAt }, current);
    blurAt = null;
  });
  document.addEventListener("copy", (e) => {
    const el = (e.target as HTMLElement | null)?.closest?.("[data-copy-source]");
    const text = window.getSelection()?.toString() ?? "";
    track("UI_COPY", { source: el?.getAttribute("data-copy-source") ?? "other", length: text.length }, current);
  });
  window.addEventListener("pagehide", () => flush(true));
}
