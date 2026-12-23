// What this Studio is running right now: a Sandbox job, model jobs, or neither (2026-12-23).
// One answer for the top bar, Home's "Now" card and the 3D scene, so they can't disagree. Pure.
// The network's busy counts are other people's Macs and never come into it.
import { mins, plural } from "./format.js";
import { freshLive } from "./board.js";

export const SERVING_S = 120;   // a model job this recent still counts as "running model jobs"

// Nothing loaded, and that's expected: Darkbloom loads the model again on the next request after a
// Sandbox job, or is loading it now. The same 10 minutes as the health check (advisor.py), and its
// own word when it has one, so the header can't be red while the check says all is well.
export function reloading(L) {
  const S = L && L.sandbox;
  if (!S || S.running) return false;
  if (S.ended_at && L.now - S.ended_at < 600) return true;
  const st = L.status, c = st && L.now - st.at <= 60 && st.why && Array.isArray(st.why.checks) ? st.why.checks.find((x) => x && x.id === "loaded") : null;
  return !!c && c.level === "info";
}

// loaded: names of the loaded models, or null when not known. lastSb: when the last Sandbox job paid.
export function activity(live, nowS, { loaded = null, accepting = true, lastSb = 0 } = {}) {
  const L = freshLive(live, nowS);
  if (!L) return { kind: "unknown", word: "Not live", head: null, lanes: [] };
  const S = L.sandbox || {}, M = L.machine && !L.machine.error ? L.machine : {};
  const names = (loaded || []).join(" + ");
  const since = L.last_job_at ? Math.max(0, L.now - L.last_job_at) : null;
  const answers = Number.isFinite(M.running) ? M.running : 0;
  const reloaded = !!(!S.running && S.model_loaded_at && L.now - S.model_loaded_at < 600);
  const ago = S.since ? `${mins(Math.max(0, nowS - S.since))} so far` : null;
  const lane = (key, on, text) => ({ key, name: key === "sb" ? "Sandbox" : "Model", on, text });
  const join = (...x) => x.filter(Boolean).join(" · ");

  if (S.running) {
    const os = (S.profile || "").startsWith("linux") ? "Linux" : "macOS", n = S.jobs > 1 ? S.jobs : 1;
    const draining = !!S.starting && S.phase === "draining", between = !!S.starting && S.phase === "between";
    const word = between ? "Between Sandbox jobs" : S.starting ? "Sandbox job starting" : S.kind === "agent" ? "Sandbox agent" : n > 1 ? `${n} Sandbox jobs` : "Sandbox job";
    const head = between || S.starting ? word : S.kind === "agent" ? "Sandbox agent session" : n > 1 ? `${n} Sandbox jobs running` : "Sandbox job running";
    return { kind: "sandbox", word, head, lanes: [
      lane("sb", true, join(n > 1 ? plural(n, "job") : S.kind === "agent" ? `${os} agent session` : `${os} slot`, ago)),
      lane("inf", draining, draining ? (answers ? `Finishing ${plural(answers, "answer")} first` : "Finishing its answers first") : "Paused until Sandbox is done")] };
  }
  const sb = lane("sb", false, join(accepting ? "Ready, no job now" : "Not taking jobs", lastSb ? `last ${mins(Math.max(0, nowS - lastSb))} ago` : null));
  const serving = answers > 0 || (since != null && since < SERVING_S);
  // a job a minute ago doesn't mean one can come now: nothing loaded beats "running"
  if (loaded && !loaded.length && !answers && reloading(L)) return { kind: "loading", word: "Model reloading", head: "Model reloading", lanes: [sb, lane("inf", false, "Loads on the next request")] };
  if (loaded && !loaded.length && !reloaded) return { kind: "none", word: "No model loaded", head: "No model loaded", lanes: [sb, lane("inf", false, "Nothing loaded")] };
  if (serving) return { kind: "model", word: "Model jobs", head: "Running model jobs", lanes: [sb, lane("inf", true, join(names, answers ? `answering ${answers} now` : `last answer ${mins(since)} ago`))] };
  if (reloaded) return { kind: "loading", word: "Model reloaded", head: `${names || "Model"} reloaded`, lanes: [sb, lane("inf", false, "Jobs coming back")] };
  return { kind: "idle", word: "Waiting for jobs", head: "Waiting for jobs", lanes: [sb, lane("inf", false, join(names ? `${names} loaded` : null, since == null ? "no jobs yet" : `no jobs for ${mins(since)}`))] };
}
