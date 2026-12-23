import { here } from "./mac.js";
// How old is too old (2026-12-23, audit items 8 and 12): one place for the rules, so a tile, the
// header and the health lights can't disagree about what still counts as current. Pure.
export const PAY_MAX_S = 600;      // live pay totals: checked every 15 s
export const DATA_MAX_S = 900;     // the 5-minute files: three missed runs

// The live pay totals, only while the pay feed works and they are recent. Else null, and the page
// uses the 5-minute file. Old totals used to win over newer files.
export function freshTotals(L, nowS) {
  const p = L && L.pay, T = p && p.totals;
  if (!T || p.ok === false) return null;
  const at = Number.isFinite(p.polled_at) ? p.polled_at : T.at;
  return Number.isFinite(at) && nowS - at > PAY_MAX_S ? null : T;
}

// The header's words while there is no fresh live status. waited: seconds since the page opened;
// feedOn: the feed itself is up and only its status part failed.
// Known problems from the last check stay on screen; "fine" is never claimed from an old check.
export function offlineStatus(h, nowS, waited, feedOn = false) {
  const old = nowS - h.updated > DATA_MAX_S;
  const problems = Array.isArray(h.problems) ? h.problems : [];
  if (problems.length) return { pill: h.pill && h.pill.level !== "ok" ? h.pill : { level: problems[0].level, text: problems[0].label }, problems, connecting: false, old };
  return { pill: { level: "stale", text: waited < 20 ? here("Connecting to the Studio…") : feedOn ? "Live checks down" : "Live feed off" }, problems: [], connecting: waited < 20, old };
}

// Health lights from an old check: the green ones go gray ("not checked since"), since nobody has
// looked; trouble stays as it was last seen.
export function ageGrid(grid, ageS) {
  if (!(ageS > DATA_MAX_S)) return grid;
  return grid.map((x) => (x.level === "ok" || x.level === "info" ? { ...x, level: "none", text: "Not checked lately", label: `Last seen: ${x.label}`, fix: null } : x));
}
