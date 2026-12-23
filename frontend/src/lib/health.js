// The System page's health grid (2026-12-09): the advisor's checks on up to 14 lights, so "fine"
// shows too. A light takes its worst check (bad > warn > info > ok). Some checks only speak up on
// trouble: their light is ok when silent. The rest always report, so silence there is "No reading",
// and no checks at all is "No reading" everywhere, never all green.
const RANK = { ok: 0, info: 1, warn: 2, bad: 3 };
export const SLOTS = [
  ["running", "Darkbloom", ["running"], null],
  ["online", "Online", ["network", "fleet", "feeds"], "No outage seen"],
  ["approved", "Approved", ["approved", "switch"], null],
  ["model", "Model loaded", ["loaded"], null],
  ["jobs", "Getting jobs", ["jobs"], null],
  ["demand", "Demand", ["demand"], null],
  ["paid", "Being paid", ["unpaid", "pay_gap", "sandbox_pay"], null],
  ["sandbox", "Sandbox", ["sandbox", "sandbox_down"], null],
  ["power", "Power", ["ups"], null],
  ["storage", "Cache drive", ["cache"], null],
  // WindowServer's leak (2026-12-10: macOS killed it at ~306k handles and logged the owner out)
  ["display", "Display server", ["windowserver"], null],
  ["manager", "Manager", ["managers", "combo"], "Only our watchdog"],
  ["update", "Updates", ["update", "update_check"], "No update issues"],
  ["data", "Dashboard data", ["stale", "history", "unpaid_record", "settings"], "Up to date"],
];

// What a live Sandbox job explains (as the header pill: App.jsx SB_EXPLAINS).
const SB_EXPLAINS = ["loaded", "approved", "switch", "jobs"];

// live: the header pill's corrections from the live feed (App.jsx liveFlags). sandboxRunning: a
// trouble check a Sandbox job explains reads "Paused for a Sandbox job"; jobsBack: jobs came back
// since the check, so the jobs light is ok. Without them the checks stand as given.
// hidden: lights this Mac can't have a reading for (lib/mac.js); a check for one still brings it back.
export function healthGrid(checks, live = {}, hidden = []) {
  let list = Array.isArray(checks) ? checks.filter((c) => c && typeof c === "object") : [];
  const trouble = (c) => c.level === "warn" || c.level === "bad";
  list = list.map((c) =>
    live.sandboxRunning && SB_EXPLAINS.includes(c.id) && trouble(c) ? { ...c, level: "info", label: "Paused for a Sandbox job", detail: c.label, fix: null }
      : live.jobsBack && c.id === "jobs" && trouble(c) ? { ...c, level: "ok", label: "Jobs are coming in again", detail: null, fix: null }
        : c);
  return SLOTS.filter(([key, , ids]) => !hidden.includes(key) || list.some((c) => ids.includes(c.id) && c.level in RANK)).map(([key, title, ids, quietOk]) => {
    const mine = list.filter((c) => ids.includes(c.id) && c.level in RANK);
    const worst = mine.reduce((a, c) => (!a || RANK[c.level] > RANK[a.level] ? c : a), null);
    // text: what the light says. Healthy: its detail (the model, the job count), which says more
    // than "Model loaded" under the title Model loaded. Trouble: the problem itself.
    if (worst) return { key, title, level: worst.level, label: worst.label, detail: worst.detail || null, fix: worst.fix || null,
      text: (worst.level === "ok" && worst.detail) || worst.label };
    if (list.length && quietOk) return { key, title, level: "ok", label: quietOk, detail: null, fix: null, text: quietOk };
    return { key, title, level: "none", label: "No reading", detail: null, fix: null, text: "No reading" };
  });
}
