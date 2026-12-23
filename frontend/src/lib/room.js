// The Control Room's numbers and states (2026-12-23), from the same live view and 5-minute files as
// the other pages, so the two never disagree. Pure: the clock and today's date are passed in.
// Design: docs/2026-12-23-ui-review/concept-v4.html
import { modelName, sandboxType, sameModel, mins, usd, usdSmart, num, plural } from "./format.js";
import { freshTotals, DATA_MAX_S } from "./fresh.js";
import { freshLive, slotWords, sandboxShare } from "./board.js";
import { sandboxStatus } from "./tiles.js";
import { spanRange } from "./payoff.js";
import { MAC, here } from "./mac.js";
import { pickMacs, macRows, macsHead } from "./macs.js";

// A Mac without the Sandbox add-on has no Sandbox row.
const laneless = (a, mac) => (mac.sandbox ? a : { ...a, lanes: a.lanes.filter((l) => l.key !== "sb") });
import { activity, reloading } from "./activity.js";
import { groupChanges, chartMarks, inTimeRows } from "./events.js";

const fin = Number.isFinite;
const LEVELS = { bad: 0, warn: 1, info: 2 };

// Where each kind of problem is in the scene. cam: the close-up; at: what the marker sits on.
// Kinds that aren't a place (old data, missing history) have no entry and get no "Show me".
const PLACE = {
  approved: ["link", "link"], running: ["link", "link"], network: ["link", "link"], jobs: ["link", "link"],
  loaded: ["core", "bay"], switch: ["core", "bay"], managers: ["core", "bay"], combo: ["core", "bay"],
  sandbox: ["slots", "slots"], sandbox_down: ["slots", "slots"],
  ups: ["core", "mac"], cache: ["core", "mac"], windowserver: ["core", "mac"], update: ["core", "mac"], update_check: ["core", "mac"],
};
const SHORT = { approved: "Link to Darkbloom: refused", running: "Darkbloom isn't running", network: "Link to Darkbloom: down", loaded: "Model bay: empty" };
const LINK_DOWN = ["approved", "running", "network"];

export function roomAlerts(problems) {
  return (Array.isArray(problems) ? problems : []).filter((p) => p && p.level !== "ok" && p.label)
    .map((p, i) => { const pl = PLACE[p.id]; return { key: `${p.id || "x"}-${i}`, id: p.id, mac: 0, level: p.level in LEVELS ? p.level : "warn", title: p.label, detail: p.detail || "", fix: p.fix || "", cam: pl ? pl[0] : null, at: pl ? pl[1] : null, short: SHORT[p.id] || p.detail || "" }; })
    .sort((a, b) => LEVELS[a.level] - LEVELS[b.level]);
}

// Slot names from the counts ("macOS 1", "macOS 2", "Linux"); the scene has room for three.
export function slotNames(slots) {
  const n = (k) => (slots && slots[k] && fin(slots[k].total) ? Math.max(0, Math.min(3, slots[k].total)) : 0);
  const list = (k, word) => [...Array(n(k)).keys()].map((i) => (n(k) > 1 ? `${word} ${i + 1}` : word));
  return [...list("macos", "macOS"), ...list("linux", "Linux")].slice(0, 3);
}

// How many Macs on the network, and how many of them are busy. Null when unknown or out of range,
// so the scene draws no ring instead of a made-up one.
const ring = (n, busy) => (fin(n) && n > 0 ? { n: Math.round(n), busy: fin(busy) ? Math.max(0, Math.min(Math.round(n), Math.round(busy))) : null } : null);

