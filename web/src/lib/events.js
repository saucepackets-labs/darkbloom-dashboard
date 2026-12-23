// The change log (sandbox.json changes, from changes.sh) as events: one row per event for the
// Sandbox page's Changes card, and marks for the pay charts (2026-12-23). Pure; mins is passed in.
export const CHANGE_BAD = new Set(["sandbox_down", "paused", "network_down", "check_failed"]);
export function changeLabel(c) {
  const v = (a, b) => (a ? `${a} → ${b}` : `${b}`);
  switch (c.kind) {
    case "macos": return `macOS ${v(c.from, c.to)}`;
    case "darkbloom": return c.from ? `Darkbloom ${v(c.from, c.to)}` : `Darkbloom ${c.to} installed`;
    case "addon": return `Sandbox add-on ${v(c.from, c.to)}`;
    case "host": return c.from ? `Sandbox re-enrolled (new host ${String(c.to).slice(0, 8)})` : `Sandbox enrolled (host ${String(c.to).slice(0, 8)})`;
    case "restart": return "Mac restarted";
    case "sandbox_down": return "Sandbox stopped taking jobs";
    case "sandbox_up": return "Sandbox back";
    case "paused": return "Sandbox paused";
    case "resumed": return "Sandbox resumed";
    case "network_down": return c.to === "net" ? "This Mac lost its internet" : "Darkbloom outage";
    case "network_up": return "Darkbloom back";
    case "check_failed": return `Update check failed: ${{ darkbloom: "Darkbloom", addon: "Sandbox add-on", macos: "macOS" }[c.from] || c.from} ${c.to}`;
    // a kind this page doesn't know yet, in plain words ("some_new_kind" -> "Some new kind")
    default: return String(c.kind || "change").replace(/_/g, " ").replace(/^./, (x) => x.toUpperCase());
  }
}

// One row per event (2026-11-16): an outage used to show as four rows ("stopped taking jobs",
// "paused", "back", "resumed") a few minutes apart, and an update as three. Changes within 15
// minutes of each other are one event, named by the most telling of them.
const RANK = { darkbloom: 0, addon: 0, macos: 0, host: 0, restart: 0, check_failed: 0, network_down: 1, sandbox_down: 2, paused: 3 };
const UP_OF = { network_down: "network_up", sandbox_down: "sandbox_up", paused: "resumed" };
export function groupChanges(list, mins) {
  const groups = [];
  for (const c of Array.isArray(list) ? list : []) {                       // newest first
    const g = groups[groups.length - 1];
    if (g && g[g.length - 1].t - c.t <= 900) g.push(c); else groups.push([c]);
  }
  return groups.map((g) => {
    const rep = [...g].sort((a, b) => (RANK[a.kind] ?? 9) - (RANK[b.kind] ?? 9))[0];
    const first = g[g.length - 1], last = g[0];
    const back = UP_OF[rep.kind] && g.find((x) => x.kind === UP_OF[rep.kind]);
    const gap = back ? mins(back.t - rep.t) : null;
    const label = rep.kind === "paused" && back ? `Sandbox paused for ${gap}`
      : back ? `${changeLabel(rep)} · back after ${gap}` : changeLabel(rep);
    return { ...rep, t: first.t, label, bad: CHANGE_BAD.has(rep.kind) && !back,
             before_jobs: first.before_jobs, before_days: first.before_days, before_per_day: first.before_per_day,
             after_jobs: last.after_jobs, after_days: last.after_days, after_per_day: last.after_per_day };
  });
}

// The words on a chart: updates by version, trouble by what it was. Null: not worth a mark.
function short(e) {
  switch (e.kind) {
    case "darkbloom": return { text: String(e.to), tone: "update" };
    case "addon": return { text: `add-on ${e.to}`, tone: "update" };
    case "macos": return { text: `macOS ${e.to}`, tone: "update" };
    case "restart": return { text: "restart", tone: "update" };
    case "network_down": return { text: e.to === "net" ? "no internet" : "outage", tone: "bad" };
    case "sandbox_down": return { text: "Sandbox down", tone: "bad" };
    default: return null;
  }
}

// Marks for a chart. indexOf(t): the bar an event falls in, or -1. Each marked bar gets
// {i, tone, notes[]} (notes go in the bar's tooltip, newest first) and the newest few that fit also
// get a text label: at least `gap` bars apart, at most `max`, so labels never run into each other.
// Twelve days in thirty had an event, so only the labelled ones get a line; the rest are dots.
export function chartMarks(events, indexOf, { gap = 5, max = 3 } = {}) {
  const by = new Map();
  for (const e of events || []) {            // newest first
    const s = short(e), i = s ? indexOf(e.t) : -1;
    if (i < 0) continue;
    const m = by.get(i) || { i, tone: s.tone, word: s.text, notes: [] };
    m.notes.push(e.label);
    by.set(i, m);
  }
  const marks = [...by.values()].sort((a, b) => b.i - a.i);
  let last = Infinity, n = 0;
  return marks.map(({ word, ...m }) => {
    const show = n < max && last - m.i >= gap;
    if (show) { last = m.i; n += 1; }
    return { ...m, label: show ? word : null };
  }).sort((a, b) => a.i - b.i);
}

// indexOf for rows with a start time t (the last row runs to `end`), and for rows with a day.
export const inTimeRows = (rows, end = Infinity) => (t) => {
  for (let i = rows.length - 1; i >= 0; i--) if (t >= rows[i].t) return i === rows.length - 1 && t >= end ? -1 : i;
  return -1;
};
export const inDayRows = (rows, dayOf) => (t) => { const d = dayOf(t); return rows.findIndex((r) => r.day === d); };
