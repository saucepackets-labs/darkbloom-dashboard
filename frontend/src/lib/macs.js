// Several Macs on one Darkbloom account (2026-12-23). macs.py finds them and splits the pay; this
// turns that into words. Pure. Null everywhere with one Mac, so nothing changes for it.
import { mins, modelName, plural } from "./format.js";
import { DATA_MAX_S } from "./fresh.js";

const fin = Number.isFinite;
export const pickMacs = (T, home) => {
  const M = (T && T.macs) || (home && home.macs) || null;
  return M && Array.isArray(M.macs) && M.macs.length > 1 ? M : null;
};

// Whose payoff it is: pay is counted for the whole account, so with several Macs it's everyone's.
export const payoffWho = (home, name, T = null) => (pickMacs(T, home) ? "All Macs" : name);

// What a Mac is doing, from Darkbloom's public list. That list can't see a Sandbox job: a Mac with
// no model loaded may be running one, so it is never called a fault. `here`: this Mac's live state.
export function macState(m, nowS, listAt, here = null) {
  if (m.local && here) return here;
  const old = !(fin(listAt) && nowS - listAt <= DATA_MAX_S), seen = fin(m.seen) ? mins(Math.max(0, nowS - m.seen)) : null;
  if (old) return { kind: "unknown", words: seen ? `last seen ${seen} ago` : "not checked lately" };
  if (!m.status) return { kind: "gone", words: seen ? `not listed for ${seen}` : "not listed" };
  if (!m.model) return { kind: "nomodel", words: "no model loaded" };
  const recent = m.status === "serving" || (fin(m.last_job) && nowS - m.last_job < 600);
  return recent ? { kind: "model", words: "running model jobs" } : { kind: "ready", words: "ready, no job now" };
}

export function macRows(M, nowS, here = null) {
  if (!M) return [];
  return M.macs.map((m) => ({ key: m.key, name: m.name, hardware: m.hardware, local: !!m.local, model: m.model ? modelName(m.model) : null, rawModel: m.model || null,
    lastJob: fin(m.last_job) ? m.last_job : null, pay: m.pay, ...macState(m, nowS, M.at, here) }))
    .sort((a, b) => (b.local ? 1 : 0) - (a.local ? 1 : 0));
}

// The table's lines under the Macs: pay that can't be put on one Mac, only when there is some.
export function sharedRows(M) {
  if (!M) return [];
  const any = (p) => p && ["today", "last24", "last7"].some((k) => p[k] && p[k].jobs > 0);
  return [["sandbox", "Sandbox, all Macs"], ["reward", "Base rewards"], ["unplaced", "Not matched to a Mac"]].filter(([k]) => any(M[k])).map(([key, name]) => ({ key, name, pay: M[key] }));
}

export const macTotal = (M, span) => [...M.macs.map((m) => m.pay), M.sandbox, M.reward, M.unplaced].reduce((s, p) => s + ((p && p[span] && p[span].micro) || 0), 0) / 1e6;

export function macsHead(rows) {
  const n = rows.filter((r) => ["model", "sandbox"].includes(r.kind)).length, gone = rows.filter((r) => r.kind === "gone").length;
  return [`${n} of ${plural(rows.length, "Mac")} running jobs`, gone ? `${gone} not listed` : null].filter(Boolean).join(" · ");
}
