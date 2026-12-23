// Pure helpers for Home's one-screen board (2026-12-09).
import { freshTotals } from "./fresh.js";
const nums = (rows, k) => rows.map((r) => (r && Number.isFinite(r[k]) ? r[k] : 0));

// Tile sparklines: pay and model pay per hour over the last 24 full hours (live when connected), and
// the last 13 full days' totals. The hour and the day in progress are left out, so the lines don't
// always dip at the end (2026-12-09).
export function sparks(home, live, nowS = NaN) {
  const H = home || {}, T = freshTotals(live, nowS);
  const live24 = T && Array.isArray(T.hourly) ? T.hourly : null;
  const hourly = (live24 || (Array.isArray(H.hourly) ? H.hourly : [])).slice(-25, -1);
  return { today: nums(hourly, "total"), model: nums(hourly, "inference"), sandbox: nums(hourly, "sandbox"), week: Array.isArray(H.daily14) ? nums(H.daily14.slice(0, -1), "total") : [] };
}

const WORD = { needs_machines: "Needs Macs", balanced: "Balanced", crowded: "Crowded" };
// The market's best models by yield per Mac-hour; yours always stays on the list. busy_now is the
// share of the model's Macs serving right now, from /api/scores (the same 5-minute sample the Market
// page's "Busy now" uses), since busy_pct is Darkbloom's 24-hour average and lags the evening
// (Qwen 4 read 63% while 29% were busy, 2026-12-09). The market's id can be a short alias
// (gemma-4-26b for gemma-4-26b-qat-4bit), so a load id that starts with it matches too.
const nowPct = (load, id) => {
  if (!Array.isArray(load) || typeof id !== "string") return null;
  const L = load.find((x) => x && x.model === id) || load.find((x) => x && typeof x.model === "string" && x.model.startsWith(id + "-"));
  return L && Number.isFinite(L.now) ? Math.round(L.now * 1000) / 10 : null;
};
// Macs like yours: the M5 Max Macs that have the model loaded, and how many are working (advisor
// peers). The network's busy share is mostly Ultras, which Darkbloom fills first (Qwen 4: 24 of 25
// Ultras busy, 2 of 14 Max, 2026-12-09), so this is the figure that says whether jobs reach a Max.
const findModel = (list, id) => !Array.isArray(list) || typeof id !== "string" ? null
  : list.find((x) => x && x.model === id) || list.find((x) => x && typeof x.model === "string" && x.model.startsWith(id + "-")) || null;
const likeYours = (peers, id) => {
  const P = findModel(peers, id);
  return P && Number.isFinite(P.macs) && P.macs > 0 && Number.isFinite(P.serving) ? { busy: P.serving, macs: P.macs } : null;
};
export function marketTop(rows, n = 4, load = null, peers = null) {
  if (!Array.isArray(rows) || !rows.length) return [];
  const y = (r) => (Number.isFinite(r.yield_h) ? r.yield_h : -Infinity);
  const sorted = rows.filter(Boolean).slice().sort((a, b) => y(b) - y(a));
  let top = sorted.slice(0, n);
  const mine = sorted.find((r) => r.yours);
  if (mine && !top.includes(mine)) top = [...sorted.slice(0, n - 1), mine];
  return top.map((r) => ({ name: r.name, yield_h: Number.isFinite(r.yield_h) ? r.yield_h : null, busy_pct: r.busy_pct ?? null,
    no_mac_7d: Number.isFinite(r.no_mac_7d_pct) ? r.no_mac_7d_pct : null, last_hour: r.last_hour || null, busy_now: nowPct(load, r.model), like: likeYours(peers, r.model),
    machines: r.machines ?? null, status: r.status_7d || r.status, word: WORD[r.status_7d || r.status] || "—", yours: !!r.yours }));
}