export function roomView({ home, live, sandbox, market, nowS, today, waited = 20, mac = MAC }) {
  const H = home || {}, n = H.now || {}, L = freshLive(live, nowS), T = freshTotals(L, nowS);
  const pick = (k) => (T && T[k]) || H[k] || null;
  const f = sandbox || {}, st = f.state || {}, P = L && L.pay && L.pay.ok ? L.pay : null;
  const stat = L && L.status && nowS - L.status.at <= 60 ? L.status : null;
  const S = L ? L.sandbox || {} : null;
  const on = !!(S && S.running), holding = on && !!S.starting;

  // ---- the model
  const loaded = stat && stat.now && Array.isArray(stat.now.model) ? stat.now.model : Array.isArray(n.model) ? n.model : [];
  const names = loaded.map(modelName).join(" + ");
  const reloaded = !!(S && !on && S.model_loaded_at && L.now - S.model_loaded_at < 600);
  const draining = holding && S.phase === "draining";
  const model = !L ? "unknown" : on && !draining ? "paused" : loaded.length ? "on" : reloaded || reloading(L) ? "paused" : stat ? "none" : "unknown";

  // ---- what needs him. A Sandbox job explains an unloaded model, a reload explains quiet minutes
  // (the same rules as Home and the header pill).
  const since = L && L.last_job_at ? Math.max(0, L.now - L.last_job_at) : null;
  const explained = (id) => (on && ["loaded", "approved", "switch", "jobs"].includes(id)) || (id === "jobs" && !on && (reloaded || reloading(L) || (since != null && since < 120)));
  const alerts = roomAlerts((H.problems || []).filter((p) => p && !explained(p.id)));
  const needs = alerts.filter((a) => a.level !== "info");
  const linkDown = alerts.some((a) => LINK_DOWN.includes(a.id) && a.level !== "info");
  const problem = linkDown || alerts.some((a) => a.level === "bad") || model === "none";
  const link = linkDown ? "down" : L ? "ok" : "unknown";

  // ---- the headline
  const lastSb = Math.max((P && P.last_sandbox && P.last_sandbox.t) || 0, (Array.isArray(f.payments) && f.payments[0] && f.payments[0].t) || 0);
  const quiet = !L ? null : since == null ? "No jobs yet" : `Last model job ${mins(since)} ago`;
  const sbAgo = lastSb ? `last one ${mins(Math.max(0, nowS - lastSb))} ago` : null;
  const nowSb = (stat && stat.now && stat.now.sandbox) || {};
  const accepting = (nowSb.accepting ?? st.accepting) !== false;
  const act = laneless(activity(live, nowS, { loaded: stat || loaded.length ? loaded.map(modelName) : null, accepting, lastSb }), mac);
  let head, sub;
  if (!L) {
    head = waited < 20 ? here("Connecting to the Studio…") : "Live feed off";
    sub = fin(H.updated) ? `Figures from ${mins(Math.max(0, nowS - H.updated))} ago` : "";
  } else if (problem && !on) {
    head = linkDown ? "Not earning" : model === "none" ? "No model jobs" : alerts[0].title;
    sub = [needs.length ? `${plural(needs.length, "thing")} need${needs.length === 1 ? "s" : ""} you` : null, quiet].filter(Boolean).join(" · ");
  } else if (on) {
    const age = S.since ? mins(Math.max(0, nowS - S.since)) : null;
    const os = (S.profile || "").startsWith("linux") ? "Linux slot" : "macOS slot";
    head = act.head;
    sub = [os, age ? `${age} so far` : null, draining ? "finishing model answers first" : "model paused"].filter(Boolean).join(" · ");
  } else {
    head = act.head;
    sub = [since == null || since >= 120 ? (reloaded ? "jobs coming back" : quiet) : null, mac.sandbox ? `Sandbox ${accepting ? "ready for a job" : "not taking jobs"}` : null, sbAgo].filter(Boolean).join(" · ");
  }

  // ---- slots. The live view knows one job at a time; which of two macOS slots it has isn't
  // reported, so the first one lights.
  const slots = slotNames(st.slots);
  const want = on ? ((S.profile || "macos").startsWith("linux") ? "Linux" : "macOS") : null;
  const slot = want ? slots.findIndex((s) => s.startsWith(want)) : -1;

  // ---- pay
  const day = pick("today"), yday = pick("yesterday"), eod = T && T.eod;
  const old = !!(day && day.day && today && day.day !== today);
  const money = { total: !old && day && fin(day.total) ? day.total : null, sandbox: !old && day && fin(day.sandbox) ? day.sandbox : null, models: !old && day && fin(day.inference) ? day.inference : null };
  const both = (money.sandbox || 0) + (money.models || 0);
  money.share = both > 0 ? (money.sandbox || 0) / both * 100 : null;
  money.note = old ? `No pay data yet for today · last figures: ${day.day}`
    : [yday && fin(yday.total) ? `Yesterday ${usd(yday.total)}` : null, eod && fin(eod.usd) ? `likely ${usd(eod.usd)} by midnight` : null].filter(Boolean).join(" · ");
  const pay = H.payoff || {}, pace = pay.pace || {}, bal = (P && P.balance) || H.balance || {};
  const range = spanRange(pace.days_left_7d, pace.days_left_30d);
  const rows = [
    ["Earning now", on && !draining ? "paid when it ends" : P && fin(P.rate_10m) ? usdSmart(P.rate_10m) + "/h" : "—", problem && !on && P && P.rate_10m === 0],
    ["Per day, last 7 days", usd(pace.per_day_7d)], ["Per day, last 30 days", usd(pace.per_day_30d)], ["Balance", usd(bal.balance_usd)]];
  const payoff = fin(pay.pct) ? { pct: Math.max(0, Math.min(100, pay.pct)), text: pay.pct >= 100 ? `${MAC.name} paid off` : `${MAC.name} ${Math.round(pay.pct)}% paid off${range ? ` · ${range} to go` : ""}` } : null;

  // ---- the network's Macs. Busy counts older than 15 minutes aren't "now".
  const W = (market && market.whole) || {}, ms = (W.inference && W.inference.models) || [], ws = W.sandbox || {};
  const fresh = !!(market && fin(market.updated) && nowS - market.updated <= DATA_MAX_S);
  const mine = ms.find((m) => loaded.some((x) => sameModel(m.model, x))) || (loaded.length ? null : ms.find((m) => m.yours)) || null;
  const net = { fresh, model: mine ? ring(mine.warm_now, fresh ? mine.running_now : null) : null, sandbox: ring(ws.macs_online, fresh ? ws.macs_busy : null), modelName: mine ? modelName(mine.model) : null };

  // ---- cards
  // the live check can leave the Sandbox out (null): then the 5-minute file's word stands
  const sbSt = { ...st, state: nowSb.state ?? st.state, accepting: nowSb.accepting ?? st.accepting }, sbKnown = sbSt.state != null || on;
  const sbT = sandboxStatus(sbSt, S, nowS, { mins }, lastSb || null);
  const share = sandboxShare(ws), words = slotWords(st.slots, S);
  const sbx = { state: !sbKnown ? "Not known yet" : L ? sbT.val : `Last seen: ${sbT.val.toLowerCase()}`, bad: !!L && sbKnown && sbT.tone === "warn", rows: [
    ["Your slots busy", words && L ? words.replace(/^Busy: /, "") : "—"],
    ["Today", !old && day && fin(day.sandbox) ? `${plural(day.sandbox_jobs || 0, "job")} · ${usd(day.sandbox)}` : "—"],
    ["Network, 24 h", share ? plural(share.jobs, "job") : "—"], ["Yours · even share", share ? `${num(share.ours)} · ${num(share.even)}` : "—"]] };
  const pm = T && Array.isArray(T.models) ? T.models.find((m) => loaded.some((x) => sameModel(m.model, x))) : null;
  const M = L && L.machine && !L.machine.error ? L.machine : null;
  const mdl = { state: !L ? (names ? `Last seen: ${names}` : "Not known yet") : model === "paused" ? (on ? "Paused for Sandbox" : `${names || "Model"} loading`) : model === "none" ? "Not loaded" : linkDown ? `${names || "Model"} · no jobs` : names ? `${names}${model === "on" ? (since != null && act.kind === "model" ? " · running" : draining ? " · finishing" : " · idle") : ""}` : "—",
    bad: model === "none" || (linkDown && !on), rows: [
      ["Today, all models", !old && day && fin(day.inference) ? `${plural(day.inference_jobs || 0, "job")} · ${usd(day.inference)}` : "—"],
      ["Pay while serving", pm && pm.today && fin(pm.today.per_hour) ? usdSmart(pm.today.per_hour) + "/h" : "—"],
      ["Last request", M && M.last_request_at ? `${mins(Math.max(0, nowS - M.last_request_at))} ago` : "—"]] };

  // ---- the checks
  const cs = stat && stat.why && Array.isArray(stat.why.checks) ? stat.why.checks : null;
  const good = (cs || []).filter((c) => c.level === "ok"), has = (id) => good.find((c) => c.id === id);
  const up = has("running");
  const ok = { known: !!cs, text: !cs ? "Waiting for the live checks." : `${good.length === cs.length ? "All " : ""}${good.length} check${good.length === 1 ? "" : "s"} pass${good.length === 1 ? "es" : ""}.`,
    list: [up && `Darkbloom ${up.detail || "running"}`, has("unpaid") && [has("unpaid").label, has("unpaid").detail].filter(Boolean).join(" · "),
      has("ups") && [has("ups").label, (has("ups").detail || "").split(",")[0]].filter(Boolean).join(" · "), has("cache") && "Cache drive passed"].filter(Boolean) };

  // ---- pay per hour
  const hourly = (Array.isArray(pick("hourly")) ? pick("hourly") : []).filter((r) => r && fin(r.t)).slice(-24);
  const current = !!T || (fin(H.updated) && nowS - H.updated < DATA_MAX_S);
  const marks = chartMarks(groupChanges(f.changes, mins), inTimeRows(hourly), { gap: 5, max: 3 });
  const hours = hourly.map((r, i) => ({ t: r.t, sb: fin(r.sandbox) ? r.sandbox : 0, inf: fin(r.inference) ? r.inference : 0, now: current && i === hourly.length - 1, mark: marks.find((m) => m.i === i) || null }));
  const top = (k) => hours.reduce((m, r) => Math.max(m, r[k]), 0);

  // ---- the account's other Macs, when there are any (macs.py)
  const thisMac = { name: MAC.name, modelName: names || null, slots, link, model, slot, since, act: act.kind, accepting: accepting && link === "ok" };
  const many = pickMacs(T, H);
  const rowsMacs = macRows(many, nowS, !L ? null : linkDown ? { kind: "down", words: "no jobs coming" } : on ? { kind: "sandbox", words: "running Sandbox" } : model === "none" ? { kind: "down", words: "no model loaded" }
    : !loaded.length && act.kind === "loading" ? { kind: "ready", words: "model reloading" } : act.kind === "model" ? { kind: "model", words: "running model jobs" } : { kind: "ready", words: "ready, no job now" });
  const other = (r) => ({ name: r.name, modelName: r.model, slots: [], link: ["gone", "unknown"].includes(r.kind) ? "unknown" : "ok", model: r.model ? "on" : "paused", slot: -1, since: null,
    act: r.kind === "model" ? "model" : "idle", accepting: true, words: r.words });

  if (many) {
    const like = rowsMacs.filter((r) => mine && r.rawModel && sameModel(mine.model, r.rawModel));
    if (net.model) net.model.mine = Math.max(1, like.length);
    if (net.sandbox) net.sandbox.mine = mac.sandbox ? 1 : 0;
    if (payoff) payoff.text = payoff.text.replace(MAC.name, "All Macs");
  }

  return {
    mode: problem && !on ? "problem" : on ? "sandbox" : L ? "normal" : "offline",
    live: !!L, asOf: L ? L.now : fin(H.updated) ? H.updated : null,
    head, sub, act, alerts, needs: needs.length, ok, money, rows, payoff, sbx, mdl, net,
    hours, maxSb: top("sb"), maxInf: top("inf"),
    macs: many ? rowsMacs.map((r) => (r.local ? thisMac : other(r))) : [thisMac], rowsMacs, macsHead: many ? macsHead(rowsMacs) : null,
  };
}

// What one job paid, small amounts in full: a model job pays about $0.00004.
export const jobUsd = (v) => (!(v > 0) ? "" : v >= 0.01 ? usd(v, 2) : "$" + v.toFixed(Math.min(8, 1 - Math.floor(Math.log10(v)))).replace(/0+$/, ""));

// Jobs paid since the last look, for the sparks: only rows newer than `seen`, oldest first.
// seen: null on the first look, which plays nothing back.
export function newPay(recent, seen) {
  const list = (Array.isArray(recent) ? recent : []).filter((r) => r && fin(r.t));
  const newest = list.reduce((m, r) => Math.max(m, r.t), seen || 0);
  if (seen == null) return { seen: newest, jobs: [] };
  return { seen: newest, jobs: list.filter((r) => r.t > seen && r.model !== "base_reward").sort((a, b) => a.t - b.t).map((r) => ({ kind: /^sandbox/.test(r.model || "") ? "sb" : "inf", usd: fin(r.usd) ? r.usd : null, name: /^sandbox/.test(r.model || "") ? sandboxType(r.model) : null, ...(r.mac ? { mac: r.mac } : {}) })) };
}