// The payout row: model payouts from the last hour and the last Sandbox payout (within a day),
// newest first. recent holds Sandbox payouts too, so the last one is added only when it isn't there
// (it showed twice, once under its raw id; 2026-12-23).
export function ticker(recent, lastSandbox, nowS, n = 8, nameOf = (m) => m) {
  const items = (Array.isArray(recent) ? recent : [])
    .filter((r) => r && Number.isFinite(r.t) && nowS - r.t <= 3600)
    .map((r) => ({ t: r.t, label: nameOf(r.model), usd: r.usd, sandbox: /^sandbox/.test(r.model || "") }));
  if (lastSandbox && Number.isFinite(lastSandbox.t) && nowS - lastSandbox.t <= 86400 && !items.some((x) => x.sandbox && x.t === lastSandbox.t))
    items.push({ t: lastSandbox.t, label: lastSandbox.model ? nameOf(lastSandbox.model) : "Sandbox", usd: lastSandbox.usd, sandbox: true, old: nowS - lastSandbox.t > 3600 });
  items.sort((a, b) => b.t - a.t);
  // a Sandbox payout is the one worth seeing: keep the newest even behind a run of model payouts
  const top = items.slice(0, n), sb = items.find((x) => x.sandbox);
  return !sb || top.includes(sb) ? top : [...top.slice(0, n - 1), sb];
}

// The live feed only while it's fresh: the same 90 s cut-off as Home's "live" word, so the tiles
// never show a frozen live view while the strip says the feed is off (review, 2026-12-09).
export const freshLive = (L, nowS) => (L && Number.isFinite(L.now) && nowS - L.now < 90 ? L : null);

// Home's Sandbox panel: today's newest jobs, or the newest few from before when today has none.
// payments: sandbox.json (5-minute, with lengths); recent: the live payouts, which can be newer.
export function sandboxJobs(payments, recent, day, dayOf, n = 5) {
  const list = (Array.isArray(payments) ? payments : []).filter((p) => p && Number.isFinite(p.t)).map((p) => ({ t: p.t, model: p.model, usd: p.usd, busy: Number.isFinite(p.busy) ? p.busy : null }));
  const newest = list.reduce((m, p) => Math.max(m, p.t), 0);
  for (const r of Array.isArray(recent) ? recent : []) if (r && /^sandbox/.test(r.model || "") && r.t > newest) list.push({ t: r.t, model: r.model, usd: r.usd, busy: null });
  list.sort((a, b) => b.t - a.t);
  const today = list.filter((p) => dayOf(p.t) === day);
  return today.length ? { today: true, rows: today.slice(0, n) } : { today: false, rows: list.slice(0, Math.min(3, n)) };
}

// This Studio against the Sandbox network (market.json whole.sandbox): jobs in the last 24 hours
// and what an even share across the Macs online would be. Null when either side is missing.
export function sandboxShare(S) {
  if (!S || !Number.isFinite(S.jobs_24h) || !Number.isFinite(S.ours_jobs_24h) || !(S.macs_online > 0)) return null;
  const even = S.jobs_24h / S.macs_online;
  return { jobs: S.jobs_24h, ours: S.ours_jobs_24h, macs: S.macs_online, even: Math.round(even),
    verdict: even < 3 ? "quiet" : S.ours_jobs_24h >= even * 0.8 ? "share" : S.ours_jobs_24h >= even * 0.4 ? "under" : "low" };
}

// Words for the Sandbox slots: "Busy: macOS 0/2 · Linux 0/1". A live job names its slot.
export function slotWords(slots, live) {
  if (!slots) return null;
  const on = live && live.running ? ((live.profile || "macos_arm64").startsWith("linux") ? "linux" : "macos") : null;
  const known = Object.entries(slots).filter(([, v]) => v && Number.isFinite(v.total) && (live || Number.isFinite(v.free)));
  if (!known.length) return null;
  return "Busy: " + known.sort(([a]) => (a === "macos" ? -1 : 1))
    .map(([k, v]) => `${k === "macos" ? "macOS" : "Linux"} ${live ? (k === on ? Math.min(v.total, 1) : 0) : v.total - v.free}/${v.total}`).join(" · ");
}
